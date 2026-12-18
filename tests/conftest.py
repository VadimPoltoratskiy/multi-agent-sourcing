"""Hermetic test configuration (TEST-01, A16).

Unmarked tests run with sockets disabled, provider keys scrubbed and fake providers. Integration
tests may reach only the local compose Postgres; live tests keep keys and network.
"""

import fnmatch
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.fakes import InMemoryBacking, fixed_clock
from relay_sourcing.adapters.postgres.checkpointer import (
    make_serde,
    open_checkpointer,
    setup_checkpointer,
)
from relay_sourcing.adapters.postgres.migrate import migrate
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.config import PolicySettings, WorkerSettings

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = REPO_ROOT / "migrations"
# Read before the scrub: the local compose superuser (can SET ROLE).
IT_PG_URL = os.environ.get("RELAY_IT_PG_URL", "postgresql://relay@127.0.0.1:55432/relay")

_SCRUB = (
    "OPENAI_*",
    "ANTHROPIC_*",
    "SLACK_*",
    "LANGSMITH_*",
    "LANGCHAIN_*",
    "OTEL_*",
    "RELAY_*_API_KEY",
    "RELAY_*_TOKEN",
    "RELAY_*_SECRET",
    "RELAY_*DATABASE_URL",
    "RELAY_FACTORY_*",
)
FIXED_NOW = "2026-12-17T09:00:00.000000Z"


@pytest.fixture(autouse=True)
def _hermetic_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("live"):
        return
    for name in list(os.environ):
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in _SCRUB):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RELAY_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("RELAY_SPECIALIST_PROVIDER", "fake")
    monkeypatch.setenv("RELAY_SLACK_MODE", "console")
    monkeypatch.setenv("RELAY_TRACING", "off")
    monkeypatch.setenv("RELAY_TRACE_CONTENT", "false")
    monkeypatch.setenv("RELAY_NOW", FIXED_NOW)
    monkeypatch.setenv("RELAY_SEED", "7")
    monkeypatch.setenv("RELAY_ENV_FILE", "")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("integration"):
            item.add_marker(pytest.mark.enable_socket)
            item.add_marker(pytest.mark.allow_hosts(["127.0.0.1", "::1"]))
        if item.get_closest_marker("live"):
            item.add_marker(pytest.mark.enable_socket)


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)


@pytest.fixture
def clock(now: datetime) -> Callable[[], datetime]:
    return fixed_clock(now)


@pytest.fixture
def settings_factory() -> Callable[..., Any]:
    def make(cls: type[Any], **overrides: Any) -> Any:
        return cls(_env_file=None, **overrides)

    return make


@pytest.fixture
def policy(settings_factory: Callable[..., Any]) -> PolicySettings:
    result: PolicySettings = settings_factory(PolicySettings)
    return result


@pytest.fixture
def backing() -> InMemoryBacking:
    return InMemoryBacking()


@pytest.fixture
def fake_deps(backing: InMemoryBacking, policy: PolicySettings) -> Any:
    from relay_sourcing.bootstrap.common import fake_graph_deps

    return fake_graph_deps(backing=backing, policy=policy)


@pytest.fixture
def fake_policies(policy: PolicySettings) -> Any:
    from relay_sourcing.bootstrap.common import fake_graph_policies

    return fake_graph_policies(policy)


@pytest.fixture
def saver() -> InMemorySaver:
    return InMemorySaver(serde=make_serde())


@pytest.fixture
def live_worker_settings() -> WorkerSettings:
    settings = WorkerSettings(_env_file=".env")
    if settings.anthropic_api_key is None and settings.openai_api_key is None:
        pytest.skip("no provider key configured for live tests")
    return settings


@pytest.fixture
def live_policy() -> PolicySettings:
    return PolicySettings(_env_file=".env")


# ---------------------------------------------------------------------------
# Postgres (integration): superuser URL, fresh database per test, scoped migrations
# ---------------------------------------------------------------------------


def _with_db(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, parts.fragment))


@asynccontextmanager
async def _database_factory() -> AsyncIterator[Callable[..., Awaitable[str]]]:
    """Yields `make(only=None)`: a fresh database with the real migrations (and the checkpointer
    tables and grants) per call; every created database is dropped on exit."""
    created: list[str] = []
    try:
        probe = await psycopg.AsyncConnection.connect(IT_PG_URL, autocommit=True)
    except psycopg.OperationalError:
        pytest.fail("Postgres is not reachable: run `docker compose up -d --wait`")
    await probe.close()

    async def make(only: Sequence[str] | None = None) -> str:
        name = f"relay_it_{uuid.uuid4().hex[:12]}"
        async with await psycopg.AsyncConnection.connect(IT_PG_URL, autocommit=True) as conn:
            await conn.execute(SQL("CREATE DATABASE {}").format(Identifier(name)))
        created.append(name)
        url = _with_db(IT_PG_URL, name)
        await migrate(url, MIGRATIONS_DIR, only=only)
        await setup_checkpointer(url)
        return url

    try:
        yield make
    finally:
        async with await psycopg.AsyncConnection.connect(IT_PG_URL, autocommit=True) as conn:
            for name in created:
                await conn.execute(
                    SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(Identifier(name))
                )


@pytest.fixture
async def pg_db_factory() -> AsyncIterator[Callable[..., Awaitable[str]]]:
    """`await make(only=None)`; scoped per-phase gates pass `only=["001_core", ...]` (R5)."""
    async with _database_factory() as make:
        yield make


@pytest.fixture
def postgres_database() -> Callable[..., AbstractAsyncContextManager[str]]:
    """A sync fixture returning `async with postgres_database(only=None) as url`, for tests that
    only need a database in some parametrised cases (no connection is made until it is used)."""

    @asynccontextmanager
    async def use(only: Sequence[str] | None = None) -> AsyncIterator[str]:
        async with _database_factory() as make:
            yield await make(only)

    return use


@pytest.fixture
async def pg_db(pg_db_factory: Callable[..., Awaitable[str]]) -> str:
    return await pg_db_factory()


@pytest.fixture
async def pg_pool(pg_db: str) -> AsyncIterator[Any]:
    pool = await open_pool(pg_db, name="it-a")
    yield pool
    await pool.close()


@pytest.fixture
async def pg_second_pool(pg_db: str) -> AsyncIterator[Any]:
    pool = await open_pool(pg_db, name="it-b")
    yield pool
    await pool.close()


@pytest.fixture
async def pg_saver(pg_db: str) -> AsyncIterator[Any]:
    async with open_checkpointer(pg_db) as saver:
        yield saver


@pytest.fixture
async def pg_empty_db() -> AsyncIterator[str]:
    """A fresh database with nothing applied (not even `schema_migrations`)."""
    name = f"relay_it_{uuid.uuid4().hex[:12]}"
    try:
        admin = await psycopg.AsyncConnection.connect(IT_PG_URL, autocommit=True)
    except psycopg.OperationalError:
        pytest.fail("Postgres is not reachable: run `docker compose up -d --wait`")
    async with admin:
        await admin.execute(SQL("CREATE DATABASE {}").format(Identifier(name)))
    yield _with_db(IT_PG_URL, name)
    async with await psycopg.AsyncConnection.connect(IT_PG_URL, autocommit=True) as conn:
        await conn.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(Identifier(name)))
