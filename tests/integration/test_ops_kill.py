"""T7 (integration): a kill engaged in one process is seen by a guard in another."""

import importlib.util
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.fakes import fixed_clock
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool

_PATH = Path(__file__).resolve().parents[1] / "unit" / "ops" / "_support.py"
_SPEC = importlib.util.spec_from_file_location("ops_support_kill", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
support = importlib.util.module_from_spec(_SPEC)
sys.modules["ops_support_kill"] = support
_SPEC.loader.exec_module(support)

PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]
ONLY = ["001_core", "004_ops"]


@pytest.mark.integration
async def test_s05_ac11_kill_seen_by_other_process(postgres_database: PostgresFactory) -> None:
    async with postgres_database(only=ONLY) as url:
        pool_a = await open_pool(url, name="operator")
        pool_b = await open_pool(url, name="worker")
        try:
            operator, worker = PostgresOpsState(pool_a), PostgresOpsState(pool_b)

            async def scout(state: Any, ctx: Any) -> Any:
                # The operator engages the switch from another process while the run is alive.
                await operator.set_kill(
                    "source", support.SOURCE, True, "os:op", "drill", support.T0
                )
                return {"offers": [], "usage": support.m.UsageTotals()}

            clock = fixed_clock(support.T0)
            async with open_checkpointer(url) as saver:
                h = support.build_harness(
                    ops_state=worker,
                    alerts=OpsAlerts(worker, now=clock, poster=None, channel=None),
                    saver=saver,
                    clock=clock,
                    bodies={"scout": scout},
                    policy_values={"expire_sweep_s": 0},
                    script=support.Script(approvals=False),
                )
                run_id = await h.start()
                await h.invoke(run_id)
                snapshot = await h.state(run_id)
                assert snapshot.values["stop_reason"] == "killed_source"
                assert h.recorder.counts["dedup"] == 0
                run = await worker.get_run(run_id)
                assert run is not None and (run.status, run.stop_reason) == (
                    "stopped",
                    "killed_source",
                )
                async with pool_a.connection() as conn:
                    rows = await (
                        await conn.execute("SELECT alert_key, kind FROM alerts")
                    ).fetchall()
                    history = await (
                        await conn.execute("SELECT scope, source, set_by FROM kill_switch_history")
                    ).fetchall()
            assert rows == [(f"kill:{run_id}", "kill")]
            assert history == [("source", support.SOURCE, "os:op")]
        finally:
            await pool_a.close()
            await pool_b.close()
