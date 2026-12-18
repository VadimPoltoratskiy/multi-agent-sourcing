"""`relay kill on|off|status` (SPEC-05, S05-AC-11). Opens one ops pool: no graph, no children."""

import argparse
import asyncio
import getpass
import json
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from typing import Literal

from relay_sourcing.bootstrap import common, wire_ops
from relay_sourcing.bootstrap.common import SettingsRefused
from relay_sourcing.config import PolicySettings, WorkerSettings, load_settings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.breaker import stamp
from relay_sourcing.ports import Alerts, OpsState

REASON_CAP = 200
ACTOR_CAP = 64
OpsOpener = Callable[
    [WorkerSettings, PolicySettings, m.Clock],
    AbstractAsyncContextManager[tuple[OpsState, Alerts]],
]


def _parse(argv: Sequence[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(prog="relay kill", exit_on_error=False)
    parser.add_argument("action", choices=["on", "off", "status"])
    parser.add_argument("--source")
    parser.add_argument("--reason")
    try:
        return parser.parse_args(list(argv))
    except (argparse.ArgumentError, SystemExit):
        return None


def _scope_label(scope: str, source: str | None) -> str:
    return "global" if scope == "global" else f"source:{source}"


async def _status(ops: OpsState, sources: Sequence[str]) -> list[str]:
    switches = {_scope_label(s.scope, s.source): s for s in await ops.list_kill_switches()}
    lines: list[str] = []
    glob = switches.get("global")
    lines.append(f"global      {'on ' if glob and glob.engaged else 'off'}" + _since(glob))
    for _, switch in sorted(switches.items()):
        if switch.scope == "source":
            state = "on " if switch.engaged else "off"
            lines.append(f"source      {switch.source}  {state}" + _since(switch))
    breakers = {b.source: b for b in await ops.list_breakers()}
    for source in sorted(set(sources) | set(breakers)):
        breaker = breakers.get(source)
        if breaker is None:
            lines.append(f"breaker     {source}  closed  failures 0")
        elif breaker.state == "closed":
            lines.append(f"breaker     {source}  closed  failures {breaker.consecutive_failures}")
        else:
            until = "-" if breaker.cooldown_until is None else stamp(breaker.cooldown_until)
            lines.append(
                f"breaker     {source}  {breaker.state}  "
                f"failures {breaker.consecutive_failures}  until {until}"
            )
    return lines


def _since(switch: m.KillSwitch | None) -> str:
    if switch is None or not switch.engaged:
        return ""
    reason = json.dumps(switch.reason or "")
    return f"  since {stamp(switch.set_at)}  by {switch.set_by}  reason {reason}"


async def _amain(
    args: argparse.Namespace,
    settings: WorkerSettings,
    policy: PolicySettings,
    sources: dict[m.SourceId, m.SourceConfig],
    opener: OpsOpener,
) -> int:
    clock = common.make_clock(policy)
    async with opener(settings, policy, clock) as (ops, alerts):
        if args.action == "status":
            for line in await _status(ops, [s for s, c in sources.items() if c.enabled]):
                print(line)
            return 0
        source: str | None = args.source
        scope: Literal["global", "source"] = "source" if source else "global"
        at = clock()
        engaged = args.action == "on"
        set_by = ("os:" + getpass.getuser())[:ACTOR_CAP]
        reason = (args.reason or "").strip()[:REASON_CAP] if engaged else None
        await ops.set_kill(scope, source, engaged, set_by, reason, at)
        if engaged:
            await alerts.alert(
                "kill",
                f"kill:{_scope_label(scope, source)}:{stamp(at)}",
                None,
                source,
                {"scope": scope, "set_by": set_by, **({"source": source} if source else {})},
            )
        print(f"kill {args.action} {_scope_label(scope, source)}")
    return 0


def _default_opener(
    settings: WorkerSettings, policy: PolicySettings, clock: m.Clock
) -> AbstractAsyncContextManager[tuple[OpsState, Alerts]]:
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def opened() -> AsyncIterator[tuple[OpsState, Alerts]]:
        async with AsyncExitStack() as stack:
            yield await wire_ops.open_ops_only(settings, stack=stack, now=clock, policy=policy)

    return opened()


def main(argv: Sequence[str], *, opener: OpsOpener | None = None) -> int:
    args = _parse(argv)
    if args is None:
        print(
            "relay kill: usage: relay kill on|off|status [--source <id>] [--reason <text>]",
            file=sys.stderr,
        )
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(WorkerSettings)
    common.configure_logging(policy.log_level)
    try:
        sources, _ = common.load_registry(policy)
    except Exception as exc:
        print(f"relay kill: sources file unreadable ({type(exc).__name__})", file=sys.stderr)
        return 1
    if args.source is not None and args.source not in sources:
        print(f"relay kill: unknown source {args.source}", file=sys.stderr)
        return 2
    if args.action == "on" and not (args.reason or "").strip():
        print("relay kill: --reason is required for kill on", file=sys.stderr)
        return 2
    if opener is None and settings.database_url is None:
        print("relay kill: missing setting RELAY_DATABASE_URL", file=sys.stderr)
        return 1
    try:
        return asyncio.run(_amain(args, settings, policy, sources, opener or _default_opener))
    except SettingsRefused as exc:
        print(f"relay kill: missing setting {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"relay kill: failed ({type(exc).__name__})", file=sys.stderr)
        return 1
