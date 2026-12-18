"""Postgres approval stores (SPEC-04, migration 003). SEC-SQL: parameters only. IDEM-01: every
write is keyed by `offer_id` and `ON CONFLICT DO NOTHING`; the log is append-only.

`PostgresDecisionStore` implements the `DecisionStore` port (decider role writes decisions and the
log; every role reads). `PostgresOpsStore` serves ops-mcp (ops role writes cards and draft POs,
never decisions); it matches ops-mcp's store protocol structurally, so this module never imports
`mcp_servers` (ARCH-04). `pg_thread_lock` is the per-thread resume lock.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain.models import (
    ApprovalCard,
    ApprovalLogEntry,
    CardStatus,
    Category,
    CommittedSpend,
    Decision,
    DraftPO,
    Opportunity,
    OpsErrorCode,
    RecordResult,
    StoreUnavailable,
)

Pool = AsyncConnectionPool[AsyncConnection[Any]]

_DRIVER_ERRORS = (psycopg.OperationalError, psycopg.InterfaceError)

_SELECT_DECISION = (
    "SELECT offer_id, buyer_id, action, quantity, reason, decided_at, via "
    "FROM decisions WHERE offer_id = %s"
)
_SELECT_CARD = (
    "SELECT c.offer_id, c.run_id, c.thread_id, c.category, c.channel, c.message_ts, c.posted_at, "
    "c.effective_expires_at, c.status, o.quantity, o.price, "
    "COALESCE((p.opportunity #>> '{margin,shipping}')::numeric, 0) "
    "FROM approval_cards c JOIN offers o ON o.offer_id = c.offer_id "
    "JOIN opportunities p ON p.offer_id = c.offer_id WHERE c.offer_id = %s"
)
_SELECT_CARDS = (
    "SELECT c.offer_id, c.run_id, c.thread_id, c.category, c.channel, c.message_ts, c.posted_at, "
    "c.effective_expires_at, c.status, o.quantity, o.price, "
    "COALESCE((p.opportunity #>> '{margin,shipping}')::numeric, 0) "
    "FROM approval_cards c JOIN offers o ON o.offer_id = c.offer_id "
    "JOIN opportunities p ON p.offer_id = c.offer_id "
    "WHERE c.status = ANY(%s) ORDER BY c.posted_at, c.offer_id"
)
_SELECT_PO = (
    "SELECT offer_id, po_id, buyer_id, decision_action, quantity, unit_price, unit_shipping, "
    "po_value, landed_cost, category, source, url, status, created_at "
    "FROM draft_po WHERE offer_id = %s"
)
_INSERT_LOG = (
    "INSERT INTO approval_log (at, offer_id, event, actor, via, code, os_user) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
)


def _decision(row: Sequence[Any]) -> Decision:
    return Decision(
        offer_id=row[0],
        buyer_id=row[1],
        action=row[2],
        quantity=row[3],
        reason=row[4],
        decided_at=row[5],
        via=row[6],
    )


def _card(row: Sequence[Any]) -> ApprovalCard:
    return ApprovalCard(
        offer_id=row[0],
        run_id=row[1],
        thread_id=row[2],
        category=row[3],
        channel=row[4],
        message_ts=row[5],
        posted_at=row[6],
        effective_expires_at=row[7],
        status=row[8],
        offer_quantity=row[9],
        unit_price=row[10],
        unit_shipping=row[11],
    )


def _po(row: Sequence[Any]) -> DraftPO:
    return DraftPO(
        offer_id=row[0],
        po_id=row[1],
        buyer_id=row[2],
        decision_action=row[3],
        quantity=row[4],
        unit_price=row[5],
        unit_shipping=row[6],
        po_value=row[7],
        landed_cost=row[8],
        category=row[9],
        source=row[10],
        url=row[11],
        status=row[12],
        created_at=row[13],
    )


def _log_params(entry: ApprovalLogEntry) -> tuple[Any, ...]:
    return (
        entry.at,
        entry.offer_id,
        entry.event,
        entry.actor,
        entry.via,
        entry.code,
        entry.os_user,
    )


def _period_bounds(period: str) -> tuple[datetime, datetime]:
    year, month = (int(part) for part in period.split("-"))
    start = datetime(year, month, 1, tzinfo=UTC)
    end = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=UTC)
    return start, end


class PostgresDecisionStore:
    """`DecisionStore` over a role pool (the decider pool writes; other roles only read)."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def record_decision(self, decision: Decision) -> RecordResult:
        try:
            async with self._pool.connection() as conn, conn.transaction():
                cur = await conn.execute(
                    "INSERT INTO decisions (offer_id, buyer_id, action, quantity, reason, "
                    "decided_at, via) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (offer_id) DO NOTHING RETURNING offer_id",
                    (
                        decision.offer_id,
                        decision.buyer_id,
                        decision.action,
                        decision.quantity,
                        decision.reason,
                        decision.decided_at,
                        decision.via,
                    ),
                )
                first = await cur.fetchone() is not None
                if first:
                    await conn.execute(
                        "UPDATE approval_cards SET status = 'decided' "
                        "WHERE offer_id = %s AND status = 'pending'",
                        (decision.offer_id,),
                    )
                stored_cur = await conn.execute(_SELECT_DECISION, (decision.offer_id,))
                row = await stored_cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        assert row is not None  # noqa: S101 - the insert or the conflicting row exists
        return RecordResult(first=first, stored=_decision(row))

    async def approval_for(self, offer_id: str) -> Decision | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_DECISION, (offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        return None if row is None else _decision(row)

    async def card(self, offer_id: str) -> ApprovalCard | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_CARD, (offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        return None if row is None else _card(row)

    async def cards(self, statuses: Sequence[CardStatus]) -> list[ApprovalCard]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_CARDS, (list(statuses),))
                rows = await cur.fetchall()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        return [_card(row) for row in rows]

    async def pending(self) -> list[ApprovalCard]:
        return await self.cards(["pending"])

    async def approved_without_po(self) -> list[Decision]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT d.offer_id, d.buyer_id, d.action, d.quantity, d.reason, "
                    "d.decided_at, d.via FROM decisions d "
                    "WHERE d.action IN ('approve', 'edit') AND NOT EXISTS "
                    "(SELECT 1 FROM draft_po po WHERE po.offer_id = d.offer_id) "
                    "ORDER BY d.decided_at, d.offer_id"
                )
                rows = await cur.fetchall()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        return [_decision(row) for row in rows]

    async def log_event(self, entry: ApprovalLogEntry) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(_INSERT_LOG, _log_params(entry))
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None

    async def approval_log(self, offer_id: str | None = None) -> list[ApprovalLogEntry]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT at, offer_id, event, actor, via, code, os_user FROM approval_log "
                    "WHERE (%s::text IS NULL OR offer_id = %s) ORDER BY id",
                    (offer_id, offer_id),
                )
                rows = await cur.fetchall()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        return [
            ApprovalLogEntry(
                at=r[0], offer_id=r[1], event=r[2], actor=r[3], via=r[4], code=r[5], os_user=r[6]
            )
            for r in rows
        ]

    async def committed_spend(self, category: Category, period: str) -> CommittedSpend:
        start, end = _period_bounds(period)
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT COALESCE(SUM(landed_cost), 0), COUNT(*) FROM draft_po "
                    "WHERE category = %s AND created_at >= %s AND created_at < %s",
                    (category, start, end),
                )
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        total = Decimal(0) if row is None else Decimal(row[0])
        count = 0 if row is None else int(row[1])
        return CommittedSpend(
            category=category, period=period, committed_landed_cost=total, draft_pos=count
        )


