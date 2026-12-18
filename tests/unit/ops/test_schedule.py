"""T8: `relay schedule` over scripted graphs with an injected clock, sleep and spawner."""

import asyncio
import importlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.bootstrap import (
    common,
    wire_approval,
    wire_decision,
    wire_learn,
    wire_ops,
    wire_scout,
    wire_valuation,
)
from relay_sourcing.bootstrap import schedule as schedule_module
from relay_sourcing.bootstrap.schedule import Scheduler, build_scheduler
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import parse_run_id
from relay_sourcing.graph.build import build_graph

from ._support import (
    CHATTY,
    OTHER,
    SOURCE,
    T0,
    Harness,
    Recorder,
    Script,
    build_harness,
    scripted_bodies,
    usage,
)


class StubPool:
    async def close(self) -> None:
        return None


class Box:
    """A settable clock."""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Proc:
    def __init__(self, code: int = 0) -> None:
        self.code = code

    async def wait(self) -> int:
        return self.code

    def kill(self) -> None:
        return None


def _listing(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir())


class Spawns:
    def __init__(self, code: int = 0) -> None:
        self.calls: list[tuple[list[str], dict[str, str], Path, list[str]]] = []
        self.code = code

    async def __call__(self, argv: Any, env: Any, cwd: Path) -> Proc:
        self.calls.append((list(argv), dict(env), cwd, _listing(cwd)))
        return Proc(self.code)


async def no_sleep(seconds: float) -> None:
    return None


def worker(**values: Any) -> WorkerSettings:
    return WorkerSettings(_env_file=None, **values)


def make(
    tmp_path: Path, box: Box | None = None, *, settings: WorkerSettings | None = None, **kwargs: Any
) -> tuple[Harness, Scheduler, Spawns, Box]:
    box = box or Box()
    values = {"data_dir": str(tmp_path), "expire_sweep_s": 0, **kwargs.pop("policy_values", {})}
    h = build_harness(clock=box, policy_values=values, **kwargs)
    settings = settings or worker()
    spawns = Spawns()
    sched = build_scheduler(
        h.runtime(settings), settings, clock=box, sleep=no_sleep, spawner=spawns
    )
    return h, sched, spawns, box


async def step(sched: Scheduler, box: Box, seconds: float = 0) -> None:
    box.advance(seconds)
    await sched.tick()
    await sched.drain()


def runs_of(h: Harness, source: str) -> list[m.RunRecord]:
    return sorted(
        (r for r in h.backing.runs.values() if r.source == source), key=lambda r: r.started_at
    )


async def test_ac01_schedule_fire_runs_only_that_source(tmp_path: Path) -> None:
    h, sched, _, box = make(tmp_path)
    await step(sched, box)
    assert {parse_run_id(r.run_id)[0] for r in sched.results if r.run_id} == {SOURCE, OTHER}
    before = len(h.backing.runs)
    await step(sched, box, 301)  # past demo-deals' 300 s, well before the 3600 s pricelist
    assert len(h.backing.runs) == before + 1
    newest = max(h.backing.runs.values(), key=lambda r: r.started_at)
    assert newest.source == SOURCE and newest.started_at == T0 + timedelta(seconds=301)
    late = [r for r in h.backing.node_executions if r.started_at > T0]
    assert late and {r.source for r in late} == {SOURCE}  # the other source's feed is not touched
    state = (await h.state(newest.run_id)).values
    assert state["source"] == SOURCE


FAILING = Script(source_usage={SOURCE: {"scout": usage(tokens=150)}})


async def test_ac02_open_breaker_skips_until_cooldown(tmp_path: Path) -> None:
    h, sched, _, box = make(tmp_path, policy_values={"run_max_tokens": 100}, script=FAILING)
    for _ in range(10):
        await step(sched, box)
        box.advance(301)
    rows = runs_of(h, SOURCE)
    statuses = [(r.status, r.skip_reason, r.trial) for r in rows]
    assert statuses[:3] == [("stopped", None, False)] * 3
    breaker = await h.ops.get_breaker(SOURCE)
    assert breaker.state == "open" and breaker.consecutive_failures >= 3
    skipped = [r for r in rows if r.status == "skipped"]
    assert skipped and all(r.skip_reason == "breaker_open" for r in skipped)
    assert [r.status for r in rows[3:8]] == ["skipped"] * 5
    assert rows[8].trial is True and rows[8].status == "stopped"  # the first fire after cooldown


