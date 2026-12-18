"""`relay run --source <id>` and the shared `run_source` / `finish_run` (SPEC-05, S05-AC-1..4, 33).

`run_source` is also what the scheduler calls for every fire. Nothing here prints a stack trace,
a DSN or a secret: errors are one line with a code and the source id or setting name.
"""

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

from relay_sourcing.bootstrap import common
from relay_sourcing.bootstrap.common import Runtime, SettingsRefused
from relay_sourcing.config import PolicySettings, WorkerSettings, load_settings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.breaker import (
    BreakerPolicy,
    FireDecision,
    apply_outcome,
    begin_trial,
    breaker_alert_key,
    classify_outcome,
    gate_fire,
    stamp,
)
from relay_sourcing.domain.budget import (
    classify_invocation,
    recursion_limit_for,
    resolve_limits,
    run_totals,
)
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.graph.build import run_config, run_graph

_log = logging.getLogger(__name__)
_CAS_RETRIES = 5

RuntimeFactory = Callable[
    [WorkerSettings, m.Clock, PolicySettings], AbstractAsyncContextManager[Runtime]
]


@dataclass(frozen=True)
class RunResult:
    run_id: str | None
    status: m.RunStatus | None
    exit_code: int
    line: str


def breaker_policy_of(policy: PolicySettings) -> BreakerPolicy:
    return BreakerPolicy(failures=policy.breaker_failures, cooldown_s=policy.breaker_cooldown_s)


def _stop_text(stop_reason: str | None) -> str:
    return stop_reason or "-"


async def _skip(
    rt: Runtime,
    run_id: str,
    source: str,
    reason: m.SkipReason,
    text: str,
) -> RunResult:
    await rt.ops_state.mark_run(run_id, "skipped", at=rt.now(), source=source, skip_reason=reason)
    return RunResult(
        run_id, "skipped", 3, f"run={run_id} status=skipped skip_reason={reason} {text}"
    )


async def count_breaker_outcome(
    rt: Runtime,
    *,
    run_id: str,
    source: str,
    outcome: m.BreakerOutcome,
    trial: bool,
    breaker_policy: BreakerPolicy,
) -> None:
    """Count a run's outcome once (first writer wins), then apply it to the breaker by CAS."""
    ops = rt.ops_state
    if not await ops.record_breaker_outcome(run_id, source, outcome, rt.now()):
        return
    for _ in range(_CAS_RETRIES):
        current = await ops.get_breaker(source)
        now = rt.now()
        new, opened = apply_outcome(current, outcome, now, run_id, trial, breaker_policy)
        if new is current:
            return
        if await ops.cas_breaker(source, current.version, new):
            if opened and new.opened_at is not None and new.cooldown_until is not None:
                await rt.alerts.alert(
                    "breaker",
                    breaker_alert_key(source, new.opened_at),
                    run_id,
                    source,
                    {
                        "failures": new.consecutive_failures,
                        "opened_at": stamp(new.opened_at),
                        "cooldown_until": stamp(new.cooldown_until),
                    },
                )
            return
    _log.warning("breaker update lost the race source=%s run_id=%s", source, run_id)


async def finish_run(
    rt: Runtime,
    *,
    run_id: str,
    source: str,
    trial: bool,
    limits: m.BudgetLimits,
    config: dict[str, Any],
    breaker_policy: BreakerPolicy,
) -> RunResult:
    """Classify the run from its checkpoint (never from the exception), record it, count it."""
    ops = rt.ops_state
    try:
        snapshot = await rt.graph.aget_state(config)  # type: ignore[arg-type]
    except Exception as exc:
        _log.warning("state read failed run_id=%s error_type=%s", run_id, type(exc).__name__)
        return RunResult(
            run_id, "running", 1, f"run={run_id} status=running stop_reason=- (state unreadable)"
        )
    values: dict[str, Any] = dict(snapshot.values or {})
    stop_reason: m.StopReason | None = values.get("stop_reason")
    tasks = tuple(snapshot.tasks or ())
    all_interrupted = bool(tasks) and all(bool(task.interrupts) for task in tasks)
    # No checkpoint yet (raised before the first one): never `completed`; the scan resumes it.
    checkpointed = bool(snapshot.created_at) and bool(snapshot.values)
    status = (
        classify_invocation(stop_reason, not snapshot.next, all_interrupted)
        if checkpointed
        else "running"
    )
    totals = run_totals(
        values.get("usage") or m.UsageTotals(),
        await ops.usage_totals(run_id),
        int(values.get("steps", 0)),
    )
    await ops.mark_run(run_id, status, at=rt.now(), stop_reason=stop_reason, totals=totals)
    if status != "running":
        outcome = classify_outcome(status, stop_reason, len(values.get("offers", [])))
        await count_breaker_outcome(
            rt,
            run_id=run_id,
            source=source,
            outcome=outcome,
            trial=trial,
            breaker_policy=breaker_policy,
        )
    line = (
        f"run={run_id} status={status} stop_reason={_stop_text(stop_reason)} "
        f"tokens={totals.input_tokens + totals.output_tokens}/{limits.max_tokens} "
        f"cost={totals.cost_usd:.4f}/{limits.max_cost_usd:.2f} "
        f"steps={totals.steps}/{limits.max_steps}"
    )
    return RunResult(run_id, status, 0 if status in ("completed", "awaiting_approval") else 1, line)


