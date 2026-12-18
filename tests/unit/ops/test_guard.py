"""T4: the guard core over the compiled graph with scripted node bodies."""

import asyncio
import random
from decimal import Decimal
from typing import Any

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.tracing import build_telemetry
from relay_sourcing.bootstrap.common import metered_chat
from relay_sourcing.domain import models as m
from relay_sourcing.domain.budget import recursion_limit_for
from relay_sourcing.graph import guard
from relay_sourcing.graph.state import NodeContext

from ._support import SOURCE, T0, Script, build_harness, step_clock, usage


def stop_of(snapshot: Any) -> str | None:
    value: str | None = snapshot.values.get("stop_reason")
    return value


# --------------------------------------------------------------------------------------------
# AC-13: one test per budget dimension
# --------------------------------------------------------------------------------------------


async def test_ac13_token_budget_stops_run() -> None:
    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    assert stop_of(await h.state(run_id)) == "budget_tokens"
    assert h.recorder.counts["scout"] == 1 and h.recorder.counts["dedup"] == 0


async def test_ac13_cost_budget_stops_run() -> None:
    h = build_harness(
        policy_values={"run_max_cost_usd": "0.5"},
        script=Script(node_usage={"scout": usage(cost="0.60")}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    assert stop_of(await h.state(run_id)) == "budget_cost"
    assert h.recorder.counts["dedup"] == 0


async def test_ac13_step_budget_stops_run() -> None:
    h = build_harness(policy_values={"run_max_steps": 3})
    run_id = await h.start()
    await h.invoke(run_id)
    assert stop_of(await h.state(run_id)) == "budget_steps"
    assert h.recorder.counts["normalise"] == 0  # trigger, scout, dedup used the 3 steps


async def test_ac13_deadline_stops_run() -> None:
    h = build_harness(policy_values={"run_deadline_s": 5}, clock=step_clock(2))
    run_id = await h.start()
    await h.invoke(run_id)
    snapshot = await h.state(run_id)
    assert stop_of(snapshot) == "budget_deadline"
    assert h.recorder.counts["learn"] == 0 and snapshot.next == ()


async def test_ac13_checkpoint_kept_and_alert() -> None:
    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    snapshot = await h.state(run_id)
    assert snapshot.next == () and len(snapshot.values["offers"]) == 2
    assert [(a[0], a[1]) for a in h.alerts.alerts] == [("budget", f"budget:{run_id}")]
    detail = h.alerts.alerts[0][4]
    assert detail["stop_reason"] == "budget_tokens" and detail["node"] == "dedup"
    run = await h.ops.get_run(run_id)
    assert run is not None and (run.status, run.stop_reason) == ("stopped", "budget_tokens")
    assert run.totals.input_tokens == 150


# --------------------------------------------------------------------------------------------
# S05-AC-9 / 12 / 13 / 14 / 16
# --------------------------------------------------------------------------------------------


class SpyOps(fakes.InMemoryOpsState):
    def __init__(self, backing: fakes.InMemoryBacking, order: list[str]) -> None:
        super().__init__(backing)
        self.order = order

    async def kill_state(self, source: str) -> m.KillState:
        self.order.append("kill_state")
        return await super().kill_state(source)

    async def usage_totals(self, run_id: str) -> m.UsageTotals:
        self.order.append("usage_totals")
        return await super().usage_totals(run_id)


async def test_s05_ac9_guard_check_order_and_accounting() -> None:
    order: list[str] = []
    backing = fakes.InMemoryBacking()

    async def scout(state: Any, ctx: NodeContext) -> Any:
        order.append("body")
        return {"offers": [], "usage": usage(tokens=10)}

    h = build_harness(backing=backing, ops_state=SpyOps(backing, order), bodies={"scout": scout})
    run_id = await h.start()
    await h.invoke(run_id)
    first = order.index("body")
    assert order[first - 2 : first + 1] == ["kill_state", "usage_totals", "body"]
    values = (await h.state(run_id)).values
    assert values["usage"].input_tokens == 10  # the body's delta, counted once
    assert values["steps"] == 4  # trigger, scout, dedup (no new offers), learn


async def test_s05_ac12_limits_fixed_at_start_and_after_resume() -> None:
    h = build_harness(policy_values={"run_max_tokens": 5000})
    config = h.policies.trigger.sources[SOURCE]
    tight = config.model_copy(
        update={"budget": m.SourceBudgetOverride(max_tokens=700, deadline_s=60)}
    )
    h = build_harness(
        policy_values={"run_max_tokens": 5000},
        sources={**h.policies.trigger.sources, SOURCE: tight},
        script=Script(fail_once={"value": ValueError("boom")}),
    )
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted):
        await h.invoke(run_id)
    before = (await h.state(run_id)).values["budget"]
    assert before.max_tokens == 700 and before.max_cost_usd == Decimal("1.00")
    assert (before.deadline_at - before.started_at).total_seconds() == 60
    await h.resume_none(run_id)
    after = (await h.state(run_id)).values["budget"]
    assert after.model_dump_json() == before.model_dump_json()


@pytest.mark.parametrize(
    ("values", "reason"),
    [({"run_max_cost_usd": "0.25"}, "budget_cost"), ({"run_max_tokens": 150}, "budget_tokens")],
)
async def test_s05_ac13_allowance_refusal_no_provider_call_and_stop(
    values: dict[str, Any], reason: str
) -> None:
    h = build_harness(policy_values=values, script=Script(spend_calls=10))
    run_id = await h.start()
    await h.invoke(run_id)
    snapshot = await h.state(run_id)
    assert stop_of(snapshot) == reason
    assert 1 <= len(h.chat.calls) <= 2  # the refused request never reached the provider
    assert snapshot.values["usage"].refused in ("cost", "tokens")
    run = await h.ops.get_run(run_id)
    assert run is not None and run.status == "stopped" and run.stop_reason == reason
    assert [a[0] for a in h.alerts.alerts] == ["budget"]
    # The refused attempt is recorded as refused_budget in the ledger.
    assert [r.outcome for r in h.backing.node_executions if r.node == "scout"] == ["refused_budget"]


async def test_s05_ac13_completed_work_kept() -> None:
    h = build_harness(policy_values={"run_max_cost_usd": "0.25"}, script=Script(spend_calls=10))
    run_id = await h.start()
    await h.invoke(run_id)
    snapshot = await h.state(run_id)
    assert len(snapshot.values["offers"]) == 2 and snapshot.next == ()
    assert h.recorder.counts["dedup"] == 0


async def test_s05_ac14_consumed_never_above_limits() -> None:
    for seed in range(50):
        rng = random.Random(seed)
        max_tokens = rng.randint(150, 900)
        max_cost = Decimal(rng.randint(5, 60)) / Decimal(100)
        per_call = Decimal(rng.randint(1, 25)) / Decimal(100)
        chat = fakes.FakeChat(mode="scripted", seed=seed, cost_per_call=per_call)
        h = build_harness(
            policy_values={"run_max_tokens": max_tokens, "run_max_cost_usd": max_cost},
            script=Script(spend_calls=20),
            chat=chat,
        )
        h.chat = metered_chat(  # type: ignore[assignment]
            chat, ops_state=h.ops, telemetry=h.telemetry, now=h.clock, trace_content=False
        )
        run_id = await h.start()
        await h.invoke(run_id)
        values = (await h.state(run_id)).values
        used = values["usage"]
        ledger = await h.ops.usage_totals(run_id)
        for total in (used, ledger):
            assert total.input_tokens + total.output_tokens <= max_tokens, seed
            assert total.cost_usd <= max_cost, seed
        assert stop_of(await h.state(run_id)) in (None, "budget_tokens", "budget_cost"), seed


async def test_s05_ac16_step_budget_not_recursion_error() -> None:
    h = build_harness(policy_values={"run_max_steps": 3})
    run_id = await h.start()
    config = h.config(run_id)
    assert config["recursion_limit"] == recursion_limit_for(3)
    await h.invoke(run_id)  # no GraphRecursionError escapes
    assert stop_of(await h.state(run_id)) == "budget_steps"


# --------------------------------------------------------------------------------------------
# S05-AC-17: timeouts, retries, the failure surface
# --------------------------------------------------------------------------------------------


def slow_body() -> Any:
    async def body(state: Any, ctx: NodeContext) -> Any:
        await asyncio.sleep(5)
        return {}

    return body


async def test_s05_ac17_timeout_retry_then_resumable() -> None:
    policy = m.GuardPolicy(node_timeout_s=Decimal("0.05"), node_max_attempts=3)
    h = build_harness(guard=policy, bodies={"value": slow_body()})
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted) as caught:
        await h.invoke(run_id)
    assert (caught.value.node, caught.value.error_type) == ("value", "TimeoutError")
    assert h.sleeps == [0.5, 1.0]
    rows = [r for r in h.backing.node_executions if r.node == "value"]
    assert [(r.attempt, r.outcome) for r in rows] == [
        (1, "timeout"),
        (2, "timeout"),
        (3, "timeout"),
    ]
    snapshot = await h.state(run_id)
    assert "value" in snapshot.next
    run = await h.ops.get_run(run_id)
    assert run is not None and run.status == "running" and not h.alerts.alerts


