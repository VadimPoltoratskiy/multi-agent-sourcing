"""P04-T5: the single decision path and the single resume path (SPEC-04 flowchart order)."""

import asyncio
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import resume
from relay_sourcing.domain import models as m

from ._support import (
    ANNA,
    BEN,
    NOW,
    RUN,
    GraphSpy,
    Harness,
    LockSpy,
    MutableClock,
    RecordingOpsClient,
    RecordingPoster,
    build_harness,
    make_deps,
    make_rt,
    ops_session,
    request,
)


def log_events(
    backing: fakes.InMemoryBacking, event: str, offer_id: str | None = None
) -> list[Any]:
    return [
        e
        for e in backing.approval_log
        if e.event == event and (offer_id is None or e.offer_id == offer_id)
    ]


class Env:
    """A started graph (3 opportunities), its ops client spy and a resume runtime."""

    def __init__(self, harness: Harness, ops: RecordingOpsClient, poster: RecordingPoster) -> None:
        self.h = harness
        self.ops = ops
        self.poster = poster
        self.backing = harness.backing
        self.clock = MutableClock()
        self.lock = LockSpy()
        self.graph = GraphSpy(harness.graph, self.lock)
        self.rt = make_rt(harness, clock=self.clock, lock=self.lock, graph=self.graph)
        self.path = resume.make_decision_path(self.rt)
        self.ids = [o.offer.offer_id for o in harness.opportunities]


async def start_env(
    backing: fakes.InMemoryBacking, client: Any, poster: RecordingPoster, **kwargs: Any
) -> Env:
    ops = RecordingOpsClient(client)
    harness = await build_harness(ops, backing, **kwargs)
    await harness.start()
    return Env(harness, ops, poster)


def slack_request(offer_id: str, action: m.DecisionAction = "approve", **kwargs: Any) -> Any:
    return m.DecisionRequest(
        offer_id=offer_id,
        action=action,
        via="slack",
        slack_team_id=ANNA.team_id,
        slack_user_id=ANNA.user_id,
        **kwargs,
    )


async def test_s04_ac8_single_decision_path_first_wins(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster)
        a, b, c = env.ids
        via_slack = await env.path(slack_request(a))
        via_console = await env.path(request(b, "reject", reason="too risky"))
        via_demo = await env.path(request(c, "approve", via="demo", buyer="system:demo"))
        assert [o.outcome for o in (via_slack, via_console, via_demo)] == ["recorded"] * 3
        assert [backing.decisions[o].via for o in (a, b, c)] == ["slack", "console", "demo"]
        assert backing.decisions[a].buyer_id == "b-anna"
        # Later attempts (any entry point) change nothing.
        before = dict(backing.decisions)
        again = await env.path(request(a, "reject", reason="changed my mind"))
        assert again.outcome == "already_decided"
        assert again.decision == before[a] and again.decision is not None
        assert again.message == "Already decided: approve by b-anna at 2026-12-17T09:00:00Z."
        assert backing.decisions == before


