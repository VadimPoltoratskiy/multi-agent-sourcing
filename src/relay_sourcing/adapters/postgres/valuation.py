"""PostgresValuationStore and PostgresStackerStore (A7). SEC-SQL: parameters only. IDEM-01.

The worker app pool has no pgvector registration: nothing here selects `embedding`.
"""

from datetime import datetime
from typing import Any

import psycopg
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain.ids import sha256_hex
from relay_sourcing.domain.models import (
    V0_EQUAL,
    CategoryWeights,
    StackerVersion,
    StackerWeights,
    StoreUnavailable,
    UnknownStackerVersion,
    Valuation,
)
from relay_sourcing.domain.valuation import weights_for

Pool = AsyncConnectionPool[AsyncConnection[Any]]

ACTIVATE_LOCK_KEY = 727002
_LIST_SQL = (
    "SELECT stacker_version, status, fitted_at, data_window, rows, min_n, fallback_categories, "
    "weights, weights_hash, holdout_definition_hash, sold_history_hash, realised_sales_hash, "
    "classical_model_version, gate, metrics, activated_at, activated_by, activation_reason "
    "FROM stacker_versions ORDER BY fitted_at NULLS FIRST, stacker_version"
)
_INSERT_SQL = (
    "INSERT INTO stacker_versions (stacker_version, status, fitted_at, data_window, rows, min_n, "
    "fallback_categories, weights, weights_hash, holdout_definition_hash, sold_history_hash, "
    "realised_sales_hash, classical_model_version, gate, metrics, activated_at, activated_by, "
    "activation_reason) VALUES "
    "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (stacker_version) DO NOTHING RETURNING stacker_version"
)
_ACTIVATE_SQL = (
    "UPDATE stacker_versions SET status = 'active', activated_at = %s, activated_by = %s, "
    "activation_reason = %s WHERE stacker_version = %s "
    "RETURNING stacker_version, status, fitted_at, data_window, rows, min_n, "
    "fallback_categories, weights, weights_hash, holdout_definition_hash, sold_history_hash, "
    "realised_sales_hash, classical_model_version, gate, metrics, activated_at, activated_by, "
    "activation_reason"
)


class PostgresValuationStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def record_valuation(
        self, valuation: Valuation, run_id: str, valued_at: datetime
    ) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO valuations (offer_id, run_id, specialist, rag, classical, "
                    "blended, spread, confidence, comparables, rag_cited_ids, stacker_version, "
                    "valued_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (offer_id) DO UPDATE SET run_id = EXCLUDED.run_id, "
                    "specialist = EXCLUDED.specialist, rag = EXCLUDED.rag, "
                    "classical = EXCLUDED.classical, blended = EXCLUDED.blended, "
                    "spread = EXCLUDED.spread, confidence = EXCLUDED.confidence, "
                    "comparables = EXCLUDED.comparables, rag_cited_ids = EXCLUDED.rag_cited_ids, "
                    "stacker_version = EXCLUDED.stacker_version, valued_at = EXCLUDED.valued_at",
                    (
                        valuation.offer_id,
                        run_id,
                        valuation.specialist,
                        valuation.rag,
                        valuation.classical,
                        valuation.blended,
                        valuation.spread,
                        valuation.confidence,
                        Jsonb([c.model_dump(mode="json") for c in valuation.comparables]),
                        Jsonb(list(valuation.rag_cited_ids)),
                        valuation.stacker_version,
                        valued_at,
                    ),
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("valuations") from None


def _placeholder(label: str) -> str:
    return "sha256:" + sha256_hex(f"v0-equal:{label}")


def _version(row: tuple[Any, ...]) -> StackerVersion:
    (
        version,
        status,
        fitted_at,
        data_window,
        rows,
        min_n,
        fallback,
        weights,
        weights_hash,
        holdout_hash,
        sold_hash,
        realised_hash,
        classical_version,
        gate,
        metrics,
        activated_at,
        activated_by,
        activation_reason,
    ) = row
    is_v0 = version == V0_EQUAL
    return StackerVersion.model_validate(
        {
            "stacker_version": version,
            "status": status,
            "fitted_at": fitted_at,
            "data_window": data_window,
            "rows": rows,
            "min_n": min_n,
            "fallback_categories": fallback,
            "weights": weights,
            "weights_hash": weights_hash or (_placeholder("weights") if is_v0 else None),
            "holdout_definition_hash": holdout_hash or (_placeholder("holdout") if is_v0 else None),
            "sold_history_hash": sold_hash or (_placeholder("sold") if is_v0 else None),
            "realised_sales_hash": realised_hash,
            "classical_model_version": classical_version,
            "gate": gate,
            "metrics": metrics,
            "activated_at": activated_at,
            "activated_by": activated_by,
            "activation_reason": activation_reason,
        }
    )


class PostgresStackerStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def current(self, category: str) -> StackerWeights:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT stacker_version, weights FROM stacker_versions WHERE status = 'active'"
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("stacker") from None
        if row is None:
            raise StoreUnavailable("stacker")
        weights = {k: CategoryWeights.model_validate(v) for k, v in row[1].items()}
        chosen, used_global = weights_for(weights, category)
        return StackerWeights(
            stacker_version=row[0],
            specialist=chosen.specialist,
            rag=chosen.rag,
            classical=chosen.classical,
            used_global=used_global,
        )

    async def save(self, version: StackerVersion) -> bool:
        if version.status not in ("fitted", "rejected"):
            raise ValueError("save accepts fitted or rejected versions; use activate")
        dumped = version.model_dump(mode="json", by_alias=True)
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    _INSERT_SQL,
                    (
                        version.stacker_version,
                        version.status,
                        version.fitted_at,
                        _jsonb(dumped["data_window"]),
                        _jsonb(dumped["rows"]),
                        version.min_n,
                        Jsonb(list(version.fallback_categories)),
                        Jsonb(dumped["weights"]),
                        version.weights_hash,
                        version.holdout_definition_hash,
                        version.sold_history_hash,
                        version.realised_sales_hash,
                        version.classical_model_version,
                        _jsonb(dumped["gate"]),
                        _jsonb(dumped["metrics"]),
                        version.activated_at,
                        version.activated_by,
                        version.activation_reason,
                    ),
                )
                return await cur.fetchone() is not None
        except psycopg.OperationalError:
            raise StoreUnavailable("stacker") from None

    async def list_versions(self) -> list[StackerVersion]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_LIST_SQL)
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("stacker") from None
        return [_version(r) for r in rows]

    async def activate(
        self, version: str, actor: str, reason: str, now: datetime
    ) -> StackerVersion:
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(%s)", (ACTIVATE_LOCK_KEY,))
                cur = await conn.execute(
                    "SELECT stacker_version FROM stacker_versions "
                    "WHERE stacker_version = %s FOR UPDATE",
                    (version,),
                )
                if await cur.fetchone() is None:
                    raise UnknownStackerVersion(version)
                await conn.execute(
                    "UPDATE stacker_versions SET status = 'superseded' "
                    "WHERE status = 'active' AND stacker_version <> %s",
                    (version,),
                )
                cur = await conn.execute(_ACTIVATE_SQL, (now, actor[:64], reason[:200], version))
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("stacker") from None
        assert row is not None  # noqa: S101 - the row was locked above
        return _version(row)


def _jsonb(value: object) -> Jsonb | None:
    return None if value is None else Jsonb(value)
