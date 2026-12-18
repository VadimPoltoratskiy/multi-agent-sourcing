"""dedup node (T8): seen offers are never revalued (AC-5). Fail closed, write keyed (IDEM-01).

An offer first recorded by this very run still counts as new, so a re-run of the node after a
crash (resume, retry) returns the same ids (S01-AC-26).
"""

import logging

from relay_sourcing.domain.models import Offer
from relay_sourcing.graph.deps import DedupDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

logger = logging.getLogger("relay_sourcing.dedup")


def make_dedup(deps: DedupDeps) -> NodeBody:
    async def dedup(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        in_run: set[str] = set()
        duplicates = 0
        new_offers: list[Offer] = []
        seen_skipped = 0
        for offer in state.get("offers", []):
            if offer.offer_id in in_run:
                duplicates += 1
                continue
            in_run.add(offer.offer_id)
            # Any failure here propagates: nothing is recorded and normalise never runs (S01-AC-27).
            first_run = await deps.offers.seen(offer.offer_id)
            if first_run is None or first_run == ctx.run_id:
                new_offers.append(offer)
            else:
                seen_skipped += 1
        if new_offers:
            await deps.offers.record_offers(ctx.run_id, new_offers, ctx.now)
        scout_drops = [d for d in state.get("dropped", []) if d.stage == "scout"]
        if scout_drops:
            await deps.offers.record_dropped(scout_drops)
        logger.info(
            "dedup.summary run_id=%s new=%d seen_skipped=%d duplicate_in_run=%d scout_drops=%d",
            ctx.run_id,
            len(new_offers),
            seen_skipped,
            duplicates,
            len(scout_drops),
        )
        return {"new_offer_ids": [offer.offer_id for offer in new_offers]}

    return dedup
