"""approval node (P00 stub body; owner P04): one interrupt per opportunity (ADR-014).

Only idempotent work runs before `interrupt()`: it re-executes on every sibling resume.
"""

import logging

from langgraph.types import interrupt

from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.graph.nodes.act import act_on_decision
from relay_sourcing.graph.state import ApprovalBody, ApprovalInput, NodeContext, SourcingUpdate

P00_STUB = True
_log = logging.getLogger(__name__)


def make_approval(deps: ApprovalDeps) -> ApprovalBody:
    async def approval(inp: ApprovalInput, ctx: NodeContext) -> SourcingUpdate:
        offer_id = inp["offer_id"]
        opportunity = inp["opportunity"]
        await deps.ops.post_approval_card(opportunity)
        value = interrupt({"offer_id": offer_id})
        if value != offer_id:
            _log.warning(
                "resume value does not match the interrupt owner", extra={"offer_id": offer_id}
            )
            return {}
        decision = await deps.decisions.approval_for(offer_id)
        if decision is None:
            _log.warning("no stored decision after resume offer_id=%s", offer_id)
            return {}
        return await act_on_decision(deps, decision, opportunity, ctx.now)

    return approval
