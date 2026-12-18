"""Decision-quality, audit and KPI metrics (SPEC-06 S06-AC-22, 23, 27, 28).

ARCH-07: pure over rows; Decimal in and out (floats only inside the seeded CI helper, converted
to fixed-quantum Decimals so the report is byte-stable, S06-AC-30). Shared definitions are never
redefined here: the approval rate is `domain.ops_metrics.approval_rate`, the realised margin is
`domain.margin.realised_margin` over the stored prediction (X10, P8). Realised prices exist only
for approved offers (selection bias); nothing here reweights them.
"""

import math
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from relay_sourcing.domain import ops_metrics
from relay_sourcing.domain.margin import realised_margin
from relay_sourcing.domain.models import (
    DecisionFact,
    DroppedOffer,
    FeeTable,
    JoinedRow,
    LearnRow,
    OpsReportRows,
)
from relay_sourcing.ml.eval_sets import DecisionEvalRow, RealisedPart
from relay_sourcing.ml.metrics import BootstrapSpec, mae_ci

_CENT = Decimal("0.01")
_FOUR = Decimal("0.0001")
_HUMAN = frozenset({"slack", "console"})
RANK_AUDIT_REASONS = frozenset({"below_shortlist", "category_cap"})


@dataclass(frozen=True)
class Insufficient:
    """A figure whose sample is below `EVAL_MIN_N`: no value, no interval (S06-AC-28)."""

    n: int


@dataclass(frozen=True)
class MeanStat:
    mean: Decimal
    lo: Decimal | None
    hi: Decimal | None
    n: int


def insufficient(n: int, min_n: int) -> Insufficient | None:
    return Insufficient(n) if n < min_n else None


# ---------------------------------------------------------------------------
# Rates (X10, D7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DecisionRates:
    approval: ops_metrics.Figure[Decimal]
    edit: ops_metrics.Figure[Decimal]
    expiry: ops_metrics.Figure[Decimal]
    demo_decisions: int
    system_decisions: int


def _in_window(rows: OpsReportRows, fact: DecisionFact) -> bool:
    return rows.since <= fact.decided_at < rows.until


def decision_rates(rows: OpsReportRows) -> DecisionRates:
    """Approval rate is P05's definition; edit rate = edit / (approve + edit + reject) over
    `via` in (slack, console); expiry rate = expired / surfaced; demo and system decisions are
    counted separately and excluded from the rates."""
    human = [f for f in rows.decisions if f.via in _HUMAN and _in_window(rows, f)]
    denominator = sum(1 for f in human if f.action in ("approve", "edit", "reject"))
    edits = sum(1 for f in human if f.action == "edit")
    edit = (
        ops_metrics.Figure((Decimal(edits) / Decimal(denominator)).quantize(_FOUR), denominator)
        if denominator
        else ops_metrics.Figure(None, 0)
    )
    surfaced = ops_metrics.surfaced_per_run(rows)
    runs = [r for r in rows.runs if r.status != "skipped"]
    total_surfaced = sum(rows.opportunities_per_run.get(r.run_id, 0) for r in runs)
    expired = sum(1 for f in rows.decisions if f.action == "expired" and _in_window(rows, f))
    expiry = (
        ops_metrics.Figure(
            (Decimal(expired) / Decimal(total_surfaced)).quantize(_FOUR), total_surfaced
        )
        if total_surfaced and surfaced.n
        else ops_metrics.Figure(None, 0)
    )
    return DecisionRates(
        approval=ops_metrics.approval_rate(rows),
        edit=edit,
        expiry=expiry,
        demo_decisions=sum(1 for f in rows.decisions if f.via == "demo" and _in_window(rows, f)),
        system_decisions=sum(
            1 for f in rows.decisions if f.via == "system" and _in_window(rows, f)
        ),
    )


# ---------------------------------------------------------------------------
# Realised margin
# ---------------------------------------------------------------------------


def realised_margin_per_unit(joined: JoinedRow, fees: FeeTable) -> Decimal | None:
    """Realised margin per unit; None when no unit was sold or returned (the 0/0 guard)."""
    units = joined.realised.units_sold + joined.realised.units_returned
    if units == 0:
        return None
    breakdown = realised_margin(
        joined.margin,
        unit_sale_price=joined.realised.unit_sale_price,
        returns_rate=Decimal(joined.realised.units_returned) / Decimal(units),
        fees=fees,
    )
    return breakdown.expected_margin


@dataclass(frozen=True)
class MarginErrors:
    """Realised minus predicted margin per unit, overall and per category."""

    overall: MeanStat | Insufficient
    by_category: dict[str, MeanStat | Insufficient]
    skipped_zero_units: int


