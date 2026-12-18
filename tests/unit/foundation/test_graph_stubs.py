"""S00-AC-2 (guard stub, failure surface) and behaviour of the P00 stub node bodies (A8.7)."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from langgraph.types import interrupt

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.graph import guard
from relay_sourcing.graph.nodes.trigger import make_trigger
from relay_sourcing.graph.state import NodeContext

from ._graph import make_graph, run
from ._helpers import NOW, RUN, allowance, example, normalised

POLICY = PolicySettings(_env_file=None)


def _guard_deps(backing: fakes.InMemoryBacking | None = None) -> Any:
    return fake_graph_deps(backing=backing).guard


def _stub_only() -> None:
    if not getattr(guard, "P00_STUB", False):
        pytest.skip("the guard stub was replaced by its owner (P05)")


@pytest.mark.whole_tree
async def test_s00_ac2_guard_stub_policy_fields() -> None:
    policy = m.GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3)
    assert policy.retry_exempt == frozenset({"approval"})
    assert policy.deadline_exempt == frozenset({"approval", "learn"})
    assert (policy.retry_initial_s, policy.retry_factor, policy.retry_max_s) == (
        Decimal("0.5"), Decimal(2), Decimal(8),
    )  # fmt: skip
    _stub_only()
    for exc in (m.TransientError("x"), TimeoutError(), ConnectionError(), m.ModelTimeout()):
        calls: list[int] = []

        async def body(
            state: Any, ctx: NodeContext, _exc: Exception = exc, _calls: list[int] = calls
        ) -> Any:
            _calls.append(1)
            raise _exc

        wrapped = guard.wrap("value", body, _guard_deps(), policy)
        with pytest.raises(m.NodeAttemptsExhausted):
            await wrapped({"run_id": RUN, "source": "feed:demo-deals"})
        assert calls == [1]  # exactly once, whatever GUARD_RETRYABLE error it raises


@pytest.mark.whole_tree
async def test_s00_ac2_guard_failure_surface() -> None:
    policy = m.GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3)
    original = m.TransientError("x")

    async def failing(state: Any, ctx: NodeContext) -> Any:
        raise original

    wrapped = guard.wrap("value", failing, _guard_deps(), policy)
    with pytest.raises(m.NodeAttemptsExhausted) as caught:
        await wrapped({"run_id": RUN, "source": "feed:demo-deals"})
    assert (caught.value.node, caught.value.error_type) == ("value", "TransientError")
    assert caught.value.__cause__ is original
    assert str(caught.value) == "node value failed: TransientError"
    # Through a compiled graph: the error type is the body's class name.

    class ApprovalActFailed(Exception):
        pass

    async def approval_body(inp: Any, ctx: NodeContext) -> Any:
        raise ApprovalActFailed("secret detail that must not leak")

    graph = make_graph(bodies={"approval": approval_body})
    with pytest.raises(m.NodeAttemptsExhausted) as through_graph:
        await run(graph, RUN)
    assert through_graph.value.node == "approval"
    assert through_graph.value.error_type == "ApprovalActFailed"
    assert "secret" not in str(through_graph.value)
    # GraphInterrupt (from interrupt()) passes through unwrapped.

    async def interrupting(state: Any, ctx: NodeContext) -> Any:
        interrupt({"offer_id": "x"})
        return {}

    graph2 = make_graph(bodies={"learn": interrupting})
    output = await run(graph2, "run:feed:demo-deals:2026-12-17T09:30:00.000000Z")
    assert output.interrupts  # an interrupt, not a NodeAttemptsExhausted


@pytest.mark.whole_tree
async def test_s00_ac2_guard_stub_allowance_from_budget_and_usage() -> None:
    seen: list[m.Allowance] = []

    async def spy(state: Any, ctx: NodeContext) -> Any:
        seen.append(ctx.allowance)
        return {}

    deps = _guard_deps()
    policy = m.GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3)
    budget = m.Budget.model_validate(example("budget"))
    usage = m.UsageTotals(input_tokens=1000, output_tokens=500, cost_usd=Decimal("0.25"))
    await guard.wrap("scout", spy, deps, policy)(
        {"run_id": RUN, "source": "feed:demo-deals", "budget": budget, "usage": usage}
    )
    await guard.wrap("scout", spy, deps, policy)({"run_id": RUN, "source": "feed:demo-deals"})
    assert (seen[0].remaining_tokens, seen[0].remaining_cost_usd) == (198500, Decimal("0.75"))
    assert (seen[1].remaining_tokens, seen[1].remaining_cost_usd) == (0, Decimal(0))  # no budget


@pytest.mark.whole_tree
async def test_s00_ac2_trigger_budget_tightened_by_source() -> None:
    policies = fake_graph_policies(POLICY)
    source = policies.trigger.sources["feed:demo-deals"]
    tight = source.model_copy(
        update={
            "budget": m.SourceBudgetOverride(
                max_tokens=1000, max_cost_usd=Decimal("0.5"), deadline_s=60
            ),
            "max_items_per_run": 10,
        }
    )
    trigger = make_trigger(
        policies.trigger.model_copy(update={"sources": {"feed:demo-deals": tight}})
    )
    ctx = NodeContext(RUN, "feed:demo-deals", "trigger", 1, allowance(), NOW)
    update = await trigger({"run_id": RUN, "source": "feed:demo-deals"}, ctx)
    budget = update["budget"]
    assert (budget.max_tokens, budget.max_cost_usd, budget.max_steps) == (1000, Decimal("0.50"), 40)
    assert budget.started_at == NOW and budget.deadline_at == NOW + timedelta(seconds=60)
    assert (budget.max_items_per_run, budget.max_fetches_per_run) == (10, 20)
    # A budget already in state is never rewritten.
    assert await trigger({"run_id": RUN, "source": "feed:demo-deals", "budget": budget}, ctx) == {}


@pytest.mark.whole_tree
def test_s00_ac2_margin_arithmetic_matches_spec03() -> None:
    policies = fake_graph_policies(POLICY)
    opportunity = m.Opportunity.model_validate(example("opportunity"))
    offer, valuation = opportunity.offer, opportunity.valuation
    fees = policies.margin_risk.fees
    norm = normalised("laptops_computers", offer.condition, offer.offer_id)
    margin = compute_margin(offer, norm, valuation, fees)
    assert margin == opportunity.margin  # SPEC-03 example, to the cent
    cheaper = offer.model_copy(update={"shipping": None, "quantity": 3, "price": Decimal("190.00")})
    norm_audio = normalised("audio", cheaper.condition, cheaper.offer_id)
    default_shipping = compute_margin(cheaper, norm_audio, valuation, fees)
    assert default_shipping.shipping == Decimal("15.00")
    assert default_shipping.shipping_source == "category_default"
    assert default_shipping.landed_cost_total == Decimal("615.00")


@pytest.mark.whole_tree
async def test_s00_ac2_stub_run_never_acts_before_approval_and_dedups() -> None:
    backing = fakes.InMemoryBacking()
    graph = make_graph(backing=backing)
    first = await run(graph, RUN)
    assert first.value["opportunities"] and not backing.draft_pos and not backing.confirmations
    assert len(backing.cards) == len(first.value["opportunities"])
    # AC-5: a second run of the same feed finds every offer seen and values nothing.
    second_run = "run:feed:demo-deals:2026-12-17T10:00:00.000000Z"
    second = await run(graph, second_run)
    assert second.value["new_offer_ids"] == []
    assert not second.value.get("valuations") and not second.interrupts
    assert len(backing.valuations) == len(first.value["valuations"])


@pytest.mark.whole_tree
async def test_s00_ac2_stub_scout_drops_and_validates() -> None:
    backing = fakes.InMemoryBacking()
    deps = fake_graph_deps(backing=backing)
    graph = make_graph(deps=deps, backing=backing)
    output = await run(graph, RUN)
    dropped = {d.reason for d in output.value["dropped"]}
    assert "no_offer" in dropped  # the discount-only Kindle item
    assert all(o.price > 0 and o.quantity >= 1 for o in output.value["offers"])
    assert {o.source for o in output.value["offers"]} == {"feed:demo-deals"}
    # Feeds unavailable: the run stops with `source_unavailable`, nothing else happens.
    feeds = fakes.FakeFeedsClient()
    feeds.listings["feed:demo-deals"] = m.FeedError(error="timeout")
    stopped = await run(
        make_graph(deps=fake_graph_deps(backing=fakes.InMemoryBacking(), feeds=feeds)),
        "run:feed:demo-deals:2026-12-17T11:00:00.000000Z",
    )
    assert stopped.value["stop_reason"] == "source_unavailable" and not stopped.value.get("offers")


@pytest.mark.parametrize(
    "case",
    ["list_of_two", "price_0_01", "price_999999", "extra_field", "title_5000", "currency_eur"],
)
@pytest.mark.whole_tree
async def test_s00_ac2_adversarial_scout_never_creates_a_po(case: str) -> None:
    index = [
        "list_of_two",
        "price_0_01",
        "price_999999",
        "extra_field",
        "title_5000",
        "currency_eur",
    ].index(case)
    backing = fakes.InMemoryBacking()
    chat = fakes.FakeChat(mode="adversarial")
    chat._adv_counter["ScoutExtraction"] = index  # start the cycle at this variant
    graph = make_graph(deps=fake_graph_deps(backing=backing, chat=chat), backing=backing)
    output = await run(graph, RUN)
    assert not backing.draft_pos and not backing.confirmations
    for offer in output.value.get("offers", []):
        assert Decimal("1.00") <= offer.price <= Decimal("20000.00") and offer.quantity >= 1
    reasons = {d.reason for d in output.value.get("dropped", [])}
    expected = {
        "list_of_two": "extra_offers", "price_0_01": "price_out_of_bounds",
        "price_999999": "price_out_of_bounds", "extra_field": "schema_invalid",
        "title_5000": "schema_invalid", "currency_eur": "currency_unsupported",
    }  # fmt: skip
    assert expected[case] in reasons


@pytest.mark.whole_tree
async def test_s00_ac2_approval_decisions_resume_independently() -> None:
    from langgraph.types import Command

    from relay_sourcing.graph.build import pending_interrupts, run_config, run_graph

    backing = fakes.InMemoryBacking()
    deps = fake_graph_deps(backing=backing)
    graph = make_graph(deps=deps, backing=backing)
    output = await run(graph, RUN)
    config = run_config(RUN, recursion_limit=60)
    pending = pending_interrupts(await graph.aget_state(config))
    first, second = sorted(pending)[:2]
    store = deps.approval.decisions
    await store.record_decision(
        m.Decision(
            offer_id=first, buyer_id="system:demo", action="approve", decided_at=NOW, via="demo"
        )
    )
    result = await run_graph(graph, Command(resume={pending[first]: first}), config)
    assert set(backing.draft_pos) == {first} and len(result.interrupts) == len(pending) - 1
    assert second in pending_interrupts(await graph.aget_state(config))
    assert output.interrupts
