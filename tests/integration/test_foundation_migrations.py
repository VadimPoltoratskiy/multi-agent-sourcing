"""S00-AC-7: migration runner, roles, local login users and the A9.3 grant matrix."""

import asyncio
import hashlib
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.postgres.migrate import discover, migrate
from relay_sourcing.bootstrap.db import is_local, provision_local
from relay_sourcing.domain.models import ChecksumMismatch

pytestmark = pytest.mark.integration

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
IT_PG_URL = os.environ.get("RELAY_IT_PG_URL", "postgresql://relay@127.0.0.1:55432/relay")


def _table_exists(rows: list[tuple[str]], name: str) -> bool:
    return any(r[0] == name for r in rows)


async def _tables(url: str) -> list[tuple[str]]:
    async with await psycopg.AsyncConnection.connect(url) as conn:
        cur = await conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        )
        return [(r[0],) for r in await cur.fetchall()]


async def test_s00_ac7_out_of_order_with_checksums(pg_empty_db: str, tmp_path: Path) -> None:
    shutil.copy(MIGRATIONS_DIR / "001_core.sql", tmp_path / "001_core.sql")
    (tmp_path / "004_x.sql").write_text("CREATE TABLE x4 (id int);\n", encoding="utf-8")
    first = await migrate(pg_empty_db, tmp_path)
    assert first.applied == ("001_core", "004_x") and first.skipped == ()
    async with await psycopg.AsyncConnection.connect(pg_empty_db) as conn:
        cur = await conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version")
        recorded = {r[0]: r[1] for r in await cur.fetchall()}
    assert recorded["004_x"] == hashlib.sha256(b"CREATE TABLE x4 (id int);\n").hexdigest()
    assert set(recorded) == {"001_core", "004_x"}
    # A gap filled later (003 after 004) is applied; the others are skipped.
    (tmp_path / "003_y.sql").write_text("CREATE TABLE y3 (id int);\n", encoding="utf-8")
    second = await migrate(pg_empty_db, tmp_path)
    assert second.applied == ("003_y",) and second.skipped == ("001_core", "004_x")
    # An edited, already-applied file raises before anything else is applied.
    (tmp_path / "004_x.sql").write_text("CREATE TABLE x4 (id int, extra int);\n", encoding="utf-8")
    (tmp_path / "005_z.sql").write_text("CREATE TABLE z5 (id int);\n", encoding="utf-8")
    with pytest.raises(ChecksumMismatch) as caught:
        await migrate(pg_empty_db, tmp_path)
    assert caught.value.version == "004_x"
    assert not _table_exists(await _tables(pg_empty_db), "z5")


async def test_s00_ac7_concurrent_runners_serialised(pg_empty_db: str, tmp_path: Path) -> None:
    shutil.copy(MIGRATIONS_DIR / "001_core.sql", tmp_path / "001_core.sql")
    for number in (2, 3, 4):
        (tmp_path / f"00{number}_t{number}.sql").write_text(
            f"CREATE TABLE t{number} (id int);\n", encoding="utf-8"
        )
    results = await asyncio.gather(*(migrate(pg_empty_db, tmp_path) for _ in range(4)))
    applied = [v for r in results for v in r.applied]
    assert sorted(applied) == ["001_core", "002_t2", "003_t3", "004_t4"]  # each applied once
    assert len(applied) == len(set(applied))


