"""learn node (SPEC-06, P7): the single join; records each surfaced opportunity's stored decision.

One idempotent `record_run` transaction (IDEM-01): a node re-runs from its start on resume, and
the store keeps the first row per `offer_id` and per `run_id`. No model call, no ops, feeds or
model dependency (S06-AC-4, SEC-Q2); time comes from `ctx.now`. Logs carry ids and counts only.
"""

import logging
from collections import Counter

from relay_sourcing.domain.models import (
    LearnRow,
    Opportunity,
    RunOutcome,
    RunRoute,
    StoredOutcome,
    UsageTotals,
)
from relay_sourcing.graph.deps import LearnDeps
from relay_sourcing.graph.state import (
    NodeBody,
    NodeContext,
    SourcingState,
    SourcingUpdate,
    empty_shortlist,
    no_new_offers,
    none_passed,
)

_log = logging.getLogger(__name__)
MISSING_DECISION = "learn_missing_decision"
DEDUP_SEEN = "dedup_seen"


def route_of(state: SourcingState) -> RunRoute:
    """The route the graph took to learn, from the shared router predicates (CROSS-PLAN P7)."""
    if no_new_offers(state):
        return "no_new_offers"
    if none_passed(state):
        return "none_passed"
    if empty_shortlist(state):
        return "empty_shortlist"
    return "approvals"


def _flags(opportunity: Opportunity) -> tuple[str, ...]:
    seen: list[str] = []
    for evidence in opportunity.critic.flags:
        if evidence.flag not in seen:
            seen.append(evidence.flag)
    return tuple(seen)


def _row(opportunity: Opportunity, stored: StoredOutcome, ctx: NodeContext) -> LearnRow | None:
    decision = stored.decision
    if decision is None:
        return None
    offer = opportunity.offer
    if decision.action == "approve":
        decided_quantity: int | None = offer.quantity
    elif decision.action == "edit":
        decided_quantity = decision.quantity
    else:
        decided_quantity = None
    valuation = opportunity.valuation
    return LearnRow.model_validate(
        {
            "offer_id": offer.offer_id,
            "run_id": ctx.run_id,
            "source": ctx.source,
            "category": opportunity.category,
            "rank": opportunity.rank_position,
            "offer_price": offer.price,
            "offer_quantity": offer.quantity,
            "first_seen_at": stored.first_seen_at or ctx.now,
            "card_posted_at": stored.card_posted_at,
            "action": decision.action,
            "via": decision.via,
            "reason": decision.reason,
            "decided_at": decision.decided_at,
            "decided_quantity": decided_quantity,
            "draft_po": stored.draft_po_quantity is not None,
            "blended": valuation.blended,
            "specialist": valuation.specialist,
            "rag": valuation.rag,
            "classical": valuation.classical,
            "spread": valuation.spread,
            "stacker_version": valuation.stacker_version,
            "expected_margin_per_unit": opportunity.margin.expected_margin,
            "critic_status": opportunity.critic.status,
            "critic_flags": _flags(opportunity),
            "recorded_at": ctx.now,
        }
    )


def make_learn(deps: LearnDeps) -> NodeBody:
    async def learn(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        opportunities = list(state.get("opportunities") or [])
        state_decisions = state.get("decisions") or {}
        stored = await deps.learning.stored_outcomes([o.offer.offer_id for o in opportunities])
        rows: list[LearnRow] = []
        missing = 0
        for opportunity in opportunities:
            offer_id = opportunity.offer.offer_id
            outcome = stored.get(offer_id) or StoredOutcome(offer_id=offer_id)
            row = _row(opportunity, outcome, ctx)
            if row is None:
                missing += 1
                _log.warning("event=%s offer_id=%s", MISSING_DECISION, offer_id)
                continue
            in_state = state_decisions.get(offer_id)
            if in_state is not None and in_state != outcome.decision:
                _log.warning("event=learn_decision_mismatch offer_id=%s", offer_id)
            rows.append(row)
        offers_seen = len(state.get("offers") or [])
        new_offers = len(state.get("new_offer_ids") or [])
        dropped = Counter(d.reason for d in state.get("dropped") or [])
        by_rule: dict[str, int] = dict(dropped)
        if offers_seen - new_offers > 0:
            by_rule[DEDUP_SEEN] = by_rule.get(DEDUP_SEEN, 0) + offers_seen - new_offers
        if missing:
            by_rule[MISSING_DECISION] = missing
        usage = state.get("usage") or UsageTotals()
        actions = Counter(row.action for row in rows)
        outcome_row = RunOutcome(
            run_id=ctx.run_id,
            source=ctx.source,
            route=route_of(state),
            offers_seen=offers_seen,
            new_offers=new_offers,
            dropped_by_rule=dict(sorted(by_rule.items())),
            surfaced=len(opportunities),
            approved=actions["approve"],
            edited=actions["edit"],
            rejected=actions["reject"],
            expired=actions["expired"],
            draft_pos=sum(1 for row in rows if row.draft_po),
            tokens=usage.input_tokens + usage.output_tokens,
            cost_usd=usage.cost_usd,
            steps=state.get("steps", 0),
            completed_at=ctx.now,
        )
        await deps.learning.record_run(rows, outcome_row)
        return {}

    return learn
