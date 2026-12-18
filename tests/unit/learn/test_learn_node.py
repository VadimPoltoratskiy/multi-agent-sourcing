"""P06-T2: the learn node (S06-AC-1..4) through the compiled graph and the real approval path."""

import ast
import dataclasses
import logging
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import resume
from relay_sourcing.domain import models as m
from relay_sourcing.graph.deps import LearnDeps
from relay_sourcing.graph.nodes.learn import make_learn
from relay_sourcing.graph.state import NodeContext

from . import _support as sp

A = sp.APPROVAL
NOW = sp.NOW
RUN = sp.RUN


def ops(backing: fakes.InMemoryBacking) -> Any:
    poster = A.RecordingPoster()
    return A.ops_session(A.make_deps(backing, poster=poster))


async def test_s06_ac1_learn_records_each_surfaced_opportunity(
    backing: fakes.InMemoryBacking,
) -> None:
    async with ops(backing) as client:
        env = await sp.start_env(backing, client, count=3)
        a, b, c = env.ids
        assert not backing.learn_rows
        await env.path(A.request(a))
        await env.path(A.request(b, "reject", reason="too risky"))
        assert not backing.learn_rows  # learn runs once, after the last branch
        env.clock.advance(hours=25)
        await resume.sweep(env.rt, "run")
    assert sorted(backing.learn_rows) == sorted(env.ids)
    decisions = fakes.InMemoryDecisionStore(backing)
    for offer_id, row in backing.learn_rows.items():
        stored = await decisions.approval_for(offer_id)
        assert stored is not None and row.action == stored.action
    approved, rejected, expired = (backing.learn_rows[x] for x in (a, b, c))
    assert (approved.action, approved.via, approved.draft_po) == ("approve", "console", True)
    assert approved.decided_quantity == env.h.opportunities[0].offer.quantity
    assert (rejected.action, rejected.reason, rejected.draft_po) == ("reject", "too risky", False)
    assert rejected.decided_quantity is None
    assert (expired.action, expired.via, expired.draft_po) == ("expired", "system", False)
    assert approved.card_posted_at is not None and approved.first_seen_at == NOW
    assert approved.rank == 1 and approved.stacker_version == "stk-4be1c09a7d22"
    assert approved.critic_flags == ("refurb_grade_unclear",)
    (outcome,) = backing.outcomes.values()
    assert outcome.route == "approvals" and outcome.surfaced == 3
    assert (outcome.approved, outcome.rejected, outcome.expired, outcome.edited) == (1, 1, 1, 0)
    assert outcome.draft_pos == 1 and outcome.run_id == RUN


async def test_s06_ac1_edit_quantity_and_stored_decision_wins(
    backing: fakes.InMemoryBacking, caplog: pytest.LogCaptureFixture
) -> None:
    learning = fakes.InMemoryLearningStore(backing)
    real = make_learn(LearnDeps(learning=learning))

    async def altered(state: Any, ctx: NodeContext) -> Any:
        # The state decision differs from the stored one; the stored decision is what is written.
        fake = {
            offer_id: m.Decision(
                offer_id=offer_id,
                buyer_id="b-ben",
                action="reject",
                reason="altered in state",
                decided_at=NOW,
                via="console",
            )
            for offer_id in state["decisions"]
        }
        return await real({**state, "decisions": fake}, ctx)

    async with ops(backing) as client:
        env = await sp.start_env(backing, client, count=1, bodies={"learn": altered})
        (a,) = env.ids
        with caplog.at_level(logging.WARNING):
            await env.path(A.request(a, "edit", quantity="4"))
    row = backing.learn_rows[a]
    assert row.action == "edit" and row.decided_quantity == 4 and row.draft_po
    mismatches = [r for r in caplog.records if "learn_decision_mismatch" in r.getMessage()]
    assert len(mismatches) == 1 and a in mismatches[0].getMessage()


