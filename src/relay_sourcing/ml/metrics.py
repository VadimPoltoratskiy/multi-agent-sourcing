"""Valuation metrics (SPEC-02 S02-AC-21..23; frozen definitions, P8).

Bootstrap intervals are seeded (`numpy.random.default_rng(spec.seed)`), BCa with a percentile
fallback and a point estimate for constant samples. ARCH-07: numpy and scipy only.
"""

import math
import warnings
from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from scipy import stats

Money6 = Annotated[Decimal, PlainSerializer(lambda d: f"{d:f}", return_type=str, when_used="json")]

_SIX = Decimal("0.000001")
_FOUR = Decimal("0.0001")
_BATCH = 1000
MethodUsed = Literal["BCa", "percentile", "point"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BootstrapSpec(_Frozen):
    """The holdout definition's `metrics.mae_ci` block, exactly."""

    method: Literal["BCa"]
    fallback: Literal["percentile"]
    level: float = Field(gt=0, lt=1)
    resamples: int = Field(ge=1)
    seed: int
    min_n: int = Field(ge=1)


class MeanCi(_Frozen):
    n: int
    mean: Money6
    lo: Money6 | None
    hi: Money6 | None
    method_used: MethodUsed


class PairedGate(_Frozen):
    n: int
    best_mae: Money6
    mean_diff: Money6
    lo: Money6 | None
    hi: Money6 | None
    threshold: Money6
    passed: bool


class DecileRow(_Frozen):
    decile: int
    n: int
    spread_lo: Money6
    spread_hi: Money6
    mae: Money6


class Calibration(_Frozen):
    spearman: Money6 | None
    deciles: list[DecileRow]


def _dec(value: float) -> Decimal:
    return Decimal(repr(round(float(value), 6))).quantize(_SIX, rounding=ROUND_HALF_EVEN)


def _array(values: Sequence[Decimal]) -> "np.ndarray":
    return np.array([float(v) for v in values], dtype=np.float64)


def _boot(
    arr: "np.ndarray", spec: BootstrapSpec, method: Literal["BCa", "percentile"]
) -> tuple[float, float]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = stats.bootstrap(
            (arr,),
            np.mean,
            confidence_level=spec.level,
            n_resamples=spec.resamples,
            method="BCa" if method == "BCa" else "percentile",
            rng=np.random.default_rng(spec.seed),
            batch=_BATCH,
        )
    return float(result.confidence_interval.low), float(result.confidence_interval.high)


def mae_ci(values: Sequence[Decimal], spec: BootstrapSpec) -> MeanCi:
    """Mean of `values` with a seeded bootstrap interval (callers pass absolute errors for MAE;
    signed values are allowed)."""
    n = len(values)
    if n == 0:
        return MeanCi(n=0, mean=Decimal(0), lo=None, hi=None, method_used="point")
    mean = (sum(values, Decimal(0)) / n).quantize(_SIX, rounding=ROUND_HALF_EVEN)
    arr = _array(values)
    if n < 2 or bool(np.all(arr == arr[0])):
        return MeanCi(n=n, mean=mean, lo=mean, hi=mean, method_used="point")
    lo, hi = _boot(arr, spec, "BCa")
    method: MethodUsed = "BCa"
    if not (math.isfinite(lo) and math.isfinite(hi)):
        lo, hi = _boot(arr, spec, "percentile")
        method = "percentile"
    return MeanCi(n=n, mean=mean, lo=_dec(lo), hi=_dec(hi), method_used=method)


def paired_gate(
    candidate_abs_errors: Sequence[Decimal],
    best_abs_errors: Sequence[Decimal],
    *,
    tolerance_ratio: Decimal,
    spec: BootstrapSpec,
) -> PairedGate:
    """Passed when the upper bound of the paired difference CI is at most
    `tolerance_ratio` x the best model's MAE."""
    if len(candidate_abs_errors) != len(best_abs_errors):
        raise ValueError("error sequences must be aligned per item")
    n = len(best_abs_errors)
    if n == 0:
        return PairedGate(
            n=0,
            best_mae=Decimal(0),
            mean_diff=Decimal(0),
            lo=None,
            hi=None,
            threshold=Decimal(0),
            passed=False,
        )
    diffs = [c - b for c, b in zip(candidate_abs_errors, best_abs_errors, strict=True)]
    ci = mae_ci(diffs, spec)
    best_mae = (sum(best_abs_errors, Decimal(0)) / n).quantize(_SIX, rounding=ROUND_HALF_EVEN)
    threshold = (tolerance_ratio * (sum(best_abs_errors, Decimal(0)) / n)).quantize(
        _SIX, rounding=ROUND_HALF_EVEN
    )
    passed = ci.hi is not None and ci.hi <= threshold
    return PairedGate(
        n=n,
        best_mae=best_mae,
        mean_diff=ci.mean,
        lo=ci.lo,
        hi=ci.hi,
        threshold=threshold,
        passed=passed,
    )


def spearman(x: Sequence[Decimal], y: Sequence[Decimal]) -> Decimal | None:
    if len(x) != len(y):
        raise ValueError("sequences must be aligned")
    if len(x) < 2 or len(set(x)) < 2 or len(set(y)) < 2:
        return None
    result = stats.spearmanr(_array(x), _array(y))
    rho = float(result.statistic)
    if not math.isfinite(rho):
        return None
    return Decimal(repr(round(rho, 4))).quantize(_FOUR, rounding=ROUND_HALF_EVEN)


def decile_table(spread: Sequence[Decimal], abs_errors: Sequence[Decimal]) -> list[DecileRow]:
    """MAE per spread decile; duplicate quantile edges are dropped, so fewer than 10 rows."""
    if len(spread) != len(abs_errors):
        raise ValueError("sequences must be aligned")
    if not spread:
        return []
    s = _array(spread)
    e = _array(abs_errors)
    edges = np.unique(np.quantile(s, np.linspace(0.0, 1.0, 11)))
    inner = edges[1:-1]
    index = np.searchsorted(inner, s, side="right")
    rows: list[DecileRow] = []
    for position in range(len(edges) - 1 if len(edges) > 1 else 1):
        mask = index == position
        if not bool(mask.any()):
            continue
        rows.append(
            DecileRow(
                decile=len(rows) + 1,
                n=int(mask.sum()),
                spread_lo=_dec(float(s[mask].min())),
                spread_hi=_dec(float(s[mask].max())),
                mae=_dec(float(e[mask].mean())),
            )
        )
    return rows


def calibration(spread: Sequence[Decimal], abs_errors: Sequence[Decimal]) -> Calibration:
    return Calibration(
        spearman=spearman(spread, abs_errors), deciles=decile_table(spread, abs_errors)
    )
