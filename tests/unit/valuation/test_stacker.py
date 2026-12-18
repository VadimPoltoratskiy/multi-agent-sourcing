"""P02-T7: stacker fit, content-derived version id and the version record."""

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import GLOBAL_KEY, stacker_version_id
from relay_sourcing.ml import fit_stacker as fs
from relay_sourcing.ml.fit_stacker import EstimateRow, build_version, fit_stacker

D = Decimal
BASE = datetime(2026, 6, 1, tzinfo=UTC)


def rows(
    category: str,
    n: int,
    *,
    seed: int = 1,
    noise: tuple[float, float, float] = (0.05, 0.30, 0.15),
    start: int = 0,
) -> list[EstimateRow]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        actual = rng.uniform(50, 900)
        est = [D(str(round(actual * (1 + rng.gauss(0, s)), 2))) for s in noise]
        out.append(
            EstimateRow(
                item_id=f"sh-{start + i + 1:07d}",
                category=category,
                specialist=max(est[0], D("0.01")),
                rag=max(est[1], D("0.01")),
                classical=max(est[2], D("0.01")),
                actual=D(str(round(actual, 2))),
                sold_at=BASE + timedelta(hours=i),
            )
        )
    return out


def gate() -> m.StackerGate:
    return m.StackerGate(
        metric="mae_diff_vs_best_single",
        ci95=(D("-1.00"), D("0.20")),
        tolerance_ratio=D("0.02"),
        passed=True,
    )


def version(fit: fs.StackerFit, **overrides: Any) -> m.StackerVersion:
    args: dict[str, Any] = {
        "holdout_definition_hash": "sha256:" + "a" * 64,
        "sold_history_hash": "sha256:" + "b" * 64,
        "classical_model_version": "xgb-00000001",
        "metrics": {"overall": {"n": 5}},
        "gate": gate(),
        "now": datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        "data_window": {"from": "2026-05-01", "to": "2026-08-14"},
        "status": "fitted",
        "row_counts": {"train": 400, "validation": 130, "holdout": 90},
    }
    args.update(overrides)
    return build_version(fit, **args)


def test_s02_ac13_weights_normalised_and_fallback_marked() -> None:
    data = rows("phones", 60) + rows("audio", 20, seed=2, start=100)
    fit = fit_stacker(data, 50)
    assert set(fit.weights) == {GLOBAL_KEY, "phones"}
    assert fit.fallback_reasons == {"audio": "fit_small"}
    assert fit.fallback_categories == ("audio",) and fit.per_category_n == {
        "audio": 20,
        "phones": 60,
    }
    for w in fit.weights.values():
        assert min(w.specialist, w.rag, w.classical) >= 0
        assert w.specialist + w.rag + w.classical == D(1)
    phones = fit.weights["phones"]
    assert phones.specialist > phones.rag  # the lowest-noise estimator gets the largest weight
    assert fit.min_n == 50


