"""The guard (SPEC-05): kill switches, budgets, timeouts, retries, ledger, spans and alerts.

`wrap(node, body, deps, policy)` is the only way a node body enters the graph (CROSS-PLAN P7:
no LangGraph `RetryPolicy`/`TimeoutPolicy`). The guard never touches the ops client (SEC-Q2), never
reads the wall clock (`deps.now`, `deps.sleep`), and logs and exports only node names, ids,
counts, `error.type` and closed reason codes: never an exception message (S05-AC-22).
"""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any

from langgraph.errors import GraphBubbleUp

from relay_sourcing.domain.budget import (
    Consumed,
    UsageInvalid,
    allowance_for,
    backoff_delays,
    consumed,
    gate,
    refusal_stop,
    run_totals,
    validate_usage,
)
from relay_sourcing.domain.models import (
    GUARD_RETRYABLE,
    AlertKind,
    Budget,
    GuardPolicy,
    KillState,
    LedgerOutcome,
    ModelTimeout,
    NodeAttemptsExhausted,
    NodeExecution,
    NodeName,
    StopReason,
    StoreUnavailable,
    TransientError,
    UsageTotals,
)
from relay_sourcing.graph.deps import GuardDeps
from relay_sourcing.graph.state import NodeContext, SourcingUpdate

_log = logging.getLogger(__name__)
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MODEL_CAP = 64

# node -> (state key counted as "in", update key counted as "out"); the closed span-count map.
_COUNTS: dict[str, tuple[str | None, str | None]] = {
    "scout": (None, "offers"),
    "dedup": ("offers", "new_offer_ids"),
    "normalise": ("new_offer_ids", "normalised"),
    "value": ("normalised", "valuations"),
    "margin_risk": ("valuations", "candidates"),
    "critic": ("candidates", "verdicts"),
    "rank": ("verdicts", "opportunities"),
}


def _error_type(exc: BaseException) -> str:
    name = type(exc).__name__
    return name if _NAME.match(name) else "Exception"


def _reason_code(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, ModelTimeout)):
        return "timeout"
    if isinstance(exc, TransientError):
        return "transient_error"
    if isinstance(exc, ConnectionError):
        return "connection_error"
    if isinstance(exc, UsageInvalid):
        return "usage_invalid"
    return "node_error"


def _model_label(usage: UsageTotals) -> str:
    ids = sorted(usage.models)
    return ",".join(ids)[:_MODEL_CAP] if ids else "none"


def _money(value: Decimal) -> str:
    """USD with at least two and at most six places, trailing zeros trimmed (`1.00`, `0.0153`)."""
    text = format(value.quantize(Decimal("0.000001")), "f").rstrip("0")
    whole, _, places = text.partition(".")
    return f"{whole}.{places.ljust(2, '0')}"


def _size(value: Any) -> int | None:
    return len(value) if isinstance(value, (list, dict, tuple)) else None


