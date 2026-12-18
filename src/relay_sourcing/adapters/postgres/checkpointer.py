"""LangGraph Postgres checkpointer (R-01 §4): own pool, strict msgpack allowlist, no pickle.

`setup_checkpointer` also applies the A9.3 checkpoint grants, so production and integration
databases carry the same privileges.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.sql import SQL, Identifier
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr

from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain.models import STATE_TYPES

CHECKPOINT_TABLES = (
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
)


def make_serde() -> JsonPlusSerializer:
    """msgpack allowlist from `STATE_TYPES`; `pickle_fallback=False` (CVE-2025-64439 hardening)."""
    return JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=list(STATE_TYPES))


@asynccontextmanager
async def open_checkpointer_pool(
    url: SecretStr | str,
) -> AsyncIterator[tuple[AsyncPostgresSaver, AsyncConnectionPool[AsyncConnection[Any]]]]:
    """An `AsyncPostgresSaver` on its own pool, yielded together with that pool."""
    pool = await open_pool(
        url,
        name="checkpoint",
        min_size=1,
        max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    try:
        yield AsyncPostgresSaver(pool, serde=make_serde()), pool
    finally:
        await pool.close()


@asynccontextmanager
async def open_checkpointer(url: SecretStr | str) -> AsyncIterator[AsyncPostgresSaver]:
    async with open_checkpointer_pool(url) as (saver, _pool):
        yield saver


async def setup_checkpointer(
    url: SecretStr | str, *, grant_to: Sequence[str] = ("relay_app", "relay_decider")
) -> None:
    """Create the checkpoint tables, then grant S/I/U/D on them to `grant_to` only."""
    async with open_checkpointer_pool(url) as (saver, pool):
        await saver.setup()
        async with pool.connection() as conn:
            await _grant(conn, grant_to)


async def _grant(conn: AsyncConnection[Any], roles: Sequence[str]) -> None:
    for role in roles:
        for table in CHECKPOINT_TABLES:
            await conn.execute(
                SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO {}").format(
                    Identifier(table), Identifier(role)
                )
            )