def test_s02_ac13_all_zero_solution_gives_equal_weights(monkeypatch: pytest.MonkeyPatch) -> None:
    zero = [
        EstimateRow(
            f"sh-{i:07d}", "phones", D("10"), D("20"), D("30"), D("0.01"), BASE + timedelta(hours=i)
        )
        for i in range(1, 5)
    ]
    negative = [r.__class__(**{**r.__dict__, "actual": D("-5")}) for r in zero]
    for data in (negative,):
        fit = fit_stacker(data, 2)
        w = fit.weights[GLOBAL_KEY]
        assert (w.specialist, w.rag, w.classical) == (D("0.333334"), D("0.333333"), D("0.333333"))
    seen: dict[str, Any] = {}
    real = fs.LinearRegression

    def spy(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(fs, "LinearRegression", spy)
    fit_stacker(zero, 2)
    assert seen == {"positive": True, "fit_intercept": False}  # no intercept, non-negative


def test_s02_ac24_fit_deterministic() -> None:
    data = rows("phones", 80) + rows("tv_video", 70, seed=3, start=200)
    shuffled = list(reversed(data))
    random.Random(5).shuffle(shuffled)
    a, b = fit_stacker(data, 50), fit_stacker(shuffled, 50)
    assert a == b
    assert version(a).stacker_version == version(b).stacker_version


def test_s02_ac14_version_id_content_derived() -> None:
    fit = fit_stacker(rows("phones", 60), 50)
    first = version(fit)
    later = version(
        fit, now=datetime(2027, 1, 1, tzinfo=UTC), gate=gate().model_copy(update={"passed": False})
    )
    assert first.stacker_version == later.stacker_version  # fitted_at and gate are not inputs
    for change in (
        {"holdout_definition_hash": "sha256:" + "c" * 64},
        {"sold_history_hash": "sha256:" + "d" * 64},
        {"classical_model_version": "xgb-00000002"},
    ):
        assert version(fit, **change).stacker_version != first.stacker_version
    other = fit_stacker(rows("phones", 61, seed=9), 50)
    assert version(other).stacker_version != first.stacker_version
    assert first.stacker_version == stacker_version_id(
        fit.weights, fit.per_category_n, fit.min_n, "sha256:" + "a" * 64, "sha256:" + "b" * 64,
        None, "xgb-00000001",
    )  # fmt: skip


async def test_s02_ac14_build_version_fields() -> None:
    fit = fit_stacker(rows("phones", 60) + rows("audio", 10, seed=4, start=300), 50)
    built = version(fit)
    assert built.status == "fitted" and built.min_n == 50
    assert built.fallback_categories == ("audio",)
    assert built.metrics is not None and built.metrics["fallback_reasons"] == {"audio": "fit_small"}
    assert built.weights_hash.startswith("sha256:") and built.realised_sales_hash is None
    assert built.classical_model_version == "xgb-00000001" and built.gate == gate()
    assert built.data_window is not None and built.data_window.from_.isoformat() == "2026-05-01"
    assert built.fitted_at == datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
    assert built.metrics is not None and built.metrics["row_counts"] == {
        "train": 400, "validation": 130, "holdout": 90,
    }  # fmt: skip
    assert built.metrics["overall"] == {"n": 5}
    kept = version(fit, metrics={"row_counts": {"mine": 1}})
    assert kept.metrics is not None and kept.metrics["row_counts"] == {"mine": 1}
    store = fakes.InMemoryStackerStore(fakes.InMemoryBacking())
    assert await store.save(built) is True and await store.save(built) is False
    assert len(await store.list_versions()) == 2  # v0-equal plus the fit


def test_s02_ac14_build_version_rows_shape() -> None:
    fit = fit_stacker(rows("phones", 60) + rows("audio", 10, seed=4, start=300), 50)
    built = version(fit)
    dumped = built.model_dump(mode="json")
    assert set(dumped["rows"]) == {"validation_slice", "realised", "per_category"}
    assert dumped["rows"]["validation_slice"] == 130 and dumped["rows"]["realised"] == 0
    assert dumped["rows"]["per_category"] == fit.per_category_n
    assert built.metrics is not None
    assert built.metrics["row_counts"] == {"train": 400, "validation": 130, "holdout": 90}
    assert m.StackerVersion.model_validate(dumped) == built


def test_s02_ac14_build_version_realised_inputs() -> None:
    fit = fit_stacker(rows("phones", 60), 50)
    plain = version(fit)
    realised = version(fit, realised_rows=12, realised_sales_hash="sha256:" + "ab" * 32)
    assert realised.rows is not None and realised.rows.realised == 12
    assert realised.realised_sales_hash == "sha256:" + "ab" * 32
    assert realised.stacker_version == stacker_version_id(
        fit.weights, fit.per_category_n, fit.min_n, "sha256:" + "a" * 64, "sha256:" + "b" * 64,
        "sha256:" + "ab" * 32, "xgb-00000001",
    )  # fmt: skip
    assert realised.stacker_version != plain.stacker_version
    assert plain.rows is not None and plain.rows.realised == 0 and plain.realised_sales_hash is None
    with pytest.raises(ValueError, match="together"):
        version(fit, realised_rows=3)
    with pytest.raises(ValueError, match="together"):
        version(fit, realised_sales_hash="sha256:" + "ab" * 32)


def test_s02_ac2_stacker_validation_only() -> None:
    validation = rows("phones", 60)
    fit = fit_stacker(validation, 50)
    assert sum(fit.per_category_n.values()) == len(validation)  # only the rows given are counted
    with pytest.raises(ValueError, match="no rows"):
        fit_stacker([], 50)
