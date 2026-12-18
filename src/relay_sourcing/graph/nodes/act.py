"""act helper: side effects after a recorded decision, keyed by `offer_id` (IDEM-01, SEC-Q2).

Only the approval node calls it, with the decision it read from the store. The action comes from
the stored decision enum, never from model text or the resume value (P1, ARCH-08).
"""

from datetime import datetime

from relay_sourcing.domain.models import Decision, Opportunity, OpsRefused, UsageTotals
from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.graph.state import SourcingUpdate


async def act_on_decision(
    deps: ApprovalDeps, decision: Decision, opportunity: Opportunity, now: datetime
) -> SourcingUpdate:
    offer_id = decision.offer_id
    if decision.action in ("approve", "edit"):
        try:
            await deps.ops.create_draft_po(offer_id)
        except OpsRefused as exc:
            await deps.ops.update_card(offer_id, "po_refused", exc.code)
        else:
            await deps.ops.post_confirmation(offer_id)
    elif decision.action == "reject":
        await deps.ops.update_card(offer_id, "rejected")
    else:
        await deps.ops.update_card(offer_id, "expired")
    return {"decisions": {offer_id: decision}, "usage": UsageTotals.of(())}
