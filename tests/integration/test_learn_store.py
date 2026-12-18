"""P06-T1: migration 005, its grants and append-only tables on Postgres."""

from collections.abc import Awaitable, Callable
from pathlib import Path

import psycopg
import pytest
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.postgres.migrate import migrate

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
OFFER = "a" * 64
LEARN_INSERT = (
    "INSERT INTO learn_rows (offer_id, run_id, source, category, rank, offer_price, "
    "offer_quantity, first_seen_at, action, via, decided_at, draft_po, blended, specialist, "
    "rag, classical, spread, stacker_version, expected_margin_per_unit, critic_status, "
    "recorded_at) VALUES "
    "(%s, 'r', 's', 'audio', 1, 1, 1, now(), 'approve', 'console', now(), true, 1, 1, 1, 1, 0, "
    "'v0-equal', 1, 'ok', now())"
)
EVAL_INSERT = (
    "INSERT INTO eval_runs (eval_id, started_at, provider, models, specialist_provider, "
    "stacker_version, set_hashes, window_start, window_end, metrics, gates, exit_code, "
    "cost_usd, complete) VALUES ('e', now(), 'fake', '{}', 'fake', 'v0-equal', '{}', now(), "
    "now(), '{}', '{}', 0, 0, true)"
)


async def _seed_offer(url: str) -> None:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO offers (offer_id, source, first_run_id, url, title, price, quantity, "
            "condition, first_seen_at) VALUES (%s, 's', 'r', 'https://x.test/1', 't', 1, 1, "
            "'new', now())",
            (OFFER,),
        )


async def _as_role(url: str, role: str, sql: str, params: tuple[object, ...] = ()) -> str | None:
    """None when the statement succeeds, else the SQLSTATE class name."""
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
        try:
            await conn.execute(sql, params)  # type: ignore[arg-type]
        except psycopg.errors.InsufficientPrivilege:
            return "denied"
        except psycopg.Error as exc:
            return type(exc).__name__
        return None


async def test_s06_migration_applies_before_002_to_004_and_rerun_is_noop(
    pg_db_factory: Callable[..., Awaitable[str]],
) -> None:
    url = await pg_db_factory(only=["001_core", "005_learn"])
    again = await migrate(url, ROOT / "migrations", only=["001_core", "005_learn"])
    assert again.applied == () and set(again.skipped) == {"001_core", "005_learn"}
    full = await migrate(url, ROOT / "migrations")  # 002-004 after 005: any order
    assert "002_valuation" in full.applied and "004_ops" in full.applied
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        cur = await conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
            "AND table_name IN ('learn_rows', 'run_outcomes', 'realised_sales', "
            "'stacker_activations', 'eval_runs') ORDER BY table_name"
        )
        assert [r[0] for r in await cur.fetchall()] == [
            "eval_runs",
            "learn_rows",
            "realised_sales",
            "run_outcomes",
            "stacker_activations",
        ]


async def test_s06_roles_learn_reads_and_writes_only_its_tables(
    pg_db_factory: Callable[..., Awaitable[str]],
) -> None:
    url = await pg_db_factory()
    await _seed_offer(url)
    assert await _as_role(url, "relay_learn", LEARN_INSERT, (OFFER,)) == "denied"
    assert await _as_role(url, "relay_learn", EVAL_INSERT) is None
    assert await _as_role(url, "relay_learn", "SELECT count(*) FROM learn_rows") is None
    assert await _as_role(url, "relay_decider", LEARN_INSERT, (OFFER,)) is None
    assert await _as_role(url, "relay_app", "SELECT count(*) FROM learn_rows") is None
    # relay_app and relay_decider never write sales, activations or eval runs.
    assert await _as_role(url, "relay_app", EVAL_INSERT) == "denied"
    assert await _as_role(url, "relay_decider", "DELETE FROM learn_rows") == "denied"


async def test_s06_append_only_tables_refuse_update_and_delete(
    pg_db_factory: Callable[..., Awaitable[str]],
) -> None:
    url = await pg_db_factory()
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO stacker_activations (activated_at, to_version, kind, actor, reason) "
            "VALUES (now(), 'v0-equal', 'refit', 'os:x', 'r')"
        )
    for statement in (
        "UPDATE stacker_activations SET reason = 'x'",
        "DELETE FROM stacker_activations",
        "UPDATE eval_runs SET exit_code = 1",
        "DELETE FROM eval_runs",
    ):
        assert await _as_role(url, "relay_learn", statement) == "denied"
    # --replace needs UPDATE on realised_sales; nothing may delete from it.
    assert await _as_role(url, "relay_learn", "UPDATE realised_sales SET batch_id = 'x'") is None
    assert await _as_role(url, "relay_learn", "DELETE FROM realised_sales") == "denied"
