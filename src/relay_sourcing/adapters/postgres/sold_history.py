"""PostgresSoldHistoryStore (SoldHistoryStore port). SEC-SQL: parameters only. IDEM-01: ON CONFLICT.

Vectors are written as text cast to `vector`, so writes never depend on the pool having the
pgvector type registered; reads accept a registered numpy value or the text form.
"""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import numpy as np
import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain.models import SoldHistoryMeta, SoldHistoryRow, StoreUnavailable

Pool = AsyncConnectionPool[AsyncConnection[Any]]

_INSERT = (
    "INSERT INTO sold_history (sold_id, category, brand, model, title, condition, release_year, "
    "sold_price, sold_at, embedding, embed_model, synth_seed) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s) "
    "ON CONFLICT (sold_id) DO NOTHING"
)
_SELECT = (
    "SELECT sold_id, category, brand, model, title, condition, release_year, sold_price, "
    "sold_at, embedding, embed_model, synth_seed FROM sold_history "
    "WHERE (%s::timestamptz IS NULL OR sold_at >= %s::timestamptz) "
    "AND (%s::timestamptz IS NULL OR sold_at < %s::timestamptz) "
    "ORDER BY sold_at, sold_id"
)
_VECTOR_TEXT = re.compile(r"^\[(.*)\]$", re.DOTALL)


async def configure_vector(conn: AsyncConnection[Any]) -> None:
    """Pool `configure` hook: register the pgvector type, then leave the connection idle."""
    await register_vector_async(conn)
    await conn.commit()


def vector_text(values: Sequence[float]) -> str:
    return "[" + ",".join(str(np.float32(x)) for x in values) + "]"


def _parse_vector(value: object) -> tuple[float, ...]:
    if isinstance(value, Vector):
        return tuple(value.to_list())
    if isinstance(value, np.ndarray):
        return tuple(value.astype(float).tolist())
    if isinstance(value, str):
        match = _VECTOR_TEXT.match(value)
        if match is None:
            raise ValueError("not a vector literal")
        return tuple(float(x) for x in match.group(1).split(","))
    if isinstance(value, (list, tuple)):
        return tuple(float(x) for x in value)
    raise ValueError("unexpected vector value")


def _params(row: SoldHistoryRow) -> tuple[Any, ...]:
    return (
        row.sold_id,
        row.category,
        row.brand,
        row.model,
        row.title,
        row.condition,
        row.release_year,
        row.sold_price,
        row.sold_at,
        vector_text(row.embedding),
        row.embed_model,
        row.synth_seed,
    )


class PostgresSoldHistoryStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def write(self, rows: Sequence[SoldHistoryRow]) -> int:
        if not rows:
            return 0
        try:
            async with self._pool.connection() as conn:
                inserted = 0
                for row in rows:
                    cur = await conn.execute(_INSERT, _params(row))
                    inserted += max(cur.rowcount, 0)
                return inserted
        except psycopg.OperationalError:
            raise StoreUnavailable("sold_history") from None

    async def replace(self, rows: Sequence[SoldHistoryRow]) -> int:
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute("DELETE FROM sold_history")
                inserted = 0
                for row in rows:
                    cur = await conn.execute(_INSERT, _params(row))
                    inserted += max(cur.rowcount, 0)
                return inserted
        except psycopg.OperationalError:
            raise StoreUnavailable("sold_history") from None

    async def read(
        self, sold_from: datetime | None, sold_before: datetime | None
    ) -> list[SoldHistoryRow]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT, (sold_from, sold_from, sold_before, sold_before))
                records = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("sold_history") from None
        return [
            SoldHistoryRow(
                sold_id=r[0],
                category=r[1],
                brand=r[2],
                model=r[3],
                title=r[4],
                condition=r[5],
                release_year=r[6],
                sold_price=r[7],
                sold_at=r[8],
                embedding=_parse_vector(r[9]),
                embed_model=r[10],
                synth_seed=r[11],
            )
            for r in records
        ]

    async def meta(self) -> SoldHistoryMeta:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*), "
                    "coalesce(array_agg(DISTINCT synth_seed) "
                    "FILTER (WHERE synth_seed IS NOT NULL), '{}'), "
                    "coalesce(array_agg(DISTINCT embed_model), '{}'), "
                    "coalesce(array_agg(DISTINCT vector_dims(embedding)), '{}') FROM sold_history"
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("sold_history") from None
        assert row is not None  # noqa: S101 - an aggregate always returns one row
        return SoldHistoryMeta(
            count=int(row[0]),
            seeds=tuple(sorted(int(s) for s in row[1])),
            embed_models=tuple(sorted(str(m) for m in row[2])),
            dims=tuple(sorted(int(d) for d in row[3])),
        )