async def test_ac02_other_sources_unaffected(tmp_path: Path) -> None:
    async def scenario(script: Script) -> tuple[Any, ...]:
        h, sched, _, box = make(tmp_path, policy_values={"run_max_tokens": 100}, script=script)
        for _ in range(5):
            await step(sched, box)
            box.advance(301)
        (row,) = runs_of(h, OTHER)
        return (
            row.status,
            row.totals,
            sorted(k for k, v in h.backing.offers.items() if v.offer.source == OTHER),
            [
                c
                for c in h.spy.calls
                if c[1] in {k for k, v in h.backing.offers.items() if v.offer.source == OTHER}
            ],
        )

    assert await scenario(FAILING) == await scenario(Script())


async def test_s05_ac4_overlap_skipped(tmp_path: Path) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def gate(ctx: Any) -> None:
        entered.set()
        await release.wait()

    h, sched, _, box = make(
        tmp_path,
        script=Script(gates={"scout": gate}),
        sources={SOURCE: build_harness().policies.trigger.sources[SOURCE]},
    )
    await sched.tick()
    await asyncio.wait_for(entered.wait(), 5)
    box.advance(301)
    await sched.tick()
    for _ in range(100):
        if any(r.status == "skipped" for r in h.backing.runs.values()):
            break
        await asyncio.sleep(0)
    skipped = [r for r in h.backing.runs.values() if r.status == "skipped" and r.source == SOURCE]
    assert [r.skip_reason for r in skipped] == ["overlap"]
    release.set()
    await sched.drain()


def many_sources(h: Harness, count: int) -> dict[str, m.SourceConfig]:
    base = h.policies.trigger.sources[SOURCE]
    return {f"feed:s{i}": base.model_copy(update={"id": f"feed:s{i}"}) for i in range(1, count + 1)}


async def test_s05_ac4_max_concurrent_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    release = asyncio.Event()

    async def gate(ctx: Any) -> None:
        started.append(ctx.source)
        await release.wait()

    probe = build_harness()
    _h, sched, _, _box = make(
        tmp_path,
        settings=worker(schedule_max_concurrent=4),
        script=Script(gates={"scout": gate}),
        sources=many_sources(probe, 6),
    )
    fired: list[str] = []
    original = schedule_module.run_source

    async def recording(rt: Any, source: str, **kwargs: Any) -> Any:
        fired.append(source)  # called once a slot is held
        return await original(rt, source, **kwargs)

    monkeypatch.setattr(schedule_module, "run_source", recording)
    await sched.tick()
    for _ in range(200):
        await asyncio.sleep(0)
    assert fired == [f"feed:s{i}" for i in range(1, 5)] and len(started) == 4  # four slots
    release.set()
    await sched.drain()
    assert fired == [f"feed:s{i}" for i in range(1, 7)]  # the last two start in fire order
    assert sorted(started) == sorted(fired)
    assert len({r.run_id for r in sched.results}) == 6 and all(
        r.exit_code == 0 for r in sched.results
    )


async def test_s05_ac5_paused_run_does_not_block_next_run(tmp_path: Path) -> None:
    h, sched, _, box = make(
        tmp_path, sources={SOURCE: build_harness().policies.trigger.sources[SOURCE]}
    )
    await step(sched, box)
    await step(sched, box, 301)
    first, second = runs_of(h, SOURCE)
    assert first.status == "awaiting_approval"
    assert second.status in ("completed", "awaiting_approval") and second.skip_reason is None


