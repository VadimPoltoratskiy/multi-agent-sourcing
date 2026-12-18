"""Stacker refit: training rows, content hash, version id and the refit gate (SPEC-06, ADR-004).

ARCH-07: pure over rows. The fit is SPEC-02's `fit_stacker` (non-negative, intercept-free, the
`STACKER_MIN_N` fallback, equal weights on all-zero); the version id is `domain.valuation.
stacker_version_id`, so a refit without realised rows reproduces `relay train`'s id. The refit
gate compares the candidate with the active version on the frozen holdout plus the most recent
share of realised sales (kept out of the fit) with SPEC-02's seeded paired bootstrap; the overall
check is hard and a category that fails its own check uses the global weights (Amendment W1-1).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from relay_sourcing.domain.ids import canonical_json, sha256_hex
from relay_sourcing.domain.models import CategoryWeights, JoinedRow, StackerGate
from relay_sourcing.domain.valuation import (
    blend,
    stacker_version_id,
    weights_for,
)
from relay_sourcing.ml.fit_stacker import EstimateRow, StackerFit, fit_stacker
from relay_sourcing.ml.metrics import BootstrapSpec, PairedGate, paired_gate

GATE_METRIC = "mae_diff_vs_active"
GATE_SHARE = Decimal("0.2")


@dataclass(frozen=True)
class TrainingSplit:
    """Rows the refit fits on, the realised rows among them, and the realised gate rows."""

    fit_rows: list[EstimateRow]
    realised_fit: list[JoinedRow]
    gate_rows: list[EstimateRow]


def realised_row(joined: JoinedRow) -> EstimateRow:
    """A realised sale as an estimate row: the three estimates stored at valuation time (they
    predate the sale, so there is no leakage) against the realised unit sale price."""
    learn = joined.learn_row
    return EstimateRow(
        item_id=learn.offer_id,
        category=learn.category,
        specialist=learn.specialist,
        rag=learn.rag,
        classical=learn.classical,
        actual=joined.realised.unit_sale_price,
        sold_at=joined.realised.sold_at,
    )


def training_rows(
    validation_estimates: Sequence[EstimateRow],
    realised: Sequence[JoinedRow],
    gate_share: Decimal = GATE_SHARE,
) -> TrainingSplit:
    """Validation rows plus realised rows; the most recent `gate_share` of the realised rows by
    `sold_at` go to the gate and are excluded from the fit."""
    ordered = sorted(realised, key=lambda j: (j.realised.sold_at, j.learn_row.offer_id))
    gate_n = int(Decimal(len(ordered)) * gate_share)
    split = len(ordered) - gate_n
    fit_part, gate_part = ordered[:split], ordered[split:]
    return TrainingSplit(
        fit_rows=[*validation_estimates, *(realised_row(j) for j in fit_part)],
        realised_fit=fit_part,
        gate_rows=[realised_row(j) for j in gate_part],
    )


def fit(fit_rows: Sequence[EstimateRow], min_n: int) -> StackerFit:
    return fit_stacker(fit_rows, min_n)


def realised_sales_hash(rows: Sequence[JoinedRow]) -> str | None:
    """`sha256:` over canonical JSON lines of the realised rows used in the fit, sorted by
    `offer_id`; an empty set is `None`, so a refit without realised rows keeps P02's id."""
    if not rows:
        return None
    lines = [
        canonical_json(
            {
                "offer_id": j.realised.offer_id,
                "sold_at": j.realised.sold_at,
                "units_sold": j.realised.units_sold,
                "units_returned": j.realised.units_returned,
                "unit_sale_price": j.realised.unit_sale_price,
                "origin": j.realised.origin,
                "specialist": j.learn_row.specialist,
                "rag": j.learn_row.rag,
                "classical": j.learn_row.classical,
            }
        )
        for j in sorted(rows, key=lambda j: j.learn_row.offer_id)
    ]
    return "sha256:" + sha256_hex("\n".join(lines))


def version_id(
    fit_: StackerFit,
    holdout_hash: str,
    sold_history_hash: str,
    realised_hash: str | None,
    classical_model_version: str,
) -> str:
    return stacker_version_id(
        fit_.weights,
        fit_.per_category_n,
        fit_.min_n,
        holdout_hash,
        sold_history_hash,
        realised_hash,
        classical_model_version,
    )


def abs_errors(
    rows: Sequence[EstimateRow], weights: Mapping[str, CategoryWeights]
) -> list[Decimal]:
    """Absolute error of the blend per row, in the order of `rows`."""
    errors: list[Decimal] = []
    for row in rows:
        chosen, _ = weights_for(weights, row.category)
        blended = blend((row.specialist, row.rag, row.classical), chosen)
        errors.append(abs(blended - row.actual))
    return errors


@dataclass(frozen=True)
class RefitGate:
    """The gate of a candidate against the active version."""

    overall: PairedGate
    categories: dict[str, PairedGate]
    small: tuple[str, ...]
    tolerance_ratio: Decimal

    @property
    def passed(self) -> bool:
        return self.overall.passed

    @property
    def failed_categories(self) -> tuple[str, ...]:
        return tuple(sorted(c for c, g in self.categories.items() if not g.passed))

    def stacker_gate(self) -> StackerGate:
        zero = Decimal(0)
        return StackerGate(
            metric=GATE_METRIC,
            ci95=(
                self.overall.lo if self.overall.lo is not None else zero,
                self.overall.hi if self.overall.hi is not None else zero,
            ),
            tolerance_ratio=self.tolerance_ratio,
            passed=self.overall.passed,
        )


def gate(
    candidate_errors: Sequence[Decimal],
    active_errors: Sequence[Decimal],
    per_category: Mapping[str, tuple[Sequence[Decimal], Sequence[Decimal]]],
    tolerance_ratio: Decimal,
    min_n: int,
    spec: BootstrapSpec,
) -> RefitGate:
    """Paired bootstrap of candidate minus active absolute error, overall and per category.

    Passes when the upper bound of the 95% interval is at most `tolerance_ratio` x the active
    MAE (P02 `paired_gate`, the active version playing the "best" role); categories with n below
    `min_n` are flagged, not gated.
    """
    overall = paired_gate(
        candidate_errors, active_errors, tolerance_ratio=tolerance_ratio, spec=spec
    )
    gated: dict[str, PairedGate] = {}
    small: list[str] = []
    for category in sorted(per_category):
        cand, active = per_category[category]
        if len(cand) < min_n:
            small.append(category)
            continue
        gated[category] = paired_gate(cand, active, tolerance_ratio=tolerance_ratio, spec=spec)
    return RefitGate(
        overall=overall, categories=gated, small=tuple(small), tolerance_ratio=tolerance_ratio
    )


def evaluate_candidate(
    rows: Sequence[EstimateRow],
    candidate: Mapping[str, CategoryWeights],
    active: Mapping[str, CategoryWeights],
    tolerance_ratio: Decimal,
    min_n: int,
    spec: BootstrapSpec,
) -> RefitGate:
    """`gate` over `rows` (holdout plus realised gate rows) for two weight sets."""
    ordered = sorted(rows, key=lambda r: r.item_id)
    cand = abs_errors(ordered, candidate)
    base = abs_errors(ordered, active)
    by_category: dict[str, tuple[list[Decimal], list[Decimal]]] = {}
    for row, c_err, a_err in zip(ordered, cand, base, strict=True):
        pair = by_category.setdefault(row.category, ([], []))
        pair[0].append(c_err)
        pair[1].append(a_err)
    return gate(cand, base, by_category, tolerance_ratio, min_n, spec)
