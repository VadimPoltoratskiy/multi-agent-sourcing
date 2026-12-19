"""`relay train [--sample N]` (A12, SPEC-02 S02-AC-2, S02-AC-3, S02-AC-14, S02-AC-22, S02-AC-30).

Pipeline: validate the frozen holdout definition, slice the sold history by date, train the
classical pricer on train rows only, estimate validation and holdout rows (comparables strictly
earlier), fit the stacker on validation rows only, evaluate on the holdout, store the version and
activate it only when the gate passes. `run_train` is the testable core (ports injected through a
factory because the classical pricer is built from the model just trained); `main` builds
settings, pools and children. Only bootstrap reads settings (ARCH-06).

The factory proxy key never enters this process: with `SPECIALIST_PROVIDER=factory` the
specialist is the `price_specialist` tool of a `valuation-mcp` child spawned after the artifact
write (CROSS-PLAN P18). Gateway spend is outside Relay budgets.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.adapters.fakes import FakeSpecialist
from relay_sourcing.adapters.mcp_valuation import McpValuation
from relay_sourcing.adapters.pgvector_comparables import PgvectorComparables
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore
from relay_sourcing.adapters.xgb_pricer import (
    XgbPricer,
    save_artifact,
    write_latest,
)
from relay_sourcing.bootstrap import common
from relay_sourcing.bootstrap.synth import OFFLINE_MAX_TOKENS, build_embedder, load_holdout
from relay_sourcing.config import (
    PolicySettings,
    TrainSettings,
    load_categories,
    load_settings,
)
from relay_sourcing.domain.models import (
    Allowance,
    SoldHistoryRow,
    StackerGate,
    UsageTotals,
    offline_allowance,
)
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.ml.eval_valuation import (
    DefinitionError,
    EstimateRowsResult,
    EstimatorPorts,
    estimate_rows,
    evaluate_with_fallbacks,
    load_definition,
    render_report,
    slice_of,
)
from relay_sourcing.ml.fit_stacker import build_version, fit_stacker
from relay_sourcing.ml.synth_sold_history import content_hash
from relay_sourcing.ml.train_xgb import MIN_TRAIN_ROWS, ClassicalModel, train_classical
from relay_sourcing.ports import ChatModel, Embedder, SoldHistoryStore, StackerStore

PortsFactory = Callable[
    [Sequence[SoldHistoryRow], ClassicalModel], AbstractAsyncContextManager[EstimatorPorts]
]


@dataclass(frozen=True)
class TrainValues:
    """Non-secret values `run_train` needs (read from `PolicySettings` by `main`)."""

    k: int
    est_max_ratio: Decimal
    rag_max_tokens: int
    min_n: int
    seed: int
    max_cost_usd: Decimal


def _after_totals(allowance: Allowance, usage: UsageTotals) -> Allowance:
    return Allowance(
        run_id=allowance.run_id,
        node=allowance.node,
        remaining_tokens=max(
            0, allowance.remaining_tokens - usage.input_tokens - usage.output_tokens
        ),
        remaining_cost_usd=max(Decimal(0), allowance.remaining_cost_usd - usage.cost_usd),
    )


async def run_train(
    ports: PortsFactory,
    sold_history: SoldHistoryStore,
    stackers: StackerStore,
    definition_bytes: bytes,
    categories: Sequence[str],
    *,
    settings_values: TrainValues,
    sample: int | None,
    out: Callable[[str], None],
    actor: str,
    now: datetime,
    write_artifact: Callable[[ClassicalModel], None],
) -> int:
    try:
        definition, definition_hash = load_definition(definition_bytes, categories)
    except DefinitionError as exc:
        out(f"train: holdout definition refused ({exc})")
        return 1
    out(f"train: definition {definition.definition_id} {definition_hash}")
    rows = await sold_history.read(None, None)
    if not rows:
        out("train: no sold history; run relay synth")
        return 1
    split = definition.split
    train_rows = [r for r in rows if slice_of(r.sold_at, split) == "train"]
    validation_rows = [r for r in rows if slice_of(r.sold_at, split) == "validation"]
    holdout_rows = [r for r in rows if slice_of(r.sold_at, split) == "holdout"]
    if len(train_rows) < MIN_TRAIN_ROWS or not validation_rows or not holdout_rows:
        out("train: the sold history is too small for the holdout split")
        return 1
    values = settings_values
    model = train_classical(train_rows, values.seed)
    write_artifact(model)
    allowance = offline_allowance(
        "train", now, max_tokens=OFFLINE_MAX_TOKENS, max_cost_usd=values.max_cost_usd
    )
    results: dict[str, EstimateRowsResult] = {}
    async with ports(rows, model) as estimator_ports:
        for name, slice_rows in (("validation", validation_rows), ("holdout", holdout_rows)):
            result = await estimate_rows(
                slice_rows,
                estimator_ports,
                allowance,
                k=values.k,
                est_max_ratio=values.est_max_ratio,
                rag_max_tokens=values.rag_max_tokens,
                sample=sample,
                seed=values.seed,
            )
            if result.refused:
                out("train: the offline allowance was exhausted; nothing stored")
                return 1
            allowance = _after_totals(allowance, result.usage)
            results[name] = result
    validation, holdout = results["validation"], results["holdout"]
    if not validation.rows or not holdout.rows:
        out("train: no usable estimate rows; nothing stored")
        return 1
    first_fit = fit_stacker(validation.rows, values.min_n)
    excluded: dict[str, int] = {}
    for result in results.values():
        for reason, count in result.excluded.items():
            excluded[reason] = excluded.get(reason, 0) + count
    report, fit = evaluate_with_fallbacks(validation.rows, holdout.rows, first_fit, definition)
    report = report.model_copy(update={"definition_hash": definition_hash, "excluded": excluded})
    out(render_report(report))
    overall = report.overall.gate
    gate = StackerGate(
        metric="mae_diff_vs_best_single",
        ci95=(
            overall.lo if overall and overall.lo is not None else Decimal(0),
            overall.hi if overall and overall.hi is not None else Decimal(0),
        ),
        tolerance_ratio=report.tolerance_ratio,
        passed=report.gate_passed,
    )
    version = build_version(
        fit,
        holdout_definition_hash=definition_hash,
        sold_history_hash=content_hash(rows),
        classical_model_version=model.version,
        metrics=report.model_dump(mode="json"),
        gate=gate,
        now=now,
        data_window={
            "from": min(r.sold_at for r in validation.rows).date().isoformat(),
            "to": max(r.sold_at for r in validation.rows).date().isoformat(),
        },
        status="fitted" if report.gate_passed else "rejected",
        row_counts={
            "train": len(train_rows),
            "validation": len(validation.rows),
            "holdout": len(holdout.rows),
        },
    )
    await stackers.save(version)
    active = next((v for v in await stackers.list_versions() if v.status == "active"), None)
    if not report.gate_passed:
        keep = active.stacker_version if active else "none"
        out(f"gate failed: overall; active version unchanged ({keep})")
        return 1
    if active is None or active.stacker_version != version.stacker_version:
        await stackers.activate(version.stacker_version, actor, "relay train: gate passed", now)
    out(f"stacker_version {version.stacker_version} active")
    return 0


# ---------------------------------------------------------------------------
# main: settings, pools, children
# ---------------------------------------------------------------------------


@dataclass
class TrainStores:
    sold_history: SoldHistoryStore
    stackers: StackerStore
    comparables: Callable[[Sequence[SoldHistoryRow], Embedder, int], Any]


async def open_stores(settings: TrainSettings, stack: AsyncExitStack) -> TrainStores | None:
    """Seam for tests: Postgres stores on the `relay_train` pool (None: URL missing)."""
    if settings.train_database_url is None:
        return None
    pool = await open_pool(settings.train_database_url, name="train", configure=configure_vector)
    stack.push_async_callback(pool.close)
    return TrainStores(
        sold_history=PostgresSoldHistoryStore(pool),
        stackers=PostgresStackerStore(pool),
        comparables=lambda _rows, embedder, dims: PgvectorComparables(pool, embedder, dims),
    )


def _missing_key(settings: TrainSettings, policy: PolicySettings) -> str | None:
    if policy.model_provider != "litellm":
        return None
    if settings.openai_api_key is None:
        return "RELAY_OPENAI_API_KEY"
    if policy.frontier_model.startswith("anthropic/") and settings.anthropic_api_key is None:
        return "RELAY_ANTHROPIC_API_KEY"
    return None


def _parse(argv: Sequence[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(prog="relay train", add_help=True)
    parser.add_argument("--sample", type=int, default=None)
    try:
        args = parser.parse_args(list(argv))
    except SystemExit:
        return None
    if args.sample is not None and args.sample < 1:
        return None
    return args


async def _amain(
    args: argparse.Namespace,
    settings: TrainSettings,
    policy: PolicySettings,
    definition_bytes: bytes,
    categories: Sequence[str],
) -> int:
    async with AsyncExitStack() as stack:
        stores = await open_stores(settings, stack)
        if stores is None:
            print("train: setting RELAY_TRAIN_DATABASE_URL is required", file=sys.stderr)
            return 1
        embedder = build_embedder(policy, settings)
        if embedder is None:
            print("train: setting RELAY_OPENAI_API_KEY is required", file=sys.stderr)
            return 1
        chat: ChatModel = common.build_chat(settings, policy)
        factory = policy.specialist_provider == "factory"
        live = policy.model_provider == "litellm" or factory
        sample = args.sample if args.sample is not None else (policy.train_sample if live else None)
        artifacts = Path(policy.artifacts_dir)

        def write_artifact(model: ClassicalModel) -> None:
            save_artifact(
                artifacts, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata
            )
            write_latest(artifacts, model.version)

        @asynccontextmanager
        async def ports(
            rows: Sequence[SoldHistoryRow], model: ClassicalModel
        ) -> AsyncIterator[EstimatorPorts]:
            classical = XgbPricer.load(artifacts, model.version, embedder, policy.embed_dims)
            comparables = stores.comparables(rows, embedder, policy.embed_dims)
            if factory:
                env = common.child_env("valuation", {}, settings=settings, policy=policy)
                client = await common.spawn_mcp(
                    "valuation", env, stack, run_root=Path(policy.data_dir) / "run"
                )
                specialist: Any = McpValuation(client).specialist
            else:
                specialist = FakeSpecialist(
                    seed=policy.seed, price_fn=seeded_specialist_price(policy.seed)
                )
            yield EstimatorPorts(
                comparables=comparables, specialist=specialist, classical=classical, chat=chat
            )

        if factory:
            print("train: gateway spend is outside Relay budgets")
        return await run_train(
            ports,
            stores.sold_history,
            stores.stackers,
            definition_bytes,
            categories,
            settings_values=TrainValues(
                k=policy.comparables_k,
                est_max_ratio=policy.est_max_ratio,
                rag_max_tokens=policy.rag_max_tokens,
                min_n=policy.stacker_min_n,
                seed=policy.seed,
                max_cost_usd=policy.train_max_cost_usd,
            ),
            sample=sample,
            out=print,
            actor=f"os:{getpass.getuser()}",
            now=common.make_clock(policy)(),
            write_artifact=write_artifact,
        )


def main(argv: Sequence[str]) -> int:
    args = _parse(argv)
    if args is None:
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(TrainSettings)
    common.configure_logging(policy.log_level)
    missing = _missing_key(settings, policy)
    if missing is not None:
        print(f"train: setting {missing} is required", file=sys.stderr)
        return 1
    loaded = load_holdout(policy)
    if isinstance(loaded, str):
        print(f"train: {loaded}", file=sys.stderr)
        return 1
    try:
        definition_bytes = Path(policy.holdout_file).read_bytes()
        categories = load_categories(policy.categories_file)
    except (OSError, ValueError):
        print("train: holdout definition refused", file=sys.stderr)
        return 1
    return asyncio.run(_amain(args, settings, policy, definition_bytes, categories))
