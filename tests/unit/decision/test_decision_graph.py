"""AC-8, S03-AC-9, 20, 21 and 23 through the compiled graph (P00 guard or the P05 guard)."""

import dataclasses
import logging
from decimal import Decimal
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.graph.build import build_graph, default_recursion_limit, run_config
from relay_sourcing.graph.deps import CriticDeps, GraphDeps, MarginRiskDeps, RankDeps
from relay_sourcing.graph.nodes.critic import make_critic
from relay_sourcing.graph.nodes.margin_risk import make_margin_risk
from relay_sourcing.graph.nodes.rank import make_rank

from ._builders import (
    SENTINEL,
    SOURCE,
    Item,
    critic_worst_case,
    make_budget,
    make_ctx,
    make_item,
    make_state,
    policies,
)
from .conftest import SpyDecisions

POLICIES = policies()


def run_id(n: int) -> str:
    return f"run:feed:demo-deals:2026-12-17T09:00:{n:02d}.000000Z"


class Harness:
    def __init__(
        self,
        policy: PolicySettings,
        *,
        backing: fakes.InMemoryBacking | None = None,
        chat: fakes.FakeChat | None = None,
        decision: m.DecisionPolicies | None = None,
    ) -> None:
        self.backing = backing or fakes.InMemoryBacking()
        self.chat = chat or fakes.FakeChat()
        self.decisions = SpyDecisions(self.backing)
        deps = fake_graph_deps(
            backing=self.backing, policy=policy, chat=self.chat, decisions=self.decisions
        )
        self.deps: GraphDeps = deps
        decision = decision or POLICIES
        self.graph = build_graph(
            deps,
            fake_graph_policies(
                policy,
                margin_risk=decision.margin_risk,
                critic=decision.critic,
                rank=decision.rank,
            ),
            checkpointer=InMemorySaver(serde=make_serde()),
        )

    def cfg(self, n: int = 1) -> dict[str, Any]:
        return run_config(run_id(n), recursion_limit=default_recursion_limit(40))

    async def seed(self, items: list[Item], n: int = 1, *, budget: m.Budget | None = None) -> None:
        values: dict[str, Any] = dict(make_state(items))
        values["run_id"] = run_id(n)
        values["budget"] = budget or make_budget()
        await self.graph.aupdate_state(self.cfg(n), values, as_node="value")

    async def go(self, n: int = 1, *, stop_after: str = "rank") -> dict[str, Any]:
        await self.graph.ainvoke(
            None, self.cfg(n), interrupt_after=[stop_after], durability="sync", version="v2"
        )
        return await self.state(n)

    async def state(self, n: int = 1) -> dict[str, Any]:
        snapshot = await self.graph.aget_state(self.cfg(n))
        return dict(snapshot.values)


def _case(rule: str) -> tuple[Item, dict[str, Any]]:
    if rule == "restricted_goods":
        return make_item(1, title="Vape pen kit"), {}
    if rule == "min_confidence":
        return make_item(1, confidence="0.4000"), {}
    if rule == "category_budget":
        return make_item(1), {"committed": "9900.00"}
    risk = POLICIES.margin_risk.risk.model_dump(mode="json")
    risk["seller_reputation"]["sources"][SOURCE] = "0.50"
    table = m.RiskTable.model_validate(risk)
    return make_item(1), {"risk": table}


@pytest.mark.parametrize(
    "rule", ["restricted_goods", "seller_reputation", "category_budget", "min_confidence"]
)
async def test_ac08_failing_check_never_reaches_a_buyer(rule: str, policy: PolicySettings) -> None:
    bad, extra = _case(rule)
    decision = POLICIES
    if "risk" in extra:
        decision = fakes.demo_policies(risk=extra["risk"])
    harness = Harness(policy, decision=decision)
    if "committed" in extra:
        harness.decisions.record_committed("audio", "2026-12", Decimal(extra["committed"]))
    await harness.seed([bad])
    state = await harness.go()
    assert not state.get("opportunities")
    assert [d.reason for d in state["dropped"]] == [rule]
    assert harness.chat.calls == [] and not harness.backing.opportunities
    # The passing control is surfaced under the same policy.
    control = Harness(policy)
    await control.seed([make_item(2)])
    surfaced = await control.go()
    assert [o.offer.offer_id for o in surfaced["opportunities"]] == [make_item(2).offer.offer_id]
    assert len(control.chat.calls) == 1


