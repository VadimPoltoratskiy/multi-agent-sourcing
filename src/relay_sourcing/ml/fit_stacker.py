"""Stacker fit and version record (ADR-004, SPEC-02 S02-AC-13, S02-AC-14).

One non-negative, intercept-free linear regression per category and one global, on the three
estimates in price space, normalised to sum 1. The version id is `domain.valuation.
stacker_version_id`; this module defines no second id function. ARCH-07: numpy/sklearn only.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

import numpy as np
from pydantic import JsonValue
from sklearn.linear_model import LinearRegression

from relay_sourcing.domain.ids import canonical_json, sha256_hex
from relay_sourcing.domain.models import (
    CategoryWeights,
    DataWindow,
    StackerGate,
    StackerRows,
    StackerStatus,
    StackerVersion,
)
from relay_sourcing.domain.valuation import GLOBAL_KEY, normalise_weights, stacker_version_id


@dataclass(frozen=True)
class EstimateRow:
    """One row of three estimates and the realised price (shared by train, eval and refit)."""

    item_id: str
    category: str
    specialist: Decimal
    rag: Decimal
    classical: Decimal
    actual: Decimal
    sold_at: datetime


@dataclass(frozen=True)
class StackerFit:
    weights: dict[str, CategoryWeights]
    per_category_n: dict[str, int]
    min_n: int
    fallback_categories: tuple[str, ...]
    fallback_reasons: dict[str, str] = field(default_factory=dict)


def _fit_one(rows: Sequence[EstimateRow]) -> CategoryWeights:
    x = np.array([[float(r.specialist), float(r.rag), float(r.classical)] for r in rows])
    y = np.array([float(r.actual) for r in rows])
    model = LinearRegression(positive=True, fit_intercept=False)
    model.fit(x, y)
    coefficients = [Decimal(repr(float(c))) for c in model.coef_]
    return normalise_weights(coefficients)


def fit_stacker(rows: Sequence[EstimateRow], min_n: int) -> StackerFit:
    if not rows:
        raise ValueError("no rows to fit")
    ordered = sorted(rows, key=lambda r: r.item_id)
    by_category: dict[str, list[EstimateRow]] = {}
    for row in ordered:
        by_category.setdefault(row.category, []).append(row)
    weights: dict[str, CategoryWeights] = {GLOBAL_KEY: _fit_one(ordered)}
    fallback: list[str] = []
    for category in sorted(by_category):
        members = by_category[category]
        if len(members) >= min_n:
            weights[category] = _fit_one(members)
        else:
            fallback.append(category)
    return StackerFit(
        weights=weights,
        per_category_n={c: len(by_category[c]) for c in sorted(by_category)},
        min_n=min_n,
        fallback_categories=tuple(fallback),
        fallback_reasons={c: "fit_small" for c in fallback},
    )


def build_version(
    fit: StackerFit,
    *,
    holdout_definition_hash: str,
    sold_history_hash: str,
    classical_model_version: str,
    metrics: Mapping[str, Any],
    gate: StackerGate,
    now: datetime,
    data_window: Mapping[str, str],
    status: StackerStatus,
    row_counts: Mapping[str, int],
    realised_rows: int = 0,
    realised_sales_hash: str | None = None,
) -> StackerVersion:
    """The `StackerVersion` for a fit. `rows` is exactly the A4.5 shape; train and holdout counts
    go into `metrics["row_counts"]`."""
    if (realised_rows > 0) != (realised_sales_hash is not None):
        raise ValueError("realised_rows and realised_sales_hash must be given together")
    version_id = stacker_version_id(
        fit.weights,
        fit.per_category_n,
        fit.min_n,
        holdout_definition_hash,
        sold_history_hash,
        realised_sales_hash,
        classical_model_version,
    )
    dumped = {k: v.model_dump(mode="json") for k, v in fit.weights.items()}
    merged: dict[str, JsonValue] = {
        "row_counts": dict(row_counts),
        "fallback_reasons": dict(sorted(fit.fallback_reasons.items())),
    }
    merged.update(dict(metrics))
    return StackerVersion(
        stacker_version=version_id,
        status=status,
        fitted_at=now,
        data_window=DataWindow.model_validate(dict(data_window)),
        rows=StackerRows(
            validation_slice=row_counts["validation"],
            realised=realised_rows,
            per_category=dict(fit.per_category_n),
        ),
        min_n=fit.min_n,
        fallback_categories=fit.fallback_categories,
        weights=fit.weights,
        weights_hash="sha256:" + sha256_hex(canonical_json(dumped)),
        holdout_definition_hash=holdout_definition_hash,
        sold_history_hash=sold_history_hash,
        realised_sales_hash=realised_sales_hash,
        classical_model_version=classical_model_version,
        gate=gate,
        metrics=merged,
    )
