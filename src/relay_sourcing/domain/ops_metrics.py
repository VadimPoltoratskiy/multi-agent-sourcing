"""Shared ops metric definitions (X10, CROSS-PLAN P9/P31): pure functions over `OpsReportRows`.

SPEC-06 imports these; a definition change needs user approval (P8). A figure with `n == 0` has
`value is None` and renders as `no data`. The window is half-open: `[since, until)`.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from relay_sourcing.domain.models import (
    BreakerState,
    NodeExecution,
    OpsReportRows,
    RunRecord,
    RunUsage,
)

_HUMAN_VIA = frozenset({"slack", "console"})
_APPROVED = frozenset({"approve", "edit"})
BUDGET_REASONS: tuple[str, ...] = (
    "budget_tokens",
    "budget_cost",
    "budget_steps",
    "budget_deadline",
)
_FOUR = Decimal("0.0001")


@dataclass(frozen=True, slots=True)
class Figure[V]:
    value: V | None
    n: int


@dataclass(frozen=True, slots=True)
class LatencyFigure:
    p50_ms: int | None
    p95_ms: int | None
    n: int


@dataclass(frozen=True, slots=True)
class NodeTotals:
    tokens: int
    cost_usd: Decimal
    n: int


@dataclass(frozen=True, slots=True)
class RunCostSummary:
    runs: tuple[RunUsage, ...]
    total_tokens: int
    total_cost_usd: Decimal
    n: int


def _figure[V](value: V, n: int) -> Figure[V]:
    return Figure(value if n > 0 else None, n)


def _active(rows: OpsReportRows) -> tuple[RunRecord, ...]:
    return tuple(run for run in rows.runs if run.status != "skipped")


def offers_per_source(rows: OpsReportRows) -> dict[str, Figure[int]]:
    runs_per_source: dict[str, int] = defaultdict(int)
    for run in _active(rows):
        runs_per_source[run.source] += 1
    sources = sorted(set(rows.offers_first_seen) | set(runs_per_source))
    return {
        source: _figure(rows.offers_first_seen.get(source, 0), runs_per_source.get(source, 0))
        for source in sources
    }


def surfaced_per_run(rows: OpsReportRows) -> Figure[Decimal]:
    runs = _active(rows)
    if not runs:
        return Figure(None, 0)
    total = sum(rows.opportunities_per_run.get(run.run_id, 0) for run in runs)
    return Figure((Decimal(total) / Decimal(len(runs))).quantize(_FOUR), len(runs))


def _human_decisions(rows: OpsReportRows) -> tuple[tuple[str, str, str], ...]:
    return tuple(
        (fact.run_id, fact.action, fact.offer_id)
        for fact in rows.decisions
        if fact.via in _HUMAN_VIA and rows.since <= fact.decided_at < rows.until
    )


def approved_human_count(rows: OpsReportRows) -> int:
    """Approved human decisions decided in the window (the approval-rate numerator)."""
    return sum(1 for _, action, _ in _human_decisions(rows) if action in _APPROVED)


def approval_rate(rows: OpsReportRows) -> Figure[Decimal]:
    if not rows.decisions_available:
        return Figure(None, 0)
    decided = _human_decisions(rows)
    approved = sum(1 for _, action, _ in decided if action in _APPROVED)
    rejected = sum(1 for _, action, _ in decided if action == "reject")
    denominator = approved + rejected
    if denominator == 0:
        return Figure(None, 0)
    return Figure((Decimal(approved) / Decimal(denominator)).quantize(_FOUR), denominator)


def cost_per_approved(rows: OpsReportRows) -> Figure[Decimal]:
    if not rows.decisions_available:
        return Figure(None, 0)
    run_ids = {run.run_id for run in rows.runs}
    approved = sum(
        1
        for fact in rows.decisions
        if fact.via in _HUMAN_VIA and fact.action in _APPROVED and fact.run_id in run_ids
    )
    if approved == 0:
        return Figure(None, 0)
    cost = sum((rows.run_costs.get(run_id, Decimal(0)) for run_id in run_ids), Decimal(0))
    return Figure(cost / Decimal(approved), approved)


def budget_stops_per_reason(rows: OpsReportRows) -> dict[str, Figure[int]]:
    n = len(rows.runs)
    counts = {reason: 0 for reason in BUDGET_REASONS}
    for run in rows.runs:
        if run.status == "stopped" and run.stop_reason in counts:
            counts[run.stop_reason] += 1
    return {reason: _figure(count, n) for reason, count in counts.items()}


def breaker_trips_per_source(rows: OpsReportRows) -> dict[str, Figure[int]]:
    counts: dict[str, int] = defaultdict(int)
    for alert in rows.breaker_alerts:
        if alert.source is not None:
            counts[alert.source] += 1
    n = sum(counts.values())
    return {source: Figure(counts[source], n) for source in sorted(counts)}


def breaker_states(rows: OpsReportRows) -> Figure[tuple[BreakerState, ...]]:
    states = tuple(sorted(rows.breakers, key=lambda state: state.source))
    return _figure(states, len(states))


def _measured(rows: OpsReportRows) -> dict[str, list[NodeExecution]]:
    by_node: dict[str, list[NodeExecution]] = defaultdict(list)
    for row in rows.node_rows:
        if row.outcome != "skipped_stop":
            by_node[row.node].append(row)
    return by_node


def _nearest_rank(sorted_values: Sequence[int], percent: int) -> int:
    rank = (percent * len(sorted_values) + 99) // 100  # ceil(p * n), p in percent
    return sorted_values[max(1, rank) - 1]


def node_latency(rows: OpsReportRows) -> dict[str, LatencyFigure]:
    result: dict[str, LatencyFigure] = {}
    for node, items in sorted(_measured(rows).items()):
        latencies = sorted(row.latency_ms for row in items)
        result[node] = LatencyFigure(
            _nearest_rank(latencies, 50), _nearest_rank(latencies, 95), len(latencies)
        )
    return result


def node_tokens_cost(rows: OpsReportRows) -> dict[str, NodeTotals]:
    return {
        node: NodeTotals(
            tokens=sum(row.input_tokens + row.output_tokens for row in items),
            cost_usd=sum((row.cost_usd for row in items), Decimal(0)),
            n=len(items),
        )
        for node, items in sorted(_measured(rows).items())
    }


def run_cost_summary(usages: Sequence[RunUsage]) -> RunCostSummary:
    ordered = tuple(sorted(usages, key=lambda usage: usage.run_id))
    return RunCostSummary(
        runs=ordered,
        total_tokens=sum(u.input_tokens + u.output_tokens for u in ordered),
        total_cost_usd=sum((u.cost_usd for u in ordered), Decimal(0)),
        n=len(ordered),
    )
