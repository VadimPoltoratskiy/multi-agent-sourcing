"""PostgresLearningStore (LearningStore port, SPEC-06). SEC-SQL: parameters only. IDEM-01.

Every write is `ON CONFLICT ... DO NOTHING` (first wins) or append-only; `--replace` of a realised
sale is the only overwrite and is logged with the previous batch id.
"""

import logging
from collections.abc import Sequence
from datetime import date
from typing import Any

import psycopg
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain.models import (
    ActivationRecord,
    Decision,
    DroppedOffer,
    EvalRun,
    InsertResult,
    JoinedRow,
    LearnRow,
    MarginBreakdown,
    RealisedSale,
    RowRejection,
    RunOutcome,
    SaleCandidate,
    StoredOutcome,
    StoreUnavailable,
    Window,
)

Pool = AsyncConnectionPool[AsyncConnection[Any]]
_log = logging.getLogger(__name__)

_LEARN_INSERT = (
    "INSERT INTO learn_rows (offer_id, run_id, source, category, rank, offer_price, "
    "offer_quantity, first_seen_at, card_posted_at, action, via, reason, decided_at, "
    "decided_quantity, draft_po, blended, specialist, rag, classical, spread, stacker_version, "
    "expected_margin_per_unit, critic_status, critic_flags, recorded_at) VALUES "
    "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
    "%s, %s, %s) ON CONFLICT (offer_id) DO NOTHING"
)
_OUTCOME_INSERT = (
    "INSERT INTO run_outcomes (run_id, source, route, offers_seen, new_offers, dropped_by_rule, "
    "surfaced, approved, edited, rejected, expired, draft_pos, tokens, cost_usd, steps, "
    "completed_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (run_id) DO NOTHING"
)

_SALE_INSERT = (
    "INSERT INTO realised_sales (offer_id, sold_at, units_sold, units_returned, "
    "unit_sale_price, origin, batch_id, imported_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (offer_id) DO NOTHING RETURNING offer_id"
)
_SALE_REPLACE = (
    "WITH prev AS (SELECT batch_id FROM realised_sales WHERE offer_id = %s) "
    "INSERT INTO realised_sales (offer_id, sold_at, units_sold, units_returned, "
    "unit_sale_price, origin, batch_id, imported_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (offer_id) DO UPDATE SET sold_at = EXCLUDED.sold_at, "
    "units_sold = EXCLUDED.units_sold, units_returned = EXCLUDED.units_returned, "
    "unit_sale_price = EXCLUDED.unit_sale_price, origin = EXCLUDED.origin, "
    "batch_id = EXCLUDED.batch_id, imported_at = EXCLUDED.imported_at "
    "RETURNING offer_id, (SELECT batch_id FROM prev)"
)
_JOINED_SQL = (
    "SELECT l.offer_id, l.run_id, l.source, l.category, l.rank, l.offer_price, "
    "l.offer_quantity, l.first_seen_at, l.card_posted_at, l.action, l.via, l.reason, "
    "l.decided_at, l.decided_quantity, l.draft_po, l.blended, l.specialist, l.rag, l.classical, "
    "l.spread, l.stacker_version, l.expected_margin_per_unit, l.critic_status, l.critic_flags, "
    "l.recorded_at, r.offer_id, r.sold_at, r.units_sold, r.units_returned, r.unit_sale_price, "
    "r.origin, r.batch_id, r.imported_at, op.opportunity -> 'margin' "
    "FROM realised_sales r "
    "JOIN learn_rows l ON l.offer_id = r.offer_id "
    "JOIN opportunities op ON op.offer_id = r.offer_id "
    "WHERE r.sold_at >= %s AND r.sold_at < %s ORDER BY r.sold_at, r.offer_id"
)
_DECISION_ROWS_SQL = (
    "SELECT offer_id, run_id, source, category, rank, offer_price, offer_quantity, "
    "first_seen_at, card_posted_at, action, via, reason, decided_at, decided_quantity, "
    "draft_po, blended, specialist, rag, classical, spread, stacker_version, "
    "expected_margin_per_unit, critic_status, critic_flags, recorded_at FROM learn_rows "
    "WHERE decided_at >= %s AND decided_at < %s ORDER BY decided_at, offer_id"
)


