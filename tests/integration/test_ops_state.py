"""T2: migration 004 and the Postgres `OpsState`, contract-tested against the in-memory fake.

`[fake]` params carry no marker and run in the default suite; `[postgres]` params are integration
tests on databases built from only 001 and 004 (R5: siblings' migrations are in flight).
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import errors

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState
from relay_sourcing.adapters.postgres.migrate import migrate
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain import models as m

ROOT = Path(__file__).resolve().parents[2]
ONLY = ["001_core", "004_ops"]
SRC = "feed:demo-deals"
T0 = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
RUN = f"run:{SRC}:2026-12-17T09:00:00.000000Z"
APPEND_ONLY = ("kill_switch_history", "breaker_outcomes", "run_budgets")
ALL_004 = (
    "source_breakers",
    "breaker_outcomes",
    "kill_switch",
    "kill_switch_history",
    "run_budgets",
    "alerts",
)

PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]


@dataclass
class Pair:
    """Two handles on one store (two pools for Postgres) and the raw pool or backing."""

    state: Any
    second: Any
    pool: Any = None
    backing: InMemoryBacking | None = None
    url: str | None = None


@pytest.fixture(
    params=["fake", pytest.param("postgres", marks=pytest.mark.integration)], name="kind"
)
def kind_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@asynccontextmanager
async def open_pair(kind: str, postgres_database: PostgresFactory) -> AsyncIterator[Pair]:
    if kind == "fake":
        backing = InMemoryBacking()
        store = InMemoryOpsState(backing)
        yield Pair(state=store, second=store, backing=backing)
        return
    async with postgres_database(only=ONLY) as url:
        first = await open_pool(url, name="ops-a")
        second = await open_pool(url, name="ops-b")
        try:
            yield Pair(
                state=PostgresOpsState(first), second=PostgresOpsState(second), pool=first, url=url
            )
        finally:
            await first.close()
            await second.close()


def run_id(minute: int, source: str = SRC) -> str:
    return f"run:{source}:2026-12-17T09:{minute:02d}:00.000000Z"


def usage_row(call_id: str, cost: str = "0.10", **fields: Any) -> m.ModelUsageRow:
    base: dict[str, Any] = {
        "call_id": call_id,
        "run_id": RUN,
        "source": SRC,
        "node": "value",
        "attempt": 1,
        "model": "fake/small",
        "input_tokens": 10,
        "output_tokens": 5,
        "cost_usd": Decimal(cost),
        "at": T0,
    }
    return m.ModelUsageRow(**{**base, **fields})


async def test_s05_ac8_half_open_trial_acquired_once(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        breaker = await pair.state.get_breaker(SRC)
        assert (breaker.state, breaker.version) == ("closed", 0)
        trial = breaker.model_copy(
            update={"state": "half_open", "cooldown_until": T0 + timedelta(minutes=30)}
        )
        results = await asyncio.gather(
            pair.state.cas_breaker(SRC, 0, trial), pair.second.cas_breaker(SRC, 0, trial)
        )
        assert sorted(results) == [False, True]
        stored = await pair.state.get_breaker(SRC)
        assert (stored.state, stored.version) == ("half_open", 1)
        assert [b.source for b in await pair.state.list_breakers()] == [SRC]
        assert await pair.state.cas_breaker(SRC, 0, trial) is False  # a stale version never wins
        # The first CAS on a source nobody read yet creates the row.
        fresh = m.BreakerState(source="feed:other", state="closed", consecutive_failures=1)
        assert await pair.state.cas_breaker("feed:other", 0, fresh) is True


async def test_s05_ac4_source_lease_exclusive(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        async with pair.state.source_lease(SRC) as first:
            assert first is True
            async with pair.second.source_lease(SRC) as second:
                assert second is False
            async with pair.second.source_lease("feed:other") as other:
                assert other is True  # a different source is independent
        async with pair.second.source_lease(SRC) as again:
            assert again is True


async def test_s05_ac19_run_lease_detects_orphan(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        async with pair.state.run_lease(RUN) as held:
            assert held is True
            async with pair.second.run_lease(RUN) as live:
                assert live is False  # the run is live elsewhere
        async with pair.second.run_lease(RUN) as orphaned:
            assert orphaned is True  # released: acquirable
        if pair.pool is not None:  # a lease dies with its connection
            conn = await psycopg.AsyncConnection.connect(pair.url, autocommit=True)
            await conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (RUN,))
            async with pair.state.run_lease(RUN) as blocked:
                assert blocked is False
            await conn.close()
            for _ in range(50):
                async with pair.state.run_lease(RUN) as free:
                    if free:
                        break
                await asyncio.sleep(0.1)
            assert free is True


async def test_s05_ac20_list_resumable_only_running(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        s = pair.state
        await s.mark_run(run_id(0), "running", at=T0)
        await s.mark_run(run_id(1), "running", at=T0)
        await s.mark_run(run_id(1), "awaiting_approval", at=T0)
        await s.mark_run(run_id(2), "running", at=T0)
        await s.mark_run(run_id(2), "completed", at=T0)
        await s.mark_run(run_id(3), "running", at=T0)
        await s.mark_run(run_id(3), "stopped", at=T0, stop_reason="budget_cost")
        await s.mark_run(run_id(4), "skipped", at=T0, skip_reason="overlap")
        assert [r.run_id for r in await s.list_resumable()] == [run_id(0)]
        assert await s.bump_resume_attempts(run_id(0)) == 1
        assert await s.bump_resume_attempts(run_id(0)) == 2
        resumable = await s.list_resumable()
        assert resumable[0].resume_attempts == 2


TRANSITIONS: list[tuple[tuple[str, ...], str, bool]] = [
    ((), "running", True),
    ((), "skipped", True),
    ((), "stopped", False),
    ((), "completed", False),
    (("running",), "running", True),
    (("running",), "awaiting_approval", True),
    (("running",), "completed", True),
    (("running",), "stopped", True),
    (("running",), "failed", True),
    (("running", "awaiting_approval"), "running", False),
    (("running", "awaiting_approval"), "completed", True),
    (("running", "awaiting_approval"), "stopped", True),
    (("running", "awaiting_approval"), "failed", False),
    (("running", "completed"), "running", False),
    (("running", "stopped"), "completed", False),
    (("running", "failed"), "running", False),
    (("skipped",), "running", False),
]


async def test_s05_ac33_mark_run_transitions(kind: str, postgres_database: PostgresFactory) -> None:
    async with open_pair(kind, postgres_database) as pair:
        for index, (path, target, allowed) in enumerate(TRANSITIONS):
            rid = run_id(index)
            for status in path:
                assert await pair.state.mark_run(rid, status, at=T0, source=SRC)  # type: ignore[arg-type]
            before = await pair.state.get_run(rid)
            later = T0 + timedelta(minutes=5)
            result = await pair.state.mark_run(
                rid,
                target,
                at=later,
                source=SRC,
                stop_reason="budget_cost" if target == "stopped" else None,  # type: ignore[arg-type]
            )
            after = await pair.state.get_run(rid)
            assert result is allowed, (path, target)
            if not allowed:
                assert after == before  # an illegal transition changes nothing
            else:
                assert after is not None and after.status == target
                terminal = target in ("completed", "stopped", "failed", "skipped")
                assert (after.ended_at is not None) is terminal


async def test_s05_ac33_mark_run_stores_totals_and_reasons(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        await pair.state.mark_run(RUN, "running", at=T0, source=SRC, trial=True)
        totals = m.RunTotals(input_tokens=10, output_tokens=5, cost_usd=Decimal("0.25"), steps=4)
        assert await pair.state.mark_run(
            RUN, "stopped", at=T0 + timedelta(minutes=1), stop_reason="budget_cost", totals=totals
        )
        run = await pair.state.get_run(RUN)
        assert run is not None and run.trial is True and run.stop_reason == "budget_cost"
        assert run.totals == totals and run.started_at == T0
        assert await pair.state.get_run(run_id(59)) is None


async def test_s05_ac32_usage_totals_from_ledger(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        s = pair.state
        assert await s.usage_totals(RUN) == m.UsageTotals()
        assert await s.record_model_usage(usage_row("a")) is True
        assert await s.record_model_usage(usage_row("a", cost="9.00")) is False  # counted once
        assert await s.record_model_usage(usage_row("b", cost="0.20", model="fake/frontier"))
        assert await s.record_model_usage(
            usage_row("c", cost="0", input_tokens=0, output_tokens=0, refused="cost")
        )
        assert await s.record_model_usage(usage_row("other", run_id=run_id(7)))
        totals = await s.usage_totals(RUN)
        assert (totals.input_tokens, totals.output_tokens) == (20, 10)
        assert totals.cost_usd == Decimal("0.30") and totals.refused == "cost"
        assert totals.models == {"fake/small": 1, "fake/frontier": 1}


async def test_s05_ac11_kill_switch_row_and_history(
    kind: str, postgres_database: PostgresFactory
) -> None:
    async with open_pair(kind, postgres_database) as pair:
        s = pair.state
        assert await s.kill_state(SRC) == m.KillState(global_on=False, source_on=False)
        await s.set_kill("global", None, True, "os:alice", "r" * 200, T0)
        await s.set_kill("source", SRC, True, "os:bob", "drill", T0 + timedelta(minutes=1))
        await s.set_kill("source", "feed:other", True, "os:bob", "x", T0)
        state = await s.kill_state(SRC)
        assert state.global_on and state.source_on
        assert state.global_switch is not None and state.global_switch.set_by == "os:alice"
        assert state.global_switch.reason == "r" * 200 and state.global_switch.set_at == T0
        assert state.source_switch is not None and state.source_switch.source == SRC
        await s.set_kill("global", None, False, "os:alice", None, T0 + timedelta(minutes=2))
        released = await s.kill_state("feed:unrelated")
        assert (released.global_on, released.source_on) == (False, False)
        assert len(await s.list_kill_switches()) == 3  # one row per scope
        if pair.backing is not None:
            history = len(pair.backing.kill_history)
        else:
            async with pair.pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*), max(char_length(reason)) FROM kill_switch_history"
                )
                (history, longest) = await cur.fetchone() or (0, 0)
                assert longest == 200
        assert history == 4  # every set_kill is kept


async def test_s05_ac27_alert_key_unique(kind: str, postgres_database: PostgresFactory) -> None:
    async with open_pair(kind, postgres_database) as pair:
        record = m.AlertRecord(
            alert_key=f"budget:{RUN}",
            kind="budget",
            run_id=RUN,
            source=SRC,
            detail={"stop_reason": "budget_cost", "blocked_offer_ids": []},
            raised_at=T0,
            delivered=("log", "table"),
        )
        assert await pair.state.record_alert(record) is True
        assert await pair.state.record_alert(record.model_copy(update={"kind": "kill"})) is False
        await pair.state.mark_alert_delivered(record.alert_key, "slack")
        await pair.state.mark_alert_delivered(record.alert_key, "slack")  # appended once
        if pair.backing is not None:
            stored = list(pair.backing.alerts.values())
            assert len(stored) == 1 and stored[0].delivered == ("log", "table", "slack")
        else:
            async with pair.pool.connection() as conn:
                cur = await conn.execute("SELECT kind, delivered, detail FROM alerts")
                rows = await cur.fetchall()
            assert len(rows) == 1 and rows[0][0] == "budget"
            assert rows[0][1] == ["log", "table", "slack"]
            assert rows[0][2] == {"stop_reason": "budget_cost", "blocked_offer_ids": []}


async def test_breaker_outcome_counted_once(kind: str, postgres_database: PostgresFactory) -> None:
    async with open_pair(kind, postgres_database) as pair:
        assert await pair.state.record_breaker_outcome(RUN, SRC, "failure", T0) is True
        assert await pair.state.record_breaker_outcome(RUN, SRC, "success", T0) is False


# --------------------------------------------------------------------------------------------
# Postgres only
# --------------------------------------------------------------------------------------------


def ledger_row(**fields: Any) -> m.NodeExecution:
    base: dict[str, Any] = {
        "run_id": RUN,
        "source": SRC,
        "node": "value",
        "step": 5,
        "attempt": 1,
        "started_at": T0,
        "latency_ms": 1840,
        "input_tokens": 6100,
        "output_tokens": 420,
        "cost_usd": Decimal("0.0153"),
        "model": "fake/small,fake/frontier",
        "outcome": "ok",
    }
    return m.NodeExecution(**{**base, **fields})


@pytest.mark.integration
async def test_s05_ac28_ledger_persisted(postgres_database: PostgresFactory) -> None:
    async with open_pair("postgres", postgres_database) as pair:
        row = ledger_row()
        await pair.state.record_node_execution(row)
        await pair.state.record_node_execution(row)  # identical key: both are stored
        await pair.state.record_node_execution(ledger_row(outcome="timeout", attempt=2))
        async with pair.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT run_id, source, node, step, attempt, started_at, latency_ms, input_tokens, "
                "output_tokens, cost_usd, model, outcome FROM run_budgets ORDER BY id"
            )
            rows = await cur.fetchall()
        assert len(rows) == 3
        assert m.NodeExecution(**dict(zip(row.model_dump().keys(), rows[0], strict=True))) == row
        report = await pair.state.report_rows(T0 - timedelta(hours=1), T0 + timedelta(hours=1))
        assert report.node_rows == (row, row, ledger_row(outcome="timeout", attempt=2))


@pytest.mark.integration
async def test_s05_ac28_migration_004_applies_out_of_order(
    postgres_database: PostgresFactory, pg_empty_db: str
) -> None:
    async with postgres_database(only=ONLY) as url:
        script = (ROOT / "migrations" / "004_ops.sql").read_text(encoding="utf-8")
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
            await conn.execute(script)  # the script itself is idempotent
        again = await migrate(url, ROOT / "migrations", only=["004_ops"])
        assert again.applied == () and again.skipped == ("004_ops",)  # applying twice is a no-op
    # 004 before 001: it references no other migration's tables.
    first = await migrate(pg_empty_db, ROOT / "migrations", only=["004_ops"])
    assert first.applied == ("004_ops",)
    second = await migrate(pg_empty_db, ROOT / "migrations", only=["001_core"])
    assert second.applied == ("001_core",)
    approval = ROOT / "migrations" / "003_approval.sql"
    if not approval.exists():
        pytest.skip("003_approval.sql lands with P04 (wave 2): its ordering check runs then")
    both = await migrate(pg_empty_db, ROOT / "migrations", only=["003_approval"])
    assert both.applied == ("003_approval",)


async def _as_role(url: str, role: str) -> psycopg.AsyncConnection[Any]:
    conn = await psycopg.AsyncConnection.connect(url, autocommit=True)
    await conn.execute(psycopg.sql.SQL("SET ROLE {}").format(psycopg.sql.Identifier(role)))
    return conn


INSERTS: dict[str, tuple[str, tuple[Any, ...]]] = {
    "run_budgets": (
        "INSERT INTO run_budgets (run_id, source, node, step, attempt, started_at, latency_ms, "
        "input_tokens, output_tokens, cost_usd, model, outcome) "
        "VALUES (%s, %s, 'value', 1, 1, now(), 1, 1, 1, 0, 'm', 'ok')",
        (RUN, SRC),
    ),
    "alerts": (
        "INSERT INTO alerts (alert_key, kind, raised_at) VALUES (%s, 'budget', now())",
        ("k-role",),
    ),
    "kill_switch_history": (
        "INSERT INTO kill_switch_history (scope, engaged, set_by, set_at) "
        "VALUES ('global', true, 'os:t', now())",
        (),
    ),
    "breaker_outcomes": (
        "INSERT INTO breaker_outcomes (run_id, source, outcome, at) "
        "VALUES (%s, %s, 'failure', now())",
        (RUN, SRC),
    ),
    "kill_switch": (
        "INSERT INTO kill_switch (scope, engaged, set_by, set_at) "
        "VALUES ('global', true, 'os:t', now())",
        (),
    ),
    "source_breakers": (
        "INSERT INTO source_breakers (source, state) VALUES (%s, 'closed')",
        (SRC,),
    ),
}


@pytest.mark.integration
async def test_s05_ac28_role_grants(postgres_database: PostgresFactory) -> None:
    async with postgres_database(only=ONLY) as url:
        decider = await _as_role(url, "relay_decider")
        try:
            for table in ("run_budgets", "alerts"):
                sql, params = INSERTS[table]
                await decider.execute(sql, params)
            await decider.execute("UPDATE alerts SET delivered = array_append(delivered, 'slack')")
            for table in ("kill_switch", "source_breakers"):
                sql, params = INSERTS[table]
                with pytest.raises(errors.InsufficientPrivilege):
                    await decider.execute(sql, params)
            with pytest.raises(errors.InsufficientPrivilege):
                await decider.execute("UPDATE alerts SET kind = 'kill'")  # only `delivered`
            for table in ALL_004:
                await decider.execute(
                    psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
                )
        finally:
            await decider.close()
        learn = await _as_role(url, "relay_learn")
        try:
            for table in ALL_004:
                await learn.execute(
                    psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
                )
                sql, params = INSERTS[table]
                with pytest.raises(errors.InsufficientPrivilege):
                    await learn.execute(sql, params)
        finally:
            await learn.close()


@pytest.mark.integration
async def test_s05_ac28_append_only_tables_no_update(postgres_database: PostgresFactory) -> None:
    async with postgres_database(only=ONLY) as url:
        admin = await psycopg.AsyncConnection.connect(url, autocommit=True)
        app = await _as_role(url, "relay_app")
        decider = await _as_role(url, "relay_decider")
        try:
            for table in APPEND_ONLY:
                sql, params = INSERTS[table]
                await app.execute(sql, params)
            await decider.execute(*INSERTS["run_budgets"])
            before = {}
            for table in APPEND_ONLY:
                cur = await admin.execute(
                    psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
                )
                before[table] = (await cur.fetchone() or (0,))[0]
            statements = {
                "kill_switch_history": "UPDATE kill_switch_history SET reason = 'x'",
                "breaker_outcomes": "UPDATE breaker_outcomes SET outcome = 'success'",
                "run_budgets": "UPDATE run_budgets SET cost_usd = 9",
            }
            for table, update in statements.items():
                for conn in (app, decider) if table == "run_budgets" else (app,):
                    with pytest.raises(errors.InsufficientPrivilege):
                        await conn.execute(update)
                    with pytest.raises(errors.InsufficientPrivilege):
                        await conn.execute(
                            psycopg.sql.SQL("DELETE FROM {}").format(psycopg.sql.Identifier(table))
                        )
                    with pytest.raises(errors.InsufficientPrivilege):
                        await conn.execute(
                            psycopg.sql.SQL("TRUNCATE {}").format(psycopg.sql.Identifier(table))
                        )
            for table in APPEND_ONLY:
                cur = await admin.execute(
                    psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
                )
                assert (await cur.fetchone() or (0,))[0] == before[table]
            cur = await admin.execute("SELECT cost_usd, outcome FROM run_budgets ORDER BY id")
            assert {row[0] for row in await cur.fetchall()} == {Decimal(0)}
        finally:
            for conn in (admin, app, decider):
                await conn.close()


@pytest.mark.integration
async def test_s05_ac18_store_unavailable_on_connection_loss(
    postgres_database: PostgresFactory,
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="closing")
        state = PostgresOpsState(pool)
        await pool.close()
        calls: list[Callable[[], Awaitable[Any]]] = [
            lambda: state.kill_state(SRC),
            lambda: state.get_breaker(SRC),
            lambda: state.mark_run(RUN, "running", at=T0),
            lambda: state.usage_totals(RUN),
            lambda: state.record_alert(
                m.AlertRecord(alert_key="k", kind="kill", detail={}, raised_at=T0)
            ),
        ]
        for call in calls:
            with pytest.raises(m.StoreUnavailable) as caught:
                await call()
            assert url not in str(caught.value) and "relay" not in str(caught.value).replace(
                "ops_state", ""
            )
            assert caught.value.__cause__ is None
        with pytest.raises(m.StoreUnavailable):
            async with state.run_lease(RUN):
                pass
