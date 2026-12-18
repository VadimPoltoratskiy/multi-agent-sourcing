"""critic node (P00 stub body; owner P03): verdict ok with no flags, no model call."""

from relay_sourcing.domain.models import CriticPolicy, CriticVerdict
from relay_sourcing.graph.deps import CriticDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True


def make_critic(deps: CriticDeps, policy: CriticPolicy) -> NodeBody:
    async def critic(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        verdicts = {
            offer_id: CriticVerdict(status="ok", flags=(), model="frontier", attempts=1)
            for offer_id in state.get("candidates", [])
        }
        return {"verdicts": verdicts}

    return critic
