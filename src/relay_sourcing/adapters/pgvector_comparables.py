"""Comparables search: pgvector adapter and a numpy reference (ADR-008, SPEC-02 S02-AC-4..6).

SEC-SQL: the vector, category, cutoff, excluded ids and k are always parameters. The embedding
is validated (width and finiteness) before any SQL. ARCH-04: values arrive as arguments.
"""

import math
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import numpy as np
import psycopg
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.adapters.postgres.sold_history import vector_text
from relay_sourcing.domain.models import (
    Allowance,
    Comparable,
    ComparablesResult,
    EmbeddingMismatch,
    NormalisedOffer,
    SoldHistoryMeta,
    SoldHistoryRow,
    StoreUnavailable,
)
from relay_sourcing.domain.valuation import merge_comparables, offer_embed_text
from relay_sourcing.ports import Embedder

Pool = AsyncConnectionPool[AsyncConnection[Any]]

SAME_CATEGORY_SQL = (
    "SELECT sold_id, title, category, condition, sold_price, sold_at, "
    "embedding <=> %s::vector AS distance FROM sold_history "
    "WHERE category = %s AND (%s::timestamptz IS NULL OR sold_at < %s::timestamptz) "
    "AND sold_id <> ALL(%s::text[]) "
    "ORDER BY embedding <=> %s::vector, sold_id LIMIT %s"
)
OTHER_CATEGORY_SQL = (
    "SELECT sold_id, title, category, condition, sold_price, sold_at, "
    "embedding <=> %s::vector AS distance FROM sold_history "
    "WHERE category <> %s AND (%s::timestamptz IS NULL OR sold_at < %s::timestamptz) "
    "AND sold_id <> ALL(%s::text[]) "
    "ORDER BY embedding <=> %s::vector, sold_id LIMIT %s"
)
TIE_SLACK = 10  # extra rows fetched so ties at 4 dp are broken by sold_id, not by index order
_ITERATIVE = "SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"


def similarity_from(value: float) -> Decimal:
    """Cosine similarity as a 4 dp Decimal in [-1, 1]."""
    clamped = max(-1.0, min(1.0, value))
    return Decimal(repr(round(clamped, 4))).quantize(Decimal("0.0001"))


def _validate(vector: Sequence[float], dims: int) -> None:
    if len(vector) != dims:
        raise EmbeddingMismatch("embedding width differs from the configured width", "comparables")
    if not all(math.isfinite(x) for x in vector):
        raise EmbeddingMismatch("embedding holds a non-finite value", "comparables")


def check_index(meta: SoldHistoryMeta, embed_model: str, dims: int) -> None:
    """Refuse a sold-history index embedded with another model or width (S02-AC-6)."""
    if meta.embed_models and set(meta.embed_models) != {embed_model}:
        raise EmbeddingMismatch("sold history was embedded with another model", "comparables")
    if meta.dims and set(meta.dims) != {dims}:
        raise EmbeddingMismatch("sold history vector width differs", "comparables")


