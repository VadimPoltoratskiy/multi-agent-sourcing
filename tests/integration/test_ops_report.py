"""T9: `report_rows` and `run_usage` on one seeded data set: fake versus Postgres, read-only
for the `relay_learn` role, and the report over Postgres (S05-AC-29)."""

import copy
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from psycopg import errors
from psycopg.types.json import Jsonb

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState, StoredOffer
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.ops_report import render
from relay_sourcing.domain import models as m

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "tests" / "unit" / "foundation" / "spec_examples" / "opportunity.json"
ONLY = ["001_core", "004_ops"]
DEMO, CHATTY = "feed:demo-deals", "feed:chatty-fixture"
SINCE = datetime(2026, 12, 10, tzinfo=UTC)
UNTIL = datetime(2026, 12, 17, tzinfo=UTC)
PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]


def rid(source: str, day: int) -> str:
    return f"run:{source}:2026-12-{day:02d}T09:00:00.000000Z"


def at(day: int, hour: int = 9) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def offer_id(n: int) -> str:
    return hashlib.sha256(f"offer-{n}".encode()).hexdigest()


def opportunity(run_id: str, n: int, source: str) -> m.Opportunity:
    data = copy.deepcopy(json.loads(EXAMPLE.read_text())["data"])
    data["offer"].update({"offer_id": offer_id(n), "source": source})
    data["valuation"]["offer_id"] = offer_id(n)
    data["run_id"] = run_id
    return m.Opportunity.model_validate(data)


# One seeded data set: (run id, status, stop reason, started day, offers first seen, opportunities).
RUNS: list[tuple[str, m.RunStatus, m.StopReason | None, int, int, int]] = [
    (rid(DEMO, 11), "completed", None, 11, 3, 2),
    (rid(DEMO, 12), "stopped", "budget_cost", 12, 0, 0),
    (rid(DEMO, 13), "skipped", None, 13, 0, 0),
    (rid(CHATTY, 14), "stopped", "budget_tokens", 14, 1, 0),
    (rid(CHATTY, 20), "completed", None, 20, 5, 1),  # outside the window
]


async def seed(state: Any, backing: InMemoryBacking | None, pool: Any) -> None:
    offer_n = 0
    for run_id, status, stop, day, offers, opps in RUNS:
        source = run_id.split(":")[1] + ":" + run_id.split(":")[2]
        await state.mark_run(
            run_id,
            "running" if status != "skipped" else "skipped",
            at=at(day),
            source=source,
            skip_reason="overlap" if status == "skipped" else None,
        )
        if status in ("completed", "stopped"):
            await state.mark_run(
                run_id,
                status,
                at=at(day, 10),
                stop_reason=stop,
                totals=m.RunTotals(
                    input_tokens=100, output_tokens=40, cost_usd=Decimal("0.5"), steps=day
                ),
            )
        for index in range(offers):
            offer_n += 1
            offer = opportunity(run_id, offer_n, source).offer
            if backing is not None:
                backing.offers[offer.offer_id] = StoredOffer(offer, run_id, at(day, 9))
            else:
                async with pool.connection() as conn:
                    await conn.execute(
                        "INSERT INTO offers (offer_id, source, first_run_id, url, title, price, "
                        "quantity, condition, first_seen_at) "
                        "VALUES (%s, %s, %s, %s, 't', 1.00, 1, 'new', %s)",
                        (offer.offer_id, source, run_id, offer.url, at(day, 9)),
                    )
            if index < opps:
                opp = opportunity(run_id, offer_n, source)
                if backing is not None:
                    backing.opportunities[offer.offer_id] = (opp, at(day, 9))
                else:
                    async with pool.connection() as conn:
                        await conn.execute(
                            "INSERT INTO opportunities (offer_id, run_id, source, category, "
                            "rank_position, rank_score, opportunity, recorded_at) "
                            "VALUES (%s, %s, %s, 'laptops_computers', 1, 1.00, %s, %s)",
                            (offer.offer_id, run_id, source, Jsonb({}), at(day, 9)),
                        )
        if status != "skipped":
            await state.record_model_usage(
                m.ModelUsageRow(
                    call_id=f"call-{run_id}",
                    run_id=run_id,
                    source=source,
                    node="value",
                    attempt=1,
                    model="fake/small",
                    input_tokens=100,
                    output_tokens=40,
                    cost_usd=Decimal("0.50"),
                    at=at(day),
                )
            )
        await state.record_node_execution(
            m.NodeExecution(
                run_id=run_id,
                source=source,
                node="value",
                step=1,
                attempt=1,
                started_at=at(day),
                latency_ms=day * 100,
                input_tokens=100,
                output_tokens=40,
                cost_usd=Decimal("0.5"),
                model="fake/small",
                outcome="skipped_stop" if status == "skipped" else "ok",
            )
        )
    await state.record_alert(
        m.AlertRecord(
            alert_key=f"breaker:{CHATTY}:x",
            kind="breaker",
            source=CHATTY,
            detail={"failures": 3},
            raised_at=at(14, 12),
        )
    )
    await state.record_alert(
        m.AlertRecord(alert_key="budget:y", kind="budget", source=DEMO, detail={}, raised_at=at(12))
    )
    await state.cas_breaker(
        CHATTY,
        0,
        m.BreakerState(
            source=CHATTY,
            state="open",
            consecutive_failures=3,
            opened_at=at(14, 12),
            cooldown_until=at(14, 18),
            last_run_id=rid(CHATTY, 14),
        ),
    )


