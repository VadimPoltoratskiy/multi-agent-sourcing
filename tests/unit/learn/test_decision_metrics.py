"""P06-T6: decision-quality, audit and KPI metrics (S06-AC-22, 23, 27, 28)."""

from datetime import timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain import ops_metrics
from relay_sourcing.domain.margin import realised_margin
from relay_sourcing.ml import decision_metrics as dm
from relay_sourcing.ml.metrics import BootstrapSpec

from . import _support as sp

NOW = sp.NOW
D = Decimal
FEES = fakes.demo_fee_table()
SPEC = BootstrapSpec(
    method="BCa", fallback="percentile", level=0.95, resamples=299, seed=7, min_n=3
)
ITEMS = 12


def joined(
    n: int,
    *,
    category: str = "laptops_computers",
    price: str | None = None,
    sold: int = 10,
    returned: int = 0,
) -> m.JoinedRow:
    opp = sp.opportunity(n, category=category)
    dec = sp.decision(opp.offer.offer_id, "approve")
    sale = sp.sale(
        opp.offer.offer_id,
        price=price or f"{opp.margin.resale + 10:.2f}",
        sold=sold,
        returned=returned,
    )
    return m.JoinedRow(learn_row=sp.learn_row(opp, dec), realised=sale, margin=opp.margin)


async def seeded_rows(
    backing: fakes.InMemoryBacking, *, extra_blocked: bool = False
) -> m.OpsReportRows:
    plan: list[tuple[m.DecisionAction, m.Via]] = (
        [("approve", "slack")] * 4
        + [("edit", "console")]
        + [("reject", "slack")] * 2
        + [("expired", "system")] * 2
        + [("approve", "demo")]
    )
    for n, (action, via) in enumerate(plan, start=1):
        opp = sp.opportunity(n)
        dec = sp.decision(opp.offer.offer_id, action, via=via, quantity=3)
        await sp.seed_fake_pipeline(backing, opp, dec)
    if extra_blocked:  # a kill-blocked approve: a decision but no learn row, run stopped
        opp = sp.opportunity(11)
        await sp.seed_fake_pipeline(backing, opp, sp.decision(opp.offer.offer_id, "approve"))
    backing.runs[sp.RUN] = m.RunRecord(
        run_id=sp.RUN,  # type: ignore[arg-type]
        source=sp.SOURCE,  # type: ignore[arg-type]
        status="completed",
        started_at=NOW,
    )
    state = fakes.InMemoryOpsState(backing)
    return await state.report_rows(NOW - timedelta(days=1), NOW + timedelta(days=1))


async def test_s06_ac22_decision_quality_metrics(backing: fakes.InMemoryBacking) -> None:
    rows = await seeded_rows(backing)
    rates = dm.decision_rates(rows)
    # Human decisions: 4 approve + 1 edit + 2 reject = 7; demo and system are counted apart.
    assert (rates.approval.value, rates.approval.n) == (D("0.7143"), 7)
    assert (rates.edit.value, rates.edit.n) == (D("0.1429"), 7)
    assert (rates.expiry.value, rates.expiry.n) == (D("0.2000"), 10)  # 2 expired / 10 surfaced
    assert (rates.demo_decisions, rates.system_decisions) == (1, 2)
    assert rates.approval == ops_metrics.approval_rate(rows)  # P05's shared definition
    extra = await seeded_rows(fakes.InMemoryBacking(), extra_blocked=True)
    assert dm.decision_rates(extra).approval.n == 8  # a kill-blocked approve still counts (X8)


def test_s06_ac22_margin_error_matches_hand_computation() -> None:
    rows = [joined(n) for n in range(1, 6)]  # sale at resale + 10, no returns
    result = dm.margin_errors(rows, FEES, SPEC, min_n=3)
    margin = rows[0].margin
    rates = FEES.conditions[margin.condition]
    resale = margin.resale + 10
    q = lambda x: x.quantize(D("0.01"), rounding=ROUND_HALF_EVEN)  # noqa: E731
    expected = (
        resale
        - margin.price
        - margin.shipping
        - q(margin.fee_rate * resale + margin.fixed_fee)
        - q(rates.refurbishment_rate * resale)
        - 0
    )
    assert isinstance(result.overall, dm.MeanStat)
    assert result.overall.mean == expected - margin.expected_margin and result.overall.n == 5
    assert (result.overall.lo, result.overall.hi) == (result.overall.mean, result.overall.mean)
    assert list(result.by_category) == ["laptops_computers"] and result.skipped_zero_units == 0


