"""wire_learn (P00 stub; owner P06): in-memory learning store."""

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryLearningStore
from relay_sourcing.bootstrap.common import LearnWiring, WireContext
from relay_sourcing.graph.deps import LearnDeps

P00_STUB = True


async def provide(ctx: WireContext) -> LearnWiring:
    backing = ctx.backing or InMemoryBacking()
    return LearnWiring(learn=LearnDeps(learning=InMemoryLearningStore(backing)))