class PostgresOpsStore:
    """The ops-role store behind ops-mcp. It never writes `decisions` (grants enforce it)."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def load_opportunity(self, offer_id: str) -> Opportunity | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT opportunity FROM opportunities WHERE offer_id = %s", (offer_id,)
                )
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        return None if row is None else Opportunity.model_validate(row[0])

    async def get_card(self, offer_id: str) -> ApprovalCard | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_CARD, (offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        return None if row is None else _card(row)

    async def insert_card(self, card: ApprovalCard) -> ApprovalCard:
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO approval_cards (offer_id, run_id, thread_id, category, channel, "
                    "message_ts, posted_at, effective_expires_at, status) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (offer_id) DO NOTHING",
                    (
                        card.offer_id,
                        card.run_id,
                        card.thread_id,
                        card.category,
                        card.channel,
                        card.message_ts,
                        card.posted_at,
                        card.effective_expires_at,
                        card.status,
                    ),
                )
                cur = await conn.execute(_SELECT_CARD, (card.offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        assert row is not None  # noqa: S101 - inserted or already present
        return _card(row)

    async def set_card_status(self, offer_id: str, status: CardStatus) -> bool:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "UPDATE approval_cards SET status = %s WHERE offer_id = %s AND status <> %s",
                    (status, offer_id, status),
                )
                return cur.rowcount > 0
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None

    async def get_decision(self, offer_id: str) -> Decision | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_DECISION, (offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        return None if row is None else _decision(row)

    async def get_draft_po(self, offer_id: str) -> DraftPO | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_SELECT_PO, (offer_id,))
                row = await cur.fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        return None if row is None else _po(row)

    async def create_draft_po(
        self, offer_id: str, plan: Callable[[Decision, Opportunity], DraftPO | OpsErrorCode]
    ) -> tuple[DraftPO, bool] | OpsErrorCode:
        """One transaction: serialise per offer, read decision and opportunity, plan, upsert.

        The decision row is immutable (no UPDATE path exists), so reading it without a row lock
        is safe; the composite foreign key makes the database refuse a PO without an approve or
        edit decision (S04-AC-21), and the advisory lock keeps concurrent calls to one row.
        """
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"po:{offer_id}",)
                )
                existing = await (await conn.execute(_SELECT_PO, (offer_id,))).fetchone()
                if existing is not None:
                    return _po(existing), False
                decision_row = await (await conn.execute(_SELECT_DECISION, (offer_id,))).fetchone()
                if decision_row is None:
                    return "not_approved"
                opp_row = await (
                    await conn.execute(
                        "SELECT opportunity FROM opportunities WHERE offer_id = %s", (offer_id,)
                    )
                ).fetchone()
                if opp_row is None:
                    return "unknown_offer"
                planned = plan(_decision(decision_row), Opportunity.model_validate(opp_row[0]))
                if isinstance(planned, str):
                    return planned
                cur = await conn.execute(
                    "INSERT INTO draft_po (offer_id, po_id, buyer_id, decision_action, quantity, "
                    "unit_price, unit_shipping, po_value, landed_cost, category, source, url, "
                    "status, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (offer_id) DO NOTHING RETURNING offer_id",
                    (
                        planned.offer_id,
                        planned.po_id,
                        planned.buyer_id,
                        planned.decision_action,
                        planned.quantity,
                        planned.unit_price,
                        planned.unit_shipping,
                        planned.po_value,
                        planned.landed_cost,
                        planned.category,
                        planned.source,
                        planned.url,
                        planned.status,
                        planned.created_at,
                    ),
                )
                created = await cur.fetchone() is not None
                await conn.execute(
                    "UPDATE approval_cards SET status = 'po_created' "
                    "WHERE offer_id = %s AND status IN ('pending', 'decided')",
                    (offer_id,),
                )
                stored = await (await conn.execute(_SELECT_PO, (offer_id,))).fetchone()
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None
        assert stored is not None  # noqa: S101 - inserted or already present
        return _po(stored), created

    async def claim_confirmation(self, offer_id: str, at: datetime) -> bool:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "UPDATE draft_po SET confirmation_claimed_at = %s "
                    "WHERE offer_id = %s AND confirmation_claimed_at IS NULL",
                    (at, offer_id),
                )
                return cur.rowcount == 1
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None

    async def release_confirmation(self, offer_id: str) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "UPDATE draft_po SET confirmation_claimed_at = NULL WHERE offer_id = %s",
                    (offer_id,),
                )
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None

    async def append_log(self, entry: ApprovalLogEntry) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(_INSERT_LOG, _log_params(entry))
        except _DRIVER_ERRORS:
            raise StoreUnavailable("ops") from None


@asynccontextmanager
async def pg_thread_lock(pool: Pool, thread_id: str) -> AsyncIterator[None]:
    """Hold `pg_advisory_lock(hashtextextended(thread_id, 0))` on a dedicated connection.

    The connection is opened outside `pool` (same conninfo), so waiting resumes never take
    connections the resumed graph needs from the working pool. The key is the thread id (= run
    id), the same key P05's `run_lease` uses, so a scheduler resume and a decision resume of one
    thread exclude each other.
    """
    conninfo, kwargs = pool.conninfo, pool.kwargs
    if not isinstance(conninfo, str):
        raise StoreUnavailable("decisions")
    try:
        conn = await AsyncConnection.connect(
            conninfo, autocommit=True, **(kwargs if isinstance(kwargs, dict) else {})
        )
    except _DRIVER_ERRORS:
        raise StoreUnavailable("decisions") from None
    try:
        try:
            await conn.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (thread_id,))
        except _DRIVER_ERRORS:
            raise StoreUnavailable("decisions") from None
        yield
    finally:
        # Closing the session releases the advisory lock, even if the unlock cannot run.
        await conn.close()


__all__ = ["PostgresDecisionStore", "PostgresOpsStore", "pg_thread_lock"]
