"""S00-AC-4: kill a worker mid-graph on Postgres and resume on the same thread (ADR-014 gate)."""

import asyncio
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.graph import guard
from relay_sourcing.graph.build import build_graph, pending_interrupts, run_config, run_graph

pytestmark = pytest.mark.integration

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUN_ID = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"


def _install_counter(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    original = guard.wrap

    def counting(node: Any, body: Any, deps: Any, policy: Any) -> Any:
        wrapped = original(node, body, deps, policy)

        async def run(state: Any) -> Any:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{node}\n")
            return await wrapped(state)

        return run

    monkeypatch.setattr(guard, "wrap", counting)


async def test_s00_ac4_kill_and_resume_mid_graph_postgres(
    pg_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counter = tmp_path / "counter.txt"
    worker_env = {k: v for k, v in os.environ.items() if not k.startswith("RELAY_")}
    worker_env["RELAY_ENV_FILE"] = ""
    for key, value in (("RELAY_NOW", "2026-12-17T09:00:00.000000Z"), ("RELAY_SEED", "7")):
        worker_env[key] = value
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(HERE / "_crash_worker.py"), pg_db, RUN_ID, str(counter)],
        cwd=ROOT,
        env=worker_env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 137, result.stderr[-2000:]
    executed = Counter(counter.read_text().split())
    assert executed == {"trigger": 1, "scout": 1, "dedup": 1, "normalise": 1, "value": 1}
    # A new pool, saver and graph on the same thread: `ainvoke(None)` continues from the checkpoint.
    _install_counter(monkeypatch, counter)
    policy = PolicySettings(_env_file=None)
    app_pool = await open_pool(pg_db, name="resume")
    try:
        async with open_checkpointer(pg_db) as saver:
            deps = fake_graph_deps(policy=policy, offers=PostgresOfferStore(app_pool))
            graph = build_graph(deps, fake_graph_policies(policy), checkpointer=saver)
            config = run_config(RUN_ID, recursion_limit=60)
            before = await graph.aget_state(config)
            assert before.next == ("value",)  # the crash left the run at `value`
            output = await run_graph(graph, None, config)
            opportunities = output.value["opportunities"]
            assert len(opportunities) >= 2 and len(output.interrupts) == len(opportunities)
            assert set(pending_interrupts(await graph.aget_state(config))) == {
                o.offer.offer_id for o in opportunities
            }
        executed = Counter(counter.read_text().split())
        assert executed["trigger"] == executed["scout"] == executed["dedup"] == 1
        assert executed["normalise"] == 1 and executed["value"] == 2
        assert executed["approval"] == len(opportunities)
        async with app_pool.connection() as conn:
            cur = await conn.execute("SELECT count(*), count(DISTINCT offer_id) FROM offers")
            row = await cur.fetchone()
        assert row is not None and row[0] == row[1] == len(output.value["new_offer_ids"])
    finally:
        await app_pool.close()
