"""wire_scout (P00 stub; owner P01): the fake feeds client plus the shared chat and offer store."""

from relay_sourcing.adapters.fakes import FakeFeedsClient
from relay_sourcing.bootstrap.common import (
    ScoutWiring,
    WireContext,
    normalise_policy,
    scout_policy,
)
from relay_sourcing.graph.deps import DedupDeps, NormaliseDeps, ScoutDeps

P00_STUB = True


async def provide(ctx: WireContext) -> ScoutWiring:
    return ScoutWiring(
        scout=ScoutDeps(feeds=FakeFeedsClient(), chat=ctx.chat),
        dedup=DedupDeps(offers=ctx.offers),
        normalise=NormaliseDeps(chat=ctx.chat, offers=ctx.offers),
        scout_policy=scout_policy(ctx.policy, ctx.sources),
        normalise_policy=normalise_policy(ctx.policy, ctx.categories),
    )
