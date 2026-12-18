"""Classical pricer training (XGBoost, SPEC-02 S02-AC-2, S02-AC-24). ARCH-07.

One-hot categoricals with an `__unknown__` slot, numpy only (no pandas). Returns the model bytes
and metadata; it never writes files (bootstrap persists them). `n_jobs=1` on CPU `hist` keeps
training deterministic.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

import numpy as np
import xgboost as xgb
from pydantic import JsonValue

from relay_sourcing.domain.ids import canonical_json, sha256_hex
from relay_sourcing.domain.models import SoldHistoryRow
from relay_sourcing.domain.valuation import FeatureVocab, classical_features, feature_layout

MIN_TRAIN_ROWS = 10
EARLY_STOPPING_SHARE = 0.10
_CENT = Decimal("0.01")
HYPERPARAMETERS: dict[str, JsonValue] = {
    "tree_method": "hist",
    "n_estimators": 300,
    "max_depth": 6,
    "learning_rate": 0.05,
    "subsample": 0.8,
    "colsample_bytree": 0.5,
    "n_jobs": 1,
    "early_stopping_rounds": 30,
}


@dataclass(frozen=True)
class ClassicalModel:
    bytes_ubj: bytes
    metadata: dict[str, JsonValue]
    version: str
    fit_ids: tuple[str, ...]
    eval_ids: tuple[str, ...]


def feature_matrix(rows: Sequence[SoldHistoryRow], vocab: FeatureVocab) -> "np.ndarray":
    """Float32 matrix; a missing release year becomes NaN here, never in the domain."""
    data = [
        [
            np.nan if x is None else x
            for x in classical_features(
                r.embedding, r.category, r.brand, r.condition, r.release_year, vocab
            )
        ]
        for r in rows
    ]
    return np.asarray(data, dtype=np.float32)


def _price(value: float) -> Decimal:
    return max(_CENT, Decimal(repr(float(value))).quantize(_CENT, rounding=ROUND_HALF_EVEN))


def train_classical(train_rows: Sequence[SoldHistoryRow], seed: int) -> ClassicalModel:
    """Fit on the older 90% of the given (train-slice) rows, early-stop on the latest 10%."""
    if len(train_rows) < MIN_TRAIN_ROWS:
        raise ValueError("too few training rows")
    ordered = sorted(train_rows, key=lambda r: (r.sold_at, r.sold_id))
    n_eval = max(1, int(len(ordered) * EARLY_STOPPING_SHARE))
    fit_rows, eval_rows = ordered[:-n_eval], ordered[-n_eval:]
    vocab = FeatureVocab.build(r.brand for r in ordered)
    x_fit, x_eval = feature_matrix(fit_rows, vocab), feature_matrix(eval_rows, vocab)
    y_fit = np.log1p(np.asarray([float(r.sold_price) for r in fit_rows], dtype=np.float64))
    y_eval = np.log1p(np.asarray([float(r.sold_price) for r in eval_rows], dtype=np.float64))
    regressor = xgb.XGBRegressor(
        tree_method="hist",
        n_estimators=300,
        max_depth=6,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.5,
        random_state=seed,
        n_jobs=1,
        early_stopping_rounds=30,
    )
    regressor.fit(x_fit, y_fit, eval_set=[(x_eval, y_eval)], verbose=False)
    trees = int(regressor.best_iteration) + 1
    booster = regressor.get_booster()[:trees]
    raw = bytes(booster.save_raw("ubj"))
    dims = len(ordered[0].embedding)
    ids = sorted(r.sold_id for r in ordered)
    metadata: dict[str, JsonValue] = {
        "xgboost_version": xgb.__version__,
        "seed": seed,
        "hyperparameters": dict(HYPERPARAMETERS),
        "layout": feature_layout(vocab, dims),
        "brands": list(vocab.brands),
        "dims": dims,
        "n_trees": trees,
        "n_fit": len(fit_rows),
        "n_eval": len(eval_rows),
        "training_rows_hash": "sha256:" + sha256_hex("\n".join(ids)),
        "ubj_sha256": hashlib.sha256(raw).hexdigest(),
    }
    version = "xgb-" + sha256_hex(canonical_json(metadata))[:8]
    return ClassicalModel(
        bytes_ubj=raw,
        metadata=metadata,
        version=version,
        fit_ids=tuple(r.sold_id for r in fit_rows),
        eval_ids=tuple(r.sold_id for r in eval_rows),
    )


def predict_rows(model: ClassicalModel, rows: Sequence[SoldHistoryRow]) -> list[Decimal]:
    brands = model.metadata["brands"]
    assert isinstance(brands, list)  # noqa: S101 - written by train_classical
    vocab = FeatureVocab.from_json([str(b) for b in brands])
    booster = xgb.Booster()
    booster.load_model(bytearray(model.bytes_ubj))
    predicted = booster.predict(xgb.DMatrix(feature_matrix(rows, vocab)))
    return [_price(float(np.expm1(p))) for p in predicted]