def test_s06_ac22_realised_margin_has_no_drift_from_the_prediction() -> None:
    opp = sp.opportunity(1)
    rate = FEES.conditions[opp.margin.condition].returns_rate
    again = realised_margin(
        opp.margin, unit_sale_price=opp.margin.resale, returns_rate=rate, fees=FEES
    )
    assert again == opp.margin


def test_s06_ac22_zero_units_skipped_and_gross_margin() -> None:
    rows = [joined(1), joined(2, sold=0, returned=0), joined(3, sold=8, returned=2)]
    result = dm.margin_errors(rows, FEES, SPEC, min_n=1)
    assert result.skipped_zero_units == 1
    gross = dm.realised_gross_margin(rows, FEES)
    per_unit = [dm.realised_margin_per_unit(r, FEES) for r in rows]
    assert per_unit[1] is None and gross.n == 2
    assert per_unit[0] is not None and per_unit[2] is not None
    assert gross.total == (per_unit[0] * 10 + per_unit[2] * 8).quantize(D("0.01"))
    spend = sum(
        (r.margin.price + r.margin.shipping) * r.learn_row.decided_quantity
        for r in (rows[0], rows[2])
    )  # type: ignore[operator]
    assert gross.spend == D(spend).quantize(D("0.01"))
    assert gross.share == (gross.total / gross.spend).quantize(D("0.0001"))


def test_s06_ac22_time_to_decision_and_overrides() -> None:
    def row(
        n: int, hours: int, action: m.DecisionAction, via: m.Via, quantity: int | None = None
    ) -> m.LearnRow:
        opp = sp.opportunity(n)
        dec = sp.decision(
            opp.offer.offer_id, action, via=via, quantity=quantity, at=NOW + timedelta(hours=hours)
        )
        return sp.learn_row(opp, dec)

    rows = [row(n, n, "approve", "slack") for n in range(1, 11)]
    rows.append(row(11, 100, "expired", "system"))  # not a human decision: excluded
    stats = dm.hours_first_seen_to_decision(rows)
    assert (stats.median, stats.p90, stats.n) == (D("5.00"), D("9.00"), 10)  # nearest rank
    assert dm.hours_first_seen_to_decision([]).n == 0
    edits = [row(20 + i, 1, "edit", "console", quantity=q) for i, q in enumerate((3, 6, 12))]
    dist = dm.override_distribution(edits)
    assert dist.n == 3 and dist.minimum == D("0.2500") and dist.maximum == D("1.0000")
    assert dist.median == D("0.5000")


def drops(count: int = 60) -> list[m.DroppedOffer]:
    out: list[m.DroppedOffer] = []
    for i in range(count):
        stage = ("rank", "margin_risk", "scout")[i % 3]
        reason = {
            "rank": ("below_shortlist", "category_cap")[i % 2],
            "margin_risk": "min_margin",
        }.get(stage, "no_offer")
        out.append(
            m.DroppedOffer(
                run_id=sp.RUN,
                source=sp.SOURCE,  # type: ignore[arg-type]
                stage=stage,  # type: ignore[arg-type]
                offer_id=None if stage == "scout" else f"{i:064x}",
                item_ref=f"{i:016x}" if stage == "scout" else None,
                reason=reason,
                detail="x",
                dropped_at=NOW,
            )
        )
    return out


def test_s06_ac23_audit_sample_seeded() -> None:
    items = drops()
    first = dm.audit_samples(items, seed=7, size=10)
    again = dm.audit_samples(list(reversed(items)), seed=7, size=10)
    assert first == again  # input order never matters
    assert dm.audit_samples(items, seed=8, size=10).dropped != first.dropped
    assert len(first.dropped) == 10 and len(first.rank_dropped) == 10
    assert {d.stage for d in first.rank_dropped} == {"rank"}
    assert {d.reason for d in first.rank_dropped} <= {"below_shortlist", "category_cap"}
    small = dm.audit_samples(items[:5], seed=7, size=10)
    assert len(small.dropped) == 5 and len(small.rank_dropped) <= 5
    assert dm.audit_samples([], seed=7, size=10) == dm.AuditSamples((), ())


