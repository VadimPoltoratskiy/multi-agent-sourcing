"""Postgres `OpsState` (A7, SPEC-05): breakers, kill switch, run rows, leases, ledgers, alerts.

SQL is parameterised only (SEC-SQL). Connection failures leave as `StoreUnavailable("ops_state")`
without the driver message (it can echo the DSN). `report_rows` and `run_usage` only SELECT, so
the read-only `relay_learn` role can call them.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

import psycopg
import psycopg_pool
from psycopg import AsyncConnection
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from relay_sourcing.domain import models as m

_DRIVER_ERRORS = (psycopg.OperationalError, psycopg_pool.PoolClosed, psycopg_pool.PoolTimeout)
_TRANSITIONS: dict[str, frozenset[str]] = {
    "running": frozenset({"awaiting_approval", "completed", "stopped", "failed", "running"}),
    "awaiting_approval": frozenset({"completed", "stopped"}),
}
_TERMINAL = frozenset({"completed", "stopped", "failed", "skipped"})

Pool = AsyncConnectionPool[AsyncConnection[Any]]


def _run(row: tuple[Any, ...]) -> m.RunRecord:
    return m.RunRecord(
        run_id=row[0],
        source=row[1],
        status=row[2],
        stop_reason=row[3],
        skip_reason=row[4],
        failure_reason=row[5],
        trial=row[6],
        resume_attempts=row[7],
        started_at=row[8],
        ended_at=row[9],
        totals=m.RunTotals.model_validate(row[10] or {}),
    )


def _breaker(row: tuple[Any, ...]) -> m.BreakerState:
    return m.BreakerState(
        source=row[0],
        state=row[1],
        consecutive_failures=row[2],
        opened_at=row[3],
        cooldown_until=row[4],
        last_run_id=row[5],
        version=row[6],
    )


def _kill(row: tuple[Any, ...]) -> m.KillSwitch:
    return m.KillSwitch(
        scope=row[0], source=row[1], engaged=row[2], reason=row[3], set_by=row[4], set_at=row[5]
    )


def _alert(row: tuple[Any, ...]) -> m.AlertRecord:
    return m.AlertRecord(
        alert_key=row[0],
        kind=row[1],
        run_id=row[2],
        source=row[3],
        detail=row[4],
        raised_at=row[5],
        delivered=tuple(row[6]),
    )


def _ledger(row: tuple[Any, ...]) -> m.NodeExecution:
    return m.NodeExecution(
        run_id=row[0],
        source=row[1],
        node=row[2],
        step=row[3],
        attempt=row[4],
        started_at=row[5],
        latency_ms=row[6],
        input_tokens=row[7],
        output_tokens=row[8],
        cost_usd=row[9],
        model=row[10],
        outcome=row[11],
    )


class PostgresOpsState:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    # -- plumbing ------------------------------------------------------------------------

    @asynccontextmanager
    async def _conn(self) -> AsyncIterator[AsyncConnection[Any]]:
        try:
            async with self._pool.connection() as conn:
                yield conn
        except _DRIVER_ERRORS:
            raise m.StoreUnavailable("ops_state") from None

    @staticmethod
    async def _all(
        conn: AsyncConnection[Any], sql: str, params: tuple[Any, ...] = ()
    ) -> list[tuple[Any, ...]]:
        async with conn.cursor(row_factory=tuple_row) as cur:
            await cur.execute(sql, params)
            return list(await cur.fetchall())

    @staticmethod
    async def _one(
        conn: AsyncConnection[Any], sql: str, params: tuple[Any, ...] = ()
    ) -> tuple[Any, ...] | None:
        async with conn.cursor(row_factory=tuple_row) as cur:
            await cur.execute(sql, params)
            return await cur.fetchone()

    # -- kill switch -----------------------------------------------------------------------

    async def kill_state(self, source: str) -> m.KillState:
        async with self._conn() as conn:
            rows = await self._all(
                conn,
                "SELECT scope, source, engaged, reason, set_by, set_at FROM kill_switch "
                "WHERE scope = 'global' OR (scope = 'source' AND source = %s)",
                (source,),
            )
        switches = [_kill(row) for row in rows]
        glob = next((s for s in switches if s.scope == "global"), None)
        src = next((s for s in switches if s.scope == "source"), None)
        return m.KillState(
            global_on=bool(glob and glob.engaged),
            source_on=bool(src and src.engaged),
            global_switch=glob,
            source_switch=src,
        )

    async def set_kill(
        self,
        scope: Literal["global", "source"],
        source: str | None,
        engaged: bool,
        set_by: str,
        reason: str | None,
        at: datetime,
    ) -> m.KillSwitch:
        switch = m.KillSwitch(
            scope=scope, source=source, engaged=engaged, reason=reason, set_by=set_by, set_at=at
        )
        params = (scope, source, engaged, reason, set_by, at)
        async with self._conn() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO kill_switch (scope, source, engaged, reason, set_by, set_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (scope, (coalesce(source, ''))) DO UPDATE SET "
                "engaged = EXCLUDED.engaged, reason = EXCLUDED.reason, "
                "set_by = EXCLUDED.set_by, set_at = EXCLUDED.set_at",
                params,
            )
            await conn.execute(
                "INSERT INTO kill_switch_history (scope, source, engaged, reason, set_by, set_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                params,
            )
        return switch

    async def list_kill_switches(self) -> list[m.KillSwitch]:
        async with self._conn() as conn:
            rows = await self._all(
                conn,
                "SELECT scope, source, engaged, reason, set_by, set_at FROM kill_switch "
                "ORDER BY scope, source NULLS FIRST",
            )
        return [_kill(row) for row in rows]

    # -- breakers --------------------------------------------------------------------------

    async def get_breaker(self, source: str) -> m.BreakerState:
        async with self._conn() as conn:
            row = await self._one(
                conn,
                "SELECT source, state, consecutive_failures, opened_at, cooldown_until, "
                "last_run_id, version FROM source_breakers WHERE source = %s",
                (source,),
            )
            if row is None:
                await conn.execute(
                    "INSERT INTO source_breakers (source, state, consecutive_failures, version) "
                    "VALUES (%s, 'closed', 0, 0) ON CONFLICT (source) DO NOTHING",
                    (source,),
                )
                row = await self._one(
                    conn,
                    "SELECT source, state, consecutive_failures, opened_at, cooldown_until, "
                    "last_run_id, version FROM source_breakers WHERE source = %s",
                    (source,),
                )
        assert row is not None  # noqa: S101 - inserted or already present
        return _breaker(row)

    async def list_breakers(self) -> list[m.BreakerState]:
        async with self._conn() as conn:
            rows = await self._all(
                conn,
                "SELECT source, state, consecutive_failures, opened_at, cooldown_until, "
                "last_run_id, version FROM source_breakers ORDER BY source",
            )
        return [_breaker(row) for row in rows]

    async def cas_breaker(self, source: str, expected_version: int, new: m.BreakerState) -> bool:
        async with self._conn() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO source_breakers (source, state, consecutive_failures, version) "
                "VALUES (%s, 'closed', 0, 0) ON CONFLICT (source) DO NOTHING",
                (source,),
            )
            cur = await conn.execute(
                "UPDATE source_breakers SET state = %s, consecutive_failures = %s, "
                "opened_at = %s, cooldown_until = %s, last_run_id = %s, version = %s "
                "WHERE source = %s AND version = %s",
                (
                    new.state,
                    new.consecutive_failures,
                    new.opened_at,
                    new.cooldown_until,
                    new.last_run_id,
                    expected_version + 1,
                    source,
                    expected_version,
                ),
            )
            return cur.rowcount == 1

    async def record_breaker_outcome(
        self, run_id: str, source: str, outcome: m.BreakerOutcome, at: datetime
    ) -> bool:
        async with self._conn() as conn:
            row = await self._one(
                conn,
                "INSERT INTO breaker_outcomes (run_id, source, outcome, at) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
                (run_id, source, outcome, at),
            )
        return row is not None

    # -- runs ------------------------------------------------------------------------------

    async def mark_run(
        self,
        run_id: str,
        status: m.RunStatus,
        *,
        at: datetime,
        source: str | None = None,
        stop_reason: m.StopReason | None = None,
        skip_reason: m.SkipReason | None = None,
        failure_reason: m.FailureReason | None = None,
        trial: bool = False,
        totals: m.RunTotals | None = None,
    ) -> bool:
        async with self._conn() as conn, conn.transaction():
            row = await self._one(
                conn, "SELECT status FROM runs WHERE run_id = %s FOR UPDATE", (run_id,)
            )
            if row is None:
                if status not in ("running", "skipped"):
                    return False
                from relay_sourcing.domain.ids import parse_run_id

                inserted = await self._one(
                    conn,
                    "INSERT INTO runs (run_id, source, status, stop_reason, skip_reason, "
                    "failure_reason, trial, started_at, ended_at, totals, updated_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
                    (
                        run_id,
                        source or parse_run_id(run_id)[0],
                        status,
                        stop_reason,
                        skip_reason,
                        failure_reason,
                        trial,
                        at,
                        at if status == "skipped" else None,
                        Jsonb((totals or m.RunTotals()).model_dump(mode="json")),
                        at,
                    ),
                )
                return inserted is not None
            if status not in _TRANSITIONS.get(row[0], frozenset()):
                return False
            await conn.execute(
                "UPDATE runs SET status = %s, stop_reason = coalesce(%s, stop_reason), "
                "failure_reason = coalesce(%s, failure_reason), ended_at = %s, "
                "totals = coalesce(%s, totals), updated_at = %s WHERE run_id = %s",
                (
                    status,
                    stop_reason,
                    failure_reason,
                    at if status in _TERMINAL else None,
                    None if totals is None else Jsonb(totals.model_dump(mode="json")),
                    at,
                    run_id,
                ),
            )
            return True

    async def get_run(self, run_id: str) -> m.RunRecord | None:
        async with self._conn() as conn:
            row = await self._one(
                conn,
                "SELECT run_id, source, status, stop_reason, skip_reason, failure_reason, trial, "
                "resume_attempts, started_at, ended_at, totals FROM runs WHERE run_id = %s",
                (run_id,),
            )
        return None if row is None else _run(row)

    async def list_resumable(self) -> list[m.RunRecord]:
        async with self._conn() as conn:
            rows = await self._all(
                conn,
                "SELECT run_id, source, status, stop_reason, skip_reason, failure_reason, trial, "
                "resume_attempts, started_at, ended_at, totals FROM runs "
                "WHERE status = 'running' AND stop_reason IS NULL ORDER BY started_at, run_id",
            )
        return [_run(row) for row in rows]

    async def bump_resume_attempts(self, run_id: str) -> int:
        async with self._conn() as conn:
            row = await self._one(
                conn,
                "UPDATE runs SET resume_attempts = resume_attempts + 1 WHERE run_id = %s "
                "RETURNING resume_attempts",
                (run_id,),
            )
        if row is None:
            raise KeyError(run_id)
        return int(row[0])

    # -- leases (session advisory locks, one dedicated connection per lease) ---------------

    def source_lease(self, source: str) -> AbstractAsyncContextManager[bool]:
        return self._lease(f"source:{source}")

    def run_lease(self, run_id: str) -> AbstractAsyncContextManager[bool]:
        return self._lease(run_id)

    @asynccontextmanager
    async def _lease(self, key: str) -> AsyncIterator[bool]:
        try:
            conn = await self._pool.getconn()
        except _DRIVER_ERRORS:
            raise m.StoreUnavailable("ops_state") from None
        previous = conn.autocommit
        got = False
        try:
            try:
                await conn.set_autocommit(True)
                row = await self._one(
                    conn, "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (key,)
                )
                got = bool(row and row[0])
            except _DRIVER_ERRORS:
                raise m.StoreUnavailable("ops_state") from None
            yield got
        finally:
            try:
                if got:
                    await conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (key,))
                if not conn.closed:
                    await conn.set_autocommit(previous)
            except psycopg.Error:
                pass
            await self._pool.putconn(conn)

    # -- ledgers ---------------------------------------------------------------------------

    async def record_node_execution(self, row: m.NodeExecution) -> None:
        async with self._conn() as conn:
            await conn.execute(
                "INSERT INTO run_budgets (run_id, source, node, step, attempt, started_at, "
                "latency_ms, input_tokens, output_tokens, cost_usd, model, outcome) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    row.run_id,
                    row.source,
                    row.node,
                    row.step,
                    row.attempt,
                    row.started_at,
                    row.latency_ms,
                    row.input_tokens,
                    row.output_tokens,
                    row.cost_usd,
                    row.model,
                    row.outcome,
                ),
            )

    async def record_model_usage(self, row: m.ModelUsageRow) -> bool:
        async with self._conn() as conn:
            inserted = await self._one(
                conn,
                "INSERT INTO model_usage (call_id, run_id, source, node, attempt, model, "
                "input_tokens, output_tokens, cost_usd, refused, at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (call_id) DO NOTHING RETURNING call_id",
                (
                    row.call_id,
                    row.run_id,
                    row.source,
                    row.node,
                    row.attempt,
                    row.model,
                    row.input_tokens,
                    row.output_tokens,
                    row.cost_usd,
                    row.refused,
                    row.at,
                ),
            )
        return inserted is not None

    async def usage_totals(self, run_id: str) -> m.UsageTotals:
        async with self._conn() as conn:
            total = await self._one(
                conn,
                "SELECT coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), "
                "coalesce(sum(cost_usd), 0) FROM model_usage WHERE run_id = %s",
                (run_id,),
            )
            refused = await self._one(
                conn,
                "SELECT refused FROM model_usage WHERE run_id = %s AND refused IS NOT NULL "
                "ORDER BY at, call_id LIMIT 1",
                (run_id,),
            )
            models = await self._all(
                conn,
                "SELECT model, count(*) FROM model_usage WHERE run_id = %s AND refused IS NULL "
                "GROUP BY model",
                (run_id,),
            )
        assert total is not None  # noqa: S101 - an aggregate always returns one row
        return m.UsageTotals(
            input_tokens=int(total[0]),
            output_tokens=int(total[1]),
            cost_usd=Decimal(total[2]),
            refused=None if refused is None else refused[0],
            models={str(name): int(count) for name, count in models},
        )

    # -- alerts ----------------------------------------------------------------------------

    async def record_alert(self, rec: m.AlertRecord) -> bool:
        async with self._conn() as conn:
            row = await self._one(
                conn,
                "INSERT INTO alerts (alert_key, kind, run_id, source, detail, raised_at, "
                "delivered) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (alert_key) DO NOTHING RETURNING alert_key",
                (
                    rec.alert_key,
                    rec.kind,
                    rec.run_id,
                    rec.source,
                    Jsonb(rec.detail),
                    rec.raised_at,
                    list(rec.delivered),
                ),
            )
        return row is not None

    async def mark_alert_delivered(self, key: str, channel: m.AlertChannel) -> None:
        async with self._conn() as conn:
            await conn.execute(
                "UPDATE alerts SET delivered = array_append(delivered, %s) "
                "WHERE alert_key = %s AND NOT (%s = ANY(delivered))",
                (channel, key, channel),
            )

    # -- report (read-only: no lazy inserts, no locks) -------------------------------------

    async def report_rows(self, since: datetime, until: datetime) -> m.OpsReportRows:
        async with self._conn() as conn:
            run_rows = await self._all(
                conn,
                "SELECT run_id, source, status, stop_reason, skip_reason, failure_reason, trial, "
                "resume_attempts, started_at, ended_at, totals FROM runs "
                "WHERE started_at >= %s AND started_at < %s "
                "ORDER BY started_at, run_id",
                (since, until),
            )
            runs = tuple(_run(row) for row in run_rows)
            run_ids = [run.run_id for run in runs]
            first_seen = await self._all(
                conn,
                "SELECT source, count(*) FROM offers "
                "WHERE first_seen_at >= %s AND first_seen_at < %s GROUP BY source",
                (since, until),
            )
            per_run = {run_id: 0 for run_id in run_ids}
            for run_id, count in await self._all(
                conn,
                "SELECT run_id, count(*) FROM opportunities WHERE run_id = ANY(%s) GROUP BY run_id",
                (run_ids,),
            ):
                per_run[run_id] = int(count)
            costs = {run_id: Decimal(0) for run_id in run_ids}
            for run_id, cost in await self._all(
                conn,
                "SELECT run_id, sum(cost_usd) FROM model_usage WHERE run_id = ANY(%s) "
                "GROUP BY run_id",
                (run_ids,),
            ):
                costs[run_id] = Decimal(cost)
            available = await self._one(conn, "SELECT to_regclass('public.decisions') IS NOT NULL")
            decisions_available = bool(available and available[0])
            facts: list[m.DecisionFact] = []
            if decisions_available:
                for offer_id, run_id, action, via, decided_at in await self._all(
                    conn,
                    "SELECT d.offer_id, o.run_id, d.action, d.via, d.decided_at "
                    "FROM decisions d JOIN opportunities o ON o.offer_id = d.offer_id "
                    "WHERE (d.decided_at >= %s AND d.decided_at < %s) OR o.run_id = ANY(%s) "
                    "ORDER BY d.decided_at, d.offer_id",
                    (since, until, run_ids),
                ):
                    facts.append(
                        m.DecisionFact(
                            offer_id=offer_id,
                            run_id=run_id,
                            action=action,
                            via=via,
                            decided_at=decided_at,
                        )
                    )
            node_rows = await self._all(
                conn,
                "SELECT run_id, source, node, step, attempt, started_at, latency_ms, "
                "input_tokens, output_tokens, cost_usd, model, outcome FROM run_budgets "
                "WHERE started_at >= %s AND started_at < %s ORDER BY id",
                (since, until),
            )
            alert_rows = await self._all(
                conn,
                "SELECT alert_key, kind, run_id, source, detail, raised_at, delivered FROM alerts "
                "WHERE kind = 'breaker' "
                "AND raised_at >= %s AND raised_at < %s ORDER BY raised_at, alert_key",
                (since, until),
            )
            breaker_rows = await self._all(
                conn,
                "SELECT source, state, consecutive_failures, opened_at, cooldown_until, "
                "last_run_id, version FROM source_breakers ORDER BY source",
            )
        return m.OpsReportRows(
            since=since,
            until=until,
            runs=runs,
            offers_first_seen={str(source): int(count) for source, count in first_seen},
            opportunities_per_run=per_run,
            decisions_available=decisions_available,
            decisions=tuple(facts),
            run_costs=costs,
            node_rows=tuple(_ledger(row) for row in node_rows),
            breaker_alerts=tuple(_alert(row) for row in alert_rows),
            breakers=tuple(_breaker(row) for row in breaker_rows),
        )

    async def run_usage(self, window: m.Window) -> list[m.RunUsage]:
        async with self._conn() as conn:
            rows = await self._all(
                conn,
                "SELECT r.run_id, r.source, coalesce(sum(u.input_tokens), 0), "
                "coalesce(sum(u.output_tokens), 0), coalesce(sum(u.cost_usd), 0), r.totals "
                "FROM runs r LEFT JOIN model_usage u ON u.run_id = r.run_id "
                "WHERE r.status <> 'skipped' AND r.started_at >= %s AND r.started_at < %s "
                "GROUP BY r.run_id, r.source, r.totals, r.started_at "
                "ORDER BY r.started_at, r.run_id",
                (window.start, window.end),
            )
        return [
            m.RunUsage(
                run_id=run_id,
                source=source,
                input_tokens=int(tokens_in),
                output_tokens=int(tokens_out),
                cost_usd=Decimal(cost),
                steps=int((totals or {}).get("steps", 0)),
            )
            for run_id, source, tokens_in, tokens_out, cost, totals in rows
        ]
