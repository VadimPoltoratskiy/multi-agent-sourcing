"""T8 (integration): single flight across processes and a SIGKILLed worker resumed from Postgres."""

import asyncio
import importlib.util
import os
import signal
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.fakes import fixed_clock
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.schedule import build_scheduler
from relay_sourcing.config import WorkerSettings

ROOT = Path(__file__).resolve().parents[2]
_PATH = ROOT / "tests" / "unit" / "ops" / "_support.py"
_SPEC = importlib.util.spec_from_file_location("ops_support_schedule", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
support = importlib.util.module_from_spec(_SPEC)
sys.modules["ops_support_schedule"] = support
_SPEC.loader.exec_module(support)

PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]
ONLY = ["001_core", "004_ops"]
SOURCES = (support.SOURCE, support.OTHER)


async def no_sleep(seconds: float) -> None:
    return None


async def no_spawn(*args: Any) -> Any:
    raise AssertionError("no sweep in these tests")


def scheduler(h: Any) -> Any:
    settings = WorkerSettings(_env_file=None)
    return build_scheduler(
        h.runtime(settings), settings, clock=h.clock, sleep=no_sleep, spawner=no_spawn
    )


@pytest.mark.integration
async def test_s05_ac4_single_flight_across_processes(postgres_database: PostgresFactory) -> None:
    async with postgres_database(only=ONLY) as url:
        pool_a = await open_pool(url, name="proc-a")
        pool_b = await open_pool(url, name="proc-b")
        try:
            state_a, state_b = PostgresOpsState(pool_a), PostgresOpsState(pool_b)
            entered: list[str] = []
            release = asyncio.Event()

            async def gate(ctx: Any) -> None:
                entered.append(ctx.source)
                await release.wait()

            def harness(state: PostgresOpsState, offset: int, script: Any) -> Any:
                clock = fixed_clock(support.T0 + timedelta(seconds=offset))
                return support.build_harness(
                    ops_state=state,
                    alerts=OpsAlerts(state, now=clock, poster=None, channel=None),
                    clock=clock,
                    policy_values={"expire_sweep_s": 0},
                    script=script,
                )

            first = harness(state_a, 0, support.Script(gates={"scout": gate}))
            second = harness(state_b, 1, support.Script())
            sched_a, sched_b = scheduler(first), scheduler(second)
            await sched_a.tick()
            for _ in range(500):
                if len(entered) == len(SOURCES):
                    break
                await asyncio.sleep(0.01)
            assert sorted(entered) == sorted(SOURCES)  # process A is mid-run on both sources
            await sched_b.once()  # process B fires the same sources: both are refused
            release.set()
            await sched_a.drain()
            async with pool_a.connection() as conn:
                rows = await (
                    await conn.execute(
                        "SELECT source, status, skip_reason FROM runs ORDER BY source, started_at"
                    )
                ).fetchall()
            for source in SOURCES:
                mine = [(r[1], r[2]) for r in rows if r[0] == source]
                assert len(mine) == 2
                assert mine[0][0] in ("completed", "awaiting_approval")  # the one real run
                assert mine[1] == ("skipped", "overlap")  # the other instance records overlap
            assert sum(1 for r in rows if r[1] != "skipped") == 2
        finally:
            await pool_a.close()
            await pool_b.close()


# The child runs one source on the Postgres saver, blocks inside `value` and is SIGKILLed.
HARNESS = r"""
import asyncio, importlib.util, sys

spec = importlib.util.spec_from_file_location("ops_support_child", sys.argv[1])
support = importlib.util.module_from_spec(spec)
sys.modules["ops_support_child"] = support
spec.loader.exec_module(support)
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.run import run_source

url, counts = sys.argv[2], sys.argv[3]


class FileRecorder(support.Recorder):
    def hit(self, node):
        super().hit(node)
        with open(counts, "a") as handle:
            handle.write(node + "\n")


async def main():
    pool = await open_pool(url, name="child")
    async with open_checkpointer(url) as saver:
        async def value(state, ctx):
            FileRecorder.hit(recorder, "value")
            print("BLOCKED", flush=True)
            await asyncio.sleep(3600)

        recorder = FileRecorder()
        h = support.build_harness(
            ops_state=PostgresOpsState(pool),
            saver=saver,
            recorder=recorder,
            bodies={"value": value},
            policy_values={"expire_sweep_s": 0},
            script=support.Script(approvals=False, node_usage={"scout": support.usage(tokens=10)}),
        )
        await run_source(
            h.runtime(), support.SOURCE, breaker_policy=support.BREAKER, origin="child"
        )

asyncio.run(main())
"""


@pytest.mark.integration
async def test_s05_ac19_kill_worker_and_resume_postgres(
    postgres_database: PostgresFactory, tmp_path: Path
) -> None:
    counts = tmp_path / "counts.txt"
    async with postgres_database(only=ONLY) as url:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            HARNESS,
            str(_PATH),
            url,
            str(counts),
            stdout=asyncio.subprocess.PIPE,
            cwd=ROOT,
            env={**os.environ, "RELAY_ENV_FILE": ""},
        )
        try:
            assert child.stdout is not None
            line = await asyncio.wait_for(child.stdout.readline(), 60)
            assert line.strip() == b"BLOCKED"
            child.send_signal(signal.SIGKILL)
            await child.wait()
        finally:
            if child.returncode is None:
                child.kill()
        assert child.returncode == -signal.SIGKILL
        pool = await open_pool(url, name="parent")
        try:
            state = PostgresOpsState(pool)
            (orphan,) = await state.list_resumable()  # the status stays `running`
            assert orphan.status == "running" and orphan.resume_attempts == 0
            async with open_checkpointer(url) as saver:
                clock = fixed_clock(support.T0)
                recorder = _file_recorder(counts)
                h = support.build_harness(
                    ops_state=state,
                    alerts=OpsAlerts(state, now=clock, poster=None, channel=None),
                    saver=saver,
                    recorder=recorder,
                    clock=clock,
                    policy_values={"expire_sweep_s": 0},
                    sources={
                        support.SOURCE: support.build_harness().policies.trigger.sources[
                            support.SOURCE
                        ]
                    },
                    script=support.Script(
                        approvals=False, node_usage={"scout": support.usage(tokens=10)}
                    ),
                )
                sched = scheduler(h)
                sched._next_fire[support.SOURCE] = support.T0 + timedelta(days=1)  # type: ignore[attr-defined]
                for _ in range(30):  # the server frees the dead worker's locks promptly
                    await sched.tick()
                    await sched.drain()
                    run = await state.get_run(orphan.run_id)
                    if run is not None and run.status != "running":
                        break
                    sched._next_scan = None  # type: ignore[attr-defined]
                    await asyncio.sleep(0.2)
                run = await state.get_run(orphan.run_id)
                assert run is not None and run.status == "completed" and run.resume_attempts == 1
                done = counts.read_text().split()
                for node in ("scout", "dedup", "normalise"):
                    assert done.count(node) == 1, node  # completed nodes never re-ran
                assert done.count("value") == 2  # the killed attempt and the resumed one
                snapshot = await h.state(orphan.run_id)
                assert snapshot.values["usage"].input_tokens == 10  # not doubled
                assert (await state.usage_totals(orphan.run_id)).input_tokens == 0
        finally:
            await pool.close()


def _file_recorder(path: Path) -> Any:
    class FileRecorder(support.Recorder):
        def hit(self, node: str) -> None:
            super().hit(node)
            with path.open("a") as handle:
                handle.write(node + "\n")

    return FileRecorder()
