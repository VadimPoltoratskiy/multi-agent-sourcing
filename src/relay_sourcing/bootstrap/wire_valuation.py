"""wire_valuation (A13.2, PD18): the value node's dependencies per mode.

- `demo` (with or without `--postgres`): P00 fakes on the shared backing, no network.
- `worker` (with Postgres pools; `worker_runtime` always opens them): a `valuation-mcp` child
  (spawned with no extra env keys; `child_env` copies the allow-listed values and the factory
  secrets from `ChildSecrets`, P17/P18) plus the Postgres stores on the `app` pool. The worker
  never reads `sold_history`.
- `decider`: the value node never runs there; fail-closed ports, no child, no pool use.
- `worker` without pools (`open_runtime(postgres=False)`, tests only): the demo fakes, no child.
"""

from datetime import datetime
from typing import Any

from relay_sourcing.adapters.fakes import (
    FakeClassicalPricer,
    FakeSpecialist,
    InMemoryBacking,
    InMemoryComparables,
    InMemorySoldHistoryStore,
    InMemoryStackerStore,
    InMemoryValuationStore,
)
from relay_sourcing.adapters.mcp_valuation import McpValuation
from relay_sourcing.adapters.postgres.sold_history import PostgresSoldHistoryStore
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore, PostgresValuationStore
from relay_sourcing.bootstrap.common import ValuationWiring, WireContext, value_policy
from relay_sourcing.domain.models import (
    Allowance,
    ClassicalEstimate,
    ComparablesResult,
    EstimatorUnavailable,
    NormalisedOffer,
    SoldHistoryMeta,
    SoldHistoryRow,
    SpecialistEstimate,
    StackerVersion,
    StackerWeights,
    StoreUnavailable,
    Valuation,
)
from relay_sourcing.graph.deps import ValueDeps

_NOT_WIRED = "not_wired"


class _ClosedComparables:
    async def search(
        self,
        offer: NormalisedOffer,
        k: int,
        allowance: Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Any = (),
    ) -> ComparablesResult:
        raise EstimatorUnavailable("comparables", _NOT_WIRED)


class _ClosedSpecialist:
    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> SpecialistEstimate:
        raise EstimatorUnavailable("specialist", _NOT_WIRED)


class _ClosedClassical:
    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> ClassicalEstimate:
        raise EstimatorUnavailable("classical", _NOT_WIRED)


class _ClosedStackers:
    async def current(self, category: str) -> StackerWeights:
        raise StoreUnavailable("stacker")

    async def save(self, version: StackerVersion) -> bool:
        raise StoreUnavailable("stacker")

    async def list_versions(self) -> list[StackerVersion]:
        raise StoreUnavailable("stacker")

    async def activate(
        self, version: str, actor: str, reason: str, now: datetime
    ) -> StackerVersion:
        raise StoreUnavailable("stacker")


class _ClosedValuations:
    async def record_valuation(
        self, valuation: Valuation, run_id: str, valued_at: datetime
    ) -> None:
        raise StoreUnavailable("valuation")


class _ClosedSoldHistory:
    async def write(self, rows: Any) -> int:
        raise StoreUnavailable("sold_history")

    async def replace(self, rows: Any) -> int:
        raise StoreUnavailable("sold_history")

    async def read(
        self, sold_from: datetime | None, sold_before: datetime | None
    ) -> list[SoldHistoryRow]:
        raise StoreUnavailable("sold_history")

    async def meta(self) -> SoldHistoryMeta:
        raise StoreUnavailable("sold_history")


async def provide(ctx: WireContext) -> ValuationWiring:
    policy = value_policy(ctx.policy)
    if ctx.mode == "worker" and ctx.pools is not None:
        pool = ctx.pools["app"]
        client = await ctx.spawn("valuation", {})
        mcp = McpValuation(client)
        return ValuationWiring(
            value=ValueDeps(
                comparables=mcp,
                specialist=mcp.specialist,
                classical=mcp.classical,
                chat=ctx.chat,
                stackers=PostgresStackerStore(pool),
                valuations=PostgresValuationStore(pool),
                offers=ctx.offers,
            ),
            value_policy=policy,
            sold_history=PostgresSoldHistoryStore(pool),
        )
    if ctx.mode == "decider":
        return ValuationWiring(
            value=ValueDeps(
                comparables=_ClosedComparables(),
                specialist=_ClosedSpecialist(),
                classical=_ClosedClassical(),
                chat=ctx.chat,
                stackers=_ClosedStackers(),
                valuations=_ClosedValuations(),
                offers=ctx.offers,
            ),
            value_policy=policy,
            sold_history=_ClosedSoldHistory(),
        )
    backing = ctx.backing or InMemoryBacking()
    return ValuationWiring(
        value=ValueDeps(
            comparables=InMemoryComparables(backing, seed=ctx.seed),
            specialist=FakeSpecialist(seed=ctx.seed),
            classical=FakeClassicalPricer(),
            chat=ctx.chat,
            stackers=InMemoryStackerStore(backing),
            valuations=InMemoryValuationStore(backing),
            offers=ctx.offers,
        ),
        value_policy=policy,
        sold_history=InMemorySoldHistoryStore(backing),
    )
