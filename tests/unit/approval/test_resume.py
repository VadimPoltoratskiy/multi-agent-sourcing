"""P04-T5: the sweep (expiry, reconciliation, errored-branch re-run) over the resume path."""

from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import resume
from relay_sourcing.domain import models as m

from ._support import (
    NOW,
    RUN,
    Harness,
    LockSpy,
    MutableClock,
    RecordingOpsClient,
    RecordingPoster,
    build_harness,
    make_deps,
    make_rt,
    ops_session,
    record_decision,
    request,
)
from .test_decision_path import Env, log_events, start_env


class LearnSpy:
    """A scripted `learn` body: counts runs and can fail a given number of times."""

    def __init__(self, fail: int = 0) -> None:
        self.runs = 0
        self.fail = fail

    async def __call__(self, state: Any, ctx: Any) -> dict[str, Any]:
        self.runs += 1
        if self.fail > 0:
            self.fail -= 1
            raise RuntimeError("learn exploded")
        return {}


async def run_status(h: Harness) -> m.RunStatus:
    run = await h.ops_state.get_run(RUN)
    assert run is not None
    return run.status


async def test_ac12_expire_records_system_buyer_and_closes_branch(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    learn = LearnSpy()
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2, bodies={"learn": learn})
        env.clock.advance(hours=24)  # exactly at the effective expiry
        dry = await resume.sweep(env.rt, "dry_run")
        assert dry.expired == env.ids and not backing.decisions and learn.runs == 0
        report = await resume.sweep(env.rt, "run")
        assert report.expired == env.ids
        for offer_id in env.ids:
            stored = backing.decisions[offer_id]
            assert (stored.buyer_id, stored.via, stored.action) == (
                "system:expiry",
                "system",
                "expired",
            )
            assert stored.reason == "effective expiry 2026-12-18T09:00:00Z passed"
            assert backing.cards[offer_id].status == "expired"
        assert env.ops.of("update_card") == env.ids and env.ops.of("create_draft_po") == []
        assert learn.runs == 1  # learn ran once, after the last branch
        assert not await env.h.pending() and await run_status(env.h) == "completed"
        assert (await resume.sweep(env.rt, "run")).expired == []


