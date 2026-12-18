"""act helper (owner P04): side effects after a recorded decision, keyed by offer_id (IDEM-01)."""

from datetime import datetime

from relay_sourcing.domain.models import Decision, Opportunity
from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.graph.state import SourcingUpdate

P00_STUB = True


async def act_on_decision(
    deps: ApprovalDeps, decision: Decision, opportunity: Opportunity, now: datetime
) -> SourcingUpdate:
    offer_id = decision.offer_id
    if decision.action in ("approve", "edit"):
        await deps.ops.create_draft_po(offer_id)
        await deps.ops.post_confirmation(offer_id)
    elif decision.action == "reject":
        await deps.ops.update_card(offer_id, "rejected")
    else:
        await deps.ops.update_card(offer_id, "expired")
    return {"decisions": {offer_id: decision}}