def failing(exc: Exception, calls: list[int]) -> Any:
    async def body(state: Any, ctx: NodeContext) -> Any:
        calls.append(ctx.attempt)
        raise exc

    return body


async def test_s05_ac17_model_timeout_retried() -> None:
    calls: list[int] = []
    h = build_harness(bodies={"value": failing(m.ModelTimeout(), calls)})
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted):
        await h.invoke(run_id)
    assert calls == [1, 2, 3]


async def test_s05_ac17_non_transient_not_retried() -> None:
    calls: list[int] = []
    h = build_harness(bodies={"value": failing(ValueError("x"), calls)})
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted) as caught:
        await h.invoke(run_id)
    assert calls == [1] and caught.value.error_type == "ValueError" and h.sleeps == []


class ApprovalActFailed(RuntimeError):
    pass


@pytest.mark.parametrize(
    "exc",
    [m.TransientError("x"), TimeoutError(), ConnectionError(), m.ModelTimeout()],
    ids=lambda e: type(e).__name__,
)
async def test_s05_ac17_retry_set_and_exempt_nodes(exc: Exception) -> None:
    policy = m.GuardPolicy(node_timeout_s=Decimal(5), node_max_attempts=3)
    assert policy.retry_exempt == frozenset({"approval"})
    h = build_harness(guard=policy)
    state: dict[str, Any] = {"run_id": h.new_run_id(), "source": SOURCE}
    for node, attempts, sleeps in (("value", 3, 2), ("approval", 1, 0), ("learn", 3, 2)):
        h.sleeps.clear()
        calls: list[int] = []
        wrapped = guard.wrap(node, failing(exc, calls), h.deps.guard, policy)  # type: ignore[arg-type]
        with pytest.raises(m.NodeAttemptsExhausted):
            await wrapped(state)
        assert (len(calls), len(h.sleeps)) == (attempts, sleeps), node
    # A RuntimeError subclass (the shape of ApprovalActFailed) gets one attempt in every node.
    for node in ("value", "approval", "scout"):
        calls = []
        wrapped = guard.wrap(node, failing(ApprovalActFailed("x"), calls), h.deps.guard, policy)  # type: ignore[arg-type]
        with pytest.raises(m.NodeAttemptsExhausted):
            await wrapped(state)
        assert len(calls) == 1, node


