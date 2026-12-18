"""`relay ops-report [--since <Nd|Nh|Nm>]` (SPEC-05, S05-AC-29).

Figures come only from `domain.ops_metrics` over recorded rows; the report prints ids, counts and
money, never text from offers or models. A figure with no data prints `no data`.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from datetime import timedelta
from decimal import Decimal

from relay_sourcing.bootstrap import common, wire_ops
from relay_sourcing.bootstrap.common import SettingsRefused
from relay_sourcing.config import PolicySettings, WorkerSettings, load_settings
from relay_sourcing.domain import models as m
from relay_sourcing.domain import ops_metrics as metrics
from relay_sourcing.domain.breaker import stamp
from relay_sourcing.ports import OpsState

_SINCE = re.compile(r"^(\d{1,5})([dhm])$")
_UNITS = {"d": "days", "h": "hours", "m": "minutes"}
NO_DATA = "no data"
OpsOpener = Callable[
    [WorkerSettings, PolicySettings, m.Clock], AbstractAsyncContextManager[OpsState]
]


def parse_since(text: str) -> timedelta | None:
    match = _SINCE.match(text)
    if match is None or int(match.group(1)) == 0:
        return None
    return timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})


def _stamp_minutes(at: m.UTC_DT) -> str:
    return stamp(at)[:16] + "Z"


def _pct(value: Decimal) -> str:
    return f"{(value * 100).quantize(Decimal(1))}%"


def _seconds(ms: int | None) -> str:
    return "-" if ms is None else f"{Decimal(ms) / 1000:.1f}s"


def _tokens(count: int) -> str:
    return f"{Decimal(count) / 1_000_000:.1f}M" if count >= 1_000_000 else str(count)


def render(rows: m.OpsReportRows) -> list[str]:
    """The report layout (SPEC-05): one line per figure, n in parentheses."""
    lines = [f"ops report {_stamp_minutes(rows.since)} .. {_stamp_minutes(rows.until)}"]
    stopped = {
        source: sum(1 for r in rows.runs if r.source == source and r.status == "stopped")
        for source in {r.source for r in rows.runs}
    }
    per_source = metrics.offers_per_source(rows)
    parts = []
    for source, fig in per_source.items():
        if fig.value is None:
            parts.append(f"{source} {NO_DATA}")
        else:
            extra = f", stopped {stopped[source]}" if stopped.get(source) else ""
            parts.append(f"{source} {fig.value} (runs n={fig.n}{extra})")
    lines.append("offers per source        " + ("   ".join(parts) if parts else NO_DATA))
    surfaced = metrics.surfaced_per_run(rows)
    lines.append(
        "surfaced per run         "
        + (NO_DATA if surfaced.value is None else f"mean {surfaced.value:.1f} (n={surfaced.n})")
    )
    rate = metrics.approval_rate(rows)
    approved = metrics.approved_human_count(rows)
    lines.append(
        "approval rate            "
        + (
            NO_DATA
            if rate.value is None
            else f"{_pct(rate.value)} (approved {approved} / decided {rate.n})"
        )
    )
    cost = metrics.cost_per_approved(rows)
    total_cost = sum((rows.run_costs.get(r.run_id, Decimal(0)) for r in rows.runs), Decimal(0))
    lines.append(
        "cost per approved opp    "
        + (
            NO_DATA
            if cost.value is None
            else f"{cost.value:.3f} USD (cost {total_cost:.2f} USD / approved {cost.n})"
        )
    )
    reasons = metrics.budget_stops_per_reason(rows)
    stops = [f"{reason} {fig.value}" for reason, fig in reasons.items() if fig.value]
    if not rows.runs:
        lines.append(f"budget stops             {NO_DATA}")
    else:
        lines.append(
            "budget stops             "
            + (", ".join(stops) if stops else "none")
            + f" (runs n={len(rows.runs)})"
        )
    trips = metrics.breaker_trips_per_source(rows)
    lines.append(
        "breaker trips            "
        + (", ".join(f"{s} {f.value}" for s, f in trips.items()) if trips else NO_DATA)
    )
    states = metrics.breaker_states(rows)
    if states.value is None:
        lines.append(f"breakers                 {NO_DATA}")
    else:
        shown = []
        for state in states.value:
            until = (
                f" until {stamp(state.cooldown_until)}"
                if state.state != "closed" and state.cooldown_until
                else ""
            )
            shown.append(f"{state.source} {state.state}{until}")
        lines.append("breakers                 " + "; ".join(shown))
    latency = metrics.node_latency(rows)
    lines.append(
        "node latency p50/p95     "
        + (
            "  ".join(
                f"{node} {_seconds(f.p50_ms)}/{_seconds(f.p95_ms)} (n={f.n})"
                for node, f in latency.items()
            )
            or NO_DATA
        )
    )
    totals = metrics.node_tokens_cost(rows)
    lines.append(
        "tokens / cost by node    "
        + (
            "  ".join(
                f"{node} {_tokens(t.tokens)} / {t.cost_usd:.2f} USD" for node, t in totals.items()
            )
            or NO_DATA
        )
    )
    return lines


def _parse(argv: Sequence[str]) -> str | None:
    parser = argparse.ArgumentParser(prog="relay ops-report", exit_on_error=False)
    parser.add_argument("--since", default="7d")
    try:
        return str(parser.parse_args(list(argv)).since)
    except (argparse.ArgumentError, SystemExit):
        return None


def _default_opener(
    settings: WorkerSettings, policy: PolicySettings, clock: m.Clock
) -> AbstractAsyncContextManager[OpsState]:
    @asynccontextmanager
    async def opened() -> AsyncIterator[OpsState]:
        async with AsyncExitStack() as stack:
            ops, _ = await wire_ops.open_ops_only(settings, stack=stack, now=clock)
            yield ops

    return opened()


async def _amain(
    delta: timedelta, settings: WorkerSettings, policy: PolicySettings, opener: OpsOpener
) -> list[str]:
    clock = common.make_clock(policy)
    until = clock()
    async with opener(settings, policy, clock) as ops:
        return render(await ops.report_rows(until - delta, until))


def main(argv: Sequence[str], *, opener: OpsOpener | None = None) -> int:
    since = _parse(argv)
    delta = None if since is None else parse_since(since)
    if delta is None:
        print("relay ops-report: invalid --since (use <N>d, <N>h or <N>m)", file=sys.stderr)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(WorkerSettings)
    common.configure_logging(policy.log_level)
    if opener is None and settings.database_url is None:
        print("relay ops-report: missing setting RELAY_DATABASE_URL", file=sys.stderr)
        return 1
    try:
        lines = asyncio.run(_amain(delta, settings, policy, opener or _default_opener))
    except SettingsRefused as exc:
        print(f"relay ops-report: missing setting {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"relay ops-report: failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0
