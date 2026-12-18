"""dedup node (P00 stub body; owner P01): seen offers are never revalued (AC-5)."""

from relay_sourcing.graph.deps import DedupDeps
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True


def make_dedup(deps: DedupDeps) -> NodeBody:
    async def dedup(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        new_ids: list[str] = []
        new_offers = []
        in_run: set[str] = set()
        for offer in state.get("offers", []):
            if offer.offer_id in in_run:
                continue
            in_run.add(offer.offer_id)
            first_run = await deps.offers.seen(offer.offer_id)
            if first_run is None or first_run == ctx.run_id:
                new_ids.append(offer.offer_id)
                new_offers.append(offer)
        if new_offers:
            await deps.offers.record_offers(ctx.run_id, new_offers, ctx.now)
        scout_drops = [d for d in state.get("dropped", []) if d.stage == "scout"]
        if scout_drops:
            await deps.offers.record_dropped(scout_drops)
        return {"new_offer_ids": new_ids}

    return dedup
