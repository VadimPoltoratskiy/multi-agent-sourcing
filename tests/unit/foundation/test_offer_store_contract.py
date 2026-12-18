"""S00-AC-22: one OfferStore contract, run against the fake and (integration) Postgres."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain import models as m
from relay_sourcing.ports import OfferStore

from ._helpers import NOW, example, opportunity


@dataclass
class Backend:
    store: OfferStore
    pool: Any = None
    backing: fakes.InMemoryBacking | None = None

    async def offer_rows(self) -> list[tuple[str, str]]:
        if self.backing is not None:
            return [(o.offer.offer_id, o.first_run_id) for o in self.backing.offers.values()]
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT offer_id, first_run_id FROM offers")
            return [(r[0], r[1]) for r in await cur.fetchall()]

    async def drop_rows(self) -> list[dict[str, Any]]:
        if self.backing is not None:
            return [
                {
                    "key": d.key, "reason": d.reason, "category": d.category, "blended": d.blended,
                    "expected_margin": d.expected_margin,
                    "expected_margin_total": d.expected_margin_total,
                    "confidence": d.confidence, "rank_score": d.rank_score,
                    "failed": [f.rule for f in d.failed] if d.failed else None,
                }
                for d in self.backing.drops.values()
            ]  # fmt: skip
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT run_id, stage, dedup_key, reason, category, blended, expected_margin, "
                "expected_margin_total, confidence, rank_score, failed FROM dropped_offers "
                "ORDER BY id"
            )
            return [
                {
                    "key": (r[0], r[1], r[2]), "reason": r[3], "category": r[4], "blended": r[5],
                    "expected_margin": r[6], "expected_margin_total": r[7], "confidence": r[8],
                    "rank_score": r[9], "failed": [f["rule"] for f in r[10]] if r[10] else None,
                }
                for r in await cur.fetchall()
            ]  # fmt: skip

    async def opportunity_rows(self) -> list[tuple[str, str, int, Decimal]]:
        if self.backing is not None:
            return [
                (o.offer.offer_id, o.category, o.rank_position, o.rank_score)
                for o, _ in self.backing.opportunities.values()
            ]  # fmt: skip
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT offer_id, category, rank_position, rank_score FROM opportunities"
            )
            return [(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]


@pytest.fixture(params=["fake", pytest.param("postgres", marks=pytest.mark.integration)])
async def backend(
    request: pytest.FixtureRequest, postgres_database: Callable[..., Any]
) -> AsyncIterator[Backend]:
    if request.param == "fake":
        backing = fakes.InMemoryBacking()
        yield Backend(fakes.InMemoryOfferStore(backing), backing=backing)
        return
    async with postgres_database() as url:
        pool = await open_pool(url, name="contract")
        try:
            yield Backend(PostgresOfferStore(pool), pool=pool)
        finally:
            await pool.close()


async def test_s00_ac22_offer_store_contract(backend: Backend) -> None:
    store = backend.store
    opp = opportunity()
    offer = opp.offer
    # seen -> first run id; unknown ids are None.
    assert await store.seen(offer.offer_id) is None
    await store.record_offers("run:feed:demo-deals:2026-12-17T09:00:00.000000Z", [offer], NOW)
    first = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
    assert await store.seen(offer.offer_id) == first
    # record_offers twice keeps one row and the first run id.
    later = "run:feed:demo-deals:2026-12-18T09:00:00.000000Z"
    await store.record_offers(later, [offer], NOW + timedelta(days=1))
    await store.record_offers(later, [], NOW)  # an empty batch is a no-op
    assert await backend.offer_rows() == [(offer.offer_id, first)]
    assert await store.seen(offer.offer_id) == first
    # record_dropped: idempotent by (run_id, stage, offer_id or item_ref), item_ref-only rows too.
    scout_drop = m.DroppedOffer.model_validate(example("dropped_offer_scout"))
    margin_drop = m.DroppedOffer.model_validate(example("dropped_offer_margin_risk"))
    await store.record_dropped([scout_drop, margin_drop])
    await store.record_dropped([scout_drop, margin_drop, scout_drop])
    other_stage = scout_drop.model_copy(update={"stage": "normalise", "reason": "schema_invalid"})
    await store.record_dropped([other_stage])
    rows = await backend.drop_rows()
    assert len(rows) == 3
    by_key = {r["key"]: r for r in rows}
    assert scout_drop.key in by_key and margin_drop.key in by_key
    assert by_key[scout_drop.key]["category"] is None and by_key[scout_drop.key]["failed"] is None
    # SPEC-03 extras are stored.
    extras = by_key[margin_drop.key]
    assert extras["reason"] == "restricted_goods" and extras["category"] == "phones"
    assert extras["blended"] == Decimal("420.00") and extras["expected_margin"] == Decimal("28.00")
    assert extras["expected_margin_total"] == Decimal("84.00")
    assert extras["confidence"] == Decimal("0.5100") and extras["rank_score"] is None
    assert extras["failed"] == ["restricted_goods", "min_confidence"]
    # record_opportunity upserts, with the category on the row.
    await store.record_opportunity(opp, NOW)
    updated = opp.model_copy(update={"rank_position": 3, "rank_score": Decimal("10.50")})
    await store.record_opportunity(updated, NOW + timedelta(minutes=1))
    assert await backend.opportunity_rows() == [
        (offer.offer_id, "laptops_computers", 3, Decimal("10.50"))
    ]
