"""rank node (SPEC-03): score, order, per-category cap and shortlist; records the outcome.

Fails closed when a candidate has no verdict (a refusal reached rank): nothing is recorded.
Everything is computed first, then written idempotently by `offer_id` (IDEM-01).
"""

import logging

from relay_sourcing.domain.models import (
    DroppedOffer,
    FailedRule,
    Opportunity,
    RankPolicy,
    UsageTotals,
)
from relay_sourcing.domain.rank import Scored, order_candidates, rank_score, shortlist
from relay_sourcing.graph.deps import RankDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

logger = logging.getLogger(__name__)


def make_rank(deps: RankDeps, policy: RankPolicy) -> NodeBody:
    async def rank(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        candidates = state.get("candidates", [])
        verdicts = state.get("verdicts", {})
        missing = [offer_id for offer_id in candidates if offer_id not in verdicts]
        if missing:
            logger.warning("rank_fails_closed candidates_without_verdict=%d", len(missing))
            return {"opportunities": []}

        offers = {o.offer_id: o for o in state.get("offers", [])}
        normalised = state.get("normalised", {})
        valuations = state.get("valuations", {})
        margins = state.get("margins", {})
        risks = state.get("risks", {})

        scored = [
            Scored(
                offer_id=offer_id,
                category=normalised[offer_id].category,
                score=rank_score(
                    margins[offer_id],
                    valuations[offer_id],
                    verdicts[offer_id],
                    policy.critic_flag_penalty,
                ),
                expected_margin_total=margins[offer_id].expected_margin_total,
            )
            for offer_id in candidates
        ]
        opportunities: list[Opportunity] = []
        drops: list[DroppedOffer] = []
        for placement in shortlist(order_candidates(scored), policy):
            item = placement.scored
            offer_id = item.offer_id
            if placement.position is not None:
                opportunities.append(
                    Opportunity(
                        offer=offers[offer_id],
                        category=item.category,
                        valuation=valuations[offer_id],
                        margin=margins[offer_id],
                        risk=risks[offer_id],
                        critic=verdicts[offer_id],
                        rank_score=item.score,
                        rank_position=placement.position,
                        run_id=ctx.run_id,
                    )
                )
                continue
            assert placement.reason is not None  # noqa: S101 - not admitted means a reason
            detail = (
                f"category cap {policy.category_cap} reached for {item.category}"
                if placement.reason == "category_cap"
                else f"shortlist of {policy.shortlist_n} is full"
            )
            valuation = valuations[offer_id]
            margin = margins[offer_id]
            drops.append(
                DroppedOffer(
                    run_id=ctx.run_id,
                    source=state["source"],
                    stage="rank",
                    offer_id=offer_id,
                    reason=placement.reason,
                    detail=detail,
                    dropped_at=ctx.now,
                    failed=(FailedRule(rule=placement.reason, reason=detail),),
                    category=item.category,
                    blended=valuation.blended,
                    expected_margin=margin.expected_margin,
                    expected_margin_total=margin.expected_margin_total,
                    confidence=valuation.confidence,
                    rank_score=item.score,
                )
            )
            logger.info("rank_drop offer_id=%s rule=%s", offer_id, placement.reason)

        if drops:
            await deps.offers.record_dropped(drops)
        for opportunity in opportunities:
            await deps.offers.record_opportunity(opportunity, ctx.now)
        return {"opportunities": opportunities, "dropped": drops, "usage": UsageTotals.of(())}

    return rank
