"""rank node (P00 stub body; owner P03): score, shortlist and per-category cap."""

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from relay_sourcing.domain.models import (
    CriticVerdict,
    DroppedOffer,
    FailedRule,
    Opportunity,
    RankPolicy,
)
from relay_sourcing.graph.deps import RankDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True

_TWO = Decimal("0.01")


def make_rank(deps: RankDeps, policy: RankPolicy) -> NodeBody:
    async def rank(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        offers = {o.offer_id: o for o in state.get("offers", [])}
        normalised = state.get("normalised", {})
        valuations = state.get("valuations", {})
        margins = state.get("margins", {})
        risks = state.get("risks", {})
        verdicts = state.get("verdicts", {})
        scored: list[tuple[Decimal, str]] = []
        for offer_id in state.get("candidates", []):
            margin = margins[offer_id]
            valuation = valuations[offer_id]
            verdict = verdicts.get(offer_id)
            flags = len(verdict.flags) if verdict else 0
            score = margin.expected_margin_total * valuation.confidence
            score *= policy.critic_flag_penalty**flags
            scored.append(
                (max(Decimal(0), score).quantize(_TWO, rounding=ROUND_HALF_EVEN), offer_id)
            )
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        opportunities: list[Opportunity] = []
        drops: list[DroppedOffer] = []
        per_category: dict[str, int] = {}
        for score, offer_id in scored:
            category = normalised[offer_id].category
            reason: Literal["category_cap", "below_shortlist"] | None = None
            if per_category.get(category, 0) >= policy.category_cap:
                reason = "category_cap"
            elif len(opportunities) >= policy.shortlist_n:
                reason = "below_shortlist"
            valuation = valuations[offer_id]
            margin = margins[offer_id]
            if reason is not None:
                detail = reason.replace("_", " ")
                drops.append(
                    DroppedOffer(
                        run_id=ctx.run_id,
                        source=ctx.source,
                        stage="rank",
                        offer_id=offer_id,
                        reason=reason,
                        detail=detail,
                        dropped_at=ctx.now,
                        failed=(FailedRule(rule=reason, reason=detail),),
                        category=category,
                        blended=valuation.blended,
                        expected_margin=margin.expected_margin,
                        expected_margin_total=margin.expected_margin_total,
                        confidence=valuation.confidence,
                        rank_score=score,
                    )
                )
                continue
            per_category[category] = per_category.get(category, 0) + 1
            opportunities.append(
                Opportunity(
                    offer=offers[offer_id],
                    category=category,
                    valuation=valuation,
                    margin=margin,
                    risk=risks[offer_id],
                    critic=verdicts.get(offer_id)
                    or CriticVerdict(status="unavailable", model="frontier", attempts=1),
                    rank_score=score,
                    rank_position=len(opportunities) + 1,
                    run_id=ctx.run_id,
                )
            )
        for opportunity in opportunities:
            await deps.offers.record_opportunity(opportunity, ctx.now)
        if drops:
            await deps.offers.record_dropped(drops)
        return {"opportunities": opportunities, "dropped": drops}

    return rank