async def test_s05_ac17_failure_surface_keeps_cause(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(0)
    planted = m.TransientError("planted-canary")
    calls: list[int] = []

    async def always(state: Any, ctx: NodeContext) -> Any:
        calls.append(1)
        raise planted

    h = build_harness(bodies={"value": always})
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted) as value_failure:
        await h.invoke(run_id)
    assert (value_failure.value.node, value_failure.value.error_type) == ("value", "TransientError")
    assert value_failure.value.__cause__ is planted and len(calls) == 3

    original = ApprovalActFailed("planted-canary approval detail")

    async def approval_body(inp: Any, ctx: NodeContext) -> Any:
        raise original

    h2 = build_harness(bodies={"approval": approval_body})
    run2 = await h2.start()
    with pytest.raises(m.NodeAttemptsExhausted) as approval_failure:
        await h2.invoke(run2)
    assert (approval_failure.value.node, approval_failure.value.error_type) == (
        "approval",
        "ApprovalActFailed",
    )
    assert approval_failure.value.__cause__ is original
    for failure in (value_failure.value, approval_failure.value):
        assert "planted-canary" not in str(failure)
    assert "planted-canary" not in caplog.text
    for harness in (h, h2):
        for span in harness.telemetry.spans:
            assert "planted-canary" not in repr(span.attributes) + repr(span.error)


