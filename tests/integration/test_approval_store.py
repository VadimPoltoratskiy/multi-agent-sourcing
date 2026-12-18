"""P04-T8: migration 003 constraints and grants, Postgres approval stores, the thread lock."""

import asyncio
import importlib.util
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from mcp import Client
from psycopg import errors
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.postgres.approval import (
    PostgresDecisionStore,
    PostgresOpsStore,
    pg_thread_lock,
)
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain import models as m
from relay_sourcing.mcp_servers.ops import OpsServerDeps, build_server

_SPEC = importlib.util.spec_from_file_location(
    "approval_support",
    Path(__file__).resolve().parents[1] / "unit" / "approval" / "_support.py",
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration
NOW = sp.NOW
ROLES = ("relay_app", "relay_decider", "relay_ops", "relay_learn")


async def role_pool(url: str, role: str, name: str) -> Any:
    async def configure(conn: Any) -> None:
        await conn.set_autocommit(True)
        await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
        await conn.set_autocommit(False)

    return await open_pool(url, name=name, configure=configure)


async def seed_card(
    url: str, n: int, *, status: m.CardStatus = "pending", **kwargs: Any
) -> m.Opportunity:
    """Offer, opportunity and card, written as superuser (what rank and ops-mcp would do)."""
    opp = sp.make_opportunity(n, **kwargs)
    pool = await open_pool(url, name="seed")
    try:
        offers = PostgresOfferStore(pool)
        await offers.record_offers(opp.run_id, [opp.offer], NOW)
        await offers.record_opportunity(opp, NOW)
        await PostgresOpsStore(pool).insert_card(
            m.ApprovalCard(
                offer_id=opp.offer.offer_id,
                run_id=opp.run_id,
                thread_id=opp.run_id,
                category=opp.category,
                channel="C1",
                message_ts=f"{1766000000 + n}.000100",
                posted_at=NOW,
                effective_expires_at=NOW + timedelta(hours=24),
                status=status,
                offer_quantity=opp.offer.quantity,
                unit_price=opp.offer.price,
                unit_shipping=opp.margin.shipping,
            )
        )
    finally:
        await pool.close()
    return opp


async def execute(url: str, sql: str, params: tuple[Any, ...] = (), role: str | None = None) -> Any:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        if role is not None:
            await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
        return await conn.execute(sql, params)


async def scalar(url: str, sql: str, params: tuple[Any, ...] = ()) -> Any:
    cur = await execute(url, sql, params)
    row = await cur.fetchone()
    return row[0]


INSERT_DECISION = (
    "INSERT INTO decisions (offer_id, buyer_id, action, quantity, reason, decided_at, via) "
    "VALUES (%s, 'b-anna', %s, %s, %s, now(), 'slack')"
)
INSERT_LOG = (
    "INSERT INTO approval_log (at, offer_id, event, actor) VALUES (now(), %s, 'card_posted', 'x')"
)
INSERT_PO = (
    "INSERT INTO draft_po (offer_id, po_id, buyer_id, decision_action, quantity, unit_price, "
    "unit_shipping, po_value, landed_cost, category, source, url, status, created_at) "
    "SELECT %s, 'DPO-' || substr(%s, 1, 12), 'b-anna', %s, 1, 10, 1, 10, 11, "
    "'laptops_computers', 'feed:demo-deals', 'https://x.test/', 'draft', now()"
)


async def test_s04_ac21_draft_po_requires_approved_decision(pg_db: str) -> None:
    rejected = await seed_card(pg_db, 1)
    missing = await seed_card(pg_db, 2)
    await execute(pg_db, INSERT_DECISION, (rejected.offer.offer_id, "reject", None, "no"))
    for offer_id, action in (
        (rejected.offer.offer_id, "approve"),  # the stored decision is a reject
        (rejected.offer.offer_id, "edit"),
        (missing.offer.offer_id, "approve"),  # no decision at all
    ):
        with pytest.raises(errors.ForeignKeyViolation):
            await execute(pg_db, INSERT_PO, (offer_id, offer_id, action))
    with pytest.raises(errors.CheckViolation):  # reject is not a PO action, even with no FK
        await execute(
            pg_db, INSERT_PO, (rejected.offer.offer_id, rejected.offer.offer_id, "reject")
        )
    approved = await seed_card(pg_db, 3)
    await execute(pg_db, INSERT_DECISION, (approved.offer.offer_id, "approve", None, None))
    await execute(pg_db, INSERT_PO, (approved.offer.offer_id, approved.offer.offer_id, "approve"))
    assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
    edit = approved.offer.offer_id
    with pytest.raises(errors.UniqueViolation):  # one PO per offer
        await execute(pg_db, INSERT_PO, (edit, edit, "approve"))
    other = await seed_card(pg_db, 4)
    await execute(pg_db, INSERT_DECISION, (other.offer.offer_id, "approve", None, None))
    with pytest.raises(errors.ForeignKeyViolation):  # the action must match the stored decision
        await execute(pg_db, INSERT_PO, (other.offer.offer_id, other.offer.offer_id, "edit"))


async def test_s04_ac21_decision_constraints_mirror_the_model(pg_db: str) -> None:
    opp = await seed_card(pg_db, 1)
    oid = opp.offer.offer_id
    bad: list[tuple[str, tuple[Any, ...]]] = [
        (INSERT_DECISION, (oid, "edit", None, None)),  # edit needs a quantity
        (INSERT_DECISION, (oid, "approve", 3, None)),  # quantity only for edit
        (INSERT_DECISION, (oid, "reject", None, None)),  # reject needs a reason
        (INSERT_DECISION, (oid, "approve", None, "why")),  # approve carries no reason
        (INSERT_DECISION, (oid, "reject", None, "x" * 501)),
        (INSERT_DECISION, ("0" * 64, "approve", None, None)),  # no card
    ]
    for sql, params in bad:
        with pytest.raises((errors.CheckViolation, errors.ForeignKeyViolation)):
            await execute(pg_db, sql, params)
    reserved = (
        "INSERT INTO decisions (offer_id, buyer_id, action, reason, decided_at, via) "
        "VALUES (%s, %s, %s, 'r', now(), %s)"
    )
    for buyer, action, via in (
        ("system:expiry", "expired", "slack"),
        ("b-anna", "expired", "system"),
        ("system:demo", "reject", "slack"),
        ("system:x", "reject", "demo"),
        ("system:other", "reject", "slack"),
    ):
        with pytest.raises(errors.CheckViolation):
            await execute(pg_db, reserved, (oid, buyer, action, via))
    assert await scalar(pg_db, "SELECT count(*) FROM decisions") == 0


async def test_s04_ac21_ops_role_cannot_write_decisions(pg_db: str) -> None:
    opp = await seed_card(pg_db, 1)
    oid = opp.offer.offer_id
    await execute(pg_db, INSERT_DECISION, (oid, "approve", None, None))
    with pytest.raises(errors.InsufficientPrivilege):
        await execute(pg_db, INSERT_DECISION, (oid, "approve", None, None), role="relay_ops")
    with pytest.raises(errors.InsufficientPrivilege):
        await execute(pg_db, "UPDATE decisions SET action = 'reject'", role="relay_ops")
    with pytest.raises(errors.InsufficientPrivilege):
        await execute(pg_db, "UPDATE decisions SET action = 'reject'", role="relay_decider")
    assert await scalar(pg_db, "SELECT action FROM decisions") == "approve"
    # The decider may insert a decision and move the card status; the ops role may not.
    other = await seed_card(pg_db, 2)
    await execute(
        pg_db, INSERT_DECISION, (other.offer.offer_id, "approve", None, None), role="relay_decider"
    )
    await execute(
        pg_db, "UPDATE approval_cards SET status = 'decided' WHERE offer_id = %s",
        (other.offer.offer_id,), role="relay_decider",
    )  # fmt: skip


async def test_s04_ac21_learn_and_app_read_grants(pg_db: str) -> None:
    opp = await seed_card(pg_db, 1)
    oid = opp.offer.offer_id
    await execute(pg_db, INSERT_DECISION, (oid, "approve", None, None))
    await execute(pg_db, INSERT_PO, (oid, oid, "approve"))
    await execute(pg_db, INSERT_LOG, (oid,))
    tables = ("approval_cards", "decisions", "draft_po", "approval_log")
    anti_join = (
        "SELECT o.offer_id FROM draft_po o LEFT JOIN decisions d ON d.offer_id = o.offer_id "
        "AND d.action IN ('approve', 'edit') WHERE d.offer_id IS NULL"
    )
    confirm_join = (
        "SELECT l.offer_id FROM approval_log l LEFT JOIN decisions d ON d.offer_id = l.offer_id "
        "AND d.action IN ('approve', 'edit') WHERE l.event = 'confirmation_posted' "
        "AND d.offer_id IS NULL"
    )
    inserts = {
        "approval_cards": (
            "INSERT INTO approval_cards (offer_id, run_id, thread_id, category, channel, "
            "message_ts, posted_at, effective_expires_at, status) VALUES "
            "(%s, 'r', 'r', 'phones', 'c', 't', now(), now(), 'pending')", (oid,)),
        "decisions": (INSERT_DECISION, (oid, "approve", None, None)),
        "draft_po": (INSERT_PO, (oid, oid, "approve")),
        "approval_log": (INSERT_LOG, (oid,)),
    }  # fmt: skip
    for role in ("relay_learn", "relay_app"):
        for table in tables:
            assert (
                await scalar(pg_db, SQL("SELECT count(*) FROM {}").format(Identifier(table))) == 1
            )
            cur = await execute(
                pg_db, SQL("SELECT count(*) FROM {}").format(Identifier(table)), role=role
            )
            assert (await cur.fetchone())[0] == 1
        assert await (await execute(pg_db, anti_join, role=role)).fetchall() == []
        assert await (await execute(pg_db, confirm_join, role=role)).fetchall() == []
    for table in tables:
        sql, params = inserts[table]
        if table == "approval_log":
            continue
        with pytest.raises(errors.InsufficientPrivilege):
            await execute(pg_db, sql, params, role="relay_learn")
    with pytest.raises(errors.InsufficientPrivilege):
        await execute(pg_db, *inserts["approval_log"], role="relay_learn")
    # relay_app: INSERT on the log only, never decisions or draft POs.
    await execute(pg_db, *inserts["approval_log"], role="relay_app")
    for table in ("decisions", "draft_po", "approval_cards"):
        with pytest.raises(errors.InsufficientPrivilege):
            await execute(pg_db, *inserts[table], role="relay_app")
    assert await scalar(pg_db, "SELECT count(*) FROM approval_log") == 2


async def test_s04_ac21_negative_grants_matrix(pg_db: str) -> None:
    opp = await seed_card(pg_db, 1)
    oid = opp.offer.offer_id
    await execute(pg_db, INSERT_DECISION, (oid, "approve", None, None))
    await execute(pg_db, INSERT_PO, (oid, oid, "approve"))
    await execute(pg_db, INSERT_LOG, (oid,))
    snapshot = (
        "SELECT (SELECT count(*) FROM decisions), (SELECT count(*) FROM draft_po), "
        "(SELECT count(*) FROM approval_cards), (SELECT count(*) FROM approval_log), "
        "(SELECT string_agg(status, ',') FROM approval_cards), "
        "(SELECT string_agg(action, ',') FROM decisions), "
        "(SELECT string_agg(status, ',') FROM draft_po), "
        "(SELECT string_agg(channel, ',') FROM approval_cards)"
    )
    before = await (await execute(pg_db, snapshot)).fetchone()
    denied: list[tuple[str, str, str, tuple[Any, ...]]] = []

    def deny(role: str, sql: str, params: tuple[Any, ...] = ()) -> None:
        denied.append((role, sql, "", params))

    deny("relay_app", INSERT_PO, (oid, oid, "approve"))
    deny("relay_app", "UPDATE draft_po SET status = 'draft'")
    deny("relay_app", "UPDATE approval_cards SET status = 'decided'")
    deny("relay_app", INSERT_DECISION, (oid, "approve", None, None))
    deny("relay_decider", INSERT_PO, (oid, oid, "approve"))
    deny("relay_decider", "UPDATE draft_po SET status = 'draft'")
    for column in ("channel", "message_ts", "run_id", "thread_id", "category", "posted_at",
                   "effective_expires_at"):  # fmt: skip
        deny("relay_decider", f"UPDATE approval_cards SET {column} = {column}")  # noqa: S608
    deny("relay_ops", "UPDATE draft_po SET quantity = quantity")
    for role in ("relay_ops", "relay_learn"):
        deny(role, INSERT_DECISION, (oid, "approve", None, None))
        deny(role, "UPDATE decisions SET reason = reason")
        deny(role, "DELETE FROM decisions")
    for role in ROLES:
        for table in ("decisions", "approval_log"):
            deny(role, f"UPDATE {table} SET offer_id = offer_id")  # noqa: S608
            deny(role, f"DELETE FROM {table}")  # noqa: S608
            deny(role, f"TRUNCATE {table}")
        for table in ("draft_po", "approval_cards"):
            deny(role, f"DELETE FROM {table}")  # noqa: S608
            deny(role, f"TRUNCATE {table}")
    assert len(denied) > 40
    for role, sql, _, params in denied:
        async with await psycopg.AsyncConnection.connect(pg_db, autocommit=True) as conn:
            await conn.execute(SQL("SET ROLE {}").format(Identifier(role)))
            with pytest.raises(errors.InsufficientPrivilege):
                await conn.execute(sql, params)
    assert await (await execute(pg_db, snapshot)).fetchone() == before  # no row changed


# ---------------------------------------------------------------------------
# Stores under the real roles
# ---------------------------------------------------------------------------


def server_deps(store: PostgresOpsStore, poster: Any, **kwargs: Any) -> OpsServerDeps:
    return OpsServerDeps(
        store=store, poster=poster, buyers=kwargs.pop("buyers", sp.shipped_buyers()),
        now=lambda: NOW, ttl_h=24, demo_decisions_allowed=kwargs.pop("demo", False),
    )  # fmt: skip


async def test_s04_ac20_create_draft_po_postgres_txn(pg_db: str) -> None:
    ops_pool = await role_pool(pg_db, "relay_ops", "ops-a")
    ops_pool_b = await role_pool(pg_db, "relay_ops", "ops-b")
    decider_pool = await role_pool(pg_db, "relay_decider", "dec-a")
    try:
        poster = sp.RecordingPoster()
        decisions = PostgresDecisionStore(decider_pool)
        big = await seed_card(pg_db, 3, price="500.00")  # 6000.00 > b-anna's 5000.00
        opp = await seed_card(pg_db, 1)
        edited = await seed_card(pg_db, 2)
        async with Client(build_server(server_deps(PostgresOpsStore(ops_pool), poster))) as client:
            ops = McpOpsClient(client)
            ref = await ops.post_approval_card(opp)  # the stored card row is reused
            assert ref.reused is True
            fresh_run = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
            assert opp.run_id == fresh_run
            for offer, action, quantity in (
                (opp, "approve", None),
                (edited, "edit", 8),
                (big, "approve", None),
            ):
                await decisions.record_decision(
                    m.Decision(offer_id=offer.offer.offer_id, buyer_id="b-anna", action=action,
                               quantity=quantity, decided_at=NOW, via="slack")
                )  # fmt: skip
            assert (await decisions.card(opp.offer.offer_id)).status == "decided"  # type: ignore[union-attr]
            po = await ops.create_draft_po(opp.offer.offer_id)
            assert po.quantity == 12 and po.landed_cost == Decimal("3285.00")
            edit_po = await ops.create_draft_po(edited.offer.offer_id)
            assert (edit_po.quantity, edit_po.landed_cost) == (8, Decimal("2190.00"))
            with pytest.raises(m.OpsRefused) as over:
                await ops.create_draft_po(big.offer.offer_id)
            assert over.value.code == "exceeds_max_po"
            assert (await decisions.card(opp.offer.offer_id)).status == "po_created"  # type: ignore[union-attr]
            first = await ops.post_confirmation(opp.offer.offer_id)
            second = await ops.post_confirmation(opp.offer.offer_id)
            assert (first.posted, second.reused) == (True, True) and len(poster.updates) == 1
            await ops.update_card(big.offer.offer_id, "po_refused", "exceeds_max_po")
        assert await scalar(pg_db, "SELECT status FROM approval_cards WHERE offer_id = %s",
                            (opp.offer.offer_id,)) == "confirmed"  # fmt: skip
        assert await scalar(pg_db, "SELECT status FROM approval_cards WHERE offer_id = %s",
                            (big.offer.offer_id,)) == "po_refused"  # fmt: skip
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 2
        # A concurrent pair (two pools, two sessions) yields one row.
        racing = await seed_card(pg_db, 4)
        await decisions.record_decision(
            m.Decision(offer_id=racing.offer.offer_id, buyer_id="b-anna", action="approve",
                       decided_at=NOW, via="slack")
        )  # fmt: skip
        async with (
            Client(build_server(server_deps(PostgresOpsStore(ops_pool), poster))) as c1,
            Client(build_server(server_deps(PostgresOpsStore(ops_pool_b), poster))) as c2,
        ):
            results = await asyncio.gather(
                McpOpsClient(c1).create_draft_po(racing.offer.offer_id),
                McpOpsClient(c2).create_draft_po(racing.offer.offer_id),
            )
        assert results[0] == results[1]
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po WHERE offer_id = %s",
                            (racing.offer.offer_id,)) == 1  # fmt: skip
        # The ops role cannot reach decisions even through the adapter.
        with pytest.raises(errors.InsufficientPrivilege):
            async with ops_pool.connection() as conn:
                await conn.execute("DELETE FROM decisions")
    finally:
        for pool in (ops_pool, ops_pool_b, decider_pool):
            await pool.close()