async def test_s05_ac6_chatty_source_stopped_others_unchanged(tmp_path: Path) -> None:
    async def scenario(with_chatty: bool) -> dict[str, Any]:
        probe = build_harness()
        registry = dict(probe.policies.trigger.sources)
        registry[CHATTY] = registry[CHATTY].model_copy(update={"enabled": with_chatty})
        chat = fakes.FakeChat(mode="scripted", seed=7, cost_per_call=Decimal("0.10"))
        h, sched, _, box = make(
            tmp_path,
            sources=registry,
            chat=chat,
            script=Script(spend_calls=50, spend_sources={CHATTY}),
        )
        for _ in range(4):
            await step(sched, box)
            box.advance(301)
        return {
            "h": h,
            "demo": [(r.status, r.totals) for r in runs_of(h, SOURCE)],
            "offers": sorted(k for k, v in h.backing.offers.items() if v.offer.source == SOURCE),
            "spy": sorted(h.spy.calls),
            "posted": sorted(h.spy.posted),
        }

    combined, baseline = await scenario(True), await scenario(False)
    chatty_rows = runs_of(combined["h"], CHATTY)
    executed = [r for r in chatty_rows if r.status != "skipped"]
    assert len(executed) == 3 and all(
        r.status == "stopped" and (r.stop_reason or "").startswith("budget_") for r in executed
    )
    assert [r.skip_reason for r in chatty_rows if r.status == "skipped"] == ["breaker_open"]
    assert (await combined["h"].ops.get_breaker(CHATTY)).state == "open"
    for key in ("demo", "offers", "spy", "posted"):
        assert combined[key] == baseline[key], key


async def test_s05_ac10_kill_blocks_new_runs_and_orphan_resume(tmp_path: Path) -> None:
    h, sched, _, box = make(
        tmp_path, script=Script(fail_once={"value": ValueError("x")}, approvals=False)
    )
    await step(sched, box)  # fires both sources; one run's value node crashes: an orphan
    (orphan,) = (r for r in h.backing.runs.values() if r.status == "running")
    healthy = OTHER if orphan.source == SOURCE else SOURCE
    value_calls = h.recorder.counts["value"]
    await h.ops.set_kill("global", None, True, "os:t", "drill", box.now)
    await step(sched, box, 3601)
    killed = [r for r in h.backing.runs.values() if r.started_at > T0]
    assert killed and all((r.status, r.skip_reason) == ("skipped", "killed_global") for r in killed)
    assert h.recorder.counts["value"] == value_calls  # the orphan was not resumed
    await h.ops.set_kill("global", None, False, "os:t", None, box.now)
    await h.ops.set_kill("source", orphan.source, True, "os:t", "drill", box.now)
    await step(sched, box, 3601)
    latest = {r.source: r for r in h.backing.runs.values() if r.started_at == box.now}
    assert (latest[orphan.source].status, latest[orphan.source].skip_reason) == (
        "skipped",
        "killed_source",
    )
    assert latest[healthy].status == "completed"  # only the killed source is refused
    still = await h.ops.get_run(orphan.run_id)
    assert still is not None and still.status == "running"  # its orphan stays unresumed
    await h.ops.set_kill("source", orphan.source, False, "os:t", None, box.now)
    await step(sched, box, 61)  # released: the scan resumes the orphan, hours past its deadline
    resumed = await h.ops.get_run(orphan.run_id)
    assert resumed is not None and (resumed.status, resumed.stop_reason) == (
        "stopped",
        "budget_deadline",
    )


async def test_s05_ac18_scheduler_tick_survives_ops_state_outage(tmp_path: Path) -> None:
    h, sched, _, box = make(tmp_path)
    h.backing.fail("ops_state", "get_breaker", m.StoreUnavailable("ops_state"))
    await step(sched, box)  # no exception, nothing started
    assert h.backing.runs == {}
    h.backing.clear_failures()
    await step(sched, box, 3601)
    assert len(h.backing.runs) == 2
    # An outage during the resume scan: the tick starts nothing and retries on the next tick.
    h2, sched2, _, box2 = make(tmp_path, script=Script(fail_once={"value": ValueError("x")}))
    await step(sched2, box2)
    h2.backing.fail("ops_state", "kill_state", m.StoreUnavailable("ops_state"))
    count = len(h2.backing.runs)
    await step(sched2, box2, 3601)
    assert len(h2.backing.runs) == count
    h2.backing.clear_failures()
    await step(sched2, box2, 61)
    assert len(h2.backing.runs) > count