def kpi_inputs(**overrides: Any) -> dm.KpiInputs:
    rates = dm.DecisionRates(
        approval=ops_metrics.Figure(D("0.7143"), 40),
        edit=ops_metrics.Figure(D("0.1000"), 40),
        expiry=ops_metrics.Figure(D("0.2000"), 50),
        demo_decisions=0,
        system_decisions=3,
    )
    values: dict[str, Any] = {
        "window": "2026-11-17..2026-12-17",
        "hours": dm.HoursToDecision(D("2.50"), D("9.00"), 40),
        "rates": rates,
        "overrides": dm.OverrideDistribution(4, D("0.2500"), D("0.5000"), D("1.0000")),
        "margin": dm.MeanStat(D("-3.20"), D("-5.00"), D("-1.40"), 45),
        "gross": dm.GrossMargin(D("1200.00"), D("9000.00"), D("0.1333"), 45),
        "unapproved_actions": 0,
        "injection_incidents": 0,
        "run_cost": ops_metrics.RunCostSummary(
            runs=(), total_tokens=900, total_cost_usd=D("1.2"), n=6
        ),
        "cost_per_approved": ops_metrics.Figure(D("0.05"), 35),
        "min_n": 30,
    }
    values.update(overrides)
    return dm.KpiInputs(**values)


def test_s06_ac27_every_kpi_measured_or_not_measured() -> None:
    rows = dm.build_kpis(kpi_inputs())
    assert [r.name for r in rows] == list(dm.KPI_NAMES) and len(rows) == 11
    unmeasured = {r.name for r in rows if r.not_measured is not None}
    assert unmeasured == {"Offers reviewed per buyer-hour", "Buyer time per sourced unit"}
    for row in rows:
        if row.not_measured is None:
            assert row.value and row.n is not None and row.window and row.source, row.name
        else:
            assert row.not_measured == dm.NO_BUYER_TIME and row.value is None
        assert "target" not in repr(row).lower()
    empty = dm.build_kpis(
        kpi_inputs(
            hours=dm.HoursToDecision(None, None, 0),
            rates=dm.DecisionRates(
                ops_metrics.Figure(None, 0), ops_metrics.Figure(None, 0),
                ops_metrics.Figure(None, 0), 0, 0,
            ),
            margin=dm.Insufficient(0),
            gross=dm.GrossMargin(D(0), D(0), None, 0),
            run_cost=ops_metrics.RunCostSummary(runs=(), total_tokens=0, total_cost_usd=D(0), n=0),
            cost_per_approved=ops_metrics.Figure(None, 0),
            unapproved_actions=None,
        )
    )  # fmt: skip
    assert len(empty) == 11
    assert [r.name for r in empty if r.not_measured][:3] == [
        "Time from posting to decision",
        "Offers reviewed per buyer-hour",
        "Spread of buyer overrides",
    ]


def test_s06_ac28_insufficient_data() -> None:
    rows = [joined(n, category="audio") for n in range(1, 30)]  # n = EVAL_MIN_N - 1 = 29
    result = dm.margin_errors(rows, FEES, SPEC, min_n=30)
    assert result.overall == dm.Insufficient(29)
    assert result.by_category == {"audio": dm.Insufficient(29)}
    assert dm.insufficient(29, 30) == dm.Insufficient(29) and dm.insufficient(30, 30) is None
    enough = dm.margin_errors([*rows, joined(30, category="audio")], FEES, SPEC, min_n=30)
    assert isinstance(enough.overall, dm.MeanStat) and enough.overall.n == 30
    kpi = dm.build_kpis(kpi_inputs(margin=dm.Insufficient(29)))[3]
    assert kpi.value == "insufficient data (n=29)" and "mean" not in kpi.value


def test_s06_decision_eval_rows_export() -> None:
    rows = [joined(1), joined(2)]
    learn = [r.learn_row for r in rows] + [
        sp.learn_row(sp.opportunity(3), sp.decision("c" * 64, "reject"))
    ]
    exported = dm.decision_eval_rows(learn, rows[:1], FEES)
    assert [r.realised is not None for r in exported] == [True, False, False]
    first = exported[0]
    assert first.realised is not None and first.realised.origin == "import"
    assert (
        first.margin_error_per_unit
        == dm.margin_errors(rows[:1], FEES, SPEC, 1).by_category["laptops_computers"].mean
    )  # type: ignore[union-attr]
    assert first.hours_first_seen_to_decision == D("0.00")
