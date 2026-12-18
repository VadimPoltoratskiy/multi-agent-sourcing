"""wire_learn (A13.2, SPEC-06): the learn node's `LearningStore`.

With Postgres pools the store sits on the process-role pool (`relay_app` in the worker and in
demo, `relay_decider` in decider processes, CROSS-PLAN P17); otherwise it is the in-memory store
over the shared backing. No settings beyond `ctx` and no clock (the guard supplies `ctx.now`).
"""

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryLearningStore
from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.bootstrap.common import LearnWiring, WireContext
from relay_sourcing.graph.deps import LearnDeps


async def provide(ctx: WireContext) -> LearnWiring:
    if ctx.pools is not None:
        return LearnWiring(learn=LearnDeps(learning=PostgresLearningStore(ctx.pools["app"])))
    backing = ctx.backing or InMemoryBacking()
    return LearnWiring(learn=LearnDeps(learning=InMemoryLearningStore(backing)))
