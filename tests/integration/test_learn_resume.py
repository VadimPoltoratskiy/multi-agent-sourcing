"""P06-T2: learn re-run after a failed first attempt, on the Postgres checkpointer and store."""

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph.build import build_graph, default_recursion_limit, run_config, run_graph
from relay_sourcing.graph.deps import LearnDeps
from relay_sourcing.graph.nodes.learn import make_learn

_SPEC = importlib.util.spec_from_file_location(
    "learn_support_it", Path(__file__).resolve().parents[1] / "unit" / "learn" / "_support.py"
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration


class FlakyStore(PostgresLearningStore):
    """`record_run` raises `StoreUnavailable` a fixed number of times, then works."""

    def __init__(self, pool: Any, failures: int) -> None:
        super().__init__(pool)
        self.failures = failures
        self.attempts = 0

    async def record_run(self, learn_rows: Any, run_outcome: m.RunOutcome) -> None:
        self.attempts += 1
        if self.failures > 0:
            self.failures -= 1
            raise m.StoreUnavailable("learning")
        await super().record_run(learn_rows, run_outcome)


async def test_s06_ac3_crash_resume_pg(pg_saver: Any, pg_pool: Any) -> None:
    policy = PolicySettings(_env_file=None)
    opps = [sp.opportunity(n) for n in (1, 2)]
    decisions = [sp.decision(opps[0].offer.offer_id), sp.decision(opps[1].offer.offer_id, "reject")]
    for opp, dec in zip(opps, decisions, strict=True):
        await sp.seed_pg_pipeline(pg_pool, opp, dec)
    store = FlakyStore(pg_pool, failures=policy.node_max_attempts)  # exhausts the guard's attempts
    ids = [o.offer.offer_id for o in opps]

    async def scripted(update: dict[str, Any]) -> Any:
        async def body(state: Any, ctx: Any) -> dict[str, Any]:
            return update

        return body

    bodies: dict[str, Any] = {
        "scout": await scripted({"offers": [o.offer for o in opps]}),
        "dedup": await scripted({"new_offer_ids": ids}),
        "normalise": await scripted({}),
        "value": await scripted({}),
        "margin_risk": await scripted({"candidates": ids}),
        "critic": await scripted({}),
        "rank": await scripted({"opportunities": opps}),
        "approval": await scripted({"decisions": dict(zip(ids, decisions, strict=True))}),
        "learn": make_learn(LearnDeps(learning=store)),
    }
    backing = fakes.InMemoryBacking()
    deps = fake_graph_deps(backing=backing, policy=policy, now=lambda: sp.NOW, learning=store)
    graph = build_graph(deps, fake_graph_policies(policy), checkpointer=pg_saver, bodies=bodies)
    config = run_config(sp.RUN, recursion_limit=default_recursion_limit(40))
    await deps.guard.ops_state.mark_run(sp.RUN, "running", at=sp.NOW, source=sp.SOURCE)
    with pytest.raises(m.NodeAttemptsExhausted):
        await run_graph(graph, {"run_id": sp.RUN, "source": sp.SOURCE}, config)
    assert store.attempts == policy.node_max_attempts
    async with pg_pool.connection() as conn:
        cur = await conn.execute("SELECT count(*) FROM learn_rows")
        assert (await cur.fetchone())[0] == 0
    await graph.ainvoke(None, config, durability="sync", version="v2")  # the resume re-runs learn
    async with pg_pool.connection() as conn:
        rows = await (
            await conn.execute("SELECT offer_id FROM learn_rows ORDER BY offer_id")
        ).fetchall()
        outcomes = await (
            await conn.execute("SELECT run_id, route, surfaced FROM run_outcomes")
        ).fetchall()
    assert [r[0] for r in rows] == sorted(ids)
    assert outcomes == [(sp.RUN, "approvals", 2)]
    snapshot = await graph.aget_state(config)
    assert snapshot.next == ()