# --------------------------------------------------------------------------------------------
# S05-AC-28 / 18 / 32 / 10
# --------------------------------------------------------------------------------------------


async def test_s05_ac28_ledger_model_from_usage_models() -> None:
    one = m.UsageTotals(input_tokens=5, models={"fake/small": 2})
    two = m.UsageTotals(input_tokens=5, models={"fake/small": 1, "fake/frontier": 1})

    async def scout_one(state: Any, ctx: NodeContext) -> Any:
        return {"offers": [], "usage": one}

    async def dedup_two(state: Any, ctx: NodeContext) -> Any:
        return {"new_offer_ids": [], "usage": two}

    h = build_harness(bodies={"scout": scout_one, "dedup": dedup_two})
    run_id = await h.start()
    await h.invoke(run_id)
    models = {r.node: r.model for r in h.backing.node_executions}
    assert models["scout"] == "fake/small" and models["dedup"] == "fake/frontier,fake/small"
    assert models["trigger"] == "none"
    spans = {s.node: s.attributes for s in h.telemetry.spans}
    assert spans["scout"]["gen_ai.request.model"] == "fake/small"
    assert spans["dedup"]["gen_ai.request.model"] == "fake/frontier,fake/small"


@pytest.mark.parametrize("mode", ["off", "console"])
async def test_s05_ac28_ledger_row_per_node_in_every_mode(mode: str) -> None:
    exporter = InMemorySpanExporter()
    telemetry = build_telemetry(mode, False, exporter=exporter)  # type: ignore[arg-type]
    h = build_harness(
        telemetry=telemetry,
        script=Script(approvals=False, node_usage={"value": usage(tokens=12, cost="0.01")}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    rows = h.backing.node_executions
    assert [r.node for r in rows] == [
        "trigger", "scout", "dedup", "normalise", "value", "margin_risk", "critic", "rank", "learn",
    ]  # fmt: skip
    assert [r.step for r in rows] == list(range(9))
    for row in rows:
        assert (row.run_id, row.source, row.attempt, row.started_at) == (run_id, SOURCE, 1, T0)
        assert row.outcome == "ok" and row.latency_ms >= 0
    value_row = next(r for r in rows if r.node == "value")
    assert (value_row.input_tokens, value_row.cost_usd, value_row.model) == (
        12,
        Decimal("0.01"),
        "fake/small",
    )
    if mode == "console":
        assert len(exporter.get_finished_spans()) == len(rows)
    else:
        assert exporter.get_finished_spans() == ()


async def test_s05_ac18_ops_state_unreadable_fails_step_resumable() -> None:
    holder: dict[str, Any] = {}

    async def scout(state: Any, ctx: NodeContext) -> Any:
        holder["h"].backing.fail("ops_state", "kill_state", ConnectionError("down"))
        return {"offers": [], "usage": m.UsageTotals()}

    h = build_harness(bodies={"scout": scout})
    holder["h"] = h
    run_id = await h.start()
    with pytest.raises(m.StoreUnavailable):
        await h.invoke(run_id)
    snapshot = await h.state(run_id)
    assert h.recorder.counts["dedup"] == 0 and stop_of(snapshot) is None
    assert [r.node for r in h.backing.node_executions if r.node == "dedup"] == []
    assert "dedup" in snapshot.next
    h.backing.clear_failures()
    await h.resume_none(run_id)
    assert (await h.state(run_id)).next == () and h.recorder.counts["dedup"] == 1


async def test_s05_ac32_resume_budget_reconciled_with_ledger() -> None:
    h = build_harness(script=Script(fail_once={"value": ValueError("crash")}))
    run_id = await h.start()
    with pytest.raises(m.NodeAttemptsExhausted):
        await h.invoke(run_id)
    # The crashed attempt spent money that never reached a checkpoint: only the ledger knows.
    await h.ops.record_model_usage(
        m.ModelUsageRow(
            call_id="crashed-attempt",
            run_id=run_id,
            source=SOURCE,
            node="value",
            attempt=1,
            model="fake/frontier",
            input_tokens=10,
            output_tokens=5,
            cost_usd=Decimal("1.00"),
            at=T0,
        )
    )
    calls_before = h.recorder.counts["value"]
    await h.resume_none(run_id)
    assert stop_of(await h.state(run_id)) == "budget_cost"
    assert h.recorder.counts["value"] == calls_before  # the body never re-ran
    assert [a[0] for a in h.alerts.alerts] == ["budget"]


async def test_skipped_stop_writes_ledger_row_and_no_body() -> None:
    h = build_harness()
    run_id = await h.start()
    await h.ops.mark_run(run_id, "stopped", at=T0, stop_reason="killed_global")
    calls: list[int] = []
    wrapped = guard.wrap("value", failing(ValueError("x"), calls), h.deps.guard, h.policies.guard)  # type: ignore[arg-type]
    assert await wrapped({"run_id": run_id, "source": SOURCE}) == {}
    assert calls == [] and [r.outcome for r in h.backing.node_executions] == ["skipped_stop"]
    assert h.alerts.alerts == []


async def test_s05_ac14_retry_sees_spend_of_failed_attempt() -> None:
    seen: list[Decimal] = []
    holder: dict[str, Any] = {}

    async def value(state: Any, ctx: NodeContext) -> Any:
        seen.append(ctx.allowance.remaining_cost_usd)
        await holder["h"].ops.record_model_usage(
            m.ModelUsageRow(
                call_id=f"c{ctx.attempt}",
                run_id=ctx.run_id,
                source=ctx.source,
                node="value",
                attempt=ctx.attempt,
                model="fake/small",
                input_tokens=1,
                output_tokens=1,
                cost_usd=Decimal("0.30"),
                at=T0,
            )
        )
        if ctx.attempt < 3:
            raise m.TransientError("flaky")
        return {}

    h = build_harness(policy_values={"run_max_cost_usd": "0.5"}, bodies={"value": value})
    holder["h"] = h
    run_id = await h.start()
    await h.invoke(run_id)  # attempt 2 spends 0.60 in total: attempt 3 must not run
    assert seen == [Decimal("0.50"), Decimal("0.20")]
    snapshot = await h.state(run_id)
    assert stop_of(snapshot) == "budget_cost"
    assert (await h.ops.usage_totals(run_id)).cost_usd == Decimal("0.60")  # no third call
    assert [a[0] for a in h.alerts.alerts] == ["budget"]