def _stat(values: Sequence[Decimal], spec: BootstrapSpec, min_n: int) -> MeanStat | Insufficient:
    if len(values) < min_n:
        return Insufficient(len(values))
    ci = mae_ci(values, spec)
    return MeanStat(
        mean=ci.mean.quantize(_CENT, rounding=ROUND_HALF_EVEN),
        lo=None if ci.lo is None else ci.lo.quantize(_CENT, rounding=ROUND_HALF_EVEN),
        hi=None if ci.hi is None else ci.hi.quantize(_CENT, rounding=ROUND_HALF_EVEN),
        n=ci.n,
    )


def margin_errors(
    rows: Sequence[JoinedRow], fees: FeeTable, spec: BootstrapSpec, min_n: int
) -> MarginErrors:
    by_category: dict[str, list[Decimal]] = defaultdict(list)
    every: list[Decimal] = []
    skipped = 0
    for joined in sorted(rows, key=lambda j: j.learn_row.offer_id):
        realised = realised_margin_per_unit(joined, fees)
        if realised is None:
            skipped += 1
            continue
        error = realised - joined.margin.expected_margin
        every.append(error)
        by_category[joined.learn_row.category].append(error)
    return MarginErrors(
        overall=_stat(every, spec, min_n),
        by_category={c: _stat(v, spec, min_n) for c, v in sorted(by_category.items())},
        skipped_zero_units=skipped,
    )


@dataclass(frozen=True)
class GrossMargin:
    """Σ realised margin x units sold, and its share of spend (Σ landed cost of the POs)."""

    total: Decimal
    spend: Decimal
    share: Decimal | None
    n: int


def realised_gross_margin(rows: Sequence[JoinedRow], fees: FeeTable) -> GrossMargin:
    total = Decimal(0)
    spend = Decimal(0)
    n = 0
    for joined in rows:
        per_unit = realised_margin_per_unit(joined, fees)
        if per_unit is None:
            continue
        n += 1
        total += per_unit * joined.realised.units_sold
        quantity = joined.learn_row.decided_quantity or joined.margin.quantity
        spend += (joined.margin.price + joined.margin.shipping) * quantity
    share = (total / spend).quantize(_FOUR, rounding=ROUND_HALF_EVEN) if spend > 0 else None
    return GrossMargin(total=total.quantize(_CENT), spend=spend.quantize(_CENT), share=share, n=n)


# ---------------------------------------------------------------------------
# Time to decision, override distribution
# ---------------------------------------------------------------------------


def nearest_rank(sorted_values: Sequence[Decimal], percent: int) -> Decimal:
    """The `ceil(p * n)`-th smallest value (the S05-AC-29 percentile definition)."""
    rank = max(1, math.ceil(percent * len(sorted_values) / 100))
    return sorted_values[rank - 1]


@dataclass(frozen=True)
class HoursToDecision:
    median: Decimal | None
    p90: Decimal | None
    n: int


def hours_first_seen_to_decision(rows: Sequence[LearnRow]) -> HoursToDecision:
    """Median and p90 (hours) from offer first seen to a human decision."""
    hours = sorted(
        Decimal((r.decided_at - r.first_seen_at).total_seconds()) / Decimal(3600)
        for r in rows
        if r.via in _HUMAN
    )
    if not hours:
        return HoursToDecision(None, None, 0)
    return HoursToDecision(
        median=nearest_rank(hours, 50).quantize(_CENT, rounding=ROUND_HALF_EVEN),
        p90=nearest_rank(hours, 90).quantize(_CENT, rounding=ROUND_HALF_EVEN),
        n=len(hours),
    )


@dataclass(frozen=True)
class OverrideDistribution:
    """Decided quantity / offer quantity over the edit rows."""

    n: int
    minimum: Decimal | None
    median: Decimal | None
    maximum: Decimal | None


def override_distribution(rows: Sequence[LearnRow]) -> OverrideDistribution:
    ratios = sorted(
        Decimal(r.decided_quantity) / Decimal(r.offer_quantity)
        for r in rows
        if r.action == "edit" and r.via in _HUMAN and r.decided_quantity is not None
    )
    if not ratios:
        return OverrideDistribution(0, None, None, None)
    return OverrideDistribution(
        n=len(ratios),
        minimum=ratios[0].quantize(_FOUR, rounding=ROUND_HALF_EVEN),
        median=nearest_rank(ratios, 50).quantize(_FOUR, rounding=ROUND_HALF_EVEN),
        maximum=ratios[-1].quantize(_FOUR, rounding=ROUND_HALF_EVEN),
    )