_LEARN_KEYS = [
    "offer_id",
    "run_id",
    "source",
    "category",
    "rank",
    "offer_price",
    "offer_quantity",
    "first_seen_at",
    "card_posted_at",
    "action",
    "via",
    "reason",
    "decided_at",
    "decided_quantity",
    "draft_po",
    "blended",
    "specialist",
    "rag",
    "classical",
    "spread",
    "stacker_version",
    "expected_margin_per_unit",
    "critic_status",
    "critic_flags",
    "recorded_at",
]
_SALE_KEYS = [
    "offer_id",
    "sold_at",
    "units_sold",
    "units_returned",
    "unit_sale_price",
    "origin",
    "batch_id",
    "imported_at",
]


def _learn_row(row: tuple[Any, ...]) -> LearnRow:
    keys = _LEARN_KEYS
    data = dict(zip(keys, row, strict=True))
    data["critic_flags"] = tuple(data["critic_flags"] or ())
    return LearnRow.model_validate(data)


def _sale(row: tuple[Any, ...]) -> RealisedSale:
    return RealisedSale.model_validate(dict(zip(_SALE_KEYS, row, strict=True)))


class PostgresLearningStore:
    """Learning store over one pool (the process-role pool: app, decider or learn)."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    # ----- writes by the learn node -----------------------------------------------------------

    async def record_run(self, learn_rows: Sequence[LearnRow], run_outcome: RunOutcome) -> None:
        rows = [
            (
                r.offer_id,
                r.run_id,
                r.source,
                r.category,
                r.rank,
                r.offer_price,
                r.offer_quantity,
                r.first_seen_at,
                r.card_posted_at,
                r.action,
                r.via,
                r.reason,
                r.decided_at,
                r.decided_quantity,
                r.draft_po,
                r.blended,
                r.specialist,
                r.rag,
                r.classical,
                r.spread,
                r.stacker_version,
                r.expected_margin_per_unit,
                r.critic_status,
                Jsonb(list(r.critic_flags)),
                r.recorded_at,
            )
            for r in learn_rows
        ]
        o = run_outcome
        outcome = (
            o.run_id,
            o.source,
            o.route,
            o.offers_seen,
            o.new_offers,
            Jsonb(dict(sorted(o.dropped_by_rule.items()))),
            o.surfaced,
            o.approved,
            o.edited,
            o.rejected,
            o.expired,
            o.draft_pos,
            o.tokens,
            o.cost_usd,
            o.steps,
            o.completed_at,
        )
        try:
            async with self._pool.connection() as conn, conn.transaction():
                if rows:
                    async with conn.cursor() as cur:
                        await cur.executemany(_LEARN_INSERT, rows)
                await conn.execute(_OUTCOME_INSERT, outcome)
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None

    async def stored_outcomes(self, offer_ids: Sequence[str]) -> dict[str, StoredOutcome]:
        ids = list(offer_ids)
        result: dict[str, StoredOutcome] = {i: StoredOutcome(offer_id=i) for i in ids}
        if not ids:
            return result
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT o.offer_id, o.first_seen_at, c.posted_at, po.quantity, "
                    "d.buyer_id, d.action, d.quantity, d.reason, d.decided_at, d.via "
                    "FROM offers o "
                    "LEFT JOIN approval_cards c ON c.offer_id = o.offer_id "
                    "LEFT JOIN decisions d ON d.offer_id = o.offer_id "
                    "LEFT JOIN draft_po po ON po.offer_id = o.offer_id "
                    "WHERE o.offer_id = ANY(%s)",
                    (ids,),
                )
                found = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        for row in found:
            decision = None
            if row[5] is not None:
                decision = Decision(
                    offer_id=row[0],
                    buyer_id=row[4],
                    action=row[5],
                    quantity=row[6],
                    reason=row[7],
                    decided_at=row[8],
                    via=row[9],
                )
            result[row[0]] = StoredOutcome(
                offer_id=row[0],
                decision=decision,
                draft_po_quantity=row[3],
                card_posted_at=row[2],
                first_seen_at=row[1],
            )
        return result

    # ----- realised sales ---------------------------------------------------------------------

    async def sales_candidates(self) -> list[SaleCandidate]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT d.offer_id, o.source, op.category, "
                    "coalesce(op.opportunity #>> '{offer,brand}', 'unknown'), o.condition, "
                    "po.quantity, d.decided_at "
                    "FROM decisions d "
                    "JOIN draft_po po ON po.offer_id = d.offer_id "
                    "JOIN offers o ON o.offer_id = d.offer_id "
                    "JOIN opportunities op ON op.offer_id = d.offer_id "
                    "LEFT JOIN realised_sales rs ON rs.offer_id = d.offer_id "
                    "WHERE d.action IN ('approve', 'edit') AND rs.offer_id IS NULL "
                    "ORDER BY d.offer_id"
                )
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return [
            SaleCandidate(
                offer_id=r[0],
                source=r[1],
                category=r[2],
                brand=(r[3] or "unknown")[:60] or "unknown",
                condition=r[4],
                quantity=r[5],
                decided_at=r[6],
            )
            for r in rows
        ]

    async def insert_realised_sales(
        self, rows: Sequence[RealisedSale], batch_id: str, replace: bool
    ) -> InsertResult:
        if not rows:
            return InsertResult(accepted=0)
        ids = sorted({r.offer_id for r in rows})
        accepted = conflicts = 0
        rejected: list[RowRejection] = []
        try:
            async with self._pool.connection() as conn:
                known_cur = await conn.execute(
                    "SELECT offer_id FROM offers WHERE offer_id = ANY(%s)", (ids,)
                )
                known = {r[0] for r in await known_cur.fetchall()}
                async with conn.transaction():
                    for position, row in enumerate(rows, start=1):
                        if row.offer_id not in known:
                            rejected.append(
                                RowRejection(
                                    row=position, offer_id=row.offer_id, reason="offer_id unknown"
                                )
                            )
                            continue
                        params = (
                            row.offer_id,
                            row.sold_at,
                            row.units_sold,
                            row.units_returned,
                            row.unit_sale_price,
                            row.origin,
                            batch_id,
                            row.imported_at,
                        )
                        if not replace:
                            cur = await conn.execute(_SALE_INSERT, params)
                            if await cur.fetchone() is None:
                                conflicts += 1
                            else:
                                accepted += 1
                            continue
                        cur = await conn.execute(_SALE_REPLACE, (row.offer_id, *params))
                        back = await cur.fetchone()
                        accepted += 1
                        if back is not None and back[1] is not None:
                            _log.info(
                                "event=realised_sale_replaced offer_id=%s batch_id=%s "
                                "previous_batch_id=%s",
                                row.offer_id,
                                batch_id,
                                back[1],
                            )
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return InsertResult(accepted=accepted, rejected=tuple(rejected), conflicts=conflicts)

    async def next_batch_seq(self, day: date) -> int:
        """`1 + the highest numeric suffix` of that day's batch ids (a replaced batch keeps its
        number, so a count would reuse it)."""
        prefix = f"sales-{day.isoformat()}-"
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT coalesce(max(substring(batch_id from '[0-9]+$')::int), 0) "
                    "FROM realised_sales WHERE left(batch_id, %s) = %s "
                    "AND batch_id ~ '[0-9]+$'",
                    (len(prefix), prefix),
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return 1 + (int(row[0]) if row else 0)

    # ----- reads for refit and eval -----------------------------------------------------------

    async def realised_joined(self, window: Window) -> list[JoinedRow]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_JOINED_SQL, (window.start, window.end))
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        n_learn = len(_LEARN_KEYS)
        n_sale = len(_SALE_KEYS)
        joined: list[JoinedRow] = []
        for row in rows:
            joined.append(
                JoinedRow(
                    learn_row=_learn_row(row[:n_learn]),
                    realised=_sale(row[n_learn : n_learn + n_sale]),
                    margin=MarginBreakdown.model_validate(row[n_learn + n_sale]),
                )
            )
        return joined

    async def decision_rows(self, window: Window) -> list[LearnRow]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(_DECISION_ROWS_SQL, (window.start, window.end))
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return [_learn_row(r) for r in rows]

    async def dropped(self, window: Window) -> list[DroppedOffer]:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT run_id, source, stage, offer_id, item_ref, reason, detail, failed, "
                    "category, blended, expected_margin, expected_margin_total, confidence, "
                    "rank_score, dropped_at FROM dropped_offers "
                    "WHERE dropped_at >= %s AND dropped_at < %s ORDER BY id",
                    (window.start, window.end),
                )
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return [
            DroppedOffer.model_validate(
                {
                    "run_id": r[0],
                    "source": r[1],
                    "stage": r[2],
                    "offer_id": r[3],
                    "item_ref": r[4],
                    "reason": r[5],
                    "detail": r[6],
                    "failed": tuple(r[7]) if r[7] else None,
                    "category": r[8],
                    "blended": r[9],
                    "expected_margin": r[10],
                    "expected_margin_total": r[11],
                    "confidence": r[12],
                    "rank_score": r[13],
                    "dropped_at": r[14],
                }
            )
            for r in rows
        ]

    async def unapproved_gated_actions(self) -> int:
        """SPEC-04 C5 anti-join: draft POs and confirmations with no approve/edit decision."""
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*) FROM ("
                    "SELECT p.offer_id FROM draft_po p LEFT JOIN decisions d "
                    "ON d.offer_id = p.offer_id AND d.action IN ('approve', 'edit') "
                    "WHERE d.offer_id IS NULL "
                    "UNION ALL SELECT l.offer_id FROM approval_log l LEFT JOIN decisions d "
                    "ON d.offer_id = l.offer_id AND d.action IN ('approve', 'edit') "
                    "WHERE l.event = 'confirmation_posted' AND d.offer_id IS NULL) AS orphans"
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return int(row[0]) if row else 0

    # ----- append-only records ----------------------------------------------------------------

    async def append_activation(self, record: ActivationRecord) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO stacker_activations (activated_at, from_version, to_version, "
                    "kind, actor, reason) VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        record.activated_at,
                        record.from_version,
                        record.to_version,
                        record.kind,
                        record.actor,
                        record.reason,
                    ),
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None

    async def latest_activation(self) -> ActivationRecord | None:
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT activated_at, from_version, to_version, kind, actor, reason "
                    "FROM stacker_activations ORDER BY activated_at DESC, id DESC LIMIT 1"
                )
                row = await cur.fetchone()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        if row is None:
            return None
        return ActivationRecord(
            activated_at=row[0],
            from_version=row[1],
            to_version=row[2],
            kind=row[3],
            actor=row[4],
            reason=row[5],
        )

    async def append_eval_run(self, row: EvalRun) -> None:
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO eval_runs (eval_id, started_at, provider, models, "
                    "specialist_provider, stacker_version, set_hashes, window_start, window_end, "
                    "metrics, gates, exit_code, cost_usd, complete) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        row.eval_id,
                        row.started_at,
                        row.provider,
                        Jsonb(row.models),
                        row.specialist_provider,
                        row.stacker_version,
                        Jsonb(row.set_hashes),
                        row.window.start,
                        row.window.end,
                        Jsonb(row.metrics),
                        Jsonb(row.gates),
                        row.exit_code,
                        row.cost_usd,
                        row.complete,
                    ),
                )
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None

    async def offer_titles(self, offer_ids: Sequence[str]) -> dict[str, str]:
        ids = list(offer_ids)
        if not ids:
            return {}
        try:
            async with self._pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT offer_id, title FROM offers WHERE offer_id = ANY(%s)", (ids,)
                )
                rows = await cur.fetchall()
        except psycopg.OperationalError:
            raise StoreUnavailable("learning") from None
        return {r[0]: r[1] for r in rows}
