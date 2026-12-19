"""Frozen holdout definition, the offline estimate loop and the valuation report (S02-AC-3,
S02-AC-5, S02-AC-21..23). ARCH-07: domain, ports and numpy/scipy only.

The definition and the metric parameters are frozen (P8): nothing here tunes either.
"""

import hashlib
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from relay_sourcing.domain.ids import sha256_hex
from relay_sourcing.domain.models import (
    Allowance,
    CategoryWeights,
    Comparable,
    ModelOutputInvalid,
    NormalisedOffer,
    RagOutput,
    SoldHistoryRow,
    SpecialistRejected,
    Usage,
    UsageTotals,
)
from relay_sourcing.domain.valuation import (
    ESTIMATORS,
    GLOBAL_KEY,
    RAG_SYSTEM_PROMPT,
    SYNTH_CATEGORIES,
    RagCheck,
    blend,
    check_bounds,
    check_rag,
    estimate_bound,
    rag_content,
    spread,
    weights_for,
)
from relay_sourcing.ml.fit_stacker import EstimateRow, StackerFit, fit_stacker
from relay_sourcing.ml.metrics import (
    BootstrapSpec,
    Calibration,
    MeanCi,
    Money6,
    PairedGate,
    calibration,
    mae_ci,
    paired_gate,
)
from relay_sourcing.ports import ChatModel, ClassicalPricer, Comparables, PriceSpecialist

# ---------------------------------------------------------------------------
# Holdout definition
# ---------------------------------------------------------------------------