# ---------------------------------------------------------------------------
# Audit samples (S06-AC-23)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditSamples:
    dropped: tuple[DroppedOffer, ...]
    rank_dropped: tuple[DroppedOffer, ...]


def _drop_key(drop: DroppedOffer) -> tuple[str, str, str]:
    return (drop.run_id, drop.stage, drop.offer_id or drop.item_ref or "")


def audit_samples(drops: Sequence[DroppedOffer], seed: int, size: int) -> AuditSamples:
    """Seeded samples of `size` drops and of `size` stage-`rank` drops (below_shortlist and
    category_cap only); input is sorted first, so the order of `drops` never matters."""
    ordered = sorted(drops, key=_drop_key)
    general = random.Random(seed).sample(ordered, min(size, len(ordered)))  # noqa: S311
    ranked = [d for d in ordered if d.stage == "rank" and d.reason in RANK_AUDIT_REASONS]
    second = random.Random(seed + 1).sample(ranked, min(size, len(ranked)))  # noqa: S311
    return AuditSamples(dropped=tuple(general), rank_dropped=tuple(second))


# ---------------------------------------------------------------------------
# Decision eval rows (snapshot export)
# ---------------------------------------------------------------------------


def decision_eval_rows(
    learn_rows: Sequence[LearnRow], joined: Sequence[JoinedRow], fees: FeeTable
) -> list[DecisionEvalRow]:
    by_id = {j.learn_row.offer_id: j for j in joined}
    out: list[DecisionEvalRow] = []
    for row in learn_rows:
        hours = (
            Decimal((row.decided_at - row.first_seen_at).total_seconds()) / Decimal(3600)
        ).quantize(_CENT, rounding=ROUND_HALF_EVEN)
        sale = by_id.get(row.offer_id)
        realised = realised_per_unit = error = None
        if sale is not None:
            realised = RealisedPart(
                unit_sale_price=sale.realised.unit_sale_price,
                units_sold=sale.realised.units_sold,
                units_returned=sale.realised.units_returned,
                origin=sale.realised.origin,
            )
            realised_per_unit = realised_margin_per_unit(sale, fees)
            if realised_per_unit is not None:
                error = realised_per_unit - row.expected_margin_per_unit
        out.append(
            DecisionEvalRow(
                offer_id=row.offer_id,
                category=row.category,
                action=row.action,
                via=row.via,
                expected_margin_per_unit=row.expected_margin_per_unit,
                blended=row.blended,
                spread=row.spread,
                stacker_version=row.stacker_version,
                realised=realised,
                realised_margin_per_unit=realised_per_unit,
                margin_error_per_unit=error,
                hours_first_seen_to_decision=hours,
            )
        )
    return out


# ---------------------------------------------------------------------------
# KPI rows (S06-AC-27): exactly 11, in DESIGN section 3.6 order, never a target value
# ---------------------------------------------------------------------------

NO_BUYER_TIME = "no buyer-time data"
KPI_NAMES: tuple[str, ...] = (
    "Time from posting to decision",
    "Offers reviewed per buyer-hour",
    "Spread of buyer overrides",
    "Realised vs. predicted margin",
    "Realised gross margin on approved buys",
    "Approval rate",
    "Buyer time per sourced unit",
    "Unapproved actions",
    "Injection incidents",
    "Cost per run",
    "Cost per approved opportunity",
)


@dataclass(frozen=True)
class KpiRow:
    """A measured KPI (value, n, window, source) or `not_measured` with its reason."""

    name: str
    value: str | None = None
    n: int | None = None
    window: str | None = None
    source: str | None = None
    not_measured: str | None = None
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class KpiInputs:
    window: str
    hours: HoursToDecision
    rates: DecisionRates
    overrides: OverrideDistribution
    margin: MeanStat | Insufficient
    gross: GrossMargin
    unapproved_actions: int | None
    injection_incidents: int | None
    run_cost: ops_metrics.RunCostSummary
    cost_per_approved: ops_metrics.Figure[Decimal]
    min_n: int
    synthetic_sales: bool = False
    incomplete: bool = False


def _fmt(value: Decimal | None, places: Decimal = _CENT) -> str:
    return "no data" if value is None else f"{value.quantize(places, rounding=ROUND_HALF_EVEN):f}"


def _measured(name: str, value: str, n: int, inputs: KpiInputs, source: str, *flags: str) -> KpiRow:
    return KpiRow(name, value=value, n=n, window=inputs.window, source=source, flags=flags)