async def test_s00_ac7_bad_names_refused(tmp_path: Path) -> None:
    (tmp_path / "001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "001_b.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate migration number 001"):
        discover(tmp_path)
    with pytest.raises(ValueError, match="duplicate migration number"):
        await migrate("postgresql://nobody@127.0.0.1:1/none", tmp_path)  # refused before connecting
    (tmp_path / "001_b.sql").unlink()
    for bad in ("1_x.sql", "001-Bad.sql", "001_UPPER.sql", "001_x.txt", "abc_001.sql"):
        (tmp_path / bad).write_text("SELECT 1;", encoding="utf-8")
        with pytest.raises(ValueError, match="bad migration file name"):
            discover(tmp_path)
        (tmp_path / bad).unlink()
    assert [p.name for p in discover(tmp_path)] == ["001_a.sql"]


async def test_s00_ac7_failed_file_rolls_back(pg_empty_db: str, tmp_path: Path) -> None:
    (tmp_path / "001_bad.sql").write_text(
        "CREATE TABLE partial_obj (id int);\nSELECT 1 / 0;\n", encoding="utf-8"
    )
    with pytest.raises(errors.DivisionByZero):
        await migrate(pg_empty_db, tmp_path)
    assert not _table_exists(await _tables(pg_empty_db), "partial_obj")
    async with await psycopg.AsyncConnection.connect(pg_empty_db) as conn:
        cur = await conn.execute("SELECT count(*) FROM schema_migrations")
        row = await cur.fetchone()
        assert row is not None and row[0] == 0


async def test_s00_ac7_roles_idempotent(pg_db_factory: Callable[..., Awaitable[str]]) -> None:
    await pg_db_factory(only=["001_core"])
    await pg_db_factory(only=["001_core"])  # roles are cluster-wide: the second run must not fail
    async with await psycopg.AsyncConnection.connect(IT_PG_URL) as conn:
        cur = await conn.execute(
            "SELECT rolname, rolcanlogin FROM pg_roles WHERE rolname IN "
            "('relay_app', 'relay_decider', 'relay_ops', 'relay_learn') ORDER BY rolname"
        )
        assert await cur.fetchall() == [
            ("relay_app", False), ("relay_decider", False), ("relay_learn", False),
            ("relay_ops", False),
        ]  # fmt: skip


async def test_s00_ac7_provision_local_login_users(
    pg_db_factory: Callable[..., Awaitable[str]],
) -> None:
    url = await pg_db_factory(only=["001_core"])
    await provision_local(url)
    assert await provision_local(url) == []  # idempotent
    async with await psycopg.AsyncConnection.connect(url) as conn:
        for group in ("relay_app", "relay_decider", "relay_ops", "relay_learn"):
            cur = await conn.execute(
                "SELECT rolcanlogin, pg_has_role(%s, %s, 'member') "
                "FROM pg_roles WHERE rolname = %s",
                (f"{group}_login", group, f"{group}_login"),
            )
            assert await cur.fetchone() == (True, True)
    assert is_local(url) and not is_local("postgresql://relay@db.example.com:5432/relay")
    with pytest.raises(PermissionError):
        await provision_local("postgresql://relay@db.example.com:5432/relay")
    for tricky in (
        "postgresql://relay@127.0.0.1:55432/relay?host=db.example.com",
        "postgresql://relay@127.0.0.1:55432/relay?hostaddr=10.1.2.3",
        "postgresql://relay@127.0.0.1,db.example.com:5432/relay",
    ):
        assert not is_local(tricky)
        with pytest.raises(PermissionError):
            await provision_local(tricky)


TABLES_001 = ("runs", "offers", "opportunities", "dropped_offers", "model_usage")
CHECKPOINT_TABLES = (
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
)
ROLES = ("relay_app", "relay_decider", "relay_ops", "relay_learn")
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _expected() -> dict[tuple[str, str], set[str]]:
    full = {"SELECT", "INSERT", "UPDATE"}
    grants: dict[tuple[str, str], set[str]] = {}
    for table in TABLES_001:
        grants[("relay_app", table)] = set(full)
        grants[("relay_learn", table)] = {"SELECT"}
    for table in ("offers", "opportunities", "dropped_offers"):
        grants[("relay_decider", table)] = {"SELECT"}
    grants[("relay_decider", "runs")] = set(full)
    grants[("relay_decider", "model_usage")] = {"SELECT", "INSERT"}
    for table in ("offers", "opportunities"):
        grants[("relay_ops", table)] = {"SELECT"}
    for table in CHECKPOINT_TABLES:
        for role in ("relay_app", "relay_decider"):
            grants[(role, table)] = {"SELECT", "INSERT", "UPDATE", "DELETE"}
    return grants


async def test_s00_ac7_grants_match_a93(pg_db_factory: Callable[..., Awaitable[str]]) -> None:
    url = await pg_db_factory()
    expected = _expected()
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        for role in ROLES:
            for table in (*TABLES_001, *CHECKPOINT_TABLES):
                actual = set()
                for privilege in PRIVILEGES:
                    cur = await conn.execute(
                        "SELECT has_table_privilege(%s, %s, %s)",
                        (role, f"public.{table}", privilege),
                    )
                    row = await cur.fetchone()
                    if row is not None and row[0]:
                        actual.add(privilege)
                assert actual == expected.get((role, table), set()), f"{role} on {table}"

        async def denied(role: str, statement: str) -> None:
            await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
            try:
                with pytest.raises(errors.InsufficientPrivilege):
                    await conn.execute(statement)  # type: ignore[arg-type]
            finally:
                await conn.execute("RESET ROLE")

        await denied("relay_ops", "INSERT INTO offers (offer_id) VALUES ('x')")
        await denied("relay_ops", "SELECT * FROM runs")
        await denied("relay_learn", "INSERT INTO runs (run_id) VALUES ('x')")
        await denied("relay_decider", "UPDATE offers SET title = 'x'")
        await denied("relay_decider", "DELETE FROM model_usage")
        await denied("relay_app", "DELETE FROM offers")
        await denied("relay_app", "TRUNCATE dropped_offers")
        await denied("relay_ops", "SELECT * FROM checkpoints")
        await denied("relay_learn", "SELECT * FROM checkpoints")
        # One positive statement per granted (role, table) pair.
        for (role, table), privileges in expected.items():
            await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
            try:
                assert "SELECT" in privileges
                await conn.execute(SQL("SELECT count(*) FROM {}").format(Identifier(table)))
            finally:
                await conn.execute("RESET ROLE")
        await conn.execute("SET ROLE relay_app")
        try:
            await conn.execute(
                "INSERT INTO runs (run_id, source, status, started_at, updated_at) "
                "VALUES ('run:r', 'feed:a', 'running', now(), now())"
            )
        finally:
            await conn.execute("RESET ROLE")


async def test_s00_ac7_checksum_checked_for_files_outside_only(
    pg_empty_db: str, tmp_path: Path
) -> None:
    shutil.copy(MIGRATIONS_DIR / "001_core.sql", tmp_path / "001_core.sql")
    (tmp_path / "002_a.sql").write_text("CREATE TABLE a2 (id int);\n", encoding="utf-8")
    await migrate(pg_empty_db, tmp_path)
    (tmp_path / "002_a.sql").write_text("CREATE TABLE a2 (id int, x int);\n", encoding="utf-8")
    with pytest.raises(ChecksumMismatch) as caught:
        await migrate(pg_empty_db, tmp_path, only=["001_core"])
    assert caught.value.version == "002_a"
