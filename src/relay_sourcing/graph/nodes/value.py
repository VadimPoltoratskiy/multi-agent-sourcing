"""value node (SPEC-02, AC-6, S02-AC-8..19, 28, 32): three estimates blended by the active stacker.

Per new offer, in order and one at a time: comparables, specialist, classical, then the frontier
RAG call, then bounds, then `stackers.current` and the blend. Content failures drop only that
offer; an allowance refusal stops the node with the work done so far (no drop, not an outage);
outages (`TransientError`, timeouts) propagate so the guard retries and the run resumes.
Imports ports, domain, `graph.state` and `graph.deps` only (ARCH-03); nothing from a model
selects an edge, a tool or a store (SEC-Q3).
"""

import logging

from relay_sourcing.domain.models import (
    Allowance,
    Comparable,
    DroppedOffer,
    ModelOutputInvalid,
    NormalisedOffer,
    RagOutput,
    SpecialistRejected,
    Usage,
    UsageTotals,
    Valuation,
    ValuePolicy,
)
from relay_sourcing.domain.valuation import (
    RAG_SYSTEM_PROMPT,
    RagCheck,
    blend,
    check_bounds,
    check_rag,
    confidence,
    estimate_bound,
    rag_content,
    spread,
)
from relay_sourcing.graph.deps import ValueDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

log = logging.getLogger("relay_sourcing.value")


class _Refused(Exception):
    """Internal control flow: an allowance refusal stops the node (never an outage, no drop)."""


def _drop(ctx: NodeContext, offer_id: str, reason: str, detail: str) -> DroppedOffer:
    return DroppedOffer(
        run_id=ctx.run_id,
        source=ctx.source,
        stage="value",
        offer_id=offer_id,
        reason=reason,
        detail=detail[:200],
        dropped_at=ctx.now,
    )


class _Meter:
    """Allowance and usage across one node run."""

    def __init__(self, allowance: Allowance) -> None:
        self.allowance = allowance
        self.usages: list[Usage] = []

    def charge(self, usage: Usage) -> None:
        self.usages.append(usage)
        self.allowance = self.allowance.after(usage)


def make_value(deps: ValueDeps, policy: ValuePolicy) -> NodeBody:
    async def rag_estimate(
        offer: NormalisedOffer, comparables: tuple[Comparable, ...], meter: _Meter
    ) -> RagCheck:
        """One RAG call with exactly one retry on identical inputs (S02-AC-9)."""
        content = rag_content(offer, comparables)
        given = [c.sold_id for c in comparables]
        last = RagCheck(None, (), (), "rag_invalid")
        for _attempt in range(2):
            try:
                completion = await deps.chat.complete_structured(
                    RagOutput,
                    RAG_SYSTEM_PROMPT,
                    content,
                    "frontier",
                    meter.allowance,
                    max_tokens=policy.rag_max_tokens,
                )
            except ModelOutputInvalid as exc:
                if exc.usage is not None:
                    meter.charge(exc.usage)
                last = RagCheck(None, (), (), "rag_invalid")
                continue
            meter.charge(completion.usage)
            if completion.value is None:
                raise _Refused
            last = check_rag(completion.value, given, policy.k)
            if last.removed:
                log.info(
                    "rag cited ids removed offer_id=%s count=%d", offer.offer_id, len(last.removed)
                )
            if last.ok:
                return last
        return last

    async def value(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        normalised = state.get("normalised", {})
        prices = {o.offer_id: o.price for o in state.get("offers", [])}
        meter = _Meter(ctx.allowance)
        valuations: dict[str, Valuation] = {}
        drops: list[DroppedOffer] = []

        def drop(offer_id: str, reason: str, detail: str) -> None:
            drops.append(_drop(ctx, offer_id, reason, detail))
            log.info("value dropped offer_id=%s reason=%s", offer_id, reason)

        try:
            for offer_id in state.get("new_offer_ids", []):
                offer = normalised.get(offer_id)
                if offer is None:
                    continue
                offer = NormalisedOffer.model_validate(offer.model_dump())
                found = await deps.comparables.search(
                    offer, policy.k, meter.allowance, sold_before=ctx.now
                )
                meter.charge(found.usage)
                if found.comparables is None:
                    raise _Refused
                if not found.comparables:
                    drop(
                        offer_id, "no_comparables", "no sold comparables before the valuation time"
                    )
                    continue
                comparables = found.comparables
                try:
                    specialist = await deps.specialist.price(offer, meter.allowance)
                except SpecialistRejected as exc:
                    drop(offer_id, "specialist_rejected", exc.reason_code)
                    continue
                meter.charge(specialist.usage)
                if specialist.price is None:
                    raise _Refused
                classical = await deps.classical.price(offer, meter.allowance)
                meter.charge(classical.usage)
                if classical.price is None:
                    raise _Refused
                check = await rag_estimate(offer, comparables, meter)
                if not check.ok or check.price is None:
                    drop(offer_id, check.failure or "rag_invalid", "rag output rejected")
                    continue
                top = max(c.sold_price for c in comparables)
                bound = estimate_bound(prices.get(offer_id), top, policy.est_max_ratio)
                violation = check_bounds(
                    {
                        "specialist": specialist.price,
                        "rag": check.price,
                        "classical": classical.price,
                    },
                    bound,
                )
                if violation is not None:
                    drop(
                        offer_id,
                        "estimate_out_of_bounds",
                        f"{violation.estimator} outside bound {bound:.2f}",
                    )
                    continue
                weights = await deps.stackers.current(offer.category)
                estimates = (specialist.price, check.price, classical.price)
                blended = blend(estimates, weights)
                gap = spread(estimates)
                valuations[offer_id] = Valuation(
                    offer_id=offer_id,
                    specialist=specialist.price,
                    rag=check.price,
                    classical=classical.price,
                    blended=blended,
                    spread=gap,
                    confidence=confidence(gap, blended),
                    comparables=comparables,
                    rag_cited_ids=check.cited_ids,
                    stacker_version=weights.stacker_version,
                )
        except _Refused:
            log.info("value stopped: allowance refused after %d valuations", len(valuations))
        for valuation in valuations.values():
            await deps.valuations.record_valuation(valuation, ctx.run_id, ctx.now)
        await deps.offers.record_dropped(drops)
        return {
            "valuations": valuations,
            "dropped": drops,
            "usage": UsageTotals.of(meter.usages),
        }

    return value


__all__ = ["make_value"]