async def test_ac11_upsert_returns_same_po_postgres(pg_db: str) -> None:
    ops_pool = await role_pool(pg_db, "relay_ops", "ops")
    try:
        opp = await seed_card(pg_db, 1)
        await execute(pg_db, INSERT_DECISION, (opp.offer.offer_id, "approve", None, None))
        store = PostgresOpsStore(ops_pool)
        async with Client(build_server(server_deps(store, sp.RecordingPoster()))) as client:
            ops = McpOpsClient(client)
            pos = [await ops.create_draft_po(opp.offer.offer_id) for _ in range(3)]
        assert pos[0] == pos[1] == pos[2]
        assert await scalar(pg_db, "SELECT count(*) FROM draft_po") == 1
        assert (
            await scalar(
                pg_db, "SELECT count(*) FROM approval_log WHERE event = 'draft_po_created'"
            )
            == 3
        )
    finally:
        await ops_pool.close()


async def test_s04_ac8_postgres_concurrent_record_one_row(
    pg_db: str, pg_pool: Any, pg_second_pool: Any
) -> None:
    opp = await seed_card(pg_db, 1)
    oid = opp.offer.offer_id

    def decision(buyer: str, action: m.DecisionAction, **kw: Any) -> m.Decision:
        return m.Decision(
            offer_id=oid, buyer_id=buyer, action=action, decided_at=NOW, via="slack", **kw
        )

    results = await asyncio.gather(
        PostgresDecisionStore(pg_pool).record_decision(decision("b-anna", "approve")),
        PostgresDecisionStore(pg_second_pool).record_decision(
            decision("b-ben", "reject", reason="no")
        ),
    )
    assert sorted(r.first for r in results) == [False, True]
    winner = next(r.stored for r in results if r.first)
    assert all(r.stored == winner for r in results)
    assert await scalar(pg_db, "SELECT count(*) FROM decisions") == 1
    assert await scalar(pg_db, "SELECT buyer_id FROM decisions") == winner.buyer_id
    assert await scalar(pg_db, "SELECT status FROM approval_cards") == "decided"