def wrap(
    node: NodeName,
    body: Callable[[Any, NodeContext], Awaitable[SourcingUpdate]],
    deps: GuardDeps,
    policy: GuardPolicy,
) -> Callable[[Any], Awaitable[SourcingUpdate]]:
    ops = deps.ops_state
    max_attempts = 1 if node in policy.retry_exempt else max(1, policy.node_max_attempts)
    jitter = deps.jitter
    delays = backoff_delays(
        policy, None if jitter is None else (lambda d: Decimal(str(jitter(float(d)))))
    )

    async def ledger(
        state: Mapping[str, Any],
        ctx: NodeContext,
        outcome: LedgerOutcome,
        started: float | None,
        usage: UsageTotals | None = None,
    ) -> None:
        usage = usage or UsageTotals()
        latency = 0 if started is None else max(0, int((time.perf_counter() - started) * 1000))
        try:
            await ops.record_node_execution(
                NodeExecution(
                    run_id=ctx.run_id,
                    source=ctx.source,
                    node=node,
                    step=int(state.get("steps", 0)),
                    attempt=ctx.attempt,
                    started_at=ctx.now,
                    latency_ms=latency,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=usage.cost_usd,
                    model=_model_label(usage),
                    outcome=outcome,
                )
            )
        except Exception:
            raise StoreUnavailable("ops_state") from None

    async def blocked_offers(run_id: str) -> list[str]:
        """Offers of this run with an approve/edit decision whose branch the stop blocked."""
        blocked: list[str] = []
        for card in await deps.decisions.cards(["decided"]):
            if card.run_id != run_id:
                continue
            decision = await deps.decisions.approval_for(card.offer_id)
            if decision is not None and decision.action in ("approve", "edit"):
                blocked.append(card.offer_id)
        return sorted(blocked)

    async def stop_run(
        state: Mapping[str, Any],
        ctx: NodeContext,
        reason: StopReason,
        budget: Budget | None,
        state_usage: UsageTotals,
        ledger_usage: UsageTotals,
    ) -> None:
        """Alert once, then mark the run stopped (alert first: it is idempotent by key)."""
        kind: AlertKind = "kill" if reason.startswith("killed") else "budget"
        totals = run_totals(state_usage, ledger_usage, int(state.get("steps", 0)))
        detail: dict[str, object] = {"stop_reason": reason, "node": node}
        if kind == "budget" and budget is not None:
            detail["consumed"] = {
                "cost_usd": _money(totals.cost_usd),
                "input_tokens": totals.input_tokens,
                "output_tokens": totals.output_tokens,
            }
            detail["limit"] = {
                "cost_usd": _money(budget.max_cost_usd),
                "max_tokens": budget.max_tokens,
            }
        blocked: list[str] = await blocked_offers(ctx.run_id) if node == "approval" else []
        detail["blocked_offer_ids"] = blocked
        raised = await deps.alerts.alert(
            kind, f"{kind}:{ctx.run_id}", ctx.run_id, ctx.source, detail
        )
        if not raised and node == "approval":
            _log.info(
                "approval branch blocked run_id=%s offer_id=%s", ctx.run_id, state.get("offer_id")
            )
        await ops.mark_run(ctx.run_id, "stopped", at=ctx.now, stop_reason=reason, totals=totals)

    async def guarded(state: Any) -> SourcingUpdate:
        run_id: str = state["run_id"]
        source: str = state["source"]
        steps = int(state.get("steps", 0))
        budget: Budget | None = state.get("budget")
        state_usage: UsageTotals = state.get("usage") or UsageTotals()
        offer_id = state.get("offer_id") if node == "approval" else None

        def open_span(attempt: int) -> Any:
            return deps.telemetry.span(node, run_id, source=source, step=steps, attempt=attempt)

        now = deps.now()
        gate_ctx = NodeContext(
            run_id, source, node, 1, allowance_for(None, Consumed(0, Decimal(0)), run_id, node), now
        )
        stop: StopReason | None = None
        already_stopped = False
        kill: KillState | None = None
        ledger_usage = UsageTotals()
        try:
            run_row = None if state.get("stop_reason") is not None else await ops.get_run(run_id)
            already_stopped = state.get("stop_reason") is not None or (
                run_row is not None and run_row.status == "stopped"
            )
            if not already_stopped:
                kill = await ops.kill_state(source)
                ledger_usage = await ops.usage_totals(run_id)
        except Exception:
            raise StoreUnavailable("ops_state") from None
        if already_stopped:
            with open_span(1) as span:
                span.outcome("skipped_stop")
                await ledger(state, gate_ctx, "skipped_stop", None)
            return {}
        assert kill is not None  # noqa: S101 - set whenever the run is not already stopped
        spent = consumed(state_usage, ledger_usage)
        stop = gate(kill, budget, spent, steps, now, node, policy.deadline_exempt)
        if stop is not None:
            try:
                await stop_run(state, gate_ctx, stop, budget, state_usage, ledger_usage)
            except Exception:
                raise StoreUnavailable("ops_state") from None
            with open_span(1) as span:
                span.outcome("skipped_stop")
                span.set("relay.stop_reason", stop)
                await ledger(state, gate_ctx, "skipped_stop", None)
            return {"stop_reason": stop}

        allowance = allowance_for(budget, spent, run_id, node)
        update: SourcingUpdate = {}
        usage = UsageTotals()
        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                # A failed attempt may have spent money (metered ledger): charge it to this one.
                try:
                    ledger_usage = await ops.usage_totals(run_id)
                except Exception:
                    raise StoreUnavailable("ops_state") from None
                spent = consumed(state_usage, ledger_usage)
                retry_stop = gate(
                    kill, budget, spent, steps, deps.now(), node, policy.deadline_exempt
                )
                if retry_stop is not None:
                    try:
                        await stop_run(
                            state, gate_ctx, retry_stop, budget, state_usage, ledger_usage
                        )
                    except Exception:
                        raise StoreUnavailable("ops_state") from None
                    with open_span(attempt) as stop_span:
                        stop_span.outcome("skipped_stop")
                        stop_span.set("relay.stop_reason", retry_stop)
                        await ledger(state, gate_ctx, "skipped_stop", None)
                    return {"stop_reason": retry_stop}
                allowance = allowance_for(budget, spent, run_id, node)
            ctx = NodeContext(run_id, source, node, attempt, allowance, deps.now())
            failure: Exception | None = None
            with open_span(attempt) as span:
                if offer_id is not None:
                    span.set("relay.offer_id", offer_id)
                started = time.perf_counter()
                try:
                    async with asyncio.timeout(float(policy.node_timeout_s)):
                        update = await body(state, ctx)
                    usage = update.get("usage") or UsageTotals()
                    validate_usage(usage)
                except GraphBubbleUp:
                    span.outcome("ok")
                    span.set("relay.reason_code", "interrupted")
                    await ledger(state, ctx, "ok", started)
                    raise
                except Exception as exc:
                    failure = exc
                    outcome: LedgerOutcome = (
                        "timeout" if isinstance(exc, (TimeoutError, ModelTimeout)) else "error"
                    )
                    span.outcome(outcome)
                    span.error(_error_type(exc), _reason_code(exc))
                    await ledger(state, ctx, outcome, started)
                else:
                    outcome = "refused_budget" if usage.refused else "ok"
                    span.outcome(outcome)
                    _success_attributes(span, node, state, update, usage, budget, spent)
                    await ledger(state, ctx, outcome, started, usage)
            if failure is None:
                break
            _log.warning(
                "node failed node=%s run_id=%s attempt=%d error_type=%s reason_code=%s",
                node,
                run_id,
                attempt,
                _error_type(failure),
                _reason_code(failure),
            )
            if not isinstance(failure, GUARD_RETRYABLE) or attempt >= max_attempts:
                raise NodeAttemptsExhausted(node, _error_type(failure)) from failure
            await deps.sleep(float(delays[attempt - 1]))

        result: dict[str, Any] = dict(update)
        result["steps"] = 1
        if usage.refused is not None:
            refused_stop = refusal_stop(usage.refused)
            if refused_stop is not None and result.get("stop_reason") is None:
                result["stop_reason"] = refused_stop
                try:
                    await stop_run(
                        state,
                        NodeContext(run_id, source, node, 1, allowance, deps.now()),
                        refused_stop,
                        budget,
                        state_usage + usage,
                        ledger_usage,
                    )
                except Exception:
                    raise StoreUnavailable("ops_state") from None
        return result  # type: ignore[return-value]

    guarded.__name__ = f"guarded_{node}"
    return guarded


