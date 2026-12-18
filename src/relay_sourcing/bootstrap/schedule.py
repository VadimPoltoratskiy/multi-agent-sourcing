"""`relay schedule [--once]` (SPEC-05, S05-AC-4..6, 18..21, 30).

The scheduler fires each enabled source on its own schedule through `run_source`, resumes orphaned
runs, and runs the approval-expiry sweep as a child `relay expire` process. The child's
decider and ops credentials are handed to `child_env` and never read, logged, parsed or used to
connect here: the scheduler holds only the worker's own database URL.
"""

import argparse
import asyncio
import functools
import logging
import shutil
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from relay_sourcing.bootstrap import common
from relay_sourcing.bootstrap.common import ChildKind, Runtime, SettingsRefused
from relay_sourcing.bootstrap.run import (
    RunResult,
    breaker_policy_of,
    count_breaker_outcome,
    default_runtime_factory,
    finish_run,
    run_source,
)
from relay_sourcing.config import (
    PolicySettings,
    WorkerSettings,
    load_child_secrets,
    load_settings,
)
from relay_sourcing.domain import models as m
from relay_sourcing.domain.breaker import BreakerPolicy
from relay_sourcing.domain.budget import recursion_limit_for, resolve_limits
from relay_sourcing.graph.build import run_config, run_graph

_log = logging.getLogger(__name__)
TICK_S = 1.0
EXPIRE_CODE = "import sys; from relay_sourcing.bootstrap.expire import main; sys.exit(main([]))"
Spawner = Callable[[Sequence[str], Mapping[str, str], Path], Awaitable[Any]]
ChildEnvFactory = Callable[[ChildKind, Mapping[str, str]], dict[str, str]]
Sleeper = Callable[[float], Awaitable[None]]


