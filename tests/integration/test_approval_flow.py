"""P04-T9: end-to-end approval on Postgres (checkpointer, decider and ops roles, ops-mcp).

Two `PgEnv` instances over one database emulate two processes. Models are fakes; the poster is a
console poster on an in-memory stream; the real `bootstrap/resume.py` functions run.
"""

import asyncio
import importlib.util
import io
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
from mcp import Client
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.console_slack import ConsolePoster
from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.postgres.approval import (
    PostgresDecisionStore,
    PostgresOpsStore,
)
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap import resume
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.bootstrap.wire_approval import bounded_pg_lock
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph.build import build_graph, pending_interrupts, run_config, run_graph
from relay_sourcing.mcp_servers.ops import OpsServerDeps, build_server

_SPEC = importlib.util.spec_from_file_location(
    "approval_support_flow",
    Path(__file__).resolve().parents[1] / "unit" / "approval" / "_support.py",
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration
NOW, RUN, SOURCE = sp.NOW, sp.RUN, sp.SOURCE
RUN2 = "run:feed:demo-deals:2026-12-17T10:00:00.000000Z"
ANTI_JOIN = (
    "SELECT o.offer_id FROM draft_po o LEFT JOIN decisions d ON d.offer_id = o.offer_id "
    "AND d.action IN ('approve', 'edit') WHERE d.offer_id IS NULL "
    "UNION ALL SELECT l.offer_id FROM approval_log l LEFT JOIN decisions d "
    "ON d.offer_id = l.offer_id AND d.action IN ('approve', 'edit') "
    "WHERE l.event = 'confirmation_posted' AND d.offer_id IS NULL"
)


async def role_pool(url: str, role: str, name: str, max_size: int = 5) -> Any:
    async def configure(conn: Any) -> None:
        await conn.set_autocommit(True)
        await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
        await conn.set_autocommit(False)

    return await open_pool(url, name=name, configure=configure, max_size=max_size)


async def query(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        cur = await conn.execute(sql, params)
        return await cur.fetchall()


async def scalar(url: str, sql: str, params: tuple[Any, ...] = ()) -> Any:
    return (await query(url, sql, params))[0][0]


async def seed(url: str, opps: list[m.Opportunity]) -> None:
    pool = await open_pool(url, name="seed")
    try:
        store = PostgresOfferStore(pool)
        for opp in opps:
            await store.record_offers(opp.run_id, [opp.offer], NOW)
            await store.record_opportunity(opp, NOW)
    finally:
        await pool.close()


@dataclass
class PgEnv:
    url: str
    clock: Any
    graph: Any
    decisions: PostgresDecisionStore
    ops_state: PostgresOpsState
    ops: Any
    rt: Any
    path: Any
    opportunities: list[m.Opportunity]
    run_id: str
    stream: io.StringIO
    admin_state: PostgresOpsState

    @property
    def ids(self) -> list[str]:
        return [o.offer.offer_id for o in self.opportunities]

    def config(self) -> dict[str, Any]:
        return run_config(self.run_id, recursion_limit=60)

    async def start(self) -> Any:
        await self.ops_state.mark_run(self.run_id, "running", at=NOW, source=SOURCE)
        output = await run_graph(
            self.graph, {"run_id": self.run_id, "source": SOURCE}, self.config()
        )
        await self.ops_state.mark_run(self.run_id, "awaiting_approval", at=NOW)
        return output

    async def pending(self) -> dict[str, str]:
        return pending_interrupts(await self.graph.aget_state(self.config()))

    async def run_status(self) -> str:
        run = await self.ops_state.get_run(self.run_id)
        assert run is not None
        return run.status


@asynccontextmanager
async def pg_env(
    url: str,
    *,
    count: int = 3,
    opportunities: list[m.Opportunity] | None = None,
    run_id: str = RUN,
    clock: Any = None,
    demo_allowed: bool = False,
    name: str = "a",
    seed_rows: bool = True,
    pool_max: int = 5,
    bodies: dict[str, Any] | None = None,
) -> AsyncIterator[PgEnv]:
    opps = opportunities or [sp.make_opportunity(n, run_id=run_id) for n in range(1, count + 1)]
    if seed_rows:
        await seed(url, opps)
    clock = clock or sp.MutableClock()
    stream = io.StringIO()
    async with AsyncExitStack() as stack:
        decider_pool = await role_pool(url, "relay_decider", f"dec-{name}", pool_max)
        stack.push_async_callback(decider_pool.close)
        ops_pool = await role_pool(url, "relay_ops", f"ops-{name}")
        stack.push_async_callback(ops_pool.close)
        admin_pool = await open_pool(url, name=f"admin-{name}")  # the operator's kill switch
        stack.push_async_callback(admin_pool.close)
        saver = await stack.enter_async_context(open_checkpointer(url))
        client = await stack.enter_async_context(
            Client(
                build_server(
                    OpsServerDeps(
                        store=PostgresOpsStore(ops_pool),
                        poster=ConsolePoster(stream),
                        buyers=sp.shipped_buyers(),
                        now=clock,
                        ttl_h=24,
                        demo_decisions_allowed=demo_allowed,
                    )
                )
            )
        )
        ops = sp.RecordingOpsClient(McpOpsClient(client))
        decisions = PostgresDecisionStore(decider_pool)
        ops_state = PostgresOpsState(decider_pool)
        policy = PolicySettings(_env_file=None)
        deps = fake_graph_deps(
            now=clock, policy=policy, ops=ops, decisions=decisions, ops_state=ops_state
        )
        ids = [o.offer.offer_id for o in opps]

        async def noop(state: Any, ctx: Any) -> dict[str, Any]:
            return {}

        async def dedup(state: Any, ctx: Any) -> dict[str, Any]:
            return {"new_offer_ids": ids}

        async def margin_risk(state: Any, ctx: Any) -> dict[str, Any]:
            return {"candidates": ids}

        async def rank(state: Any, ctx: Any) -> dict[str, Any]:
            return {"opportunities": opps}

        scripted: dict[str, Any] = {
            "scout": noop, "dedup": dedup, "normalise": noop, "value": noop,
            "margin_risk": margin_risk, "critic": noop, "rank": rank,
        }  # fmt: skip
        scripted.update(bodies or {})
        graph = build_graph(deps, fake_graph_policies(policy), checkpointer=saver, bodies=scripted)
        rt = resume.ResumeRuntime(
            graph=graph,
            run_config=lambda thread: run_config(thread, recursion_limit=60),
            decisions=decisions,
            ops_state=ops_state,
            buyers=sp.shipped_buyers(),
            thread_lock=bounded_pg_lock(decider_pool),
            now=clock,
            providers_are_fake=True,
            slack_mode="console",
            resume_max_attempts=3,
        )
        yield PgEnv(
            url, clock, graph, decisions, ops_state, ops, rt, resume.make_decision_path(rt),
            opps, run_id, stream, PostgresOpsState(admin_pool),
        )  # fmt: skip


def req(offer_id: str, action: m.DecisionAction = "approve", **kwargs: Any) -> m.DecisionRequest:
    return sp.request(offer_id, action, **kwargs)


async def test_ac09_pause_survives_restart_postgres(pg_db: str) -> None:
    async with pg_env(pg_db) as env:
        output = await env.start()
        ids = env.ids
        assert sorted(i.value["offer_id"] for i in output.interrupts) == sorted(ids)
        before = await env.pending()
        assert env.stream.getvalue().count("APPROVAL CARD") == 3
    # Every pool is closed; a new runtime sees the same pending interrupts.
    async with pg_env(pg_db, name="b", seed_rows=False) as again:
        assert await again.pending() == before
        snapshot = await again.graph.aget_state(again.config())
        assert snapshot.next and not again.stream.getvalue()
        assert (
            await scalar(pg_db, "SELECT count(*) FROM approval_cards WHERE status = 'pending'") == 3
        )
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 0
        assert await again.run_status() == "awaiting_approval"


async def test_s04_ac11_concurrent_resumes_one_thread_postgres(pg_db: str) -> None:
    async with pg_env(pg_db, name="a") as a, pg_env(pg_db, name="b", seed_rows=False) as b:
        await a.start()
        one, two, three = a.ids
        results = await asyncio.gather(
            a.path(req(one)), b.path(req(two)), a.path(req(three, "reject", reason="no"))
        )
        assert [r.outcome for r in results] == ["recorded"] * 3
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 2
        assert await scalar(pg_db, "SELECT count(*) FROM approval_log WHERE event = 'resumed'") == 3
        assert (
            await scalar(
                pg_db, "SELECT count(*) FROM approval_log WHERE event = 'confirmation_posted'"
            )
            == 2
        )
        assert await a.pending() == {}
        assert await a.run_status() == "completed"
        statuses = dict(await query(pg_db, "SELECT offer_id, status FROM approval_cards"))
        assert statuses == {one: "confirmed", two: "confirmed", three: "rejected"}
        # Each branch's side effects ran exactly once across both runtimes.
        created = sorted(a.ops.of("create_draft_po") + b.ops.of("create_draft_po"))
        assert created == sorted([one, two])


async def test_s04_ac9_click_racing_a_sweep_and_two_sweeps(pg_db: str) -> None:
    async with (
        pg_env(pg_db, name="a", count=2) as a,
        pg_env(pg_db, name="b", count=2, seed_rows=False) as b,
    ):
        await a.start()
        one, two = a.ids
        a.clock.advance(hours=24, seconds=-1)
        b.clock.at = a.clock.at
        click = a.path(req(one))
        sweep = resume.sweep(b.rt, "run")
        outcome, _ = await asyncio.gather(click, sweep)
        assert outcome.outcome in ("recorded", "already_decided")
        assert (
            await scalar(pg_db, "SELECT count(*) FROM decisions WHERE offer_id = %s", (one,)) == 1
        )
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
        assert (
            await scalar(
                pg_db,
                "SELECT count(*) FROM approval_log WHERE event = 'resumed' AND offer_id = %s",
                (one,),
            )
            == 1
        )
        a.clock.advance(seconds=2)
        b.clock.at = a.clock.at
        reports = await asyncio.gather(resume.sweep(a.rt, "run"), resume.sweep(b.rt, "run"))
        assert sorted(x for r in reports for x in r.expired) == [two]
        assert (
            await scalar(pg_db, "SELECT count(*) FROM decisions WHERE offer_id = %s", (two,)) == 1
        )
        assert (
            await scalar(
                pg_db,
                "SELECT count(*) FROM approval_log WHERE event = 'resumed' AND offer_id = %s",
                (two,),
            )
            == 1
        )
        assert await a.run_status() == "completed"


async def test_s04_ac26_ac27_postgres_expiry_and_reconcile(pg_db: str) -> None:
    async with pg_env(pg_db, name="a", count=3) as env:
        await env.start()
        one, two, three = env.ids
        # A decision recorded whose process died before resuming (no resume attempt at all).
        await env.decisions.record_decision(
            m.Decision(
                offer_id=one, buyer_id="b-anna", action="approve", decided_at=NOW, via="console"
            )
        )
        env.clock.advance(hours=25)
        report = await resume.sweep(env.rt, "run")
        assert sorted(report.expired) == sorted([two, three])
        assert report.reconciled == [one]
        decisions = dict(
            await query(pg_db, "SELECT offer_id, buyer_id || '/' || via FROM decisions")
        )
        assert decisions[two] == decisions[three] == "system:expiry/system"
        assert decisions[one] == "b-anna/console"  # console and sweep decisions keep their `via`
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
        assert await env.run_status() == "completed"
        assert (await resume.sweep(env.rt, "run")).reconciled == []


async def test_s04_ac27_sweep_rerun_postgres(pg_db: str) -> None:
    async with pg_env(pg_db, name="a", count=1) as env:
        await env.start()
        one = env.ids[0]
        env.ops.raise_once("post_confirmation", one, m.TransientError("slack_unavailable"))
        outcome = await env.path(req(one))
        assert outcome.outcome == "recorded_resume_pending"
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
        assert (
            await scalar(
                pg_db, "SELECT count(*) FROM approval_log WHERE event = 'confirmation_posted'"
            )
            == 0
        )
        assert await env.run_status() == "awaiting_approval"
        report = await resume.sweep(env.rt, "run")  # under the decider role, on pg_saver
        assert report.reruns == [(one, RUN)] and report.reconciled == [one]
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
        assert (
            await scalar(
                pg_db, "SELECT count(*) FROM approval_log WHERE event = 'confirmation_posted'"
            )
            == 1
        )
        assert (
            await scalar(pg_db, "SELECT resume_attempts FROM runs WHERE run_id = %s", (RUN,)) == 1
        )
        assert await env.run_status() == "completed"
        assert await scalar(pg_db, "SELECT status FROM approval_cards") == "confirmed"
        again = await resume.sweep(env.rt, "run")
        assert again.reruns == [] and await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1


async def test_ac14_reason_in_state_decisions_postgres(pg_db: str) -> None:
    async with pg_env(pg_db, count=1) as env:
        await env.start()
        one = env.ids[0]
        outcome = await env.path(req(one, "reject", reason="  Battery\x07 unknown  "))
        assert outcome.outcome == "recorded"
        stored = await scalar(pg_db, "SELECT reason FROM decisions")
        assert stored == "Battery unknown"
        state = (await env.graph.aget_state(env.config())).values
        assert state["decisions"][one].reason == stored


async def test_inv_ac10_anti_join_zero_rows(pg_db: str) -> None:
    run1 = [sp.make_opportunity(n, run_id=RUN) for n in range(1, 5)]
    run1.append(sp.make_opportunity(5, run_id=RUN, price="900.00"))  # 10800.00 beats every limit
    run2 = [sp.make_opportunity(6, run_id=RUN2)]
    async with (
        pg_env(pg_db, opportunities=run1, name="a") as env,
        pg_env(pg_db, opportunities=run2, run_id=RUN2, name="b") as other,
    ):
        await env.start()
        await other.start()
        approve, edit, reject, expire, refused = env.ids
        assert (await env.path(req(approve))).outcome == "recorded"
        assert (await env.path(req(edit, "edit", quantity="4"))).outcome == "recorded"
        assert (await env.path(req(reject, "reject", reason="no"))).outcome == "recorded"
        # A PO the server refuses (the demo decision skips max_po only on a fake-mode server).
        refused_out = await env.path(req(refused, "approve", via="demo", buyer="system:demo"))
        assert refused_out.outcome == "recorded"
        assert (
            await scalar(pg_db, "SELECT status FROM approval_cards WHERE offer_id = %s", (refused,))
            == "po_refused"
        )
        # A kill-blocked approve on the other run: the decision is kept, nothing is created.
        await other.admin_state.set_kill("global", None, True, "os:test", "test", NOW)
        blocked = other.ids[0]
        assert (await other.path(req(blocked))).outcome == "recorded"
        await other.admin_state.set_kill("global", None, False, "os:test", None, NOW)
        env.clock.advance(hours=25)
        await resume.sweep(env.rt, "run")  # expires the one undecided offer of run 1
        assert (
            await scalar(pg_db, "SELECT action FROM decisions WHERE offer_id = %s", (expire,))
            == "expired"
        )
        assert await query(pg_db, ANTI_JOIN) == []
        pos = {r[0] for r in await query(pg_db, "SELECT offer_id FROM draft_po")}
        assert (
            pos >= {approve, edit}
            and blocked not in pos
            and reject not in pos
            and expire not in pos
        )
        assert (
            await scalar(pg_db, "SELECT status FROM runs WHERE run_id = %s", (RUN2,)) == "stopped"
        )
        assert (
            await scalar(pg_db, "SELECT status FROM approval_cards WHERE offer_id = %s", (blocked,))
            == "decided"
        )
        orphans = await resume.sweep(other.rt, "report")
        # The kill-blocked approve, and the approve whose PO the server refused, never got a PO.
        assert {o.offer_id: o.reason for o in orphans.orphaned} == {
            blocked: "run_stopped",
            refused: "no_interrupt",
        }


async def test_resumes_do_not_starve_a_small_working_pool(pg_db: str) -> None:
    # Six decisions on one thread against a working pool of two connections: all resume.
    async with pg_env(pg_db, count=6, pool_max=2) as env:
        await env.start()
        results = await asyncio.gather(*(env.path(req(offer)) for offer in env.ids))
        assert [r.outcome for r in results] == ["recorded"] * 6
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 6
        assert await env.run_status() == "completed"


async def test_lock_holders_on_many_threads_do_not_starve_the_pool(pg_db: str) -> None:
    pool = await role_pool(pg_db, "relay_decider", "small", max_size=2)
    try:
        lock = bounded_pg_lock(pool)
        done: list[int] = []

        async def holder(n: int) -> None:
            async with lock(f"run:thread-{n}"):
                async with pool.connection() as conn:  # the resumed work needs the pool
                    await conn.execute("SELECT 1")
                await asyncio.sleep(0.05)
            done.append(n)

        await asyncio.wait_for(asyncio.gather(*(holder(n) for n in range(10))), 20)
        assert sorted(done) == list(range(10))
    finally:
        await pool.close()
