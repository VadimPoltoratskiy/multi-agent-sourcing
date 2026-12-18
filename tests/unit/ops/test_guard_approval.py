"""T5: the guard in approval branches, the kill switch and alerts (INV-AC10)."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters.alerts import clean_detail
from relay_sourcing.domain import models as m
from relay_sourcing.graph import guard
from relay_sourcing.graph.build import pending_interrupts

from ._support import OTHER, SOURCE, T0, Harness, Script, build_harness, usage

PO_CALLS = ("create_draft_po", "post_confirmation")


async def two_waiting(h: Harness, source: str = SOURCE) -> tuple[str, list[str]]:
    run_id = await h.start(source)
    await h.invoke(run_id, source)
    snapshot = await h.state(run_id)
    ids = sorted(pending_interrupts(snapshot))
    assert len(ids) == 2
    return run_id, ids


def po_calls(h: Harness) -> list[tuple[str, str]]:
    return [call for call in h.spy.calls if call[0] in PO_CALLS]


async def kill(h: Harness, scope: str = "global", source: str | None = None) -> None:
    await h.ops.set_kill(scope, source, True, "os:test", "drill", T0)  # type: ignore[arg-type]


async def test_s05_ac10_global_kill_stops_all() -> None:
    h = build_harness(script=Script(approvals=False))
    await kill(h)
    first, second = await h.start(SOURCE), await h.start(OTHER, T0 + timedelta(seconds=1))
    await h.invoke(first, SOURCE)
    await h.invoke(second, OTHER)
    for run_id in (first, second):
        assert (await h.state(run_id)).values["stop_reason"] == "killed_global"
        run = await h.ops.get_run(run_id)
        assert run is not None and run.status == "stopped"
    assert h.recorder.counts["scout"] == 0
    assert sorted(a[0] for a in h.alerts.alerts) == ["kill", "kill"]


async def test_s05_ac10_source_kill_stops_one() -> None:
    h = build_harness(script=Script(approvals=False))
    await kill(h, "source", SOURCE)
    stopped = await h.start(SOURCE)
    other = await h.start(OTHER, T0 + timedelta(seconds=1))
    await h.invoke(stopped, SOURCE)
    await h.invoke(other, OTHER)
    assert (await h.state(stopped)).values["stop_reason"] == "killed_source"
    done = await h.state(other)
    assert done.values.get("stop_reason") is None and done.next == ()
    assert h.recorder.counts["learn"] == 1


@pytest.mark.parametrize("approved_index", [0, 1])
async def test_s05_ac10_kill_blocks_po_after_approval(approved_index: int) -> None:
    h = build_harness()
    run_id, ids = await two_waiting(h)
    approved = ids[approved_index]
    await h.decide(run_id, approved)
    await kill(h)
    await h.resume_approval(run_id, approved)
    snapshot = await h.state(run_id)
    assert snapshot.values["stop_reason"] == "killed_global" and snapshot.next == ()
    assert po_calls(h) == [] and h.backing.draft_pos == {} and h.backing.confirmations == {}
    run = await h.ops.get_run(run_id)
    assert run is not None and (run.status, run.stop_reason) == ("stopped", "killed_global")
    ((kind, key, _, _, detail),) = h.alerts.alerts
    assert (kind, key) == ("kill", f"kill:{run_id}")
    assert detail["blocked_offer_ids"] == [approved]  # also when the other branch comes first
    assert detail["node"] == "approval" and detail["stop_reason"] == "killed_global"


async def test_s05_ac15_approval_exempt_from_deadline_and_steps() -> None:
    now = [T0]
    h = build_harness(
        policy_values={"run_max_steps": 8, "run_deadline_s": 60}, clock=lambda: now[0]
    )
    run_id, ids = await two_waiting(h)
    assert (await h.state(run_id)).values["steps"] == 8  # the step limit is already reached
    now[0] = T0 + timedelta(days=2)  # and the deadline is long past
    await h.decide(run_id, ids[0])
    await h.resume_approval(run_id, ids[0])
    assert (ids[0], "create_draft_po") in [(o, c) for c, o in h.spy.calls]
    assert h.recorder.counts["learn"] == 0  # the second branch still waits
    snapshot = await h.state(run_id)
    assert snapshot.values.get("stop_reason") is None
    await h.decide(run_id, ids[1], "reject")
    await h.resume_approval(run_id, ids[1])
    assert (await h.state(run_id)).next == () and h.recorder.counts["learn"] == 1


async def test_s05_ac15_resumed_branch_stops_on_cost_in_ledger() -> None:
    h = build_harness()
    run_id, ids = await two_waiting(h)
    await h.ops.record_model_usage(
        m.ModelUsageRow(
            call_id="spent",
            run_id=run_id,
            source=SOURCE,
            node="value",
            attempt=1,
            model="fake/frontier",
            input_tokens=1,
            output_tokens=1,
            cost_usd=Decimal("1.00"),
            at=T0,
        )
    )
    await h.decide(run_id, ids[0])
    await h.resume_approval(run_id, ids[0])
    assert (await h.state(run_id)).values["stop_reason"] == "budget_cost"
    assert po_calls(h) == []


async def test_s05_ac31_stopped_run_skips_later_branches() -> None:
    h = build_harness()
    run_id, ids = await two_waiting(h)
    bodies_before = h.recorder.counts["approval"]
    await h.decide(run_id, ids[0])
    await kill(h)
    await h.resume_approval(run_id, ids[0])
    # The sibling re-executes in the same superstep and is stopped as well.
    skipped = [
        r for r in h.backing.node_executions if r.node == "approval" and r.outcome == "skipped_stop"
    ]
    assert len(skipped) == 2 and h.recorder.counts["approval"] == bodies_before
    assert len(h.alerts.alerts) == 1
    await h.ops.set_kill("global", None, False, "os:test", None, T0)
    await h.resume_none(run_id)
    assert h.recorder.counts["approval"] == bodies_before and h.recorder.counts["learn"] == 0
    assert po_calls(h) == [] and len(h.alerts.alerts) == 1
    # Guard level: the run row is stopped and the kill is off: a branch call is skipped.
    calls: list[int] = []

    async def body(state: Any, ctx: Any) -> Any:
        calls.append(1)
        return {}

    wrapped = guard.wrap("approval", body, h.deps.guard, h.policies.guard)
    payload = {"run_id": run_id, "source": SOURCE, "offer_id": ids[1]}
    assert await wrapped(payload) == {} and calls == []
    learn = guard.wrap("learn", body, h.deps.guard, h.policies.guard)
    assert await learn({"run_id": run_id, "source": SOURCE}) == {} and calls == []
    assert len(h.alerts.alerts) == 1


async def test_s05_ac34_blocked_approval_listed_no_later_po() -> None:
    h = build_harness()
    run_id, ids = await two_waiting(h)
    await h.decide(run_id, ids[1])
    decision = await h.decisions.approval_for(ids[1])
    await kill(h)
    await h.resume_approval(run_id, ids[1])
    assert h.alerts.alerts[0][4]["blocked_offer_ids"] == [ids[1]]
    await h.ops.set_kill("global", None, False, "os:test", None, T0)
    await h.resume_none(run_id)
    fresh = await h.start(SOURCE, T0 + timedelta(minutes=5))
    await h.invoke(fresh, SOURCE)  # the same offers: dedup finds them seen, nothing to approve
    assert po_calls(h) == []
    assert await h.decisions.approval_for(ids[1]) == decision
    assert (await h.state(fresh)).next == ()


async def test_s05_ac27_one_alert_per_key_after_resume() -> None:
    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    await h.resume_none(run_id)
    await h.resume_none(run_id)
    wrapped = guard.wrap("dedup", _noop, h.deps.guard, h.policies.guard)
    state = {
        "run_id": run_id,
        "source": SOURCE,
        "usage": usage(tokens=150),
        "budget": (await h.state(run_id)).values["budget"],
    }
    await wrapped(state)
    await wrapped(state)
    assert [a[1] for a in h.alerts.alerts] == [f"budget:{run_id}"]


async def _noop(state: Any, ctx: Any) -> Any:
    return {}


async def test_s05_ac27_budget_alert() -> None:
    h = build_harness(
        policy_values={"run_max_cost_usd": "0.5"},
        script=Script(node_usage={"scout": usage(cost="0.60", tokens=40)}),
    )
    run_id = await h.start()
    await h.invoke(run_id)
    ((kind, _, rid, source, detail),) = h.alerts.alerts
    assert (kind, rid, source) == ("budget", run_id, SOURCE)
    assert detail["stop_reason"] == "budget_cost" and detail["node"] == "dedup"
    assert detail["consumed"]["cost_usd"] == "0.60"  # type: ignore[index]
    assert detail["consumed"]["input_tokens"] == 40  # type: ignore[index]
    assert detail["limit"] == {"cost_usd": "0.50", "max_tokens": h.policy.run_max_tokens}
    assert detail["blocked_offer_ids"] == []
    assert clean_detail(detail) == detail  # only enums, ids, counts, tokens, money, node names
