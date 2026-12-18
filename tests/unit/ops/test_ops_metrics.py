"""T9: shared metric definitions (S05-AC-29, X10), hand-computed on a frozen data set."""

import ast
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from relay_sourcing.domain import models as m
from relay_sourcing.domain import ops_metrics as metrics

SINCE = datetime(2026, 12, 10, tzinfo=UTC)
UNTIL = datetime(2026, 12, 17, tzinfo=UTC)
DEMO, CHATTY = "feed:demo-deals", "feed:chatty-fixture"


def rid(source: str, day: int) -> str:
    return f"run:{source}:2026-12-{day:02d}T09:00:00.000000Z"


def run(
    source: str, day: int, status: m.RunStatus, stop: m.StopReason | None = None
) -> m.RunRecord:
    return m.RunRecord(
        run_id=rid(source, day),
        source=source,
        status=status,
        stop_reason=stop,
        started_at=datetime(2026, 12, day, 9, tzinfo=UTC),
    )


def ledger(node: m.NodeName, latency: int, outcome: m.LedgerOutcome = "ok") -> m.NodeExecution:
    return m.NodeExecution(
        run_id=rid(DEMO, 11),
        source=DEMO,
        node=node,
        step=1,
        attempt=1,
        started_at=SINCE + timedelta(days=1),
        latency_ms=latency,
        input_tokens=100,
        output_tokens=50,
        cost_usd=Decimal("0.010000"),
        model="fake/small",
        outcome=outcome,
    )


def fact(n: int, run_id: str, action: m.DecisionAction, via: m.Via, at: datetime) -> m.DecisionFact:
    return m.DecisionFact(
        offer_id=f"{n:064x}", run_id=run_id, action=action, via=via, decided_at=at
    )


def rows() -> m.OpsReportRows:
    inside = SINCE + timedelta(days=2)
    runs = (
        run(DEMO, 11, "completed"),
        run(DEMO, 12, "stopped", "budget_cost"),
        run(DEMO, 13, "skipped"),
        run(CHATTY, 14, "stopped", "budget_tokens"),
        run(CHATTY, 15, "stopped", "budget_tokens"),
    )
    return m.OpsReportRows(
        since=SINCE,
        until=UNTIL,
        runs=runs,
        offers_first_seen={DEMO: 10},
        opportunities_per_run={r.run_id: n for r, n in zip(runs, (3, 1, 0, 0, 0), strict=True)},
        decisions_available=True,
        decisions=(
            fact(1, rid(DEMO, 11), "approve", "slack", inside),
            fact(2, rid(DEMO, 11), "edit", "console", inside),
            fact(3, rid(DEMO, 12), "approve", "slack", inside),
            fact(4, rid(DEMO, 12), "reject", "slack", inside),
            fact(5, rid(DEMO, 11), "approve", "demo", inside),
            fact(6, rid(DEMO, 11), "expired", "system", inside),
            # decided after the window on an in-window run: counts for cost, not for the rate
            fact(7, rid(DEMO, 11), "approve", "slack", UNTIL + timedelta(hours=1)),
            # decided at exactly `until`: outside the half-open window
            fact(8, rid(DEMO, 12), "reject", "slack", UNTIL),
        ),
        run_costs={
            runs[0].run_id: Decimal("0.40"),
            runs[1].run_id: Decimal("1.00"),
            runs[2].run_id: Decimal("0"),
            runs[3].run_id: Decimal("1.00"),
            runs[4].run_id: Decimal("1.00"),
        },
        node_rows=(
            *(ledger("scout", latency) for latency in range(1, 11)),
            ledger("scout", 999, "skipped_stop"),
            ledger("value", 100),
            ledger("value", 300),
        ),
        breaker_alerts=(
            m.AlertRecord(
                alert_key=f"breaker:{CHATTY}:a",
                kind="breaker",
                source=CHATTY,
                detail={},
                raised_at=inside,
            ),
        ),
        breakers=(
            m.BreakerState(source=DEMO, state="closed", consecutive_failures=0),
            m.BreakerState(source=CHATTY, state="open", consecutive_failures=3),
        ),
    )