def _success_attributes(
    span: Any,
    node: NodeName,
    state: Mapping[str, Any],
    update: Mapping[str, Any],
    usage: UsageTotals,
    budget: Budget | None,
    spent: Consumed,
) -> None:
    span.set("gen_ai.usage.input_tokens", usage.input_tokens)
    span.set("gen_ai.usage.output_tokens", usage.output_tokens)
    span.set("relay.cost_usd", _money(usage.cost_usd))
    span.set("gen_ai.request.model", _model_label(usage))
    in_key, out_key = _COUNTS.get(node, (None, None))
    count_in = _size(state.get(in_key)) if in_key else None
    count_out = _size(update.get(out_key)) if out_key else None
    if count_in is not None:
        span.set("relay.offer_count_in", count_in)
    if count_out is not None:
        span.set("relay.offer_count_out", count_out)
    dropped = _size(update.get("dropped"))
    if dropped is not None:
        span.set("relay.dropped_count", dropped)
    valuations = update.get("valuations")
    if isinstance(valuations, dict) and valuations:
        first = valuations[sorted(valuations)[0]]
        version = getattr(first, "stacker_version", None)
        if isinstance(version, str):
            span.set("relay.stacker_version", version)
    if budget is not None:
        total_tokens = spent.tokens + usage.input_tokens + usage.output_tokens
        span.set("relay.budget.remaining_tokens", max(0, budget.max_tokens - total_tokens))
        remaining = max(Decimal(0), budget.max_cost_usd - spent.cost_usd - usage.cost_usd)
        span.set("relay.budget.remaining_cost_usd", _money(remaining))
