"""margin_risk node (P00 stub body; owner P03): SPEC-03 margin; min_margin and min_confidence."""

from decimal import ROUND_HALF_EVEN, Decimal

from relay_sourcing.domain.models import (
    RISK_RULE_ORDER,
    Category,
    DroppedOffer,
    FailedRule,
    MarginBreakdown,
    MarginRiskPolicy,
    Offer,
    RiskCheck,
    RiskReport,
    Valuation,
)
from relay_sourcing.graph.deps import MarginRiskDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True

_TWO = Decimal("0.01")
_FOUR = Decimal("0.0001")
_NOT_EVALUATED = "not evaluated (P00 stub)"


def _q(value: Decimal, step: Decimal = _TWO) -> Decimal:
    return value.quantize(step, rounding=ROUND_HALF_EVEN)


def compute_margin(
    offer: Offer, valuation: Valuation, category: Category, policy: MarginRiskPolicy
) -> MarginBreakdown:
    row = policy.fees.row_for(category)
    rates = policy.fees.conditions[offer.condition]
    resale = valuation.blended
    shipping = offer.shipping if offer.shipping is not None else row.default_shipping
    fees = _q(resale * row.fee_rate + row.fixed_fee)
    refurbishment = _q(resale * rates.refurbishment_rate)
    returns_reserve = _q(resale * rates.returns_rate)
    expected = resale - offer.price - shipping - fees - refurbishment - returns_reserve
    return MarginBreakdown(
        resale=resale,
        price=offer.price,
        shipping=shipping,
        fees=fees,
        refurbishment=refurbishment,
        returns_reserve=returns_reserve,
        expected_margin=expected,
        shipping_source="offer" if offer.shipping is not None else "category_default",
        fee_rate=row.fee_rate,
        fixed_fee=row.fixed_fee,
        condition=offer.condition,
        category=category,
        margin_ratio=_q(expected / resale, _FOUR),
        quantity=offer.quantity,
        expected_margin_total=expected * offer.quantity,
        landed_cost_total=(offer.price + shipping) * offer.quantity,
    )


def make_margin_risk(deps: MarginRiskDeps, policy: MarginRiskPolicy) -> NodeBody:
    async def margin_risk(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        offers = {o.offer_id: o for o in state.get("offers", [])}
        valuations = state.get("valuations", {})
        already_dropped = {d.offer_id for d in state.get("dropped", []) if d.offer_id}
        margins: dict[str, MarginBreakdown] = {}
        risks: dict[str, RiskReport] = {}
        candidates: list[str] = []
        drops: list[DroppedOffer] = []
        for offer_id, normalised in state.get("normalised", {}).items():
            valuation = valuations.get(offer_id)
            if valuation is None:
                if offer_id not in already_dropped:
                    drops.append(
                        DroppedOffer(
                            run_id=ctx.run_id,
                            source=ctx.source,
                            stage="margin_risk",
                            offer_id=offer_id,
                            reason="missing_valuation",
                            detail="no valuation for this offer",
                            dropped_at=ctx.now,
                            failed=(FailedRule(rule="missing_valuation", reason="no valuation"),),
                        )
                    )
                continue
            offer = offers[offer_id]
            margin = compute_margin(offer, valuation, normalised.category, policy)
            min_margin = _q(policy.min_margin, _FOUR)
            min_conf = _q(policy.min_confidence, _FOUR)
            checks = []
            for rule in RISK_RULE_ORDER:
                if rule == "min_margin":
                    ok = margin.margin_ratio >= min_margin
                    checks.append(
                        RiskCheck(
                            rule="min_margin",
                            passed=ok,
                            observed=str(margin.margin_ratio),
                            threshold=str(min_margin),
                            reason=f"margin ratio {margin.margin_ratio} "
                            f"{'>=' if ok else '<'} {min_margin}",
                        )
                    )
                elif rule == "min_confidence":
                    ok = valuation.confidence >= min_conf
                    checks.append(
                        RiskCheck(
                            rule="min_confidence",
                            passed=ok,
                            observed=str(valuation.confidence),
                            threshold=str(min_conf),
                            reason=f"confidence {valuation.confidence} "
                            f"{'>=' if ok else '<'} {min_conf}",
                        )
                    )
                else:
                    checks.append(RiskCheck(rule=rule, passed=True, reason=_NOT_EVALUATED))
            report = RiskReport(passed=all(c.passed for c in checks), checks=tuple(checks))
            margins[offer_id] = margin
            risks[offer_id] = report
            if report.passed:
                candidates.append(offer_id)
                continue
            failed = tuple(FailedRule(rule=c.rule, reason=c.reason) for c in checks if not c.passed)
            drops.append(
                DroppedOffer(
                    run_id=ctx.run_id,
                    source=ctx.source,
                    stage="margin_risk",
                    offer_id=offer_id,
                    reason=failed[0].rule,
                    detail=failed[0].reason,
                    dropped_at=ctx.now,
                    failed=failed,
                    category=normalised.category,
                    blended=valuation.blended,
                    expected_margin=margin.expected_margin,
                    expected_margin_total=margin.expected_margin_total,
                    confidence=valuation.confidence,
                )
            )
        if drops:
            await deps.offers.record_dropped(drops)
        return {
            "margins": margins,
            "risks": risks,
            "candidates": candidates,
            "dropped": drops,
        }

    return margin_risk
