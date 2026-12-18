"""wire_valuation (P00 stub; owner P02): in-memory fakes over the shared backing."""

from relay_sourcing.adapters.fakes import (
    FakeClassicalPricer,
    FakeSpecialist,
    InMemoryBacking,
    InMemoryComparables,
    InMemorySoldHistoryStore,
    InMemoryStackerStore,
    InMemoryValuationStore,
)
from relay_sourcing.bootstrap.common import ValuationWiring, WireContext, value_policy
from relay_sourcing.graph.deps import ValueDeps

P00_STUB = True


async def provide(ctx: WireContext) -> ValuationWiring:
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
        value_policy=value_policy(ctx.policy),
        sold_history=InMemorySoldHistoryStore(backing),
    )