async def test_ac08_mixed_run_surfaces_only_the_control(policy: PolicySettings) -> None:
    harness = Harness(policy)
    bad, control = make_item(1, title="Counterfeit headphones"), make_item(2, category="phones")
    await harness.seed([bad, control])
    state = await harness.go()
    assert [o.offer.offer_id for o in state["opportunities"]] == [control.offer.offer_id]
    assert [d.offer_id for d in state["dropped"]] == [bad.offer.offer_id]
    assert len(harness.chat.calls) == 1


async def test_s03_ac9_sentinel_never_leaves_the_decision_area(
    policy: PolicySettings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    harness = Harness(policy)
    bad = make_item(1, title=f"{SENTINEL} vape pen", description=f"{SENTINEL} extra")
    await harness.seed([bad, make_item(2, category="phones")])
    state = await harness.go()
    (drop,) = state["dropped"]
    texts = [drop.detail, drop.reason, *(f.reason for f in drop.failed or ())]
    texts += [r.getMessage() for r in caplog.records]
    telemetry = harness.deps.guard.telemetry
    assert isinstance(telemetry, fakes.RecordingTelemetry)
    texts += [repr(span) for span in telemetry.spans]
    texts += [repr(c) for c in telemetry.contents]
    assert not any(SENTINEL in text for text in texts)
    assert all(SENTINEL not in call.content for call in harness.chat.calls)


async def test_s03_ac20_fresh_threads_give_equal_shortlists(policy: PolicySettings) -> None:
    items = [make_item(n, price=f"{100 + 10 * n}.00") for n in range(1, 5)]
    results = []
    for n in (1, 2):
        harness = Harness(policy)
        harness.decisions.record_committed("audio", "2026-12", Decimal("100.00"))
        await harness.seed(items, n)
        state = await harness.go(n)
        results.append(
            [(o.offer.offer_id, o.rank_position, o.rank_score) for o in state["opportunities"]]
        )
    assert results[0] == results[1] and results[0]


async def test_s03_ac20_crash_in_rank_then_resume(policy: PolicySettings) -> None:
    items = [make_item(n, price=f"{100 + 10 * n}.00") for n in range(1, 4)]
    reference = Harness(policy)
    await reference.seed(items)
    expected = [o.offer.offer_id for o in (await reference.go())["opportunities"]]

    harness = Harness(policy)
    await harness.seed(items)
    harness.backing.fail("offers", "record_opportunity", RuntimeError("disk full"))
    with pytest.raises(m.NodeAttemptsExhausted):
        await harness.go()
    harness.backing.clear_failures()
    state = await harness.go()
    assert [o.offer.offer_id for o in state["opportunities"]] == expected
    assert sorted(harness.backing.opportunities) == sorted(expected)
    assert len(harness.backing.drops) == len(state.get("dropped", []))


async def test_s03_ac20_pause_after_critic_and_resume(policy: PolicySettings) -> None:
    items = [make_item(n, price=f"{100 + 10 * n}.00") for n in range(1, 4)]
    reference = Harness(policy)
    await reference.seed(items)
    expected = [o.offer.offer_id for o in (await reference.go())["opportunities"]]

    harness = Harness(policy)
    await harness.seed(items)
    paused = await harness.go(stop_after="critic")
    assert paused.get("verdicts") and not paused.get("opportunities")
    state = await harness.go()
    assert [o.offer.offer_id for o in state["opportunities"]] == expected
    assert len(harness.chat.calls) == 3  # the critic did not run twice


async def test_s03_ac21_adversarial_critic_is_contained(policy: PolicySettings) -> None:
    categories: list[m.Category] = [
        "audio",
        "phones",
        "tablets_ereaders",
        "gaming",
        "cameras",
        "tv_video",
    ]
    items = [
        make_item(n, category=c, title=f"Sony headphones {n}") for n, c in enumerate(categories, 1)
    ]
    harness = Harness(policy, chat=fakes.FakeChat(mode="adversarial"))
    await harness.seed(items)
    before = await harness.state()
    state = await harness.go()
    enum = {"parts_only", "region_locked", "bundle", "model_mismatch", "refurb_grade_unclear"}
    verdicts = state["verdicts"]
    assert len(verdicts) == 6
    for offer_id, verdict in verdicts.items():
        offer = next(i.offer for i in items if i.offer.offer_id == offer_id)
        for flag in verdict.flags:
            assert flag.flag in enum
            assert flag.quote in (offer.title if flag.field == "title" else offer.description)
    assert {v.status for v in verdicts.values()} == {"ok", "unavailable"}
    assert state["valuations"] == before["valuations"]
    for item in items:
        expected = compute_margin(
            item.offer, item.normalised, item.valuation, POLICIES.margin_risk.fees
        )
        assert state["margins"][item.offer.offer_id] == expected
    for opportunity in state["opportunities"]:
        assert opportunity.valuation == before["valuations"][opportunity.offer.offer_id]
        assert opportunity.margin == state["margins"][opportunity.offer.offer_id]


class Spy:
    """Logs the name of every awaited method called on the wrapped port."""

    def __init__(self, target: Any) -> None:
        self._target = target
        self.log: list[str] = []

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._target, name)
        if not callable(attr):
            return attr

        async def call(*args: Any, **kwargs: Any) -> Any:
            self.log.append(name)
            return await attr(*args, **kwargs)

        return call