class DefinitionError(ValueError):
    """The holdout definition is missing, invalid or inconsistent with the category enum."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SynthSection(_Frozen):
    seed: int
    size: int = Field(ge=1)
    anchor_date: date
    months: int = Field(ge=1)
    outlier_share: float = Field(ge=0, lt=1)
    categories: tuple[str, ...]


class SplitSection(_Frozen):
    train_before: AwareDatetime
    validation_before: AwareDatetime
    holdout_before: AwareDatetime


class StackerGateSpec(_Frozen):
    tolerance_ratio: Decimal = Field(ge=0)


class MetricsSection(_Frozen):
    mae_ci: BootstrapSpec
    stacker_gate: StackerGateSpec


class HoldoutDefinition(_Frozen):
    definition_id: str = Field(min_length=1, max_length=64)
    synth: SynthSection
    split: SplitSection
    metrics: MetricsSection


Slice = Literal["train", "validation", "holdout"]


def load_definition(raw: bytes, categories: Sequence[str]) -> tuple[HoldoutDefinition, str]:
    """Validate the definition and return it with the sha256 of its file bytes."""
    try:
        definition = HoldoutDefinition.model_validate_json(raw)
    except ValidationError:
        raise DefinitionError("holdout definition is invalid") from None
    split = definition.split
    if not split.train_before < split.validation_before < split.holdout_before:
        raise DefinitionError("holdout definition split dates must be strictly increasing")
    listed = definition.synth.categories
    expected = {c for c in categories if c != "other"}
    if len(set(listed)) != len(listed) or set(listed) != expected:
        raise DefinitionError("holdout definition categories differ from the category enum")
    return definition, "sha256:" + hashlib.sha256(raw).hexdigest()


def slice_of(sold_at: datetime, split: SplitSection) -> Slice | None:
    """Assign a row to a slice by its sale date only; boundaries are exclusive as written."""
    if sold_at < split.train_before:
        return "train"
    if sold_at < split.validation_before:
        return "validation"
    if sold_at < split.holdout_before:
        return "holdout"
    return None


# ---------------------------------------------------------------------------
# Offline estimate loop (S02-AC-5, S02-AC-18)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EstimatorPorts:
    comparables: Comparables
    specialist: PriceSpecialist
    classical: ClassicalPricer
    chat: ChatModel


@dataclass(frozen=True)
class EstimateRowsResult:
    rows: list[EstimateRow]
    excluded: dict[str, int]
    usage: UsageTotals
    refused: bool


def offer_from_row(row: SoldHistoryRow) -> NormalisedOffer:
    return NormalisedOffer(
        offer_id=sha256_hex(row.sold_id),
        title=row.title,
        category=row.category,
        brand=row.brand or "unknown",
        condition=row.condition,
        summary=row.title,
        details="",
        release_year=row.release_year,
    )


@dataclass
class _Loop:
    allowance: Allowance
    usages: list[Usage] = field(default_factory=list)
    refused: bool = False

    def charge(self, usage: Usage) -> None:
        self.usages.append(usage)
        self.allowance = self.allowance.after(usage)
        if usage.refused is not None:
            self.refused = True


async def _rag(
    ports: EstimatorPorts,
    offer: NormalisedOffer,
    comparables: Sequence[Comparable],
    loop: _Loop,
    *,
    k: int,
    max_tokens: int,
) -> RagCheck | None:
    content = rag_content(offer, comparables)
    given = [c.sold_id for c in comparables]
    last: RagCheck | None = None
    for _attempt in range(2):
        try:
            completion = await ports.chat.complete_structured(
                RagOutput,
                RAG_SYSTEM_PROMPT,
                content,
                "frontier",
                loop.allowance,
                max_tokens=max_tokens,
            )
        except ModelOutputInvalid as exc:
            if exc.usage is not None:
                loop.charge(exc.usage)
            last = RagCheck(None, (), (), "rag_invalid")
            continue
        loop.charge(completion.usage)
        if completion.value is None:
            return None
        last = check_rag(completion.value, given, k)
        if last.ok:
            return last
    return last


async def estimate_rows(
    rows: Sequence[SoldHistoryRow],
    ports: EstimatorPorts,
    allowance: Allowance,
    *,
    k: int,
    est_max_ratio: Decimal,
    rag_max_tokens: int,
    sample: int | None = None,
    seed: int,
) -> EstimateRowsResult:
    """Three estimates per sold row, comparables strictly earlier and never the row itself."""
    ordered = sorted(rows, key=lambda r: r.sold_id)
    if sample is not None and sample < len(ordered):
        rng = random.Random(seed)  # noqa: S311 - seeded sampling, not cryptographic
        chosen = set(rng.sample([r.sold_id for r in ordered], sample))
        ordered = [r for r in ordered if r.sold_id in chosen]
    loop = _Loop(allowance=allowance)
    result: list[EstimateRow] = []
    excluded: dict[str, int] = {}

    def exclude(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    for row in ordered:
        offer = offer_from_row(row)
        found = await ports.comparables.search(
            offer, k, loop.allowance, sold_before=row.sold_at, exclude_ids=[row.sold_id]
        )
        loop.charge(found.usage)
        if found.comparables is None:
            break
        if not found.comparables:
            exclude("no_comparables")
            continue
        try:
            specialist = await ports.specialist.price(offer, loop.allowance)
        except SpecialistRejected:
            exclude("specialist_rejected")
            continue
        loop.charge(specialist.usage)
        if specialist.price is None:
            break
        classical = await ports.classical.price(offer, loop.allowance)
        loop.charge(classical.usage)
        if classical.price is None:
            break
        check = await _rag(ports, offer, found.comparables, loop, k=k, max_tokens=rag_max_tokens)
        if check is None:
            break
        if not check.ok or check.price is None:
            exclude(check.failure or "rag_invalid")
            continue
        top = max(c.sold_price for c in found.comparables)
        violation = check_bounds(
            {"specialist": specialist.price, "rag": check.price, "classical": classical.price},
            estimate_bound(None, top, est_max_ratio),
        )
        if violation is not None:
            exclude("estimate_out_of_bounds")
            continue
        result.append(
            EstimateRow(
                item_id=row.sold_id,
                category=row.category,
                specialist=specialist.price,
                rag=check.price,
                classical=classical.price,
                actual=row.sold_price,
                sold_at=row.sold_at,
            )
        )
    return EstimateRowsResult(
        rows=result, excluded=excluded, usage=UsageTotals.of(loop.usages), refused=loop.refused
    )


# ---------------------------------------------------------------------------
# Report (S02-AC-21..23)
# ---------------------------------------------------------------------------

MODEL_KEYS: tuple[str, ...] = (*ESTIMATORS, "stacker")


class CategoryReport(_Frozen):
    n: int
    models: dict[str, MeanCi]
    best_single: str | None
    gate: PairedGate | None
    gated: bool
    flagged_low_n: bool
    calibration: Calibration
    fallback: str | None = None


class ValuationReport(_Frozen):
    definition_id: str
    definition_hash: str | None = None
    min_n: int
    tolerance_ratio: Money6
    overall: CategoryReport
    categories: dict[str, CategoryReport]
    excluded: dict[str, int] = Field(default_factory=dict)
    gate_passed: bool
    failed_categories: list[str]
    fallbacks: dict[str, str] = Field(default_factory=dict)


def _abs(estimate: Decimal, actual: Decimal) -> Decimal:
    return abs(estimate - actual)


StackerEstimate = Callable[[EstimateRow], Decimal]


def _blended(weights: Mapping[str, CategoryWeights]) -> StackerEstimate:
    def estimate(row: EstimateRow) -> Decimal:
        chosen, _ = weights_for(weights, row.category)
        return blend((row.specialist, row.rag, row.classical), chosen)

    return estimate


def _category_report(
    rows: Sequence[EstimateRow],
    stacker: StackerEstimate,
    definition: HoldoutDefinition,
) -> CategoryReport:
    spec = definition.metrics.mae_ci
    errors: dict[str, list[Decimal]] = {name: [] for name in MODEL_KEYS}
    spreads: list[Decimal] = []
    for row in rows:
        triple = (row.specialist, row.rag, row.classical)
        for name, estimate in zip(ESTIMATORS, triple, strict=True):
            errors[name].append(_abs(estimate, row.actual))
        errors["stacker"].append(_abs(stacker(row), row.actual))
        spreads.append(spread(triple))
    models = {name: mae_ci(errors[name], spec) for name in MODEL_KEYS}
    n = len(rows)
    best: str | None = None
    if n:
        best = min(ESTIMATORS, key=lambda name: (models[name].mean, ESTIMATORS.index(name)))
    gated = n >= spec.min_n
    gate: PairedGate | None = None
    if gated and best is not None:
        gate = paired_gate(
            errors["stacker"],
            errors[best],
            tolerance_ratio=definition.metrics.stacker_gate.tolerance_ratio,
            spec=spec,
        )
    return CategoryReport(
        n=n,
        models=models,
        best_single=best,
        gate=gate,
        gated=gated,
        flagged_low_n=not gated,
        calibration=calibration(spreads, errors["stacker"]),
    )


def evaluate(
    rows: Sequence[EstimateRow],
    weights: Mapping[str, CategoryWeights],
    definition: HoldoutDefinition,
) -> ValuationReport:
    return _evaluate(rows, _blended(weights), definition)


def _evaluate(
    rows: Sequence[EstimateRow], stacker: StackerEstimate, definition: HoldoutDefinition
) -> ValuationReport:
    by_category: dict[str, list[EstimateRow]] = {}
    for row in sorted(rows, key=lambda r: r.item_id):
        by_category.setdefault(row.category, []).append(row)
    ordered = [c for c in SYNTH_CATEGORIES if c in by_category] + sorted(
        c for c in by_category if c not in SYNTH_CATEGORIES
    )
    categories = {c: _category_report(by_category[c], stacker, definition) for c in ordered}
    overall = _category_report(sorted(rows, key=lambda r: r.item_id), stacker, definition)
    failed = [c for c, rep in categories.items() if rep.gate is not None and not rep.gate.passed]
    overall_ok = overall.gate is not None and overall.gate.passed
    return ValuationReport(
        definition_id=definition.definition_id,
        min_n=definition.metrics.mae_ci.min_n,
        tolerance_ratio=definition.metrics.stacker_gate.tolerance_ratio,
        overall=overall,
        categories=categories,
        gate_passed=overall_ok,
        failed_categories=failed,
    )


SELECTION_FOLDS = 5


def out_of_fold_report(
    rows: Sequence[EstimateRow], min_n: int, definition: HoldoutDefinition,
    folds: int = SELECTION_FOLDS,
) -> ValuationReport:  # fmt: skip
    """The stacker scored out of fold on its own fit rows: rows ordered by `item_id` are dealt
    into `folds` folds, and each fold is blended with weights fitted on the other folds. This
    judges the per-category weights without the holdout and without scoring rows in-sample."""
    ordered = sorted(rows, key=lambda r: r.item_id)
    folds = max(2, min(folds, len(ordered)))
    oof: dict[int, Decimal] = {}
    for k in range(folds):
        rest = [r for i, r in enumerate(ordered) if i % folds != k]
        blended = _blended(fit_stacker(rest, min_n).weights)
        for i in range(k, len(ordered), folds):
            oof[i] = blended(ordered[i])
    position = {id(row): i for i, row in enumerate(ordered)}
    return _evaluate(ordered, lambda row: oof[position[id(row)]], definition)


def evaluate_with_fallbacks(
    fit_rows: Sequence[EstimateRow],
    holdout_rows: Sequence[EstimateRow],
    fit: StackerFit,
    definition: HoldoutDefinition,
) -> tuple[ValuationReport, StackerFit]:
    """Two-level gate (Amendment W1-1, revised W4-1). A category whose own weights fail the
    paired check **out of fold on the fit rows** (`gate_failed`), or has fewer than min_n of them
    (`validation_small`), uses the global weights; categories with fewer than `STACKER_MIN_N`
    rows never had their own (`fit_small`). The holdout plays no part in choosing fallbacks, so
    the returned holdout report (on the pruned weights, overall gate hard) is an honest
    estimate. Returns that report and the pruned fit."""
    selection = out_of_fold_report(fit_rows, fit.min_n, definition)
    reasons = dict(fit.fallback_reasons)
    for category in fit.weights:
        if category == GLOBAL_KEY:
            continue
        rep = selection.categories.get(category)
        if rep is None or rep.gate is None:
            reasons[category] = "validation_small"
        elif not rep.gate.passed:
            reasons[category] = "gate_failed"
    pruned = StackerFit(
        weights={k: v for k, v in fit.weights.items() if k not in reasons},
        per_category_n=fit.per_category_n,
        min_n=fit.min_n,
        fallback_categories=tuple(sorted(reasons)),
        fallback_reasons=dict(sorted(reasons.items())),
    )
    report = evaluate(holdout_rows, pruned.weights, definition)
    return with_fallbacks(report, pruned.fallback_reasons), pruned


def with_fallbacks(report: ValuationReport, reasons: Mapping[str, str]) -> ValuationReport:
    """Mark the categories that use the global weights (W1-1), with the reason, so a failed
    per-category check reads as the recorded fallback rather than as a broken gate."""
    categories = {
        name: rep.model_copy(update={"fallback": reasons.get(name)})
        for name, rep in report.categories.items()
    }
    return report.model_copy(
        update={"categories": categories, "fallbacks": dict(sorted(reasons.items()))}
    )


def _fmt(ci: MeanCi) -> str:
    if ci.lo is None or ci.hi is None:
        return f"{ci.mean:.2f}"
    return f"{ci.mean:.2f} [{ci.lo:.2f}, {ci.hi:.2f}]"


def _row(name: str, rep: CategoryReport) -> str:
    cells = " | ".join(_fmt(rep.models[m]) for m in MODEL_KEYS)
    verdict = "not gated (n < min_n)"
    if rep.gate is not None:
        verdict = "pass" if rep.gate.passed else "FAIL"
    fallback = f" | fallback={rep.fallback}" if rep.fallback else ""
    return f"{name} | n={rep.n} | {cells} | best={rep.best_single} | {verdict}{fallback}"


def render_report(report: ValuationReport) -> str:
    lines = [
        f"definition {report.definition_id} {report.definition_hash or ''}".rstrip(),
        "category | n | specialist | rag | classical | stacker (MAE [95% CI]) | best | gate",
    ]
    lines.extend(_row(name, rep) for name, rep in report.categories.items())
    lines.append(_row("overall", report.overall))
    rho = report.overall.calibration.spearman
    lines.append(f"calibration: spearman(spread, abs error) = {'n/a' if rho is None else rho}")
    for decile in report.overall.calibration.deciles:
        lines.append(
            f"  decile {decile.decile}: n={decile.n} spread "
            f"{decile.spread_lo:.2f}..{decile.spread_hi:.2f} mae {decile.mae:.2f}"
        )
    if report.excluded:
        lines.append(
            "excluded: " + ", ".join(f"{k}={v}" for k, v in sorted(report.excluded.items()))
        )
    if report.fallbacks:
        lines.append(
            "global weights used for: "
            + ", ".join(f"{k} ({v})" for k, v in sorted(report.fallbacks.items()))
        )
    lines.append("gate: passed (overall)" if report.gate_passed else "gate: failed (overall)")
    return "\n".join(lines)