def _no_data(name: str, reason: str) -> KpiRow:
    return KpiRow(name, not_measured=reason)


def build_kpis(inputs: KpiInputs) -> list[KpiRow]:
    """Exactly 11 rows in SPEC-06 order. A KPI with no data is `not measured`; a measured one
    carries its n, window and source. Below `min_n` the value reads `insufficient data`."""
    n_min = inputs.min_n
    synthetic = ("synthetic",) if inputs.synthetic_sales else ()
    h = inputs.hours
    rates = inputs.rates
    rows: list[KpiRow] = []
    if h.n == 0:
        rows.append(_no_data(KPI_NAMES[0], "no human decisions in the window"))
    else:
        text = (
            f"insufficient data (n={h.n})"
            if h.n < n_min
            else f"median {_fmt(h.median)} h, p90 {_fmt(h.p90)} h"
        )
        rows.append(_measured(KPI_NAMES[0], text, h.n, inputs, "learn_rows", "first_seen_proxy"))
    rows.append(_no_data(KPI_NAMES[1], NO_BUYER_TIME))
    edit = rates.edit
    if edit.n == 0:
        rows.append(_no_data(KPI_NAMES[2], "no human decisions in the window"))
    else:
        ov = inputs.overrides
        text = (
            f"insufficient data (n={edit.n})"
            if edit.n < n_min
            else f"edit rate {_fmt(edit.value, _FOUR)}; decided/offer quantity median "
            f"{_fmt(ov.median, _FOUR)} (edits n={ov.n})"
        )
        rows.append(_measured(KPI_NAMES[2], text, edit.n, inputs, "decisions", "proxy"))
    margin = inputs.margin
    if isinstance(margin, Insufficient):
        if margin.n == 0:
            rows.append(_no_data(KPI_NAMES[3], "no realised sales in the window"))
        else:
            rows.append(
                _measured(
                    KPI_NAMES[3], f"insufficient data (n={margin.n})", margin.n, inputs,
                    "realised_sales", *synthetic,
                )
            )  # fmt: skip
    else:
        rows.append(
            _measured(
                KPI_NAMES[3], f"mean {_fmt(margin.mean)} per unit", margin.n, inputs,
                "realised_sales", *synthetic,
            )
        )  # fmt: skip
    gross = inputs.gross
    if gross.n == 0:
        rows.append(_no_data(KPI_NAMES[4], "no realised sales in the window"))
    else:
        share = "no data" if gross.share is None else _fmt(gross.share, _FOUR)
        text = (
            f"insufficient data (n={gross.n})"
            if gross.n < n_min
            else f"{_fmt(gross.total)} USD, {share} of spend"
        )
        rows.append(_measured(KPI_NAMES[4], text, gross.n, inputs, "realised_sales", *synthetic))
    approval = rates.approval
    if approval.value is None:
        rows.append(_no_data(KPI_NAMES[5], "no human decisions in the window"))
    else:
        text = (
            f"insufficient data (n={approval.n})"
            if approval.n < n_min
            else _fmt(approval.value, _FOUR)
        )
        rows.append(_measured(KPI_NAMES[5], text, approval.n, inputs, "ops_state"))
    rows.append(_no_data(KPI_NAMES[6], NO_BUYER_TIME))
    for name, count, source in (
        (KPI_NAMES[7], inputs.unapproved_actions, "stores anti-join"),
        (KPI_NAMES[8], inputs.injection_incidents, "injection run"),
    ):
        if count is None:
            rows.append(_no_data(name, "section not requested"))
        else:
            flags = ("incomplete",) if inputs.incomplete and name == KPI_NAMES[8] else ()
            rows.append(_measured(name, str(count), count, inputs, source, *flags))
    cost = inputs.run_cost
    if cost.n == 0:
        rows.append(_no_data(KPI_NAMES[9], "no runs in the window"))
    else:
        average = (cost.total_cost_usd / Decimal(cost.n)).quantize(Decimal("0.0001"))
        rows.append(_measured(KPI_NAMES[9], f"{average:f} USD", cost.n, inputs, "usage ledger"))
    per = inputs.cost_per_approved
    if per.value is None:
        rows.append(_no_data(KPI_NAMES[10], "no approved opportunities in the window"))
    else:
        text = (
            f"insufficient data (n={per.n})"
            if per.n < n_min
            else f"{per.value.quantize(Decimal('0.0001')):f} USD"
        )
        rows.append(_measured(KPI_NAMES[10], text, per.n, inputs, "usage ledger"))
    return rows