async def test_s04_ac32_postgres_log_rows_have_only_c5_columns(pg_db: str) -> None:
    columns = await (
        await execute(
            pg_db,
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'approval_log' "
            "ORDER BY ordinal_position",
        )
    ).fetchall()
    assert [c[0] for c in columns] == [
        "id",
        "at",
        "offer_id",
        "event",
        "actor",
        "via",
        "code",
        "os_user",
    ]
    with pytest.raises(errors.CheckViolation):
        await execute(
            pg_db,
            "INSERT INTO approval_log (at, offer_id, event, actor) "
            "VALUES (now(), 'x', 'payload', 'a')",
        )
    opp = await seed_card(pg_db, 1)
    pool = await role_pool(pg_db, "relay_ops", "ops")
    try:
        store = PostgresOpsStore(pool)
        entry = m.ApprovalLogEntry(
            at=NOW, offer_id=opp.offer.offer_id, event="confirmation_posted", actor="ops-mcp"
        )
        await store.append_log(entry)
        await store.append_log(entry)  # at most one confirmation row per offer
        assert (
            await scalar(
                pg_db, "SELECT count(*) FROM approval_log WHERE event = 'confirmation_posted'"
            )
            == 1
        )
    finally:
        await pool.close()


async def test_ac14_postgres_reason_stored_verbatim(pg_db: str) -> None:
    pool = await role_pool(pg_db, "relay_decider", "dec")
    try:
        opp = await seed_card(pg_db, 1)
        reason = "Battery <b>not stated</b>\nsecond line"
        result = await PostgresDecisionStore(pool).record_decision(
            m.Decision(offer_id=opp.offer.offer_id, buyer_id="b-anna", action="reject",
                       reason=reason, decided_at=NOW, via="console")
        )  # fmt: skip
        assert result.stored.reason == reason
        assert await scalar(pg_db, "SELECT reason FROM decisions") == reason
    finally:
        await pool.close()


async def test_pg_thread_lock_excludes_across_pools(
    pg_db: str, pg_pool: Any, pg_second_pool: Any
) -> None:
    order: list[str] = []

    async def worker(name: str, pool: Any, hold: float) -> None:
        async with pg_thread_lock(pool, "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"):
            order.append(f"{name}-in")
            await asyncio.sleep(hold)
            order.append(f"{name}-out")

    first = asyncio.create_task(worker("a", pg_pool, 0.3))
    await asyncio.sleep(0.1)
    second = asyncio.create_task(worker("b", pg_second_pool, 0.0))
    await asyncio.gather(first, second)
    assert order == ["a-in", "a-out", "b-in", "b-out"]  # b waited for a
    # Another thread id does not wait.
    async with pg_thread_lock(pg_pool, "run:a"), pg_thread_lock(pg_second_pool, "run:b"):
        pass
    # The key is the one P05's run lease uses: the lease is refused while the lock is held.
    from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState

    state = PostgresOpsState(pg_second_pool)
    async with pg_thread_lock(pg_pool, "run:lease"), state.run_lease("run:lease") as free:
        assert free is False
    async with state.run_lease("run:lease") as free:
        assert free is True