async def run_source(
    rt: Runtime, source: str, *, breaker_policy: BreakerPolicy, origin: str
) -> RunResult:
    """One run for `source`: registry, kill and breaker gates, single flight, invoke, record."""
    config = rt.policies.trigger.sources.get(source)
    if config is None or not config.enabled:
        return RunResult(None, None, 2, f"relay run: unknown or disabled source {source}")
    ops = rt.ops_state
    run_id = make_run_id(source, rt.now())
    limits = resolve_limits(rt.policies.trigger.global_limits, config)
    decision: FireDecision = gate_fire(
        await ops.get_breaker(source), await ops.kill_state(source), rt.now()
    )
    if decision.action == "skip":
        assert decision.reason is not None  # noqa: S101 - a skip always carries a reason
        until = f"until {stamp(decision.until)}" if decision.until else ""
        scope = "scope global" if decision.reason == "killed_global" else f"source {source}"
        return await _skip(rt, run_id, source, decision.reason, until or scope)
    async with ops.source_lease(source) as free:
        if not free:
            return await _skip(rt, run_id, source, "overlap", f"source {source}")
        trial = decision.action == "trial"
        if trial:
            breaker = await ops.get_breaker(source)
            if not await ops.cas_breaker(
                source, breaker.version, begin_trial(breaker, rt.now(), breaker_policy)
            ):
                return await _skip(rt, run_id, source, "breaker_open", f"source {source}")
        if not await ops.mark_run(run_id, "running", at=rt.now(), source=source, trial=trial):
            return RunResult(run_id, None, 1, f"relay run: run id already used {run_id}")
        invoke_config = run_config(run_id, recursion_limit=recursion_limit_for(limits.max_steps))
        async with ops.run_lease(run_id):
            try:
                await run_graph(rt.graph, {"run_id": run_id, "source": source}, invoke_config)
            except Exception as exc:
                _log.warning(
                    "run invocation failed origin=%s run_id=%s error_type=%s",
                    origin,
                    run_id,
                    type(exc).__name__,
                )
            return await finish_run(
                rt,
                run_id=run_id,
                source=source,
                trial=trial,
                limits=limits,
                config=invoke_config,
                breaker_policy=breaker_policy,
            )


def default_runtime_factory(
    settings: WorkerSettings, now: m.Clock, policy: PolicySettings
) -> AbstractAsyncContextManager[Runtime]:
    return common.worker_runtime(settings, now=now, policy=policy)


def _parse(argv: Sequence[str]) -> str | None:
    parser = argparse.ArgumentParser(prog="relay run", exit_on_error=False)
    parser.add_argument("--source", required=True)
    try:
        return str(parser.parse_args(list(argv)).source)
    except (argparse.ArgumentError, SystemExit):
        return None


async def _amain(
    source: str,
    settings: WorkerSettings,
    policy: PolicySettings,
    runtime_factory: RuntimeFactory,
) -> RunResult:
    async with runtime_factory(settings, common.make_clock(policy), policy) as rt:
        return await run_source(rt, source, breaker_policy=breaker_policy_of(policy), origin="cli")


def main(argv: Sequence[str], *, runtime_factory: RuntimeFactory | None = None) -> int:
    import asyncio

    source = _parse(argv)
    if source is None:
        print("relay run: usage: relay run --source <id>", file=sys.stderr)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(WorkerSettings)
    common.configure_logging(policy.log_level)
    try:
        sources, _ = common.load_registry(policy)
    except Exception as exc:
        print(f"relay run: sources file unreadable ({type(exc).__name__})", file=sys.stderr)
        return 1
    known = sources.get(source)
    if known is None or not known.enabled:
        print(f"relay run: unknown or disabled source {source}", file=sys.stderr)
        return 2
    if settings.database_url is None and runtime_factory is None:
        print("relay run: missing setting RELAY_DATABASE_URL", file=sys.stderr)
        return 1
    try:
        result = asyncio.run(
            _amain(source, settings, policy, runtime_factory or default_runtime_factory)
        )
    except SettingsRefused as exc:
        print(f"relay run: missing setting {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"relay run: failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(result.line)
    return result.exit_code