async def test_s05_ac19_orphan_resumed_completed_nodes_not_rerun(tmp_path: Path) -> None:
    h, sched, _, box = make(
        tmp_path,
        script=Script(
            approvals=False,
            fail_once={"value": ValueError("crash")},
            node_usage={"scout": usage(tokens=10)},
        ),
        sources={SOURCE: build_harness().policies.trigger.sources[SOURCE]},
    )
    await step(sched, box)
    (orphan,) = runs_of(h, SOURCE)
    assert orphan.status == "running"
    await step(sched, box, 61)
    counts = h.recorder.counts
    assert (counts["scout"], counts["dedup"], counts["normalise"]) == (1, 1, 1)
    assert counts["value"] == 2  # the crashed attempt and the resumed one
    assert [r.node for r in h.backing.node_executions].count("trigger") == 1
    resumed = await h.ops.get_run(orphan.run_id)
    assert resumed is not None and resumed.status == "completed" and resumed.resume_attempts == 1
    assert (await h.state(orphan.run_id)).values["usage"].input_tokens == 10  # not doubled
    assert (await h.ops.usage_totals(orphan.run_id)).input_tokens == 0


async def test_s05_ac20_scheduler_never_resumes_paused_or_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h, sched, _, box = make(tmp_path, sources={})
    calls: list[Any] = []

    async def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)

    monkeypatch.setattr(schedule_module, "run_graph", spy)
    for index, final in enumerate(("awaiting_approval", "completed", "stopped", "failed")):
        run_id = h.new_run_id(SOURCE, T0 + timedelta(seconds=index))
        await h.ops.mark_run(run_id, "running", at=T0, source=SOURCE)
        await h.ops.mark_run(run_id, final, at=T0)  # type: ignore[arg-type]
    skipped = h.new_run_id(SOURCE, T0 + timedelta(seconds=9))
    await h.ops.mark_run(skipped, "skipped", at=T0, source=SOURCE, skip_reason="overlap")
    await step(sched, box)
    assert calls == [] and await h.ops.list_resumable() == []


async def test_s05_ac21_resume_cap_marks_failed(tmp_path: Path) -> None:
    async def always(state: Any, ctx: Any) -> Any:
        raise ValueError("always")

    h, sched, _, box = make(
        tmp_path,
        bodies={"value": always},
        sources={SOURCE: build_harness().policies.trigger.sources[SOURCE]},
    )
    await step(sched, box)
    (run,) = runs_of(h, SOURCE)
    assert run.status == "running"
    for _ in range(4):
        await step(sched, box, 60)
    final = await h.ops.get_run(run.run_id)
    assert final is not None and (final.status, final.failure_reason) == (
        "failed",
        "resume_attempts_exhausted",
    )
    assert final.resume_attempts == 3
    assert [a[0] for a in h.alerts.alerts] == ["failure"]
    assert h.alerts.alerts[0][1] == f"failure:{run.run_id}"
    assert (await h.ops.get_breaker(SOURCE)).consecutive_failures == 1  # one breaker failure


async def test_s05_ac21_removed_source_marked_failed(tmp_path: Path) -> None:
    h, sched, _, box = make(tmp_path, sources={})
    gone = "run:feed:gone:2026-12-17T08:00:00.000000Z"
    await h.ops.mark_run(gone, "running", at=T0, source="feed:gone")
    await step(sched, box)
    run = await h.ops.get_run(gone)
    assert run is not None and (run.status, run.failure_reason) == ("failed", "source_unknown")
    assert [a[0] for a in h.alerts.alerts] == ["failure"]
    assert h.backing.breakers == {}  # no breaker change


async def test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in (
        ("RELAY_DATABASE_URL", "postgresql://worker@127.0.0.1/w"),
        ("RELAY_DECIDER_DATABASE_URL", "postgresql://decider@127.0.0.1/d"),
        ("RELAY_OPS_DATABASE_URL", "postgresql://ops@127.0.0.1/o"),
        ("RELAY_ANTHROPIC_API_KEY", "sk-ant-api03-WORKERKEYWORKERKEY12345"),
        ("RELAY_OPENAI_API_KEY", "sk-WORKERKEYWORKERKEY1234567"),
    ):
        monkeypatch.setenv(name, value)
    h, sched, spawns, box = make(tmp_path, policy_values={"expire_sweep_s": 300})
    await h.ops.set_kill("global", None, True, "os:t", "drill", T0)
    for _ in range(3):
        await step(sched, box)
        box.advance(300)
    assert len(spawns.calls) == 3  # one per interval, also under a global kill
    argv, env, cwd, listing = spawns.calls[0]
    assert argv[1] == "-c" and "bootstrap.expire import main" in argv[2]
    allowed = common.CHILD_ENV_KEYS["expire"] | {"PATH", "LANG", "LC_ALL", "TZ", "PYTHONPATH"}
    assert set(env) <= allowed
    assert "RELAY_DECIDER_DATABASE_URL" in env and "RELAY_OPS_DATABASE_URL" in env
    assert "RELAY_DATABASE_URL" not in env
    assert not [k for k in env if k.endswith("API_KEY")]  # no model key (LangSmith only when on)
    for key, value in env.items():
        if key.endswith(("_FILE", "_DIR")):
            assert Path(value).is_absolute(), key
    assert ".env" not in listing and cwd.parent == tmp_path / "run"
    assert not cwd.exists()  # removed after the child exited
    assert {r.exit_code for r in sched.results} == {3}  # killed: every fire was refused
    assert sched.sweep_exit_codes == [0, 0, 0]