def test_s05_ac29_report_measured_with_n_and_no_data() -> None:
    r = rows()
    per_source = metrics.offers_per_source(r)
    assert per_source[DEMO] == metrics.Figure(10, 2)  # runs n excludes the skipped run
    assert per_source[CHATTY] == metrics.Figure(0, 2)
    assert metrics.surfaced_per_run(r) == metrics.Figure(Decimal("1.0000"), 4)  # (3+1+0+0)/4
    rate = metrics.approval_rate(r)
    assert rate == metrics.Figure(Decimal("0.7500"), 4)  # 3 approved / (3 + 1 rejected)
    assert metrics.approved_human_count(r) == 3
    cost = metrics.cost_per_approved(r)
    assert cost.n == 4 and cost.value == Decimal("3.40") / 4  # incl. the late human approval
    stops = metrics.budget_stops_per_reason(r)
    assert (stops["budget_cost"].value, stops["budget_tokens"].value) == (1, 2)
    assert stops["budget_steps"].value == 0 and stops["budget_cost"].n == 5
    assert metrics.breaker_trips_per_source(r) == {CHATTY: metrics.Figure(1, 1)}
    states = metrics.breaker_states(r)
    assert states.n == 2 and [s.source for s in states.value or ()] == [CHATTY, DEMO]
    latency = metrics.node_latency(r)
    assert latency["scout"] == metrics.LatencyFigure(5, 10, 10)  # skipped_stop row excluded
    assert latency["value"] == metrics.LatencyFigure(100, 300, 2)
    totals = metrics.node_tokens_cost(r)
    assert totals["scout"] == metrics.NodeTotals(1500, Decimal("0.100000"), 10)
    # An empty window prints `no data`: n = 0 and value None.
    empty = r.model_copy(update={"runs": (), "decisions": (), "node_rows": (), "breakers": ()})
    assert metrics.surfaced_per_run(empty) == metrics.Figure(None, 0)
    assert metrics.approval_rate(empty) == metrics.Figure(None, 0)
    assert metrics.cost_per_approved(empty) == metrics.Figure(None, 0)
    assert metrics.node_latency(empty) == {} and metrics.breaker_states(empty).value is None
    assert metrics.offers_per_source(empty)[DEMO] == metrics.Figure(None, 0)
    # Without the 003 tables there are no decisions to count.
    absent = r.model_copy(update={"decisions_available": False, "decisions": ()})
    assert metrics.approval_rate(absent).value is None and metrics.cost_per_approved(absent).n == 0


def test_s05_ac29_shared_metric_definitions() -> None:
    source = Path(metrics.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names}
    assert imported <= {
        "collections",
        "collections.abc",
        "dataclasses",
        "decimal",
        "relay_sourcing.domain.models",
    }
    r = rows()
    assert metrics.node_latency(r) == metrics.node_latency(r)  # pure: fixed in, fixed out
    ten = r.model_copy(
        update={"node_rows": tuple(ledger("scout", latency) for latency in range(1, 11))}
    )
    figure = metrics.node_latency(ten)["scout"]
    assert (figure.p50_ms, figure.p95_ms) == (5, 10)  # nearest rank on [1..10]


def test_run_cost_summary() -> None:
    usages = [
        m.RunUsage(
            run_id=rid(DEMO, 12),
            source=DEMO,
            input_tokens=10,
            output_tokens=5,
            cost_usd=Decimal("0.5"),
            steps=3,
        ),
        m.RunUsage(
            run_id=rid(DEMO, 11),
            source=DEMO,
            input_tokens=20,
            output_tokens=5,
            cost_usd=Decimal("0.25"),
            steps=4,
        ),
    ]
    summary = metrics.run_cost_summary(usages)
    assert [u.run_id for u in summary.runs] == [rid(DEMO, 11), rid(DEMO, 12)]
    assert (summary.total_tokens, summary.total_cost_usd, summary.n) == (40, Decimal("0.75"), 2)
