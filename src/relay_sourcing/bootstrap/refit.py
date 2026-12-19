"""`relay refit [--dry-run | --list | --activate <v> --reason <t> [--force]]` (A12, SPEC-06).

`run_refit` is the testable core (ports injected through a factory, like `relay train`); `main`
builds settings, the `relay_learn` pool and the valuation ports. Offline: no metering, no ops
client, no Slack (S06-AC-33). Every `refit` and `--list` first reconciles an activation made
without a record (CLARIFICATIONS D3). The gate runs before the single `save`, which stores the
final status (`fitted` then `activate`, or `rejected`); a crash between `save` and `activate`
leaves `fitted`, handled by `no change ... fitted` and `--activate` after a dry-run gate.
"""

import argparse
import asyncio
import getpass
import logging
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.adapters.fakes import FakeClassicalPricer, FakeSpecialist, HashingEmbedder
from relay_sourcing.adapters.mcp_valuation import McpValuation
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore
from relay_sourcing.bootstrap import common
from relay_sourcing.bootstrap.synth import OFFLINE_MAX_TOKENS, load_holdout
from relay_sourcing.config import LearnSettings, PolicySettings, load_categories, load_settings
from relay_sourcing.domain.models import (
    V0_EQUAL,
    ActivationKind,
    ActivationRecord,
    Allowance,
    SoldHistoryRow,
    StackerVersion,
    UnknownStackerVersion,
    UsageTotals,
    Window,
    offline_allowance,
)
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.ml import refit as ml
from relay_sourcing.ml.eval_valuation import (
    DefinitionError,
    EstimateRowsResult,
    EstimatorPorts,
    HoldoutDefinition,
    estimate_rows,
    evaluate_with_fallbacks,
    load_definition,
    slice_of,
)
from relay_sourcing.ml.fit_stacker import build_version
from relay_sourcing.ml.synth_sold_history import content_hash
from relay_sourcing.ports import ChatModel, LearningStore, SoldHistoryStore, StackerStore

_log = logging.getLogger(__name__)
PortsFactory = Callable[[Sequence[SoldHistoryRow]], AbstractAsyncContextManager[EstimatorPorts]]
USAGE = "usage: relay refit [--dry-run | --list | --activate <version> --reason <text> [--force]]"
RECONCILE_ACTOR = "system:refit"
RECONCILE_REASON = "reconciled: activation without record"
_FAR_PAST = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class RefitDeps:
    stackers: StackerStore
    learning: LearningStore
    sold_history: SoldHistoryStore
    ports: PortsFactory
    now: Callable[[], datetime]
    actor: str
    definition_bytes: bytes
    categories: Sequence[str]
    min_rows: int
    tolerance_ratio: Decimal
    eval_min_n: int
    stacker_min_n: int
    k: int
    est_max_ratio: Decimal
    rag_max_tokens: int
    max_cost_usd: Decimal
    seed: int
    sample: int | None = None


@dataclass(frozen=True)
class RefitArgs:
    dry_run: bool = False
    list_versions: bool = False
    activate: str | None = None
    reason: str | None = None
    force: bool = False


def parse_args(argv: Sequence[str]) -> RefitArgs | None:
    parser = argparse.ArgumentParser(prog="relay refit", exit_on_error=False)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--list", dest="list_versions", action="store_true")
    parser.add_argument("--activate")
    parser.add_argument("--reason")
    parser.add_argument("--force", action="store_true")
    try:
        ns = parser.parse_args(list(argv))
    except (argparse.ArgumentError, SystemExit):
        return None
    if ns.activate is not None and (ns.dry_run or ns.list_versions):
        return None
    if ns.activate is None and (ns.reason is not None or ns.force):
        return None
    return RefitArgs(ns.dry_run, ns.list_versions, ns.activate, ns.reason, ns.force)


def _active(versions: Sequence[StackerVersion]) -> StackerVersion | None:
    return next((v for v in versions if v.status == "active"), None)


def _after(allowance: Allowance, usage: UsageTotals) -> Allowance:
    return Allowance(
        run_id=allowance.run_id,
        node=allowance.node,
        remaining_tokens=max(
            0, allowance.remaining_tokens - usage.input_tokens - usage.output_tokens
        ),
        remaining_cost_usd=max(Decimal(0), allowance.remaining_cost_usd - usage.cost_usd),
    )


