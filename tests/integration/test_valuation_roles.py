"""S02-AC-20 (roles): the 002 grants. Databases hold only 001_core and 002_valuation (R5)."""

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest

from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import vector_text
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore

_SPEC = importlib.util.spec_from_file_location(
    "valuation_data",
    Path(__file__).resolve().parents[1] / "unit" / "valuation" / "valuation_data.py",
)
assert _SPEC is not None and _SPEC.loader is not None
vd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vd)

pytestmark = pytest.mark.integration
ONLY = ["001_core", "002_valuation"]
ZERO_VECTOR = vector_text([0.0] * 1536)
INSERT_SOLD = (
    "INSERT INTO sold_history (sold_id, category, brand, model, title, condition, sold_price, "
    "sold_at, embedding, embed_model) VALUES ('sh-0009999', 'phones', 'B', 'M', 'T', 'used', "
    "10.00, now(), %s::vector, 'x')"
)
INSERT_VALUATION = (
    "INSERT INTO valuations (offer_id, run_id, specialist, rag, classical, blended, spread, "
    "confidence, comparables, rag_cited_ids, stacker_version, valued_at) VALUES "
    "(%s, 'run', 10, 10, 10, 10, 0, 1, '[{}]', '[\"a\"]', 'v0-equal', now())"
)
INSERT_STACKER = (
    "INSERT INTO stacker_versions (stacker_version, status, weights, weights_hash, "
    "holdout_definition_hash, sold_history_hash) VALUES ('stk-0000000000f1', 'fitted', '{}', "
    "'sha256:a', 'sha256:b', 'sha256:c')"
)


async def _denied(conn: Any, role: str, sql: str, params: tuple[Any, ...] = ()) -> bool:
    await conn.execute(f"SET ROLE {role}")
    try:
        await conn.execute(sql, params)
    except psycopg.errors.InsufficientPrivilege:
        return True
    else:
        return False
    finally:
        await conn.execute("RESET ROLE")


async def _allowed(conn: Any, role: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    await conn.execute(f"SET ROLE {role}")
    try:
        await conn.execute(sql, params)
    finally:
        await conn.execute("RESET ROLE")


async def test_s02_ac20_role_grants_matrix(postgres_database: Callable[..., Any]) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="roles-setup")
        try:
            await PostgresOfferStore(pool).record_offers(vd.RUN, [vd.offer(1)], vd.NOW)
        finally:
            await pool.close()
        offer_id = vd.offer_id(1)
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
            await _allowed(conn, "relay_valuation", "SELECT count(*) FROM sold_history")
            await _allowed(conn, "relay_valuation", "SELECT count(*) FROM stacker_versions")
            for sql, params in (
                (INSERT_SOLD, (ZERO_VECTOR,)),
                ("UPDATE sold_history SET brand = 'x'", ()),
                ("DELETE FROM sold_history", ()),
                (INSERT_STACKER, ()),
                ("UPDATE stacker_versions SET status = 'rejected'", ()),
                ("DELETE FROM stacker_versions", ()),
                (INSERT_VALUATION, (offer_id,)),
                ("UPDATE valuations SET run_id = 'x'", ()),
                ("DELETE FROM valuations", ()),
            ):
                assert await _denied(conn, "relay_valuation", sql, params), sql
            # relay_app: reads stackers, upserts valuations, cannot write sold_history or stackers.
            await _allowed(conn, "relay_app", "SELECT count(*) FROM stacker_versions")
            await _allowed(conn, "relay_app", INSERT_VALUATION, (offer_id,))
            await _allowed(conn, "relay_app", "UPDATE valuations SET run_id = 'again'")
            for sql, params in (
                (INSERT_SOLD, (ZERO_VECTOR,)),
                ("DELETE FROM sold_history", ()),
                (INSERT_STACKER, ()),
                ("UPDATE stacker_versions SET status = 'rejected'", ()),
                ("SELECT count(*) FROM sold_history", ()),
            ):
                assert await _denied(conn, "relay_app", sql, params), sql
            # relay_train: owns sold_history and stackers, never writes valuations.
            await _allowed(conn, "relay_train", INSERT_SOLD, (ZERO_VECTOR,))
            await _allowed(conn, "relay_train", "DELETE FROM sold_history")
            await _allowed(conn, "relay_train", INSERT_STACKER)
            for sql, params in (
                (INSERT_VALUATION, ("f" * 64,)),
                ("UPDATE valuations SET run_id = 'x'", ()),
                ("DELETE FROM valuations", ()),
                ("DELETE FROM stacker_versions", ()),
            ):
                assert await _denied(conn, "relay_train", sql, params), sql


async def _use_learn_role(conn: Any) -> None:
    await conn.execute("SET ROLE relay_learn")
    await conn.commit()


async def test_s02_ac20_learn_role_grants(postgres_database: Callable[..., Any]) -> None:
    async with postgres_database(only=ONLY) as url:
        setup = await open_pool(url, name="learn-setup")
        try:
            await PostgresOfferStore(setup).record_offers(vd.RUN, [vd.offer(1)], vd.NOW)
        finally:
            await setup.close()
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
            for table in ("sold_history", "valuations", "stacker_versions"):
                await _allowed(conn, "relay_learn", f"SELECT count(*) FROM {table}")  # noqa: S608
            assert await _denied(conn, "relay_learn", INSERT_SOLD, (ZERO_VECTOR,))
            assert await _denied(conn, "relay_learn", INSERT_VALUATION, (vd.offer_id(1),))
            assert await _denied(conn, "relay_learn", "DELETE FROM sold_history")
            assert await _denied(conn, "relay_learn", "UPDATE valuations SET run_id = 'x'")
        pool = await open_pool(url, name="learn", configure=_use_learn_role)
        try:
            store = PostgresStackerStore(pool)
            version = vd.stacker_version(9)
            assert await store.save(version) is True
            activated = await store.activate(version.stacker_version, "os:learn", "refit", vd.NOW)
            assert activated.status == "active"
            statuses = [v.status for v in await store.list_versions()]
            assert statuses.count("active") == 1
        finally:
            await pool.close()
