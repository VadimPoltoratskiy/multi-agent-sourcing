"""P04-T6: `relay expire` over a real in-memory runtime (fake nodes, the demo feed)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_sourcing.bootstrap import common, expire, resume
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.graph.build import run_graph

from ._support import NOW, MutableClock

SOURCE = "feed:demo-deals"


class Env:
    def __init__(self, runtime: common.Runtime, clock: MutableClock, run_id: str) -> None:
        self.runtime = runtime
        self.clock = clock
        self.run_id = run_id
        self.backing = runtime.backing
        assert self.backing is not None
        self.ops: Any = runtime.deps.approval.ops
        self.factory = runtime.wirings["approval"].decision_path

    @property
    def ids(self) -> list[str]:
        return sorted(self.backing.cards)  # type: ignore[union-attr]

    def rt(self) -> resume.ResumeRuntime:
        return self.factory.resume_runtime(self.runtime)

    def path(self) -> Any:
        return self.factory(self.runtime)


@asynccontextmanager
async def started(monkeypatch: pytest.MonkeyPatch, **policy: Any) -> AsyncIterator[Env]:
    clock = MutableClock()
    run_policy = PolicySettings(_env_file=None, **policy)
    async with common.open_runtime(
        settings=WorkerSettings(_env_file=None),
        mode="demo",  # the in-memory wiring has sold history only in demo mode
        postgres=False,
        now=clock,
        policy=run_policy,
    ) as runtime:
        run_id = make_run_id(SOURCE, NOW)
        await runtime.ops_state.mark_run(run_id, "running", at=NOW, source=SOURCE)
        await run_graph(
            runtime.graph, {"run_id": run_id, "source": SOURCE}, runtime.run_config(run_id)
        )
        await runtime.ops_state.mark_run(run_id, "awaiting_approval", at=NOW)

        @asynccontextmanager
        async def reuse(**kwargs: Any) -> AsyncIterator[common.Runtime]:
            yield runtime

        monkeypatch.setattr(expire, "open_runtime", reuse)
        env = Env(runtime, clock, run_id)
        assert len(env.ids) >= 2
        yield env


def settings() -> tuple[SlackSettings, PolicySettings]:
    return SlackSettings(_env_file=None), PolicySettings(_env_file=None)


async def amain(mode: resume.SweepMode) -> int:
    s, p = settings()
    return await expire._amain(mode, s, p)


def test_s04_ac26_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert expire.parse_mode([]) == "run"
    assert expire.parse_mode(["--dry-run"]) == "dry_run"
    assert expire.parse_mode(["--report"]) == "report"
    for bad in (["--dry-run", "--report"], ["--wat"], ["extra"]):
        assert expire.parse_mode(bad) is None
    assert expire.main(["--dry-run", "--report"]) == 2
    assert "usage" in capsys.readouterr().err


async def test_ac12_s04_ac26_expire_default_and_dry_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with started(monkeypatch) as env:
        count = len(env.ids)
        env.clock.advance(hours=25)
        assert await amain("dry_run") == 0
        dry = capsys.readouterr().out.splitlines()
        assert [ln for ln in dry if ln.startswith("would expire")] == [
            f"would expire offer={o[:12]}" for o in env.ids
        ]
        assert dry[-1] == f"expired={count} reconciled=0 orphaned=0"
        assert not env.backing.decisions and not env.backing.draft_pos  # nothing recorded
        assert await amain("run") == 0
        lines = capsys.readouterr().out.splitlines()
        assert sorted(ln for ln in lines if ln.startswith("expired offer=")) == sorted(
            f"expired offer={o[:12]}" for o in env.ids
        )
        assert lines[-1] == f"expired={count} reconciled=0 orphaned=0"
        assert {d.action for d in env.backing.decisions.values()} == {"expired"}
        assert {c.status for c in env.backing.cards.values()} == {"expired"}
        run = await env.runtime.ops_state.get_run(env.run_id)
        assert run is not None and run.status == "completed"
        assert await amain("run") == 0
        assert capsys.readouterr().out.splitlines() == ["expired=0 reconciled=0 orphaned=0"]


async def test_s04_ac9_two_concurrent_sweeps_one_decision_each(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with started(monkeypatch) as env:
        env.clock.advance(hours=25)
        codes = await asyncio.gather(amain("run"), amain("run"))
        assert codes == [0, 0]
        capsys.readouterr()
        assert len(env.backing.decisions) == len(env.ids)
        assert len(env.backing.approval_log) > 0
        recorded = [e for e in env.backing.approval_log if e.event == "decision_recorded"]
        assert len(recorded) == len(env.ids)
        assert [e for e in env.backing.approval_log if e.event == "resumed" and not e.code] and True
        updates = [c for c in env.ops.calls if c[0] == "update_card"]
        assert len(updates) == len(env.ids)  # one effective resume per branch


async def test_s04_ac27_crash_after_record_reconciled(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with started(monkeypatch) as env:
        first = env.ids[0]
        real = resume.resume_offer

        async def crash(offer_id: str, rt: resume.ResumeRuntime) -> Any:
            raise ConnectionError("the process died before resuming")

        monkeypatch.setattr(resume, "resume_offer", crash)
        outcome = await env.path()(
            m.DecisionRequest(offer_id=first, action="approve", via="demo", buyer_id="system:demo")
        )
        assert outcome.outcome == "recorded_resume_pending" and not env.backing.draft_pos
        monkeypatch.setattr(resume, "resume_offer", real)
        assert await amain("run") == 0
        lines = capsys.readouterr().out.splitlines()
        assert f"reconciled offer={first[:12]}" in lines
        assert lines[-1].startswith("expired=0 reconciled=1 orphaned=0")
        assert list(env.backing.draft_pos) == [first]
        assert await amain("run") == 0
        assert len(env.backing.draft_pos) == 1  # reconciled once


async def test_s04_ac39_expire_report_lists_orphaned(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with started(monkeypatch) as env:
        first, second = env.ids[0], env.ids[1]
        await env.runtime.ops_state.set_kill("global", None, True, "os:t", None, NOW)
        await env.path()(
            m.DecisionRequest(offer_id=first, action="approve", via="demo", buyer_id="system:demo")
        )
        await env.runtime.ops_state.set_kill("global", None, False, "os:t", None, NOW)
        calls = len(env.ops.calls)
        decisions = dict(env.backing.decisions)
        capsys.readouterr()  # drop the cards echoed by the demo wiring
        assert await amain("report") == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[0].startswith(f"orphaned offer={first[:12]} buyer=system:demo action=approve")
        assert "stop_reason=killed_global reason=run_stopped" in lines[0]
        assert lines[-1] == "orphaned=1"
        assert len(env.ops.calls) == calls and env.backing.decisions == decisions
        assert second in env.backing.cards and second not in env.backing.decisions
    assert expire.main(["--report", "--dry-run"]) == 2


async def test_s04_ac39_expire_report_rerun_exhausted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async with started(monkeypatch) as env:
        first = env.ids[0]
        for _ in range(8):  # every confirmation fails: the branch never finishes
            env.ops.raise_once("post_confirmation", first, m.TransientError("slack_unavailable"))
        outcome = await env.path()(
            m.DecisionRequest(offer_id=first, action="approve", via="demo", buyer_id="system:demo")
        )
        assert outcome.outcome == "recorded_resume_pending"
        capsys.readouterr()
        assert await amain("dry_run") == 0
        dry = capsys.readouterr().out.splitlines()
        assert f"rerun offer={first[:12]} run={env.run_id}" in dry
        run = await env.runtime.ops_state.get_run(env.run_id)
        assert run is not None and run.resume_attempts == 0  # dry run bumps nothing
        for _ in range(3):
            assert await amain("run") == 0
        capsys.readouterr()
        assert await amain("run") == 0
        assert "orphaned=1" in capsys.readouterr().out.splitlines()[-1]
        assert await amain("report") == 0
        report = capsys.readouterr().out.splitlines()
        assert report[0].startswith(f"orphaned offer={first[:12]} buyer=system:demo")
        assert report[0].endswith("reason=rerun_exhausted") and report[-1] == "orphaned=1"
        # Within its bound, a finishing re-run is counted as reconciled.
    async with started(monkeypatch) as env2:
        second = env2.ids[0]
        env2.ops.raise_once("post_confirmation", second, m.TransientError("x"))
        await env2.path()(
            m.DecisionRequest(offer_id=second, action="approve", via="demo", buyer_id="system:demo")
        )
        capsys.readouterr()
        assert await amain("run") == 0
        out = capsys.readouterr().out.splitlines()
        assert f"reconciled offer={second[:12]}" in out
        assert out[-1].startswith("expired=0 reconciled=1")
    assert InMemorySaver


def test_s04_ac26_expire_never_connects_with_ops_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    decider_url = "postgresql://decider-sentinel@127.0.0.1:1/relay"
    ops_url = "postgresql://ops-sentinel@127.0.0.1:1/relay"
    monkeypatch.setenv("RELAY_DECIDER_DATABASE_URL", decider_url)
    monkeypatch.setenv("RELAY_OPS_DATABASE_URL", ops_url)
    monkeypatch.setenv("RELAY_SLACK_MODE", "console")
    opened: list[str] = []
    spawned: list[tuple[str, dict[str, str]]] = []

    class FakePool:
        async def close(self) -> None:
            return None

    async def open_pool(url: Any, **kwargs: Any) -> FakePool:
        opened.append(url.get_secret_value() if hasattr(url, "get_secret_value") else str(url))
        return FakePool()

    @asynccontextmanager
    async def open_checkpointer_pool(url: Any) -> AsyncIterator[tuple[Any, Any]]:
        opened.append(url.get_secret_value() if hasattr(url, "get_secret_value") else str(url))
        yield InMemorySaver(), FakePool()

    async def spawn_mcp(kind: str, env: Any, stack: Any, **kwargs: Any) -> Any:
        spawned.append((kind, dict(env)))
        return object()

    async def no_sweep(rt: Any, mode: Any) -> resume.SweepReport:
        return resume.SweepReport()

    monkeypatch.setattr(common, "open_pool", open_pool)
    monkeypatch.setattr(common, "open_checkpointer_pool", open_checkpointer_pool)
    monkeypatch.setattr(common, "spawn_mcp", spawn_mcp)
    monkeypatch.setattr(resume, "sweep", no_sweep)
    assert expire.main([]) == 0
    assert capsys.readouterr().out.splitlines() == ["expired=0 reconciled=0 orphaned=0"]
    assert opened and set(opened) == {decider_url}  # never the ops URL
    ops_envs = [env for kind, env in spawned if kind == "ops"]
    assert len(ops_envs) == 1 and ops_envs[0]["RELAY_DATABASE_URL"] == ops_url
    for kind, env in spawned:
        if kind != "ops":
            assert ops_url not in env.values() and decider_url not in env.values()
    assert ops_url not in opened