async def reconcile(deps: RefitDeps) -> None:
    """Append a `reconciled` record when the active version differs from the latest record's
    `to_version` (an activation whose record was never written, D2/D3)."""
    active = _active(await deps.stackers.list_versions())
    if active is None:
        return
    latest = await deps.learning.latest_activation()
    recorded = latest.to_version if latest is not None else None
    if recorded == active.stacker_version:
        return
    if latest is None and active.stacker_version == V0_EQUAL:
        return  # the built-in starting point needs no record
    await deps.learning.append_activation(
        ActivationRecord(
            activated_at=deps.now(),
            from_version=recorded,
            to_version=active.stacker_version,
            kind="reconciled",
            actor=RECONCILE_ACTOR,
            reason=RECONCILE_REASON,
        )
    )


@dataclass(frozen=True)
class Evidence:
    definition: HoldoutDefinition
    definition_hash: str
    sold_hash: str
    train_n: int
    validation: EstimateRowsResult
    holdout: EstimateRowsResult
    realised: list[Any]
    excluded: dict[str, int]


async def gather(
    deps: RefitDeps, out: Callable[[str], None], *, need_validation: bool
) -> Evidence | int:
    """Sold history, estimates for the slices and the realised joined rows; an exit code on
    failure (the previously active version is untouched)."""
    try:
        definition, definition_hash = load_definition(deps.definition_bytes, deps.categories)
    except DefinitionError as exc:
        out(f"refit: holdout definition refused ({exc})")
        return 1
    rows = await deps.sold_history.read(None, None)
    if not rows:
        out("refit: no sold history; run relay synth")
        return 1
    split = definition.split
    train_n = sum(1 for r in rows if slice_of(r.sold_at, split) == "train")
    validation_rows = [r for r in rows if slice_of(r.sold_at, split) == "validation"]
    holdout_rows = [r for r in rows if slice_of(r.sold_at, split) == "holdout"]
    now = deps.now()
    realised = await deps.learning.realised_joined(
        Window(start=_FAR_PAST, end=now + timedelta(seconds=1))
    )
    if need_validation and len(validation_rows) + len(realised) < deps.min_rows:
        out(
            f"refit: fewer than {deps.min_rows} training rows "
            f"(have {len(validation_rows) + len(realised)}); active version unchanged"
        )
        return 1
    allowance = offline_allowance(
        "refit", now, max_tokens=OFFLINE_MAX_TOKENS, max_cost_usd=deps.max_cost_usd
    )
    empty = EstimateRowsResult(rows=[], excluded={}, usage=UsageTotals(), refused=False)
    results: dict[str, EstimateRowsResult] = {"validation": empty}
    async with deps.ports(rows) as ports:
        for name, slice_rows in (("validation", validation_rows), ("holdout", holdout_rows)):
            if name == "validation" and not need_validation:
                continue
            result = await estimate_rows(
                slice_rows,
                ports,
                allowance,
                k=deps.k,
                est_max_ratio=deps.est_max_ratio,
                rag_max_tokens=deps.rag_max_tokens,
                sample=deps.sample,
                seed=deps.seed,
            )
            if result.refused:
                out("refit: the offline allowance was exhausted; active version unchanged")
                return 1
            allowance = _after(allowance, result.usage)
            results[name] = result
    excluded: dict[str, int] = {}
    for result in results.values():
        for reason, count in result.excluded.items():
            excluded[reason] = excluded.get(reason, 0) + count
    return Evidence(
        definition=definition,
        definition_hash=definition_hash,
        sold_hash=content_hash(rows),
        train_n=train_n,
        validation=results["validation"],
        holdout=results["holdout"],
        realised=list(realised),
        excluded=excluded,
    )