async def test_s04_ac8_sweep_decision_via_system(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        env.clock.advance(hours=25)
        report = await resume.sweep(env.rt, "run")
        stored = backing.decisions[env.ids[0]]
        assert (stored.via, stored.buyer_id, stored.action) == (
            "system",
            "system:expiry",
            "expired",
        )
        assert report.expired == env.ids


async def test_s04_ac9_duplicate_no_resume(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster)
        a = env.ids[0]
        first = await env.path(slack_request(a))
        invocations = len(env.graph.invocations)
        for duplicate in (
            slack_request(a),  # double click / Slack redelivery
            request(a, "approve"),  # repeated relay decide
            request(a, "approve", via="demo", buyer="system:demo"),
        ):
            second = await env.path(duplicate)
            assert second.outcome == "already_decided" and second.decision == first.decision
        assert len(env.graph.invocations) == invocations  # no second resume
        assert len(log_events(backing, "decision_duplicate", a)) == 3
        assert len(log_events(backing, "decision_recorded", a)) == 1
        assert len(log_events(backing, "resumed", a)) == 1
        assert env.ops.of("create_draft_po") == [a] and env.ops.of("post_confirmation") == [a]
        assert len(backing.draft_pos) == 1


async def test_s04_ac9_click_racing_sweeper(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        env.clock.advance(hours=24, seconds=-1)  # the click is still in time
        click = env.path(slack_request(env.ids[0]))
        sweep_task = resume.sweep(env.rt, "run")
        outcomes = await asyncio.gather(click, sweep_task)
        decisions = list(backing.decisions.values())
        assert len(decisions) == 1
        assert outcomes[0].outcome in ("recorded", "already_decided")
        resumed = [i for i in env.graph.invocations if hasattr(i[0], "resume")]
        assert len(resumed) == 1  # one effective resume of the one pending interrupt


async def test_s04_ac9_two_sweeps_one_resume(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        env.clock.advance(hours=25)
        await asyncio.gather(resume.sweep(env.rt, "run"), resume.sweep(env.rt, "run"))
        assert len(backing.decisions) == 2
        assert {d.buyer_id for d in backing.decisions.values()} == {"system:expiry"}
        for offer_id in env.ids:
            assert len(log_events(backing, "decision_recorded", offer_id)) == 1
            assert backing.cards[offer_id].status == "expired"
        assert env.ops.of("update_card").count(env.ids[0]) == 1


async def test_s04_ac10_resume_by_interrupt_id_thread_from_card(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster)
        a = env.ids[0]
        pending = await env.h.pending()
        outcome = await env.path(slack_request(a))
        assert outcome.outcome == "recorded"
        resumes = [(i, t, n) for i, t, n in env.graph.invocations if hasattr(i, "resume")]
        assert len(resumes) == 1
        command, thread, lock_events = resumes[0]
        assert command.resume == {pending[a]: a}  # interrupt id -> offer id, never the decision
        assert thread == backing.cards[a].thread_id == RUN
        # The invocation happened inside the thread lock (entered, not yet exited).
        assert env.lock.events[: lock_events + 1].count(("enter", thread)) >= 1
        assert env.lock.events[:lock_events][-1] == ("enter", thread)


async def test_s04_ac12_resume_not_pending_is_noop(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        assert (await env.path(slack_request(a))).outcome == "recorded"
        calls = len(env.ops.calls)
        assert await resume.resume_offer(a, env.rt) == "noop"
        assert len(env.ops.calls) == calls  # nothing re-executed
        assert len(log_events(backing, "resume_noop", a)) == 1
        with pytest.raises(LookupError):
            await resume.resume_offer("e" * 64, env.rt)


async def test_s04_ac15_unknown_buyer_refused_click_and_submit(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster)
        a = env.ids[0]
        stranger = m.DecisionRequest(
            offer_id=a, action="approve", via="slack", slack_team_id="T9", slack_user_id="U9"
        )
        missing = m.DecisionRequest(offer_id=a, action="approve", via="slack")
        for req in (
            stranger,
            missing,
            request(a, buyer="b-nobody"),
            request(a, buyer="system:expiry"),
        ):
            outcome = await env.path(req)
            assert (outcome.outcome, outcome.refusal) == ("refused", "unknown_buyer")
            assert outcome.message == "You are not registered as a Relay buyer."
        assert not backing.decisions and env.ops.of("create_draft_po") == []
        refused = log_events(backing, "decision_refused", a)
        assert len(refused) == 4 and {e.code for e in refused} == {"unknown_buyer"}
        assert refused[0].actor == "slack:T9:U9"  # ids only (D-6)
        assert backing.cards[a].status == "pending" and not env.graph.invocations


async def test_s04_ac15_out_of_category_refused(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        ben = m.DecisionRequest(
            offer_id=a,
            action="approve",
            via="slack",
            slack_team_id=BEN.team_id,
            slack_user_id=BEN.user_id,
        )
        outcome = await env.path(ben)
        assert (outcome.outcome, outcome.refusal) == ("refused", "category")
        assert outcome.message == "You are not authorised for category laptops_computers."
        assert not backing.decisions
        assert log_events(backing, "decision_refused", a)[0].code == "category"


async def test_s04_ac15_console_wrong_mode_and_demo_rules(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        socket_rt = make_rt(env.h, slack_mode="socket", graph=env.graph, lock=env.lock)
        outcome = await resume.make_decision_path(socket_rt)(request(a))
        assert (outcome.outcome, outcome.refusal) == ("refused", "mode")
        assert not backing.decisions


@pytest.mark.parametrize("text", ["0", "-1", "2.5", "abc", "13", ""])
async def test_s04_ac16_quantity_bounds(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, text: str
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        outcome = await env.path(request(env.ids[0], "edit", quantity=text))
        assert (outcome.outcome, outcome.refusal) == ("refused", "quantity")
        assert outcome.message == "Enter a whole number from 1 to 12."
        assert not backing.decisions


@pytest.mark.parametrize("text", [None, "", "   ", "x" * 501])
async def test_s04_ac16_reason_bounds(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, text: str | None
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        outcome = await env.path(request(env.ids[0], "reject", reason=text))
        assert (outcome.outcome, outcome.refusal) == ("refused", "reason")
        assert not backing.decisions and backing.cards[env.ids[0]].status == "pending"


async def test_s04_ac17_max_po_refused(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        # 20 x 250.01 = 5000.20 (one cent over anna's limit of 5000.00 is 5000.01).
        env = await start_env(backing, client, poster, count=1, price="250.01", quantity=20)
        a = env.ids[0]
        over = await env.path(request(a))
        assert (over.outcome, over.refusal) == ("refused", "max_po")
        assert over.message == "PO value $5000.20 exceeds your limit of $5000.00."
        assert not backing.decisions
        edit = await env.path(request(a, "edit", quantity="19"))  # 4750.19 fits
        assert edit.outcome == "recorded" and backing.decisions[a].quantity == 19
        assert backing.draft_pos[a].quantity == 19


async def test_s04_ac17_value_equal_to_limit_accepted(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1, price="250.00", quantity=20)
        assert (await env.path(request(env.ids[0]))).outcome == "recorded"


async def test_s04_ac18_click_after_expiry_refused(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        expiry = backing.cards[a].effective_expires_at
        env.clock.at = expiry
        outcome = await env.path(request(a))
        assert (outcome.outcome, outcome.refusal) == ("refused", "expired")
        assert outcome.message == "This offer expired at 2026-12-18T09:00:00Z."
        assert not backing.decisions
        env.clock.advance(seconds=-1)
        assert (await env.path(request(a))).outcome == "recorded"


async def test_s04_ac15_no_pending_card(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        for offer_id in ("f" * 64, "short"):
            outcome = await env.path(request(offer_id))
            assert (outcome.outcome, outcome.refusal) == ("refused", "no_pending_card")
            assert outcome.message == "This offer is not awaiting a decision."
        assert not backing.decisions


async def test_s04_ac34_last_resume_marks_run_completed(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        marked: list[tuple[str, str]] = []
        real = env.h.ops_state.mark_run

        async def spy(run_id: str, status: Any, **kwargs: Any) -> bool:
            marked.append((run_id, status))
            return await real(run_id, status, **kwargs)

        env.h.ops_state.mark_run = spy  # type: ignore[method-assign]
        await env.path(request(a))
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.status == "awaiting_approval" and marked == []
        await env.path(request(b))
        assert marked == [(RUN, "completed")]
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.status == "completed"


async def test_s04_ac36_demo_via_requires_fakes_and_demo_buyer(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster, demo_allowed=True)) as client:
        env = await start_env(backing, client, poster, count=3, price="900.00")
        a, b, c = env.ids
        real_rt = make_rt(env.h, fake_providers=False, graph=env.graph, lock=env.lock)
        approve = request(a, "approve", via="demo", buyer="system:demo")
        refused_real = await resume.make_decision_path(real_rt)(approve)
        assert (refused_real.outcome, refused_real.refusal) == ("refused", "demo_not_allowed")
        wrong_buyer = await env.path(request(a, "approve", via="demo", buyer="b-anna"))
        assert wrong_buyer.refusal == "demo_not_allowed"
        assert not backing.decisions
        ok = await env.path(approve)
        edit = await env.path(request(b, "edit", via="demo", buyer="system:demo", quantity="1"))
        reject = await env.path(
            request(c, "reject", via="demo", buyer="system:demo", reason="demo reject")
        )
        assert [o.outcome for o in (ok, edit, reject)] == ["recorded"] * 3
        assert backing.draft_pos[a].quantity == 12 and backing.draft_pos[b].quantity == 1
        assert c not in backing.draft_pos and backing.decisions[c].reason == "demo reject"
        no_reason = await env.path(request(c, "reject", via="demo", buyer="system:demo"))
        assert no_reason.outcome == "already_decided"


async def test_s04_ac36_demo_reject_needs_reason(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster, demo_allowed=True)) as client:
        env = await start_env(backing, client, poster, count=1)
        outcome = await env.path(request(env.ids[0], "reject", via="demo", buyer="system:demo"))
        assert (outcome.outcome, outcome.refusal) == ("refused", "reason")


async def test_s04_ac36_decide_alias_same_path(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        via_alias = await resume.decide(env.rt, request(a))
        via_path = await env.path(request(b))
        assert via_alias.outcome == via_path.outcome == "recorded"
        assert via_alias.message == via_path.message
        assert env.ops.of("create_draft_po") == [a, b]  # the same spy calls per request
        assert (await resume.decide(env.rt, request(a))).outcome == "already_decided"


async def test_s04_ac40_kill_blocked_approval_no_po_after_release(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await env.h.ops_state.set_kill("global", None, True, "os:test", "test", NOW)
        outcome = await env.path(request(a))
        assert outcome.outcome == "recorded" and a in backing.decisions  # the decision is kept
        assert env.ops.of("create_draft_po") == [] and env.ops.of("post_confirmation") == []
        assert env.ops.of("update_card") == [] and backing.cards[a].status == "decided"
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.status == "stopped"
        await env.h.ops_state.set_kill("global", None, False, "os:test", None, NOW)
        report = await resume.sweep(env.rt, "run")
        assert report.reconciled == [] and [o.offer_id for o in report.orphaned] == [a]
        assert report.orphaned[0].reason == "run_stopped"
        await env.h.graph.ainvoke(None, env.h.config(), durability="sync", version="v2")
        assert env.ops.of("create_draft_po") == [] and not backing.draft_pos
        assert backing.cards[a].status == "decided"


async def test_s04_ac41_decision_on_stopped_run_recorded_not_resumed(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        await env.h.ops_state.mark_run(RUN, "stopped", at=NOW, stop_reason="killed_global")
        calls = len(env.ops.calls)
        invocations = len(env.graph.invocations)
        outcome = await env.path(request(a))
        assert outcome.outcome == "recorded_run_stopped" and a in backing.decisions
        assert "stopped by an operator" in outcome.message
        assert len(env.ops.calls) == calls and len(env.graph.invocations) == invocations
        assert backing.cards[a].status == "decided"
        env.clock.advance(hours=25)
        report = await resume.sweep(env.rt, "run")
        assert backing.decisions[b].action == "expired"  # recorded...
        assert len(env.graph.invocations) == invocations  # ...not resumed
        assert env.ops.of("update_card") == [] and report.reconciled == []
        listing = await resume.sweep(env.rt, "report")
        assert [(o.offer_id, o.reason, o.stop_reason) for o in listing.orphaned] == [
            (a, "run_stopped", "killed_global")
        ]
        assert not any(i for i in env.graph.invocations[invocations:])


async def test_ac11_double_click_one_po(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        results = await asyncio.gather(
            env.path(slack_request(a)), env.path(slack_request(a)), env.path(slack_request(a))
        )
        assert sorted(r.outcome for r in results) == ["already_decided"] * 2 + ["recorded"]
        assert len(backing.draft_pos) == 1 and len(backing.confirmations) == 1
        assert env.ops.of("create_draft_po") == [a] and env.ops.of("post_confirmation") == [a]
        assert len(poster.updates) == 1


async def test_ac14_reject_reason_stored_with_offer(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        dirty = "  Battery\x07 health <b>unknown</b>‮\n second line  "
        outcome = await env.path(request(a, "reject", reason=dirty))
        assert outcome.outcome == "recorded"
        stored = backing.decisions[a].reason
        assert stored == "Battery health <b>unknown</b>\n second line"  # controls stripped
        state = (await env.h.graph.aget_state(env.h.config())).values
        assert state["decisions"][a].reason == stored  # AC-14: reason in state


async def test_s04_ac32_decision_events(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        await env.path(request(a, "approve", os_user="alice"))
        await env.path(request(a, "approve", os_user="alice"))
        await env.path(request(b, "reject", reason=None))  # refused: reason
        by_event = {e.event: e for e in backing.approval_log if e.offer_id == a}
        assert by_event["decision_recorded"].via == "console"
        assert by_event["decision_recorded"].os_user == "alice"
        assert by_event["decision_recorded"].actor == "b-anna"
        assert by_event["decision_duplicate"].os_user == "alice"
        assert len(log_events(backing, "resumed", a)) == 1
        assert log_events(backing, "decision_refused", b)[0].code == "reason"
        await resume.resume_offer(a, env.rt)
        assert len(log_events(backing, "resume_noop", a)) == 1
        # No raw payload column: only the closed ApprovalLogEntry fields exist.
        assert set(m.ApprovalLogEntry.model_fields) == {
            "at", "offer_id", "event", "actor", "via", "code", "os_user",
        }  # fmt: skip


async def test_store_unavailable_before_record_records_nothing(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        backing.fail("decisions", "record_decision", m.StoreUnavailable("decisions"))
        outcome = await env.path(request(env.ids[0]))
        assert outcome.outcome == "store_unavailable"
        assert outcome.message == "Could not record your decision; please try again."
        backing.clear_failures()
        assert not backing.decisions
        assert (await env.path(request(env.ids[0]))).outcome == "recorded"


async def test_failure_after_record_is_resume_pending(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        env.ops.raise_once("create_draft_po", a, m.TransientError("boom"))
        outcome = await env.path(request(a))
        assert outcome.outcome == "recorded_resume_pending" and a in backing.decisions
        assert outcome.message == "Decision recorded; processing will complete shortly."