async def test_ac12_run_closes_after_last_branch(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        await env.path(request(a, "reject", reason="no"))
        assert await run_status(env.h) == "awaiting_approval"
        env.clock.advance(hours=25)
        await resume.sweep(env.rt, "run")
        assert backing.decisions[b].action == "expired" and await run_status(env.h) == "completed"


async def test_s04_ac26_expire_sweep_records_and_resumes(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=3)
        a, b, c = env.ids
        await env.path(request(a))  # decided in time, branch finished
        env.clock.advance(hours=30)
        report = await resume.sweep(env.rt, "run")
        assert sorted(report.expired) == sorted([b, c]) and report.orphaned == []
        assert backing.cards[a].status == "confirmed"
        assert {backing.cards[x].status for x in (b, c)} == {"expired"}
        assert len(log_events(backing, "decision_recorded", b)) == 1


async def test_s04_ac27_crash_after_record_reconciled(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        await record_decision(backing, a, "approve")  # recorded; the process died before resuming
        await record_decision(backing, b, "reject")
        assert {backing.cards[x].status for x in (a, b)} == {"decided"}
        dry = await resume.sweep(env.rt, "dry_run")
        assert sorted(dry.reconciled) == sorted([a, b]) and not backing.draft_pos
        report = await resume.sweep(env.rt, "run")
        assert sorted(report.reconciled) == sorted([a, b])
        assert env.ops.of("create_draft_po") == [a] and len(backing.draft_pos) == 1
        assert backing.cards[a].status == "confirmed" and backing.cards[b].status == "rejected"
        again = await resume.sweep(env.rt, "run")
        assert again.reconciled == [] and env.ops.of("create_draft_po") == [a]
        assert await run_status(env.h) == "completed"


async def test_s04_ac39_expire_report_lists_orphaned(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=3)
        a, b, c = env.ids
        # a: approved, then the global kill stops the run (guard-blocked approve).
        await env.h.ops_state.set_kill("global", None, True, "os:t", None, NOW)
        await env.path(request(a))
        await env.h.ops_state.set_kill("global", None, False, "os:t", None, NOW)
        # c: an approve recorded for an offer whose branch has no pending interrupt.
        stray = await build_stray_card(env)
        await record_decision(backing, stray, "approve")
        invocations = len(env.graph.invocations)
        calls = len(env.ops.calls)
        report = await resume.sweep(env.rt, "report")
        assert [(o.offer_id, o.reason) for o in report.orphaned] == [
            (a, "run_stopped"),
            (stray, "no_interrupt"),
        ]
        assert report.orphaned[0].stop_reason == "killed_global"
        assert report.orphaned[0].buyer_id == "b-anna" and report.orphaned[0].action == "approve"
        line = report.orphaned[0].line()
        assert line.startswith(f"orphaned offer={a[:12]} buyer=b-anna action=approve decided_at=")
        assert "stop_reason=killed_global reason=run_stopped" in line
        assert len(env.graph.invocations) == invocations and len(env.ops.calls) == calls
        assert b in backing.cards and c in backing.cards and b not in backing.decisions


async def build_stray_card(env: Env) -> str:
    """A pending card of another run that has no paused graph."""
    from ._support import make_opportunity, seed_opportunity

    other_run = "run:feed:demo-deals:2026-12-17T10:00:00.000000Z"
    stray = await seed_opportunity(env.backing, make_opportunity(77, run_id=other_run))
    await env.ops._inner.post_approval_card(stray)
    return stray.offer.offer_id


async def crash_after_po(env: Env, offer_id: str, *, always: bool = False) -> None:
    if always:
        env.ops.raise_always("post_confirmation", m.TransientError("slack_unavailable"))
    else:
        env.ops.raise_once("post_confirmation", offer_id, m.TransientError("slack_unavailable"))
    outcome = await env.path(request(offer_id))
    assert outcome.outcome == "recorded_resume_pending"


async def test_ac11_crash_after_po_before_checkpoint(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await crash_after_po(env, a)
        assert len(backing.draft_pos) == 1 and not backing.confirmations
        assert (
            backing.cards[a].status == "po_created"
            and await run_status(env.h) == "awaiting_approval"
        )
        report = await resume.sweep(env.rt, "run")  # the only thing that touches the run
        assert len(backing.draft_pos) == 1 and len(backing.confirmations) == 1
        assert backing.cards[a].status == "confirmed"
        assert report.reconciled == [a] and report.reruns == [(a, RUN)]
        rerun = [e for e in log_events(backing, "resumed", a) if e.code == "rerun"]
        assert len(rerun) == 1
        assert await run_status(env.h) == "completed"
        assert env.ops.of("create_draft_po") == [a, a]  # re-entered once, idempotent
        again = await resume.sweep(env.rt, "run")
        assert again.reruns == [] and again.reconciled == [] and len(backing.draft_pos) == 1


async def test_s04_ac27_sweep_rerun_bounded_then_orphaned(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await crash_after_po(env, a, always=True)
        for attempt in range(1, 4):
            before = len(env.ops.of("post_confirmation"))
            report = await resume.sweep(env.rt, "run")
            assert len(env.ops.of("post_confirmation")) == before + 1  # one spy call each
            assert report.reruns == [(a, RUN)] and report.reconciled == []
            run = await env.h.ops_state.get_run(RUN)
            assert run is not None and run.resume_attempts == attempt
        before = len(env.ops.calls)
        fourth = await resume.sweep(env.rt, "run")
        assert fourth.reruns == [] and len(env.ops.calls) == before  # no fourth re-run
        assert [(o.offer_id, o.reason) for o in fourth.orphaned] == [(a, "rerun_exhausted")]
        listing = await resume.sweep(env.rt, "report")
        assert [(o.offer_id, o.reason) for o in listing.orphaned] == [(a, "rerun_exhausted")]
        assert "reason=rerun_exhausted" in listing.orphaned[0].line()
        exhausted = [
            e
            for e in backing.approval_log
            if e.event == "resume_anomaly" and e.code == "resume_exhausted"
        ]
        assert len(exhausted) == 1
        assert await run_status(env.h) == "awaiting_approval"


async def test_s04_ac27_sweep_rerun_kill_gated(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await crash_after_po(env, a)
        await env.h.ops_state.set_kill("global", None, True, "os:t", "stop", NOW)
        calls = len(env.ops.calls)
        blocked = await resume.sweep(env.rt, "run")
        assert blocked.blocked == [RUN] and blocked.reruns == [] and len(env.ops.calls) == calls
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.resume_attempts == 0  # no attempt consumed
        await env.h.ops_state.set_kill("global", None, False, "os:t", None, NOW)
        done = await resume.sweep(env.rt, "run")
        assert done.reconciled == [a] and backing.cards[a].status == "confirmed"


async def test_s04_ac27_sweep_reruns_errored_learn(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    learn = LearnSpy(fail=1)
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1, bodies={"learn": learn})
        a = env.ids[0]
        outcome = await env.path(request(a))  # the last branch finishes, then learn raises
        assert outcome.outcome == "recorded_resume_pending" and learn.runs == 1
        assert await run_status(env.h) == "awaiting_approval"
        calls = len(env.ops.calls)
        report = await resume.sweep(env.rt, "run")
        assert learn.runs == 2 and len(env.ops.calls) == calls  # only `learn` ran again
        assert report.reruns == [(None, RUN)] and report.reconciled == [RUN]
        assert await run_status(env.h) == "completed"


async def test_s04_ac27_sweep_dry_run_lists_rerun(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await crash_after_po(env, a)
        invocations = len(env.graph.invocations)
        report = await resume.sweep(env.rt, "dry_run")
        assert report.reruns == [(a, RUN)]
        run = await env.h.ops_state.get_run(RUN)
        assert run is not None and run.resume_attempts == 0
        assert len(env.graph.invocations) == invocations and not backing.confirmations


async def test_resume_runtime_from_runtime_reads_policy() -> None:
    from relay_sourcing.bootstrap import common
    from relay_sourcing.config import PolicySettings, SlackSettings

    policy = PolicySettings(_env_file=None, resume_max_attempts=5)
    async with common.open_runtime(
        settings=SlackSettings(_env_file=None), mode="decider", postgres=False, policy=policy
    ) as runtime:
        wiring = runtime.wirings["approval"]
        rt = resume.ResumeRuntime.from_runtime(runtime, wiring, wiring.decision_path.buyers)
        assert rt.resume_max_attempts == 5 and rt.providers_are_fake and rt.slack_mode == "console"
        assert rt.decisions is wiring.decisions and rt.thread_lock is wiring.thread_lock
        assert rt.graph is runtime.graph and rt.ops_state is runtime.ops_state
        assert {b.buyer_id for b in rt.buyers.buyers} == {"b-anna", "b-ben"}
    assert LockSpy and MutableClock and Harness and RecordingOpsClient and make_rt and build_harness
