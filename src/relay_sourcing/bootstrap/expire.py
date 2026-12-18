"""`relay expire [--dry-run | --report]`: the approval-expiry sweep (S04-AC-26, 27, 39, R2).

The same sweep `relay schedule` runs as a child process. This process connects only with the
decider-role database URL; the ops URL it may hold in its environment is forwarded to its own
ops-mcp child by the spawner and never used here (SEC-SECRET). Exit codes: 0 done, 1 store
unavailable or missing setting, 2 usage error.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from relay_sourcing.bootstrap import resume
from relay_sourcing.bootstrap.common import (
    SettingsRefused,
    configure_logging,
    make_clock,
    open_runtime,
)
from relay_sourcing.bootstrap.wire_approval import DecisionPathFactory
from relay_sourcing.config import PolicySettings, SlackSettings, load_settings
from relay_sourcing.domain.approval import BuyersFileError
from relay_sourcing.domain.models import StoreUnavailable
from relay_sourcing.domain.text import mask_secrets


def _tag(identifier: str) -> str:
    """`offer=<12 hex>` for an offer id, `run=<run id>` for a run id."""
    return f"run={identifier}" if identifier.startswith("run:") else f"offer={identifier[:12]}"


def render(report: resume.SweepReport, mode: resume.SweepMode) -> list[str]:
    lines: list[str] = []
    if mode == "report":
        lines.extend(orphan.line() for orphan in report.orphaned)
        lines.append(f"orphaned={len(report.orphaned)}")
        return lines
    verb = "would expire" if mode == "dry_run" else "expired"
    lines.extend(f"{verb} offer={offer[:12]}" for offer in report.expired)
    verb = "would reconcile" if mode == "dry_run" else "reconciled"
    if mode == "dry_run":
        lines.extend(f"{verb} offer={offer[:12]}" for offer in report.reconciled)
        lines.extend(
            f"rerun offer={(offer or '-')[:12]} run={run_id}" for offer, run_id in report.reruns
        )
    else:
        lines.extend(f"{verb} {_tag(item)}" for item in report.reconciled)
        lines.extend(f"rerun_blocked_kill run={run_id}" for run_id in report.blocked)
    reconciled = len(report.reconciled) + (len(report.reruns) if mode == "dry_run" else 0)
    lines.append(
        f"expired={len(report.expired)} reconciled={reconciled} orphaned={len(report.orphaned)}"
    )
    return lines


def parse_mode(argv: Sequence[str]) -> resume.SweepMode | None:
    parser = argparse.ArgumentParser(prog="relay expire", exit_on_error=False)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", action="store_true")
    try:
        ns = parser.parse_args(list(argv))
    except (argparse.ArgumentError, SystemExit):
        return None
    if ns.dry_run and ns.report:
        return None
    return "dry_run" if ns.dry_run else "report" if ns.report else "run"


async def _amain(mode: resume.SweepMode, settings: SlackSettings, policy: PolicySettings) -> int:
    async with open_runtime(
        settings=settings,
        mode="decider",
        postgres=True,
        now=make_clock(policy),
        policy=policy,
    ) as runtime:
        factory = runtime.wirings["approval"].decision_path
        assert isinstance(factory, DecisionPathFactory)  # noqa: S101 - set by wire_approval
        report = await resume.sweep(factory.resume_runtime(runtime), mode)
    for line in render(report, mode):
        print(line)
    return 0


def _first_leaf(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return exc


def _report(exc: BaseException) -> int:
    if isinstance(exc, BuyersFileError):
        print(f"relay expire: {mask_secrets(str(exc))}", file=sys.stderr)
    elif isinstance(exc, SettingsRefused):
        print(f"relay expire: setting {exc} is required", file=sys.stderr)
    else:
        print("relay expire: the store is unavailable", file=sys.stderr)
    return 1


def main(argv: Sequence[str]) -> int:
    mode = parse_mode(argv)
    if mode is None:
        print("relay expire: usage: relay expire [--dry-run | --report]", file=sys.stderr)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(SlackSettings)
    configure_logging(policy.log_level)
    handled = (BuyersFileError, SettingsRefused, StoreUnavailable)
    try:
        return asyncio.run(_amain(mode, settings, policy))
    except BaseExceptionGroup as group:
        leaf = _first_leaf(group)
        if isinstance(leaf, handled):
            return _report(leaf)
        raise
    except handled as exc:
        return _report(exc)
    except Exception as exc:
        print(f"relay expire: failed ({type(exc).__name__})", file=sys.stderr)
        return 1