def _route_case(route: str) -> dict[str, Any]:
    opps = [sp.opportunity(n) for n in (1, 2, 3)]
    offers = [o.offer for o in opps]
    drop = m.DroppedOffer(
        run_id=RUN,
        source=sp.SOURCE,  # type: ignore[arg-type]
        stage="margin_risk",
        offer_id=offers[0].offer_id,
        reason="min_margin",
        detail="below floor",
        dropped_at=NOW,
    )
    rank_drop = m.DroppedOffer(
        run_id=RUN,
        source=sp.SOURCE,  # type: ignore[arg-type]
        stage="rank",
        offer_id=offers[1].offer_id,
        reason="below_shortlist",
        detail="outside the shortlist",
        dropped_at=NOW,
    )

    async def scout(state: Any, ctx: Any) -> Any:
        return {"offers": offers}

    async def noop(state: Any, ctx: Any) -> Any:
        return {}

    ids = [o.offer_id for o in offers]
    bodies: dict[str, Any] = {"scout": scout, "normalise": noop, "value": noop, "critic": noop}

    async def dedup(state: Any, ctx: Any) -> Any:
        return {"new_offer_ids": [] if route == "no_new_offers" else ids[:2]}

    async def margin_risk(state: Any, ctx: Any) -> Any:
        if route == "none_passed":
            return {"candidates": [], "dropped": [drop]}
        return {"candidates": ids[:2]}

    async def rank(state: Any, ctx: Any) -> Any:
        return {"opportunities": [], "dropped": [rank_drop]}

    bodies.update({"dedup": dedup, "margin_risk": margin_risk, "rank": rank})
    return bodies


@pytest.mark.parametrize(
    ("route", "by_rule"),
    [
        ("no_new_offers", {"dedup_seen": 3}),
        ("none_passed", {"dedup_seen": 1, "min_margin": 1}),
        ("empty_shortlist", {"dedup_seen": 1, "below_shortlist": 1}),
    ],
)
async def test_s06_ac2_learn_short_circuit_run_outcome(
    backing: fakes.InMemoryBacking, route: str, by_rule: dict[str, int]
) -> None:
    async with ops(backing) as client:
        # The scripted upstream bodies replace the harness defaults; the graph routes to learn.
        env = await sp.start_env(backing, client, count=1, bodies=_route_case(route))
    assert not backing.learn_rows
    (outcome,) = backing.outcomes.values()
    assert outcome.route == route and outcome.surfaced == 0
    assert outcome.dropped_by_rule == by_rule
    assert (outcome.approved, outcome.rejected, outcome.expired, outcome.draft_pos) == (0, 0, 0, 0)
    assert outcome.offers_seen == 3 and outcome.run_id == env.h.run_id
    assert not await env.h.pending()  # the route went to learn without an approval branch


def _ctx(now: Any = NOW) -> NodeContext:
    allowance = m.Allowance(
        run_id=RUN,
        node="learn",
        remaining_tokens=1000,
        remaining_cost_usd=m.Decimal(1),  # type: ignore[attr-defined]
    )
    return NodeContext(RUN, sp.SOURCE, "learn", 1, allowance, now)


async def test_s06_ac3_learn_rerun_idempotent(backing: fakes.InMemoryBacking) -> None:
    opp = sp.opportunity(1)
    dec = sp.decision(opp.offer.offer_id, "approve")
    await sp.seed_fake_pipeline(backing, opp, dec)
    learn = make_learn(LearnDeps(learning=fakes.InMemoryLearningStore(backing)))
    state: Any = {
        "run_id": RUN,
        "source": sp.SOURCE,
        "offers": [opp.offer],
        "new_offer_ids": [opp.offer.offer_id],
        "candidates": [opp.offer.offer_id],
        "opportunities": [opp],
        "decisions": {opp.offer.offer_id: dec},
        "dropped": [],
        "steps": 7,
    }
    assert await learn(state, _ctx()) == {}
    first = (dict(backing.learn_rows), dict(backing.outcomes))
    assert await learn(state, _ctx()) == {}
    assert (dict(backing.learn_rows), dict(backing.outcomes)) == first
    assert len(backing.learn_rows) == 1 and len(backing.outcomes) == 1