def comparable(rows: m.OpsReportRows) -> dict[str, Any]:
    """Everything but the 003-dependent fields (absent while P04's tables are not applied)."""
    data = rows.model_dump()
    for key in ("decisions", "decisions_available"):
        data.pop(key)
    data["runs"] = sorted(data["runs"], key=lambda r: r["run_id"])
    return data


@asynccontextmanager
async def stores(kind: str, postgres_database: PostgresFactory) -> AsyncIterator[Any]:
    if kind == "fake":
        backing = InMemoryBacking()
        state = InMemoryOpsState(backing)
        await seed(state, backing, None)
        yield state
        return
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="report")
        try:
            state = PostgresOpsState(pool)
            await seed(state, None, pool)
            state.url = url  # type: ignore[attr-defined]
            yield state
        finally:
            await pool.close()


@pytest.fixture(
    params=["fake", pytest.param("postgres", marks=pytest.mark.integration)], name="kind"
)
def kind_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


async def expected_rows() -> m.OpsReportRows:
    async with stores("fake", None) as state:  # type: ignore[arg-type]
        return await state.report_rows(SINCE, UNTIL)  # type: ignore[no-any-return]


async def test_s05_ac29_report_rows_contract(kind: str, postgres_database: PostgresFactory) -> None:
    expected = await expected_rows()
    async with stores(kind, postgres_database) as state:
        rows = await state.report_rows(SINCE, UNTIL)
        assert comparable(rows) == comparable(expected)
        assert [r.run_id for r in rows.runs if r.status != "skipped"] == [
            rid(DEMO, 11), rid(DEMO, 12), rid(CHATTY, 14)
        ]  # fmt: skip
        assert rows.offers_first_seen == {DEMO: 3, CHATTY: 1}  # the offer on day 20 is outside
        assert rows.opportunities_per_run[rid(DEMO, 11)] == 2
        assert rows.run_costs[rid(DEMO, 13)] == Decimal(0)  # skipped run: no usage
        assert [a.alert_key for a in rows.breaker_alerts] == [f"breaker:{CHATTY}:x"]
        assert [b.source for b in rows.breakers] == [CHATTY]
        assert len(rows.node_rows) == 4 and rows.until == UNTIL
        assert rows.decisions == ()
        if kind == "postgres":
            assert rows.decisions_available is False  # 003 is not applied here


async def test_s05_ac29_run_usage_contract(kind: str, postgres_database: PostgresFactory) -> None:
    window = m.Window(start=SINCE, end=UNTIL)
    async with stores("fake", None) as fake_state:  # type: ignore[arg-type]
        expected = await fake_state.run_usage(window)
    async with stores(kind, postgres_database) as state:
        usages = await state.run_usage(window)
        assert sorted(usages, key=lambda u: u.run_id) == sorted(expected, key=lambda u: u.run_id)
        by_run = {u.run_id: u for u in usages}
        assert rid(DEMO, 13) not in by_run  # skipped runs are not listed
        assert by_run[rid(DEMO, 11)] == m.RunUsage(
            run_id=rid(DEMO, 11), source=DEMO, input_tokens=100, output_tokens=40,
            cost_usd=Decimal("0.50"), steps=11,
        )  # fmt: skip
        assert rid(CHATTY, 20) not in by_run  # outside the window


@pytest.mark.integration
async def test_s05_ac29_report_over_postgres(postgres_database: PostgresFactory) -> None:
    expected = await expected_rows()
    async with stores("postgres", postgres_database) as state:
        rows = await state.report_rows(SINCE, UNTIL)
    pg_lines = render(rows)
    fake_lines = render(expected.model_copy(update={"decisions_available": False}))
    assert pg_lines == fake_lines
    assert any(line.startswith("approval rate") and line.endswith("no data") for line in pg_lines)
    if not (ROOT / "migrations" / "003_approval.sql").exists():
        pytest.skip("003_approval.sql lands with P04 (wave 2): the approval figures run then")


@pytest.mark.integration
async def test_s05_ac29_learn_role_reads_report_rows(postgres_database: PostgresFactory) -> None:
    async def as_learn(conn: Any) -> None:
        await conn.set_autocommit(True)
        await conn.execute("SET ROLE relay_learn")
        await conn.set_autocommit(False)

    async with stores("postgres", postgres_database) as state:
        learn_pool = await open_pool(state.url, name="learn", configure=as_learn)
        try:
            learner = PostgresOpsState(learn_pool)
            window = m.Window(start=SINCE, end=UNTIL)
            assert await learner.report_rows(SINCE, UNTIL) == await state.report_rows(SINCE, UNTIL)
            assert await learner.run_usage(window) == await state.run_usage(window)
            # The role cannot write at all, so neither call wrote; no lazy breaker insert is used.
            with pytest.raises(errors.InsufficientPrivilege):
                await learner.get_breaker("feed:never-seen")
            async with learn_pool.connection() as conn:
                cur = await conn.execute("SELECT count(*) FROM source_breakers")
                assert (await cur.fetchone() or (0,))[0] == 1
        finally:
            await learn_pool.close()
