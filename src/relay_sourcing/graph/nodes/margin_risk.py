"""margin_risk node (SPEC-03): margin breakdown, six risk checks, one drop per failing offer.

Ports arrive through `MarginRiskDeps`; time and run identity come from `ctx`. All reads happen
before any write, and every write is idempotent on the drop key (IDEM-01).
"""

import logging

from relay_sourcing.domain.ids import period_label
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.domain.models import (
    Category,
    CommittedSpend,
    DroppedOffer,
    FailedRule,
    MarginBreakdown,
    MarginRiskPolicy,
    RiskReport,
    UsageTotals,
)
from relay_sourcing.domain.risk import evaluate_risk, failed_rules, primary_rule
from relay_sourcing.graph.deps import MarginRiskDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

logger = logging.getLogger(__name__)


def make_margin_risk(deps: MarginRiskDeps, policy: MarginRiskPolicy) -> NodeBody:
    async def margin_risk(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        source = state["source"]
        offers = {o.offer_id: o for o in state.get("offers", [])}
        normalised = state.get("normalised", {})
        valuations = state.get("valuations", {})
        already_dropped = {d.offer_id for d in state.get("dropped", []) if d.offer_id}
        pending = [i for i in state.get("new_offer_ids", []) if i not in already_dropped]

        drops: list[DroppedOffer] = []
        margins: dict[str, MarginBreakdown] = {}
        for offer_id in pending:
            valuation = valuations.get(offer_id)
            if valuation is None:
                reason = "no valuation for offer"
                drops.append(
                    DroppedOffer(
                        run_id=ctx.run_id,
                        source=source,
                        stage="margin_risk",
                        offer_id=offer_id,
                        reason="missing_valuation",
                        detail=reason,
                        dropped_at=ctx.now,
                        failed=(FailedRule(rule="missing_valuation", reason=reason),),
                    )
                )
                logger.info(
                    "margin_risk_drop offer_id=%s source=%s rule=missing_valuation",
                    offer_id,
                    source,
                )
                continue
            if offer_id not in normalised or offer_id not in offers:
                raise RuntimeError("invariant violated: valued offer without offer or normalised")
            margins[offer_id] = compute_margin(
                offers[offer_id], normalised[offer_id], valuation, policy.fees
            )

        # Reads first (fail closed), once per category; nothing is written before they succeed.
        period = period_label(ctx.now)
        categories: list[Category] = []
        for offer_id in margins:
            category = normalised[offer_id].category
            if category not in categories:
                categories.append(category)
        committed: dict[Category, CommittedSpend] = {}
        for category in categories:
            committed[category] = await deps.decisions.committed_spend(category, period)

        risks: dict[str, RiskReport] = {}
        candidates: list[str] = []
        for offer_id, margin in margins.items():
            valuation = valuations[offer_id]
            norm = normalised[offer_id]
            report = evaluate_risk(
                offers[offer_id],
                norm,
                valuation,
                margin,
                source=source,
                committed=committed[norm.category],
                now=ctx.now,
                policy=policy,
            )
            risks[offer_id] = report
            if report.passed:
                candidates.append(offer_id)
                continue
            failed = failed_rules(report)
            rule = primary_rule(report)
            assert rule is not None  # noqa: S101 - a failed report has a failed rule
            drops.append(
                DroppedOffer(
                    run_id=ctx.run_id,
                    source=source,
                    stage="margin_risk",
                    offer_id=offer_id,
                    reason=rule,
                    detail=failed[0].reason,
                    dropped_at=ctx.now,
                    failed=failed,
                    category=norm.category,
                    blended=valuation.blended,
                    expected_margin=margin.expected_margin,
                    expected_margin_total=margin.expected_margin_total,
                    confidence=valuation.confidence,
                )
            )
            logger.info(
                "margin_risk_drop offer_id=%s source=%s rule=%s reason=%s",
                offer_id,
                source,
                rule,
                failed[0].reason,
            )

        if drops:
            await deps.offers.record_dropped(drops)
        return {
            "margins": margins,
            "risks": risks,
            "candidates": candidates,
            "dropped": drops,
            "usage": UsageTotals.of(()),
        }

    return margin_risk