async def test_s06_ac3_learn_missing_decision_counted_not_recorded(
    backing: fakes.InMemoryBacking, caplog: pytest.LogCaptureFixture
) -> None:
    opp = sp.opportunity(1)
    await sp.seed_fake_pipeline(backing, opp, None)
    learn = make_learn(LearnDeps(learning=fakes.InMemoryLearningStore(backing)))
    state: Any = {
        "run_id": RUN,
        "source": sp.SOURCE,
        "offers": [opp.offer],
        "new_offer_ids": [opp.offer.offer_id],
        "candidates": [opp.offer.offer_id],
        "opportunities": [opp],
    }
    with caplog.at_level(logging.WARNING):
        await learn(state, _ctx())
    assert not backing.learn_rows
    (outcome,) = backing.outcomes.values()
    assert outcome.surfaced == 1 and outcome.dropped_by_rule == {"learn_missing_decision": 1}
    assert any("learn_missing_decision" in r.getMessage() for r in caplog.records)


class FlakyLearning(fakes.InMemoryLearningStore):
    """`record_run` raises a non-retryable error once (a failed learn after the last branch)."""

    def __init__(self, backing: fakes.InMemoryBacking) -> None:
        super().__init__(backing)
        self.failures = 1

    async def record_run(self, learn_rows: Any, run_outcome: m.RunOutcome) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError("learn store exploded")
        await super().record_run(learn_rows, run_outcome)


async def test_s06_ac3_learn_failure_rerun_by_sweep(backing: fakes.InMemoryBacking) -> None:
    flaky = FlakyLearning(backing)
    body = make_learn(LearnDeps(learning=flaky))
    async with ops(backing) as client:
        env = await sp.start_env(backing, client, count=2, bodies={"learn": body})
        a, b = env.ids
        await env.path(A.request(a))
        outcome = await env.path(A.request(b, "reject", reason="no"))
        assert outcome.outcome == "recorded_resume_pending" and flaky.failures == 0
        assert not backing.learn_rows and not backing.outcomes
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.status == "awaiting_approval"
        snapshot = await env.h.graph.aget_state(env.h.config())
        assert any(t.name == "learn" and t.error is not None for t in snapshot.tasks)
        calls = len(env.ops.calls)
        await resume.sweep(env.rt, "run")  # nothing but the sweep touches the run again
        assert len(env.ops.calls) == calls  # only `learn` ran again
    assert sorted(backing.learn_rows) == sorted([a, b]) and len(backing.outcomes) == 1
    run = await env.h.ops_state.get_run(RUN)
    assert run is not None and run.status == "completed"


class _Spies:
    def __init__(self) -> None:
        self.chat = fakes.FakeChat()
        self.ops = fakes.SpyOpsClient(fakes.InMemoryBacking(), now=lambda: NOW)
        self.feeds = fakes.FakeFeedsClient()


async def test_s06_ac4_learn_deps_and_no_model_call(backing: fakes.InMemoryBacking) -> None:
    assert {f.name for f in dataclasses.fields(LearnDeps)} == {"learning"}
    spies = _Spies()
    opp = sp.opportunity(1)
    dec = sp.decision(opp.offer.offer_id, "reject")
    await sp.seed_fake_pipeline(backing, opp, dec)
    learn = make_learn(LearnDeps(learning=fakes.InMemoryLearningStore(backing)))
    await learn(
        {"run_id": RUN, "source": sp.SOURCE, "opportunities": [opp], "new_offer_ids": ["x"]},  # type: ignore[typeddict-item]
        _ctx(),
    )
    assert spies.chat.calls == [] and spies.ops.calls == []
    assert getattr(spies.feeds, "calls", []) == []


def test_s06_ac4_learn_module_imports_ports_and_domain_only() -> None:
    import relay_sourcing.graph.nodes.learn as learn_module

    tree = ast.parse(Path(learn_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    forbidden = ("adapters", "config", "bootstrap", "mcp_servers", "litellm", "psycopg")
    assert not [i for i in imported if any(part in i.split(".") for part in forbidden)]
    assert not {"OpsClient", "FeedsClient", "ChatModel"} & names
    assert "datetime.now" not in Path(learn_module.__file__).read_text(encoding="utf-8")
