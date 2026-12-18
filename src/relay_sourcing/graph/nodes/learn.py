"""learn node (P00 stub body; owner P06): returns no update."""

from relay_sourcing.graph.deps import LearnDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True


def make_learn(deps: LearnDeps) -> NodeBody:
    async def learn(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        return {}

    return learn
