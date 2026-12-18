"""S00-AC-5 and S00-AC-6: one interrupt per opportunity on one thread, on Postgres (ADR-014 gate).

If S00-AC-5 or S00-AC-6 fails, ADR-014's fallback (one child thread per opportunity) applies and
the implementer reports BLOCKED. These tests are never weakened.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph import guard
from relay_sourcing.graph.build import build_graph, pending_interrupts, run_config, run_graph

pytestmark = pytest.mark.integration

RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@dataclass
class Scenario:
    url: str
    backing: fakes.InMemoryBacking
    ops: fakes.SpyOpsClient
    deps: Any
    policies: Any
    executions: list[str]

    @property
    def config(self) -> dict[str, Any]:
        return run_config(RUN, recursion_limit=60)

    @asynccontextmanager
    async def graph(self) -> AsyncIterator[Any]:
        """A graph on a brand-new saver instance (its own pool): every call is a 'restart'."""
        async with open_checkpointer(self.url) as saver:
            yield build_graph(self.deps, self.policies, checkpointer=saver)

    async def start(self) -> tuple[Any, dict[str, str], list[str]]:
        async with self.graph() as graph:
            out = await run_graph(graph, {"run_id": RUN, "source": "feed:demo-deals"}, self.config)
        ids = {i.value["offer_id"]: i.id for i in out.interrupts}
        order = [o.offer.offer_id for o in out.value["opportunities"]]
        return out, ids, order

    async def decide(self, offer_id: str, action: str, **extra: Any) -> None:
        decision = m.Decision(
            offer_id=offer_id, buyer_id="system:demo", action=action, decided_at=NOW, via="demo",
            **extra,
        )  # fmt: skip
        recorded = await self.deps.approval.decisions.record_decision(decision)
        assert recorded.first

    async def resume(self, interrupt_id: str, offer_id: str) -> Any:
        async with self.graph() as graph:
            return await run_graph(graph, Command(resume={interrupt_id: offer_id}), self.config)

    async def pending(self) -> dict[str, str]:
        async with self.graph() as graph:
            return pending_interrupts(await graph.aget_state(self.config))


@pytest.fixture
def scenario(pg_db: str, monkeypatch: pytest.MonkeyPatch) -> Scenario:
    policy = PolicySettings(_env_file=None, shortlist_n=3, category_cap=2)
    backing = fakes.InMemoryBacking()
    deps = fake_graph_deps(backing=backing, policy=policy)
    executions: list[str] = []
    original = guard.wrap

    def counting(node: Any, body: Any, guard_deps: Any, guard_policy: Any) -> Any:
        wrapped = original(node, body, guard_deps, guard_policy)

        async def run(state: Any) -> Any:
            executions.append(node)
            return await wrapped(state)

        return run

    monkeypatch.setattr(guard, "wrap", counting)
    return Scenario(
        pg_db, backing, deps.approval.ops, deps, fake_graph_policies(policy), executions
    )  # type: ignore[arg-type]


async def test_s00_ac5_send_interrupts_resume_independently(scenario: Scenario) -> None:
    out, ids, order = await scenario.start()
    assert len(order) == 3 and len(ids) == 3
    assert all(set(i.value) == {"offer_id"} for i in out.interrupts)  # ids only, no card text
    a, b, c = order
    ops, backing = scenario.ops, scenario.backing
    assert sorted(ops.posted) == sorted(order)  # each card posted once
    assert scenario.executions.count("learn") == 0

    # Decision A is recorded and resumed on a fresh saver instance.
    await scenario.decide(a, "approve")
    resumed = await scenario.resume(ids[a], a)
    assert a in backing.draft_pos and a in backing.confirmations  # A's PO exists before B or C
    assert b not in backing.decisions and c not in backing.decisions
    assert b not in backing.draft_pos and c not in backing.draft_pos
    assert {i.id for i in resumed.interrupts} == {ids[b], ids[c]}  # the siblings are still pending
    assert await scenario.pending() == {b: ids[b], c: ids[c]}  # with unchanged interrupt ids
    assert scenario.executions.count("learn") == 0

    # B (reject) and C (edit, quantity 1), each on its own fresh saver instance.
    await scenario.decide(b, "reject", reason="too risky")
    after_b = await scenario.resume(ids[b], b)
    assert backing.cards[b].status == "rejected" and b not in backing.draft_pos
    assert {i.id for i in after_b.interrupts} == {ids[c]}
    assert scenario.executions.count("learn") == 0
    await scenario.decide(c, "edit", quantity=1)
    final = await scenario.resume(ids[c], c)
    assert backing.draft_pos[c].quantity == 1 and not final.interrupts
    assert scenario.executions.count("learn") == 1  # once, after the last branch
    assert set(final.value["decisions"]) == {a, b, c}
    assert {d.action for d in final.value["decisions"].values()} == {"approve", "reject", "edit"}
    # Re-executions of pending siblings answer reused=True: no second card per offer.
    assert sorted(ops.posted) == sorted(order)
    post_calls = [offer for method, offer in ops.calls if method == "post_approval_card"]
    assert len(post_calls) > 3 and set(post_calls) == set(order)
    assert len(backing.cards) == 3 and len(backing.confirmations) == 2  # A and C confirmed


async def test_s00_ac5_unknown_interrupt_id_is_noop(scenario: Scenario) -> None:
    _, ids, order = await scenario.start()
    before = dict(scenario.backing.draft_pos), dict(scenario.backing.decisions)
    unknown = "0" * 32
    async with scenario.graph() as graph:
        result = await run_graph(graph, Command(resume={unknown: order[0]}), scenario.config)
        # Nothing was consumed: every branch is still waiting on its original interrupt.
        assert {i.id for i in result.interrupts} == set(ids.values())
        assert pending_interrupts(await graph.aget_state(scenario.config)) == ids
    assert (dict(scenario.backing.draft_pos), dict(scenario.backing.decisions)) == before
    assert scenario.executions.count("learn") == 0


async def test_s00_ac5_duplicate_resume_is_noop(scenario: Scenario) -> None:
    _, ids, order = await scenario.start()
    a, b, c = order
    await scenario.decide(a, "approve")
    await scenario.resume(ids[a], a)
    pos_before, cards_before = dict(scenario.backing.draft_pos), dict(scenario.backing.cards)
    # The same interrupt id again (a late duplicate callback): not pending, so nothing happens.
    async with scenario.graph() as graph:
        again = await run_graph(graph, Command(resume={ids[a]: a}), scenario.config)
        assert {i.id for i in again.interrupts} == {ids[b], ids[c]}
        assert pending_interrupts(await graph.aget_state(scenario.config)) == {b: ids[b], c: ids[c]}
    assert dict(scenario.backing.draft_pos) == pos_before
    assert dict(scenario.backing.cards) == cards_before
    assert scenario.ops.posted.count(a) == 1 and len(scenario.backing.confirmations) == 1
    assert scenario.executions.count("learn") == 0


async def test_s00_ac6_failed_branch_rerun_only(scenario: Scenario) -> None:
    # The first card post for the third opportunity fails once, before its interrupt.
    # Decide which offer is "C" by running the same deterministic graph once on a scratch thread.
    policy = PolicySettings(_env_file=None, shortlist_n=3, category_cap=2)
    scratch = fake_graph_deps(policy=policy)
    scratch_graph = build_graph(scratch, fake_graph_policies(policy), checkpointer=InMemorySaver())
    scratch_out = await run_graph(
        scratch_graph,
        {"run_id": RUN, "source": "feed:demo-deals"},
        run_config(RUN, recursion_limit=60),
    )
    a, b, c = (o.offer.offer_id for o in scratch_out.value["opportunities"])
    scenario.ops.raise_once("post_approval_card", c, RuntimeError("slack hiccup"))

    async with scenario.graph() as graph:
        with pytest.raises(m.NodeAttemptsExhausted) as caught:
            await run_graph(graph, {"run_id": RUN, "source": "feed:demo-deals"}, scenario.config)
        assert (caught.value.node, caught.value.error_type) == ("approval", "RuntimeError")
    # The run is resumable on a fresh saver: `ainvoke(None)` re-runs only the failed branch.
    approvals_before = scenario.executions.count("approval")
    async with scenario.graph() as graph:
        snapshot = await graph.aget_state(scenario.config)
        errored = [t.name for t in snapshot.tasks if t.error]
        assert errored == ["approval"]  # exactly one branch failed
        out = await run_graph(graph, None, scenario.config)
    ids = {i.value["offer_id"]: i.id for i in out.interrupts}
    assert set(ids) == {a, b, c}  # pending interrupts are now A, B and C
    assert (
        scenario.ops.posted.count(a) == scenario.ops.posted.count(b) == 1
    )  # no new card for A or B
    assert scenario.ops.posted.count(c) == 1
    assert scenario.executions.count("approval") - approvals_before <= 3
    assert not scenario.backing.decisions  # no decision was consumed
    assert await scenario.pending() == ids  # the same ids on a fresh instance

    # The final resumes behave as in S00-AC-5.
    await scenario.decide(a, "approve")
    await scenario.resume(ids[a], a)
    assert a in scenario.backing.draft_pos and scenario.executions.count("learn") == 0
    await scenario.decide(b, "reject", reason="no")
    await scenario.resume(ids[b], b)
    await scenario.decide(c, "edit", quantity=1)
    final = await scenario.resume(ids[c], c)
    assert not final.interrupts and scenario.executions.count("learn") == 1
    assert scenario.backing.draft_pos[c].quantity == 1
    assert set(final.value["decisions"]) == {a, b, c}