class PgvectorComparables:
    """`Comparables` over the `sold_history` table, cosine distance, HNSW."""

    def __init__(self, pool: Pool, embedder: Embedder, dims: int) -> None:
        self._pool = pool
        self._embedder = embedder
        self._dims = dims

    async def _query(
        self,
        conn: AsyncConnection[Any],
        sql: str,
        literal: str,
        category: str,
        sold_before: datetime | None,
        exclude: list[str],
        limit: int,
    ) -> list[Comparable]:
        cur = await conn.execute(
            sql, (literal, category, sold_before, sold_before, exclude, literal, limit)
        )
        return [
            Comparable(
                sold_id=r[0],
                title=r[1],
                category=r[2],
                condition=r[3],
                sold_price=r[4],
                sold_at=r[5],
                similarity=similarity_from(1.0 - float(r[6])),
            )
            for r in await cur.fetchall()
        ]

    async def search(
        self,
        offer: NormalisedOffer,
        k: int,
        allowance: Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> ComparablesResult:
        embedded = await self._embedder.embed([offer_embed_text(offer)], allowance)
        if embedded.vectors is None:
            return ComparablesResult(comparables=None, usage=embedded.usage)
        vector = embedded.vectors[0]
        _validate(vector, self._dims)
        literal = vector_text(vector)
        exclude = list(exclude_ids)
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(_ITERATIVE)
                same: list[Comparable] = []
                if offer.category != "other":
                    same = await self._query(
                        conn,
                        SAME_CATEGORY_SQL,
                        literal,
                        offer.category,
                        sold_before,
                        exclude,
                        k + TIE_SLACK,
                    )
                others: list[Comparable] = []
                if len(same) < k:
                    others = await self._query(
                        conn,
                        OTHER_CATEGORY_SQL,
                        literal,
                        offer.category,
                        sold_before,
                        exclude,
                        k - len(same) + TIE_SLACK,
                    )
        except psycopg.OperationalError:
            raise StoreUnavailable("sold_history") from None
        return ComparablesResult(
            comparables=merge_comparables(same, others, k), usage=embedded.usage
        )


class NumpyComparables:
    """Exact reference with the same semantics as `PgvectorComparables`: cosine by dot product
    over an L2-normalised matrix, ties broken by `sold_id`."""

    def __init__(self, rows: Sequence[SoldHistoryRow], embedder: Embedder, dims: int) -> None:
        self._embedder = embedder
        self._dims = dims
        ordered = sorted(rows, key=lambda r: r.sold_id)
        self._ids = [r.sold_id for r in ordered]
        self._rank = np.arange(len(ordered))
        self._position = {sold_id: i for i, sold_id in enumerate(self._ids)}
        self._rows = ordered
        matrix = np.asarray([r.embedding for r in ordered], dtype=np.float32).reshape(
            len(ordered), dims
        )
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        self._matrix = matrix / norms
        self._categories = np.array([r.category for r in ordered], dtype=object)
        self._sold_at = np.array([r.sold_at.timestamp() for r in ordered], dtype=np.float64)

    def _pick(self, mask: "np.ndarray", sims: "np.ndarray", n: int) -> list[Comparable]:
        index = np.flatnonzero(mask)
        order = np.lexsort((self._rank[index], -np.round(sims[index], 4)))[:n]
        picked = index[order]
        result = []
        for i in picked:
            row = self._rows[int(i)]
            result.append(
                Comparable(
                    sold_id=row.sold_id,
                    title=row.title,
                    category=row.category,
                    condition=row.condition,
                    sold_price=row.sold_price,
                    sold_at=row.sold_at,
                    similarity=similarity_from(float(sims[i])),
                )
            )
        return result

    async def search(
        self,
        offer: NormalisedOffer,
        k: int,
        allowance: Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> ComparablesResult:
        embedded = await self._embedder.embed([offer_embed_text(offer)], allowance)
        if embedded.vectors is None:
            return ComparablesResult(comparables=None, usage=embedded.usage)
        vector = embedded.vectors[0]
        _validate(vector, self._dims)
        query = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(query))
        if norm > 0:
            query = query / norm
        sims = (self._matrix @ query).astype(np.float64)
        eligible = np.ones(len(self._ids), dtype=bool)
        if sold_before is not None:
            eligible &= self._sold_at < sold_before.timestamp()
        for excluded in exclude_ids:
            position = self._position.get(excluded)
            if position is not None:
                eligible[position] = False
        same_mask = eligible & (self._categories == offer.category)
        same = self._pick(same_mask, sims, k) if offer.category != "other" else []
        others: list[Comparable] = []
        if len(same) < k:
            others = self._pick(
                eligible & (self._categories != offer.category), sims, k - len(same)
            )
        return ComparablesResult(
            comparables=merge_comparables(same, others, k), usage=embedded.usage
        )