async def test_s05_ac30_expire_sweep_zero_disables_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    loads: list[str] = []
    monkeypatch.setattr(
        schedule_module,
        "load_child_secrets",
        lambda kind: loads.append(kind),  # type: ignore[arg-type,return-value]
    )
    h, sched, spawns, box = make(tmp_path)  # EXPIRE_SWEEP_S=0 in the harness policy
    for _ in range(4):
        await step(sched, box, 301)
    assert spawns.calls == [] and loads == []
    assert "expiry sweep disabled (run relay expire separately)" in caplog.text
    assert len(h.backing.runs) >= 4  # fires and scans carry on


def test_s05_ac30_scheduler_never_connects_with_child_urls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    psycopg = importlib.import_module("psycopg")  # TEST-01: no direct client import in unit tests
    psycopg_pool = importlib.import_module("psycopg_pool")

    caplog.set_level(logging.DEBUG)
    worker_url = "postgresql://worker-sentinel@127.0.0.1:5432/w"
    decider_url = "postgresql://decider-sentinel@127.0.0.1:5432/d"
    ops_url = "postgresql://ops-sentinel@127.0.0.1:5432/o"
    monkeypatch.setenv("RELAY_DATABASE_URL", worker_url)
    monkeypatch.setenv("RELAY_DECIDER_DATABASE_URL", decider_url)
    monkeypatch.setenv("RELAY_OPS_DATABASE_URL", ops_url)
    monkeypatch.setenv("RELAY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RELAY_EXPIRE_SWEEP_S", "300")
    connected: list[str] = []
    spawned: list[dict[str, str]] = []
    backing = fakes.InMemoryBacking()

    def record(url: Any) -> None:
        connected.append(url.get_secret_value() if hasattr(url, "get_secret_value") else str(url))

    async def fake_open_pool(url: Any, **kwargs: Any) -> object:
        record(url)
        return StubPool()

    @asynccontextmanager
    async def fake_checkpointer_pool(url: Any) -> AsyncIterator[tuple[Any, object]]:
        record(url)
        yield InMemorySaver(serde=make_serde()), StubPool()

    async def fake_connect(conninfo: str = "", *args: Any, **kwargs: Any) -> Any:
        record(conninfo)
        raise AssertionError("no connection may be opened")

    def fake_pool_init(self: Any, conninfo: str = "", *args: Any, **kwargs: Any) -> None:
        record(conninfo)
        raise AssertionError("no pool may be built")

    async def fake_spawn(argv: Any, env: Any, cwd: Path) -> Proc:
        spawned.append(dict(env))
        return Proc()

    monkeypatch.setattr(common, "open_pool", fake_open_pool)
    monkeypatch.setattr(common, "open_checkpointer_pool", fake_checkpointer_pool)
    monkeypatch.setattr(
        common, "PostgresOfferStore", lambda pool: fakes.InMemoryOfferStore(backing)
    )
    monkeypatch.setattr(wire_ops, "PostgresOpsState", lambda pool: fakes.InMemoryOpsState(backing))
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", staticmethod(fake_connect))
    monkeypatch.setattr(psycopg_pool.AsyncConnectionPool, "__init__", fake_pool_init)
    monkeypatch.setattr(common, "spawn_cli_child", fake_spawn)
    # The sibling phases' wiring is out of scope here: stand-ins over the same fakes.
    policy = PolicySettings(_env_file=None)
    deps = common.fake_graph_deps(backing=backing, policy=policy)

    async def scout_w(ctx: Any) -> Any:
        return common.ScoutWiring(
            scout=deps.scout,
            dedup=deps.dedup,
            normalise=deps.normalise,
            scout_policy=common.scout_policy(ctx.policy, ctx.sources),
            normalise_policy=common.normalise_policy(ctx.policy, ctx.categories),
        )

    async def valuation_w(ctx: Any) -> Any:
        return common.ValuationWiring(
            value=deps.value,
            value_policy=common.value_policy(ctx.policy),
            sold_history=fakes.InMemorySoldHistoryStore(backing),
        )

    async def decision_w(ctx: Any) -> Any:
        return common.decision_policies(ctx.policy)

    async def approval_w(ctx: Any) -> Any:
        return common.ApprovalWiring(
            approval=deps.approval,
            decisions=fakes.InMemoryDecisionStore(backing),
            thread_lock=common.new_thread_lock(),
            decision_path=lambda rt: None,  # type: ignore[arg-type,return-value]
        )

    async def learn_w(ctx: Any) -> Any:
        return common.LearnWiring(learn=deps.learn)

    for module, fn in (
        (wire_scout, scout_w),
        (wire_valuation, valuation_w),
        (wire_decision, decision_w),
        (wire_approval, approval_w),
        (wire_learn, learn_w),
    ):
        monkeypatch.setattr(module, "provide", fn)
    recorder = Recorder()
    holder: dict[str, Harness] = {}

    def scripted_graph(deps_: Any, policies: Any, *, checkpointer: Any, **kwargs: Any) -> Any:
        h = build_harness(backing=backing)
        bodies = scripted_bodies(recorder, h, Script(approvals=False))
        return build_graph(deps_, policies, checkpointer=checkpointer, bodies=bodies)  # type: ignore[arg-type]

    monkeypatch.setattr(common, "build_graph", scripted_graph)
    captured: dict[str, Any] = {}
    original = schedule_module.build_scheduler

    def capture(rt: Any, settings: Any, **kwargs: Any) -> Scheduler:
        captured["rt"], captured["scheduler"] = rt, original(rt, settings, **kwargs)
        return captured["scheduler"]  # type: ignore[no-any-return]

    monkeypatch.setattr(schedule_module, "build_scheduler", capture)
    assert schedule_module.main(["--once"]) == 0
    _ = holder
    assert connected and set(connected) == {worker_url}
    assert len(spawned) == 1 and spawned[0]["RELAY_DECIDER_DATABASE_URL"] == decider_url
    assert (
        spawned[0]["RELAY_OPS_DATABASE_URL"] == ops_url and "RELAY_DATABASE_URL" not in spawned[0]
    )
    for sentinel in (decider_url, ops_url):
        assert sentinel not in caplog.text
        assert not holds(captured["rt"], sentinel)
        scheduler = captured["scheduler"]
        public = {k: v for k, v in vars(scheduler).items() if k != "_child_env"}
        assert not holds(public, sentinel)
    assert [r.exit_code for r in captured["scheduler"].results].count(0) >= 1


def holds(obj: Any, needle: str, depth: int = 6, seen: set[int] | None = None) -> bool:
    """Does `needle` appear anywhere in the plain data reachable from `obj`?"""
    seen = set() if seen is None else seen
    if depth < 0 or id(obj) in seen:
        return False
    seen.add(id(obj))
    if isinstance(obj, str):
        return needle in obj
    if hasattr(obj, "get_secret_value"):
        return needle in obj.get_secret_value()
    if isinstance(obj, (int, float, bool, bytes, type(None))) or (
        callable(obj) and not hasattr(obj, "__dict__")
    ):
        return False
    if isinstance(obj, dict):
        return any(holds(v, needle, depth - 1, seen) for v in obj.values())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(holds(v, needle, depth - 1, seen) for v in obj)
    skip = ("graph", "checkpointer", "_semaphore", "_tasks", "stack")
    try:
        members = vars(obj)
    except TypeError:
        members = {}
    return any(holds(v, needle, depth - 1, seen) for k, v in members.items() if k not in skip)