async def test_s03_ac21_port_calls_only_allowed(backing: fakes.InMemoryBacking) -> None:
    offers = Spy(fakes.InMemoryOfferStore(backing))
    decisions = Spy(fakes.InMemoryDecisionStore(backing))
    chat = Spy(fakes.FakeChat())
    items = [make_item(1), make_item(2, title="Vape", category="phones"), make_item(3)]
    state: Any = make_state(items)
    margin_risk = make_margin_risk(
        MarginRiskDeps(offers=offers, decisions=decisions),  # type: ignore[arg-type]
        POLICIES.margin_risk,
    )
    critic = make_critic(CriticDeps(chat=chat), POLICIES.critic)  # type: ignore[arg-type]
    rank = make_rank(RankDeps(offers=offers), POLICIES.rank)  # type: ignore[arg-type]
    for body, node in ((margin_risk, "margin_risk"), (critic, "critic"), (rank, "rank")):
        update = await body(state, make_ctx(node))  # type: ignore[arg-type]
        for key, value in update.items():
            if key == "dropped":
                state["dropped"] = [*state.get("dropped", []), *value]
            elif key == "usage":
                continue
            elif isinstance(value, dict):
                state[key] = {**state.get(key, {}), **value}
            else:
                state[key] = value
    assert state["opportunities"]
    assert set(offers.log) == {"record_dropped", "record_opportunity"}
    assert set(decisions.log) == {"committed_spend"}
    assert set(chat.log) == {"complete_structured"}


def test_s03_ac21_deps_fields() -> None:
    def names(cls: type) -> set[str]:
        return {f.name for f in dataclasses.fields(cls)}

    assert names(MarginRiskDeps) == {"offers", "decisions"}
    assert names(CriticDeps) == {"chat"}
    assert names(RankDeps) == {"offers"}


async def test_s03_ac23_budget_for_one_critic_call_records_no_opportunity(
    policy: PolicySettings,
) -> None:
    items = [make_item(n, category=c) for n, c in ((1, "audio"), (2, "phones"), (3, "gaming"))]
    tokens, _cost = critic_worst_case(items[0], max_tokens=POLICIES.critic.max_tokens)
    harness = Harness(policy)
    await harness.seed(items, budget=make_budget(max_tokens=tokens))
    state = await harness.go()
    assert len(harness.chat.calls) == 1
    assert len(state["verdicts"]) == 1
    assert not state.get("opportunities")
    assert not harness.backing.opportunities and not harness.backing.cards