class Scheduler:
    def __init__(
        self,
        rt: Runtime,
        *,
        settings: WorkerSettings,
        breaker_policy: BreakerPolicy,
        clock: m.Clock,
        sleep: Sleeper,
        spawner: Spawner,
        child_env_factory: ChildEnvFactory,
    ) -> None:
        self.rt = rt
        self._settings = settings
        self._breaker_policy = breaker_policy
        self._clock = clock
        self._sleep = sleep
        self._spawner = spawner
        self._child_env = child_env_factory
        self._semaphore = asyncio.Semaphore(settings.schedule_max_concurrent)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._next_fire: dict[str, datetime] = {}
        self._next_scan: datetime | None = None
        self._next_sweep: datetime | None = None
        self._sweep_running = False
        self.results: list[RunResult] = []
        self.sweep_exit_codes: list[int | None] = []
        if not rt.policy.expire_sweep_enabled:
            _log.info("expiry sweep disabled (run relay expire separately)")

    # -- one pass --------------------------------------------------------------------------

    async def tick(self) -> None:
        """Start whatever is due. Automated segments run as tasks; `drain` awaits them."""
        now = self._clock()
        try:
            if self._next_scan is None or now >= self._next_scan:
                self._next_scan = now + timedelta(seconds=self._settings.resume_scan_s)
                await self.resume_scan()
            policy = self.rt.policy
            if policy.expire_sweep_enabled and (
                self._next_sweep is None or now >= self._next_sweep
            ):
                self._next_sweep = now + timedelta(seconds=policy.expire_sweep_s)
                self._spawn_task(self.expire_sweep())
        except m.StoreUnavailable as exc:
            _log.warning("scheduler tick skipped error_type=%s", type(exc).__name__)
            return
        for source_id, config in self.rt.policies.trigger.sources.items():
            if not config.enabled:
                continue
            due = self._next_fire.get(source_id)
            if due is not None and now < due:
                continue
            self._next_fire[source_id] = now + timedelta(seconds=config.schedule.every_s)
            self._spawn_task(self._fire(source_id))

    def _spawn_task(self, coro: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for every started automated segment and sweep (not for approvals)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _fire(self, source: str) -> None:
        async with self._semaphore:
            try:
                result = await run_source(
                    self.rt, source, breaker_policy=self._breaker_policy, origin="schedule"
                )
            except m.StoreUnavailable as exc:
                _log.warning("fire skipped source=%s error_type=%s", source, type(exc).__name__)
                return
            except Exception as exc:
                _log.warning("fire failed source=%s error_type=%s", source, type(exc).__name__)
                return
            self.results.append(result)

    # -- resume scan -----------------------------------------------------------------------

    async def resume_scan(self) -> None:
        ops = self.rt.ops_state
        sources = self.rt.policies.trigger.sources
        for run in await ops.list_resumable():
            kill = await ops.kill_state(run.source)
            if kill.global_on:
                return  # nothing is resumed under a global kill
            if kill.source_on:
                continue
            async with ops.run_lease(run.run_id) as orphaned:
                if not orphaned:
                    continue  # a live process holds it
                config = sources.get(run.source)
                if config is None or not config.enabled:
                    await self._fail(run, "source_unknown", count_breaker=False)
                elif run.resume_attempts >= self.rt.policy.resume_max_attempts:
                    await self._fail(run, "resume_attempts_exhausted", count_breaker=True)
                else:
                    await self._resume(run, config)

    async def _fail(
        self, run: m.RunRecord, reason: m.FailureReason, *, count_breaker: bool
    ) -> None:
        rt = self.rt
        if not await rt.ops_state.mark_run(
            run.run_id, "failed", at=rt.now(), failure_reason=reason
        ):
            return
        await rt.alerts.alert(
            "failure",
            f"failure:{run.run_id}",
            run.run_id,
            run.source,
            {"failure_reason": reason},
        )
        if count_breaker:
            await count_breaker_outcome(
                rt,
                run_id=run.run_id,
                source=run.source,
                outcome="failure",
                trial=run.trial,
                breaker_policy=self._breaker_policy,
            )

    async def _resume(self, run: m.RunRecord, config: m.SourceConfig) -> None:
        rt = self.rt
        async with rt.ops_state.source_lease(run.source) as free:
            if not free:
                return  # another run of this source is in its automated segment
            await rt.ops_state.bump_resume_attempts(run.run_id)
            limits = resolve_limits(rt.policies.trigger.global_limits, config)
            resume_config = run_config(
                run.run_id, recursion_limit=recursion_limit_for(limits.max_steps)
            )
            try:
                await run_graph(rt.graph, None, resume_config)
            except Exception as exc:
                _log.warning(
                    "resume invocation failed run_id=%s error_type=%s",
                    run.run_id,
                    type(exc).__name__,
                )
            result = await finish_run(
                rt,
                run_id=run.run_id,
                source=run.source,
                trial=run.trial,
                limits=limits,
                config=resume_config,
                breaker_policy=self._breaker_policy,
            )
            self.results.append(result)

    # -- expiry sweep (child process, explicit env) ----------------------------------------

    async def expire_sweep(self) -> None:
        if self._sweep_running:
            return
        self._sweep_running = True
        run_root = self.rt.policy.data_dir / "run"
        cwd: Path | None = None
        try:
            run_root.mkdir(parents=True, exist_ok=True)
            cwd = Path(tempfile.mkdtemp(prefix="relay-expire-", dir=run_root))
            env = self._child_env("expire", {})
            proc = await self._spawner([sys.executable, "-c", EXPIRE_CODE], env, cwd)
            timeout = max(float(self.rt.policy.expire_sweep_s), 60.0)
            try:
                async with asyncio.timeout(timeout):
                    code = await proc.wait()
            except TimeoutError:
                proc.kill()
                code = None
            self.sweep_exit_codes.append(code)
            _log.info("expiry sweep exit code=%s", code)
        except Exception as exc:
            self.sweep_exit_codes.append(None)
            _log.warning("expiry sweep failed error_type=%s", type(exc).__name__)
        finally:
            self._sweep_running = False
            if cwd is not None:
                shutil.rmtree(cwd, ignore_errors=True)

    # -- drivers ---------------------------------------------------------------------------

    async def once(self) -> None:
        await self.tick()
        await self.drain()

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            await self._sleep(TICK_S)
        await self.drain()


def _default_spawner(argv: Sequence[str], env: Mapping[str, str], cwd: Path) -> Awaitable[Any]:
    return common.spawn_cli_child(argv, env, cwd)


def build_scheduler(
    rt: Runtime,
    settings: WorkerSettings,
    *,
    clock: m.Clock | None = None,
    sleep: Sleeper = asyncio.sleep,
    spawner: Spawner | None = None,
) -> Scheduler:
    child_secrets = load_child_secrets("expire") if rt.policy.expire_sweep_enabled else None
    return Scheduler(
        rt,
        settings=settings,
        breaker_policy=breaker_policy_of(rt.policy),
        clock=clock or rt.now,
        sleep=sleep,
        spawner=spawner or _default_spawner,
        child_env_factory=functools.partial(
            common.child_env, settings=settings, policy=rt.policy, secrets=child_secrets
        ),
    )


def _parse(argv: Sequence[str]) -> bool | None:
    parser = argparse.ArgumentParser(prog="relay schedule", exit_on_error=False)
    parser.add_argument("--once", action="store_true")
    try:
        return bool(parser.parse_args(list(argv)).once)
    except (argparse.ArgumentError, SystemExit):
        return None


RuntimeFactory = Callable[
    [WorkerSettings, m.Clock, PolicySettings], AbstractAsyncContextManager[Runtime]
]


async def _amain(
    once: bool, settings: WorkerSettings, policy: PolicySettings, factory: RuntimeFactory
) -> None:
    async with factory(settings, common.make_clock(policy), policy) as rt:
        scheduler = build_scheduler(rt, settings)
        if once:
            await scheduler.once()
            return
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stop.set)
        await scheduler.run_forever(stop)


def main(argv: Sequence[str], *, runtime_factory: RuntimeFactory | None = None) -> int:
    once = _parse(argv)
    if once is None:
        print("relay schedule: usage: relay schedule [--once]", file=sys.stderr)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(WorkerSettings)
    common.configure_logging(policy.log_level)
    if settings.database_url is None and runtime_factory is None:
        print("relay schedule: missing setting RELAY_DATABASE_URL", file=sys.stderr)
        return 1
    factory = runtime_factory or default_runtime_factory
    try:
        asyncio.run(_amain(once, settings, policy, factory))
    except SettingsRefused as exc:
        print(f"relay schedule: missing setting {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"relay schedule: failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0
