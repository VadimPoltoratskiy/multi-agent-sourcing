"""T7 (integration): a budget stop keeps the Postgres checkpoint and records one alert row."""

import importlib.util
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from pathlib import Path

import pytest

from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.fakes import fixed_clock
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool

_PATH = Path(__file__).resolve().parents[1] / "unit" / "ops" / "_support.py"
_SPEC = importlib.util.spec_from_file_location("ops_support_checkpoint", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
support = importlib.util.module_from_spec(_SPEC)
sys.modules["ops_support_checkpoint"] = support
_SPEC.loader.exec_module(support)

PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]
ONLY = ["001_core", "004_ops"]


@pytest.mark.integration
async def test_ac13_stop_keeps_postgres_checkpoint(postgres_database: PostgresFactory) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="ops")
        try:
            async with open_checkpointer(url) as saver:
                state = PostgresOpsState(pool)
                clock = fixed_clock(support.T0)
                h = support.build_harness(
                    ops_state=state,
                    alerts=OpsAlerts(state, now=clock, poster=None, channel=None),
                    saver=saver,
                    clock=clock,
                    policy_values={"run_max_cost_usd": "0.5", "expire_sweep_s": 0},
                    script=support.Script(
                        node_usage={"scout": support.usage(tokens=40, cost="0.60")}
                    ),
                )
                run_id = await h.start()
                await h.invoke(run_id)
                snapshot = await h.state(run_id)
                assert snapshot.values["stop_reason"] == "budget_cost" and snapshot.next == ()
                assert len(snapshot.values["offers"]) == 2  # completed work is in the checkpoint
                run = await state.get_run(run_id)
                assert run is not None and (run.status, run.stop_reason) == (
                    "stopped",
                    "budget_cost",
                )
                assert run.totals.input_tokens == 40 and run.ended_at is not None
                async with pool.connection() as conn:
                    cur = await conn.execute(
                        "SELECT alert_key, kind, delivered, detail FROM alerts"
                    )
                    rows = await cur.fetchall()
                    ledger = await (
                        await conn.execute(
                            "SELECT node, outcome FROM run_budgets WHERE run_id = %s ORDER BY id",
                            (run_id,),
                        )
                    ).fetchall()
                assert [(r[0], r[1]) for r in rows] == [(f"budget:{run_id}", "budget")]
                assert rows[0][2] == ["log", "table"]
                assert rows[0][3]["stop_reason"] == "budget_cost" and rows[0][3]["node"] == "dedup"
                assert rows[0][3]["limit"] == {"cost_usd": "0.50", "max_tokens": 200000}
                assert ledger[-1] == ("dedup", "skipped_stop")
                assert Decimal(rows[0][3]["consumed"]["cost_usd"]) == Decimal("0.60")
                # A second pass over the finished run neither re-runs nodes nor re-alerts.
                await h.resume_none(run_id)
                async with pool.connection() as conn:
                    count = await (await conn.execute("SELECT count(*) FROM alerts")).fetchone()
                assert count == (1,)
        finally:
            await pool.close()
