"""PostgresOfferStore (OfferStore port). SEC-SQL: parameters only. IDEM-01: ON CONFLICT."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import psycopg
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain.models import DroppedOffer, Offer, Opportunity, StoreUnavailable

Pool = AsyncConnectionPool[AsyncConnection[Any]]


class PostgresOfferStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def seen(self, offer_id: str) -> str | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT first_run_id FROM offers WHERE offer_id = %s", (offer_id,)
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("offers") from None
        return None if row is None else str(row[0])

    async def record_offers(self, run_id: str, offers: Sequence[Offer], at: datetime) -> None:
        if not offers:
            return
        rows = [
            (
                o.offer_id,
                o.source,
                run_id,
                o.url,
                o.title,
                o.price,
                o.quantity,
                o.condition,
                o.shipping,
                o.expires_at,
                at,
            )
            for o in offers
        ]
        try:
            async with self._pool.connection() as conn, conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO offers (offer_id, source, first_run_id, url, title, price, "
                    "quantity, condition, shipping, expires_at, first_seen_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (offer_id) DO NOTHING",
                    rows,
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("offers") from None

    async def record_opportunity(self, opportunity: Opportunity, at: datetime) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO opportunities (offer_id, run_id, source, category, "
                    "rank_position, rank_score, opportunity, recorded_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (offer_id) DO UPDATE SET run_id = EXCLUDED.run_id, "
                    "source = EXCLUDED.source, category = EXCLUDED.category, "
                    "rank_position = EXCLUDED.rank_position, rank_score = EXCLUDED.rank_score, "
                    "opportunity = EXCLUDED.opportunity, recorded_at = EXCLUDED.recorded_at",
                    (
                        opportunity.offer.offer_id,
                        opportunity.run_id,
                        opportunity.offer.source,
                        opportunity.category,
                        opportunity.rank_position,
                        opportunity.rank_score,
                        Jsonb(opportunity.model_dump(mode="json")),
                        at,
                    ),
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("offers") from None

    async def record_dropped(self, drops: Sequence[DroppedOffer]) -> None:
        if not drops:
            return
        rows = [
            (
                d.run_id,
                d.source,
                d.stage,
                d.offer_id,
                d.item_ref,
                d.reason,
                d.detail,
                Jsonb([f.model_dump(mode="json") for f in d.failed]) if d.failed else None,
                d.category,
                d.blended,
                d.expected_margin,
                d.expected_margin_total,
                d.confidence,
                d.rank_score,
                d.dropped_at,
            )
            for d in drops
        ]
        try:
            async with self._pool.connection() as conn, conn.cursor() as cur:
                await cur.executemany(
                    "INSERT INTO dropped_offers (run_id, source, stage, offer_id, item_ref, "
                    "reason, detail, failed, category, blended, expected_margin, "
                    "expected_margin_total, confidence, rank_score, dropped_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (run_id, stage, dedup_key) DO NOTHING",
                    rows,
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("offers") from None
