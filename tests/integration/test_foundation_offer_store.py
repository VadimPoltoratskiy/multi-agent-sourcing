"""S00-AC-22 (Postgres extras): concurrency, verbatim storage, no page text, SEC-SQL."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.domain import models as m

pytestmark = pytest.mark.integration

EXAMPLE = Path(__file__).resolve().parents[1] / "unit" / "foundation" / "spec_examples"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def _offer(**changes: Any) -> m.Offer:
    data = json.loads((EXAMPLE / "offer.json").read_text())["data"]
    return m.Offer.model_validate({**data, **changes})


async def test_s00_ac22_offer_store_concurrent_writers_keep_one_row(
    pg_pool: Any, pg_second_pool: Any
) -> None:
    offer = _offer()
    first, second = PostgresOfferStore(pg_pool), PostgresOfferStore(pg_second_pool)
    await asyncio.gather(
        *(
            store.record_offers(f"run:feed:demo-deals:2026-12-17T09:00:0{i}.000000Z", [offer], NOW)
            for i, store in enumerate([first, second] * 3)
        )
    )
    async with pg_pool.connection() as conn:
        cur = await conn.execute("SELECT count(*), min(first_run_id) FROM offers")
        row = await cur.fetchone()
    assert row is not None and row[0] == 1
    assert await first.seen(offer.offer_id) == row[1] == await second.seen(offer.offer_id)


async def test_s00_ac22_offer_store_stores_text_verbatim_and_parameterised(pg_pool: Any) -> None:
    hostile = 'x\'); DROP TABLE offers; -- "quoted" <b>&amp;'
    offer = _offer(title=hostile, description="page text must never be stored")
    store = PostgresOfferStore(pg_pool)
    await store.record_offers("run:feed:demo-deals:2026-12-17T09:00:00.000000Z", [offer], NOW)
    async with pg_pool.connection() as conn:
        cur = await conn.execute("SELECT title, price, shipping, expires_at FROM offers")
        row = await cur.fetchone()
        columns = await conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'offers'"
        )
        names = {r[0] for r in await columns.fetchall()}
    assert row is not None and row[0] == hostile
    assert str(row[1]) == "649.00" and str(row[2]) == "0.00" and row[3] is not None
    # The offers table has no column for page or description text (the model never sees storage).
    assert names == {
        "offer_id", "source", "first_run_id", "url", "title", "price", "quantity", "condition",
        "shipping", "expires_at", "first_seen_at",
    }  # fmt: skip


async def test_s00_ac22_offer_store_dropped_rows_without_both_ids_are_impossible(
    pg_pool: Any,
) -> None:
    async with pg_pool.connection() as conn:
        with pytest.raises(Exception, match=r"dropped_offers_check|check constraint"):
            await conn.execute(
                "INSERT INTO dropped_offers (run_id, source, stage, reason, detail, dropped_at) "
                "VALUES ('run:x', 'feed:a', 'scout', 'no_offer', 'd', now())"
            )
