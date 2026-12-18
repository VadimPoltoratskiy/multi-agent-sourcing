"""`relay decide`: record one buyer decision from the console through the single decision path.

Works only with `RELAY_SLACK_MODE=console` (checked before any runtime or database work,
S04-AC-29). The decision is logged with `via=console` and the OS user. Exit codes (C8): 0 recorded
or recorded on a stopped run, 1 store unavailable or missing setting, 2 usage error, 3 already
decided, 5 refused, 6 recorded with the resume pending. Output never contains a secret.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from relay_sourcing.bootstrap.common import (
    SettingsRefused,
    configure_logging,
    make_clock,
    open_runtime,
)
from relay_sourcing.config import PolicySettings, SlackSettings, load_settings
from relay_sourcing.domain.approval import BuyersFileError
from relay_sourcing.domain.models import DecisionOutcome, DecisionRequest
from relay_sourcing.domain.text import mask_secrets
from relay_sourcing.ports import DecisionPath

EXIT_CODES = {
    "recorded": 0,
    "recorded_run_stopped": 0,
    "store_unavailable": 1,
    "already_decided": 3,
    "refused": 5,
    "recorded_resume_pending": 6,
}


@dataclass(frozen=True)
class DecideArgs:
    offer: str
    buyer: str
    action: str
    quantity: str | None = None
    reason: str | None = None


def parse_args(argv: Sequence[str]) -> DecideArgs | None:
    parser = argparse.ArgumentParser(prog="relay decide", exit_on_error=False)
    parser.add_argument("--offer", required=True)
    parser.add_argument("--buyer", required=True)
    parser.add_argument("--action", required=True, choices=["approve", "reject", "edit"])
    parser.add_argument("--quantity")
    parser.add_argument("--reason")
    try:
        ns = parser.parse_args(list(argv))
    except (argparse.ArgumentError, SystemExit):
        return None
    return DecideArgs(ns.offer, ns.buyer, ns.action, ns.quantity, ns.reason)


def os_user() -> str:
    try:
        return getpass.getuser()
    except (OSError, KeyError, ImportError):
        return "unknown"


def format_line(outcome: DecisionOutcome, args: DecideArgs) -> str:
    label = f"refused:{outcome.refusal}" if outcome.outcome == "refused" else outcome.outcome
    return f"{label} offer={args.offer[:12]} action={args.action} buyer={args.buyer}"


async def run_decide(args: DecideArgs, path: DecisionPath, user: str) -> int:
    """Record through `path` (via=console + OS user), print one line, return the exit code."""
    outcome = await path(
        DecisionRequest(
            offer_id=args.offer,
            action=args.action,
            via="console",
            buyer_id=args.buyer,
            quantity=args.quantity,
            reason=args.reason,
            os_user=user,
        )
    )
    print(format_line(outcome, args))
    return EXIT_CODES[outcome.outcome]


async def _amain(args: DecideArgs, settings: SlackSettings, policy: PolicySettings) -> int:
    async with open_runtime(
        settings=settings,
        mode="decider",
        postgres=True,
        now=make_clock(policy),
        policy=policy,
    ) as runtime:
        path = runtime.wirings["approval"].decision_path(runtime)
        return await run_decide(args, path, os_user())


def _first_leaf(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return exc


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)
    if args is None:
        print(
            "relay decide: usage: relay decide --offer <id> --buyer <id> "
            "--action approve|reject|edit [--quantity N] [--reason TEXT]",
            file=sys.stderr,
        )
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(SlackSettings)
    configure_logging(policy.log_level)
    if policy.slack_mode != "console":
        print(
            "relay decide: works only with RELAY_SLACK_MODE=console (nothing recorded)",
            file=sys.stderr,
        )
        return 5
    try:
        return asyncio.run(_amain(args, settings, policy))
    except BaseExceptionGroup as group:
        leaf = _first_leaf(group)
        if isinstance(leaf, (BuyersFileError, SettingsRefused)):
            return _report(leaf)
        raise
    except (BuyersFileError, SettingsRefused) as exc:
        return _report(exc)
    except Exception as exc:
        print(f"relay decide: failed ({type(exc).__name__})", file=sys.stderr)
        return 1


def _report(exc: BaseException) -> int:
    if isinstance(exc, BuyersFileError):
        print(f"relay decide: {mask_secrets(str(exc))}", file=sys.stderr)
    else:
        print(f"relay decide: setting {exc} is required", file=sys.stderr)
    return 1