def _money(value: Decimal | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _gate_line(active: str, gate: ml.RefitGate) -> str:
    return (
        f"gate: MAE diff vs active {active} ci95=[{_money(gate.overall.lo)}, "
        f"{_money(gate.overall.hi)}] tolerance={_money(gate.overall.threshold)} "
        f"(ratio {gate.tolerance_ratio}) {'PASS' if gate.passed else 'FAIL'}"
    )


def _classical_version(versions: Sequence[StackerVersion], active: StackerVersion) -> str:
    if active.classical_model_version:
        return active.classical_model_version
    recorded = [v for v in versions if v.classical_model_version and v.fitted_at]
    if recorded:
        return str(max(recorded, key=lambda v: v.fitted_at or _FAR_PAST).classical_model_version)
    return "none"


def _metrics(
    gate: ml.RefitGate,
    spec02_ok: bool,
    evidence: Evidence,
    split: ml.TrainingSplit,
    eval_rows: int,
) -> dict[str, Any]:
    return {
        "refit": {
            "gate_rows": eval_rows,
            "realised_gate_rows": len(split.gate_rows),
            "holdout_rows": len(evidence.holdout.rows),
            "overall_mean_diff": _money(gate.overall.mean_diff),
            "overall_passed": gate.passed,
            "spec02_overall_passed": spec02_ok,
            "categories_failed_vs_active": list(gate.failed_categories),
            "categories_small": list(gate.small),
        },
        "excluded": dict(sorted(evidence.excluded.items())),
    }


async def _activate_record(
    deps: RefitDeps, version: str, kind: ActivationKind, reason: str, previous: str | None
) -> None:
    now = deps.now()
    await deps.stackers.activate(version, deps.actor, reason, now)
    await deps.learning.append_activation(
        ActivationRecord(
            activated_at=now,
            from_version=previous,
            to_version=version,
            kind=kind,
            actor=deps.actor,
            reason=reason,
        )
    )


async def _refit(args: RefitArgs, deps: RefitDeps, out: Callable[[str], None]) -> int:
    await reconcile(deps)
    evidence = await gather(deps, out, need_validation=True)
    if isinstance(evidence, int):
        return evidence
    split = ml.training_rows(evidence.validation.rows, evidence.realised)
    total = len(evidence.validation.rows) + len(split.realised_fit)
    if total < deps.min_rows:
        out(f"refit: fewer than {deps.min_rows} training rows (have {total}); active unchanged")
        return 1
    versions = await deps.stackers.list_versions()
    active = _active(versions)
    if active is None:
        out("refit: no active stacker version")
        return 1
    eval_rows = [*evidence.holdout.rows, *split.gate_rows]
    spec = evidence.definition.metrics.mae_ci
    first = ml.fit(split.fit_rows, deps.stacker_min_n)
    # W3-2 / W4-1: fallback categories come only from SPEC-02's per-category check, made out
    # of fold on the fit rows, so the version id is a function of the training inputs (IDEM-01),
    # never of which version is active; the frozen holdout then judges the result.
    report, final_fit = evaluate_with_fallbacks(
        split.fit_rows, evidence.holdout.rows, first, evidence.definition
    )
    gate = ml.evaluate_candidate(
        eval_rows, final_fit.weights, active.weights, deps.tolerance_ratio, deps.eval_min_n, spec
    )
    spec02_ok = report.gate_passed
    passed = spec02_ok and gate.passed
    realised_hash = ml.realised_sales_hash(split.realised_fit)
    classical = _classical_version(versions, active)
    new_id = ml.version_id(
        final_fit, evidence.definition_hash, evidence.sold_hash, realised_hash, classical
    )
    known = {v.stacker_version: v for v in versions}
    if new_id in known:
        out(f"no change {new_id} {known[new_id].status}")
        return 0
    dates = [r.sold_at for r in split.fit_rows]
    version = build_version(
        final_fit,
        holdout_definition_hash=evidence.definition_hash,
        sold_history_hash=evidence.sold_hash,
        classical_model_version=classical,
        metrics=_metrics(gate, spec02_ok, evidence, split, len(eval_rows)),
        gate=gate.stacker_gate().model_copy(update={"passed": passed}),
        now=deps.now(),
        data_window={"from": min(dates).date().isoformat(), "to": max(dates).date().isoformat()},
        status="fitted" if passed else "rejected",
        row_counts={
            "train": evidence.train_n,
            "validation": len(evidence.validation.rows),
            "holdout": len(evidence.holdout.rows),
        },
        realised_rows=len(split.realised_fit),
        realised_sales_hash=realised_hash,
    )
    assert version.stacker_version == new_id  # noqa: S101 - one id definition (P02)
    fallback = ",".join(final_fit.fallback_categories)
    out(
        f"refit: fitted {new_id} rows={total} (validation_slice={len(evidence.validation.rows)} "
        f"realised={len(split.realised_fit)}) categories={len(final_fit.per_category_n)} "
        f"fallback=[{fallback}]"
    )
    out(_gate_line(active.stacker_version, gate))
    failed = [
        name
        for name, ok in (
            ("SPEC-02 overall gate on the frozen holdout", spec02_ok),
            ("paired gate against the active version", gate.passed),
        )
        if not ok
    ]
    if failed:
        out("gate: FAIL " + " and ".join(failed))
    if args.dry_run:
        return 0 if passed else 1
    await deps.stackers.save(version)
    if not passed:
        out(
            f"gate failed ({' and '.join(failed)}): {new_id} stored rejected; "
            f"active version unchanged ({active.stacker_version})"
        )
        return 1
    await _activate_record(
        deps, new_id, "refit", "relay refit: gate passed", active.stacker_version
    )
    out(f"activated {new_id} (previous {active.stacker_version})")
    return 0


async def _list(deps: RefitDeps, out: Callable[[str], None]) -> int:
    await reconcile(deps)
    for v in await deps.stackers.list_versions():
        window = f"{v.data_window.from_}..{v.data_window.to}" if v.data_window else "-"
        rows = f"{v.rows.validation_slice}+{v.rows.realised}" if v.rows else "-"
        fitted = v.fitted_at.isoformat() if v.fitted_at else "-"
        out(f"{v.stacker_version} {v.status} fitted_at={fitted} rows={rows} window={window}")
    return 0


async def _activate(args: RefitArgs, deps: RefitDeps, out: Callable[[str], None]) -> int:
    target_id = args.activate
    if target_id is None or not args.reason:
        out("refit: --activate needs --reason; nothing changed")
        return 2
    await reconcile(deps)
    versions = await deps.stackers.list_versions()
    target = next((v for v in versions if v.stacker_version == target_id), None)
    if target is None:
        out(f"refit: unknown stacker version {target_id[:32]}; nothing changed")
        return 2
    active = _active(versions)
    previous = active.stacker_version if active else None
    if active is not None and active.stacker_version == target_id:
        out(f"no change {target_id} active")
        return 0
    kind: ActivationKind
    if target.status == "rejected":
        if not args.force:
            out(f"refit: {target_id} is rejected; use --force; nothing changed")
            return 2
        kind = "forced"
    elif target.status == "fitted":
        if active is None:
            out("refit: no active stacker version")
            return 1
        evidence = await gather(deps, out, need_validation=False)
        if isinstance(evidence, int):
            return evidence
        split = ml.training_rows([], evidence.realised)
        gate = ml.evaluate_candidate(
            [*evidence.holdout.rows, *split.gate_rows],
            target.weights,
            active.weights,
            deps.tolerance_ratio,
            deps.eval_min_n,
            evidence.definition.metrics.mae_ci,
        )
        out(_gate_line(active.stacker_version, gate))
        if not gate.passed:
            out(f"refit: gate failed for {target_id}; active version unchanged")
            return 1
        kind = "refit"
    else:
        kind = "rollback"
    await _activate_record(deps, target_id, kind, args.reason[:200], previous)
    out(f"activated {target_id} (previous {previous or '-'})")
    return 0


async def run_refit(argv: Sequence[str], deps: RefitDeps, out: Callable[[str], None]) -> int:
    """The testable core of `relay refit`; returns the exit code."""
    args = parse_args(argv)
    if args is None:
        out(USAGE)
        return 2
    try:
        if args.activate is not None:
            return await _activate(args, deps, out)
        if args.list_versions:
            return await _list(deps, out)
        return await _refit(args, deps, out)
    except UnknownStackerVersion:
        out("refit: unknown stacker version; nothing changed")
        return 2
    except Exception as exc:
        _log.warning("refit failed error_type=%s", type(exc).__name__)
        out(f"refit: failed ({type(exc).__name__}); active version unchanged")
        return 1


# ---------------------------------------------------------------------------
# main: settings, pool, valuation ports
# ---------------------------------------------------------------------------


def _missing_key(settings: LearnSettings, policy: PolicySettings) -> str | None:
    if policy.model_provider != "litellm":
        return None
    for model_id in (policy.small_model, policy.frontier_model):
        prefix = model_id.split("/", 1)[0]
        if prefix in ("anthropic", "openai") and getattr(settings, f"{prefix}_api_key") is None:
            return f"RELAY_{prefix.upper()}_API_KEY"
    return None


def build_ports(
    settings: LearnSettings,
    policy: PolicySettings,
    chat: ChatModel,
    stack: AsyncExitStack,
) -> PortsFactory:
    """Valuation ports: the P00 fakes over the history read from the store with fake providers,
    otherwise a valuation-mcp child (its secrets come only through `ChildSecrets`, R4)."""
    fake = policy.specialist_provider == "fake" and policy.model_provider == "fake"

    @asynccontextmanager
    async def ports(rows: Sequence[SoldHistoryRow]) -> AsyncIterator[EstimatorPorts]:
        if fake:
            embedder = HashingEmbedder(dims=policy.embed_dims)
            yield EstimatorPorts(
                comparables=NumpyComparables(rows, embedder, policy.embed_dims),
                specialist=FakeSpecialist(
                    seed=policy.seed, price_fn=seeded_specialist_price(policy.seed)
                ),
                classical=FakeClassicalPricer(),
                chat=chat,
            )
            return
        env = common.child_env("valuation", {}, settings=settings, policy=policy)
        client = await common.spawn_mcp(
            "valuation", env, stack, run_root=Path(policy.data_dir) / "run"
        )
        mcp = McpValuation(client)
        yield EstimatorPorts(
            comparables=mcp, specialist=mcp.specialist, classical=mcp.classical, chat=chat
        )

    return ports


async def _amain(
    argv: Sequence[str],
    settings: LearnSettings,
    policy: PolicySettings,
    definition_bytes: bytes,
    categories: Sequence[str],
) -> int:
    async with AsyncExitStack() as stack:
        assert settings.learn_database_url is not None  # noqa: S101 - checked by main
        try:
            pool = await open_pool(
                settings.learn_database_url, name="learn", configure=configure_vector
            )
        except Exception as exc:
            print(f"refit: store unavailable ({type(exc).__name__})")
            return 1
        stack.push_async_callback(pool.close)
        chat = common.build_chat(settings, policy)
        live = policy.model_provider == "litellm" or policy.specialist_provider == "factory"
        deps = RefitDeps(
            stackers=PostgresStackerStore(pool),
            learning=PostgresLearningStore(pool),
            sold_history=PostgresSoldHistoryStore(pool),
            ports=build_ports(settings, policy, chat, stack),
            now=common.make_clock(policy),
            actor=f"os:{getpass.getuser()}"[:64],
            definition_bytes=definition_bytes,
            categories=categories,
            min_rows=settings.refit_min_rows,
            tolerance_ratio=settings.refit_tolerance_ratio,
            eval_min_n=settings.eval_min_n,
            stacker_min_n=policy.stacker_min_n,
            k=policy.comparables_k,
            est_max_ratio=policy.est_max_ratio,
            rag_max_tokens=policy.rag_max_tokens,
            max_cost_usd=policy.train_max_cost_usd,
            seed=policy.seed,
            sample=policy.train_sample if live else None,
        )
        return await run_refit(argv, deps, print)


def main(argv: Sequence[str]) -> int:
    if parse_args(argv) is None:
        print(USAGE)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(LearnSettings)
    common.configure_logging(policy.log_level)
    if settings.learn_database_url is None:
        print("refit: store unavailable (setting RELAY_LEARN_DATABASE_URL is required)")
        return 1
    missing = _missing_key(settings, policy)
    if missing is not None:
        print(f"refit: setting {missing} is required", file=sys.stderr)
        return 1
    loaded = load_holdout(policy)
    if isinstance(loaded, str):
        print(f"refit: {loaded}", file=sys.stderr)
        return 1
    try:
        definition_bytes = Path(policy.holdout_file).read_bytes()
        categories = load_categories(policy.categories_file)
    except (OSError, ValueError):
        print("refit: holdout definition refused", file=sys.stderr)
        return 1
    return asyncio.run(_amain(argv, settings, policy, definition_bytes, categories))
