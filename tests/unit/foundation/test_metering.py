"""S00-AC-17 (metering, build_chat seam, wire stubs read policy only): A13."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing import config as c
from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import (
    common,
    wire_approval,
    wire_decision,
    wire_learn,
    wire_ops,
    wire_scout,
    wire_valuation,
)
from relay_sourcing.domain import models as m
from relay_sourcing.domain.text import build_user_content

from ._helpers import NOW, RUN, allowance, normalised

CONTENT = build_user_content(
    source="feed:demo-deals",
    untrusted={"title": "t", "text": "Price $5.00", "item_ref": "x", "page_text": None},
)


def _ids(prefix: str = "call") -> Any:
    counter = iter(range(10_000))
    return lambda: f"{prefix}-{next(counter)}"


async def test_s00_ac17_metering_records_every_call() -> None:
    backing = fakes.InMemoryBacking()
    state = fakes.InMemoryOpsState(backing)
    telemetry = fakes.RecordingTelemetry()
    chat = fakes.FakeChat()
    chat.script("small", m.ScoutExtraction, [m.ModelTimeout(), "not json", {"offer": None}])
    metered = common.metered_chat(
        chat,
        ops_state=state,
        telemetry=telemetry,
        now=fakes.fixed_clock(NOW),
        trace_content=False,
        new_call_id=_ids(),
    )

    async def call(budget_tokens: int = 1_000_000) -> Any:
        return await metered.complete_structured(
            m.ScoutExtraction,
            "s",
            CONTENT,
            "small",
            allowance(tokens=budget_tokens),
            max_tokens=800,
        )

    with pytest.raises(m.ModelTimeout):
        await call()
    with pytest.raises(m.ModelOutputInvalid):
        await call()
    await call()  # success
    refused = await call(budget_tokens=10)  # refusal: no provider call, still a ledger row
    assert refused.value is None
    rows = list(backing.model_usage.values())
    assert len(rows) == 4 and len({r.call_id for r in rows}) == 4
    assert {(r.run_id, r.node, r.source) for r in rows} == {(RUN, "value", "feed:demo-deals")}
    assert [r.refused for r in rows] == [None, None, None, "tokens"]
    assert all(r.model == "fake/small" for r in rows)
    assert rows[0].output_tokens == 50 and rows[3].input_tokens == 0
    assert telemetry.contents == []  # content is traced only with TRACE_CONTENT=true
    traced = common.metered_chat(
        fakes.FakeChat(),
        ops_state=state,
        telemetry=telemetry,
        now=fakes.fixed_clock(NOW),
        trace_content=True,
        new_call_id=_ids("traced"),
    )
    await traced.complete_structured(
        m.ScoutExtraction, "s", CONTENT, "small", allowance(), max_tokens=800
    )
    assert len(telemetry.contents) == 1 and "Price $5.00" in (telemetry.contents[0][0] or "")
    # The other metered ports write one row per call too.
    ids = _ids("ports")
    embedder = common.metered_embedder(
        fakes.HashingEmbedder(), ops_state=state, now=fakes.fixed_clock(NOW), new_call_id=ids
    )
    specialist = common.metered_specialist(
        fakes.FakeSpecialist(), ops_state=state, now=fakes.fixed_clock(NOW), new_call_id=ids
    )
    classical = common.metered_classical(
        fakes.FakeClassicalPricer(), ops_state=state, now=fakes.fixed_clock(NOW), new_call_id=ids
    )
    comparables = common.metered_comparables(
        fakes.InMemoryComparables(backing),
        ops_state=state,
        now=fakes.fixed_clock(NOW),
        new_call_id=ids,
    )
    before = len(backing.model_usage)
    await embedder.embed(["a b"], allowance())
    await specialist.price(normalised(), allowance())
    await classical.price(normalised(), allowance())
    await comparables.search(normalised(), 3, allowance())
    assert len(backing.model_usage) == before + 4


@pytest.mark.whole_tree
async def test_s00_ac17_build_chat_seam(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = fakes.FakeChat(cost_per_call=Decimal("0.01"))
    monkeypatch.setattr(common, "build_chat", lambda settings, policy=None: spy)
    async with common.open_runtime(
        settings=c.WorkerSettings(_env_file=None),
        mode="demo",
        postgres=False,
        policy=c.PolicySettings(_env_file=None),
    ) as runtime:
        chats = {
            runtime.deps.scout.chat,
            runtime.deps.normalise.chat,
            runtime.deps.critic.chat,
            runtime.deps.value.chat,
        }
        assert len(chats) == 1 and next(iter(chats)) is not spy  # wrapped by metered_chat
        run_id = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
        await common.run_graph(
            runtime.graph,
            {"run_id": run_id, "source": "feed:demo-deals"},
            runtime.run_config(run_id),
        )
        assert spy.calls  # the patched chat served every node's calls
        chat_rows = [
            r
            for r in runtime.backing.model_usage.values()
            if r.model.startswith(("fake/small", "fake/frontier"))
        ]
        assert len(chat_rows) == len(spy.calls)  # every chat call metered
        total = await runtime.ops_state.usage_totals(run_id)
        assert total.cost_usd == Decimal("0.01") * len(spy.calls)
    # decider mode: no model keys needed, and every call fails closed.
    monkeypatch.undo()
    async with common.open_runtime(
        settings=c.SlackSettings(_env_file=None),
        mode="decider",
        postgres=False,
        policy=c.PolicySettings(_env_file=None, model_provider="litellm"),
    ) as decider:
        with pytest.raises(m.ModelUnavailable) as caught:
            await decider.deps.scout.chat.complete_structured(
                m.ScoutExtraction, "s", CONTENT, "small", allowance(), max_tokens=800
            )
        assert caught.value.reason_code == "decider_no_models"
    # worker/demo mode with litellm and no keys is refused, naming the variable only.
    with pytest.raises(common.SettingsRefused, match="RELAY_ANTHROPIC_API_KEY"):
        async with common.open_runtime(
            settings=c.WorkerSettings(_env_file=None),
            mode="worker",
            postgres=False,
            policy=c.PolicySettings(_env_file=None, model_provider="litellm"),
        ):
            pass
    with pytest.raises(common.SettingsRefused, match="RELAY_FACTORY_GATEWAY_URL"):
        async with common.open_runtime(
            settings=c.WorkerSettings(_env_file=None),
            mode="demo",
            postgres=False,
            policy=c.PolicySettings(_env_file=None, specialist_provider="factory"),
        ):
            pass


@pytest.mark.whole_tree
async def test_s00_ac17_wire_stubs_read_policy_only() -> None:
    policy = c.PolicySettings(_env_file=None, shortlist_n=4, category_cap=2, min_margin="0.2")
    sources, categories = common.load_registry(policy)

    def context(settings: Any, mode: Any) -> common.WireContext:
        backing = fakes.InMemoryBacking()

        async def spawn(kind: Any, extra: Any) -> Any:
            if kind == "feeds" and mode == "worker":  # the worker connects feeds-mcp in provide()
                return object()
            raise AssertionError("the stubs never spawn")

        return common.WireContext(
            mode=mode,
            settings=settings,
            policy=policy,
            now=fakes.fixed_clock(NOW),
            seed=policy.seed,
            sources=sources,
            categories=categories,
            chat=fakes.FakeChat(),
            offers=fakes.InMemoryOfferStore(backing),
            backing=backing,
            stack=__import__("contextlib").AsyncExitStack(),
            pools=None,
            spawn=spawn,
        )

    async def policies(ctx: common.WireContext) -> list[Any]:
        scout = await wire_scout.provide(ctx)
        valuation = await wire_valuation.provide(ctx)
        decision = await wire_decision.provide(ctx)
        approval = await wire_approval.provide(ctx)
        ops = await wire_ops.provide(ctx, decisions=approval.decisions)
        await wire_learn.provide(ctx)
        return [
            scout.scout_policy,
            scout.normalise_policy,
            valuation.value_policy,
            decision,
            ops.guard_policy,
            ops.trigger_policy,
        ]

    from_worker = await policies(context(c.WorkerSettings(_env_file=None), "worker"))
    from_slack = await policies(context(c.SlackSettings(_env_file=None), "decider"))
    assert from_worker == from_slack
    decision_policies = from_worker[3]
    assert (
        decision_policies.rank.shortlist_n == 4
        and decision_policies.margin_risk.min_margin == Decimal("0.2")
    )
    assert from_worker[0].max_tokens == policy.scout_max_tokens
    assert asyncio.get_running_loop() is not None
