"""P02-T8: bootstrap metrics, paired gate, calibration and the offline estimate loop."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.config import load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import GLOBAL_KEY, seeded_specialist_price
from relay_sourcing.ml.eval_valuation import (
    EstimatorPorts,
    estimate_rows,
    evaluate,
    load_definition,
    render_report,
    slice_of,
)
from relay_sourcing.ml.fit_stacker import EstimateRow
from relay_sourcing.ml.metrics import (
    BootstrapSpec,
    calibration,
    decile_table,
    mae_ci,
    paired_gate,
    spearman,
)

from . import valuation_data as vd

D = Decimal
SPEC = BootstrapSpec(
    method="BCa", fallback="percentile", level=0.95, resamples=999, seed=7, min_n=30
)
BASE = datetime(2026, 9, 1, tzinfo=UTC)


def est_rows(
    category: str,
    n: int,
    make: Any,
    *,
    start: int = 0,
) -> list[EstimateRow]:
    out = []
    for i in range(n):
        actual = D(200 + (i * 7) % 90)
        specialist, rag, classical = make(actual, i)
        out.append(
            EstimateRow(
                f"sh-{start + i + 1:07d}", category, D(specialist), D(rag), D(classical), actual,
                BASE + timedelta(hours=i),
            )
        )  # fmt: skip
    return out


def weights(a: str, b: str, c: str) -> dict[str, m.CategoryWeights]:
    return {GLOBAL_KEY: m.CategoryWeights(specialist=D(a), rag=D(b), classical=D(c))}


async def holdout_estimates(rows600: list[m.SoldHistoryRow], definition: Any) -> list[EstimateRow]:
    holdout = [r for r in rows600 if slice_of(r.sold_at, definition.split) == "holdout"]
    ports = EstimatorPorts(
        comparables=NumpyComparables(rows600, fakes.HashingEmbedder(), 1536),
        specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
        classical=fakes.FakeClassicalPricer(),
        chat=fakes.FakeChat(),
    )
    result = await estimate_rows(
        holdout, ports, vd.allowance(), k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024, seed=7
    )
    return result.rows


# --- mae_ci ------------------------------------------------------------------------------------


def test_s02_ac21_degenerate_percentile() -> None:
    constant = mae_ci([D("5.00")] * 40, SPEC)
    assert (constant.n, constant.mean, constant.lo, constant.hi) == (40, D("5"), D("5"), D("5"))
    assert constant.method_used == "point"
    single = mae_ci([D("2")], SPEC)
    assert single.lo == single.hi == D("2")
    empty = mae_ci([], SPEC)
    assert (empty.n, empty.mean, empty.lo, empty.hi) == (0, D(0), None, None)
    ci = mae_ci([D(i % 11) for i in range(60)], SPEC)
    assert ci.method_used in ("BCa", "percentile") and ci.lo is not None and ci.hi is not None
    assert ci.lo <= ci.mean <= ci.hi
    assert mae_ci([D(i % 11) for i in range(60)], SPEC) == ci  # seeded: reproducible


def test_s02_ac21_mae_ci_signed_values() -> None:
    values = [D("-3"), D("5"), D("-1"), D("7"), D("-2"), D("4")] * 6
    ci = mae_ci(values, SPEC)
    assert ci.mean == D("1.666667")  # 60 / 36
    assert ci.lo is not None and ci.hi is not None and ci.lo < ci.mean < ci.hi


async def test_s02_ac21_report_shape(rows600: list[m.SoldHistoryRow], definition600: Any) -> None:
    definition, _ = definition600
    rows = await holdout_estimates(rows600, definition)
    assert len(rows) > 50
    report = evaluate(rows, weights("0.3", "0.3", "0.4"), definition)
    assert report.overall.n == len(rows) and report.min_n == 30
    assert set(report.overall.models) == {"specialist", "rag", "classical", "stacker"}
    for model in report.overall.models.values():
        assert model.n == len(rows) and model.lo is not None and model.hi is not None
        assert model.lo <= model.mean <= model.hi
    assert report.overall.gate is not None and report.overall.gated
    for category in report.categories.values():
        assert category.flagged_low_n and category.gate is None  # every category n < 30 here
        assert category.n < 30
    assert sum(c.n for c in report.categories.values()) == len(rows)
    text = render_report(report)
    assert "overall" in text and "calibration" in text
    json.dumps(report.model_dump(mode="json"))  # JSON-able for the version's metrics column


# --- paired gate (S02-AC-22) -------------------------------------------------------------------


def test_s02_ac22_paired_gate_primitive() -> None:
    best = [D(10 + i % 7) for i in range(40)]
    same = paired_gate(best, best, tolerance_ratio=D("0.02"), spec=SPEC)
    assert same.passed and same.mean_diff == 0
    worse = [b * D("1.10") for b in best]
    failed = paired_gate(worse, best, tolerance_ratio=D("0.02"), spec=SPEC)
    assert not failed.passed
    mean_best = sum(best, D(0)) / len(best)
    assert failed.threshold == (D("0.02") * mean_best).quantize(D("0.000001"))
    assert failed.hi is not None and failed.hi > failed.threshold
    with pytest.raises(ValueError, match="aligned"):
        paired_gate(best[:-1], best, tolerance_ratio=D("0.02"), spec=SPEC)


def test_s02_ac22_clear_win_loss_and_tolerance() -> None:
    definition, _ = load_definition(vd.FROZEN.read_bytes(), _categories())
    # stacker clearly better than every single model
    data = est_rows("phones", 40, lambda a, i: (a + 10, a - 10, a + 10))
    win = evaluate(data, weights("0.34", "0.33", "0.33"), definition)
    gate = win.categories["phones"].gate
    assert gate is not None and gate.passed and gate.mean_diff < 0
    assert win.categories["phones"].best_single in ("specialist", "rag", "classical")
    # stacker clearly worse than the best single model
    data = est_rows("phones", 40, lambda a, i: (a, a + 50, a + 50))
    lose = evaluate(data, weights("0", "0.5", "0.5"), definition)
    gate = lose.categories["phones"].gate
    assert gate is not None and not gate.passed and not lose.gate_passed
    assert lose.categories["phones"].best_single == "specialist"
    assert "phones" in lose.failed_categories
    # within tolerance: 0.5 worse on a best error of 100 (threshold 2.00)
    data = est_rows("phones", 40, lambda a, i: (a + 100, a + 101, a + 300))
    tolerated = evaluate(data, weights("0.5", "0.5", "0"), definition)
    gate = tolerated.categories["phones"].gate
    assert gate is not None and gate.passed and gate.mean_diff == D("0.5")
    assert gate.threshold == D("2.000000")


def _categories() -> list[str]:
    return list(load_categories(vd.ROOT / "config" / "categories.yaml"))


def test_s02_ac22_small_n_reported_flagged_not_gated() -> None:
    definition, _ = load_definition(vd.FROZEN.read_bytes(), _categories())
    data = est_rows("audio", 10, lambda a, i: (a, a + 50, a + 50)) + est_rows(
        "phones", 35, lambda a, i: (a, a + 50, a + 50), start=100
    )
    report = evaluate(data, weights("0", "0.5", "0.5"), definition)
    audio = report.categories["audio"]
    assert audio.n == 10 and audio.flagged_low_n and audio.gate is None and not audio.gated
    assert "audio" not in report.failed_categories and "phones" in report.failed_categories
    assert report.categories["phones"].best_single == "specialist"
    assert render_report(report).count("not gated") >= 1


# --- calibration (S02-AC-23) -------------------------------------------------------------------


def test_s02_ac23_spearman_decile_primitives() -> None:
    assert spearman([D(1)] * 5, [D(i) for i in range(5)]) is None
    assert spearman([D(1)], [D(2)]) is None
    spread = [D(i) for i in range(100)]
    errors = [D(i) * D("1.5") for i in range(100)]
    assert spearman(spread, errors) == D("1.0000")
    table = decile_table(spread, errors)
    assert len(table) == 10 and table[-1].mae > table[0].mae
    assert sum(row.n for row in table) == 100
    tied = decile_table([D(1)] * 30 + [D(2)] * 30, [D(i) for i in range(60)])
    assert 1 < len(tied) < 10  # duplicate quantile edges are dropped
    assert sum(row.n for row in tied) == 60
    combined = calibration(spread, errors)
    assert combined.spearman == spearman(spread, errors) and combined.deciles == table
    assert decile_table([], []) == []


async def test_s02_ac23_report_calibration_present_and_stable(
    rows600: list[m.SoldHistoryRow], definition600: Any
) -> None:
    definition, _ = definition600
    rows = await holdout_estimates(rows600, definition)
    first = evaluate(rows, weights("0.3", "0.3", "0.4"), definition)
    second = evaluate(rows, weights("0.3", "0.3", "0.4"), definition)
    assert first == second
    assert first.overall.calibration.spearman is not None
    assert first.overall.calibration.deciles
    mono = [
        EstimateRow(
            f"sh-{i + 1:07d}",
            "phones",
            D(100 + i),
            D(100),
            D(100),
            D(100),
            BASE + timedelta(hours=i),
        )
        for i in range(60)
    ]
    report = evaluate(mono, weights("0.34", "0.33", "0.33"), definition)
    rho = report.overall.calibration.spearman
    assert rho is not None and rho > 0
    deciles = report.overall.calibration.deciles
    assert deciles[-1].mae > deciles[0].mae


# --- estimate_rows (S02-AC-5, S02-AC-18) -------------------------------------------------------


class Spy:
    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.usages: list[m.Usage] = []
        self.calls: list[dict[str, Any]] = []

    async def search(
        self, offer: Any, k: int, allowance: Any, sold_before: Any = None, exclude_ids: Any = ()
    ) -> Any:
        self.calls.append({"sold_before": sold_before, "exclude_ids": list(exclude_ids)})
        result = await self.inner.search(offer, k, allowance, sold_before, exclude_ids)
        self.usages.append(result.usage)
        return result

    async def price(self, offer: Any, allowance: Any) -> Any:
        result = await self.inner.price(offer, allowance)
        self.usages.append(result.usage)
        return result


def spy_ports(
    rows600: list[m.SoldHistoryRow], chat: fakes.FakeChat
) -> tuple[EstimatorPorts, list[Spy]]:
    spies = [
        Spy(NumpyComparables(rows600, fakes.HashingEmbedder(), 1536)),
        Spy(fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7))),
        Spy(fakes.FakeClassicalPricer()),
    ]
    ports = EstimatorPorts(comparables=spies[0], specialist=spies[1], classical=spies[2], chat=chat)  # type: ignore[arg-type]
    return ports, spies


async def test_s02_ac5_estimate_rows_cutoff(rows600: list[m.SoldHistoryRow]) -> None:
    ports, spies = spy_ports(rows600, fakes.FakeChat())
    target = rows600[100:112]
    await estimate_rows(
        target, ports, vd.allowance(), k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024, seed=7
    )
    by_id = {r.sold_id: r for r in target}
    calls = spies[0].calls
    assert len(calls) == len(target)
    for call, row in zip(calls, sorted(target, key=lambda r: r.sold_id), strict=True):
        assert call["sold_before"] == row.sold_at and call["exclude_ids"] == [row.sold_id]
        assert row.sold_id in by_id


async def test_s02_ac18_estimate_rows_usage_and_refusal(rows600: list[m.SoldHistoryRow]) -> None:
    chat = fakes.FakeChat(cost_per_call=D("0.01"))
    chat.script("frontier", m.RagOutput, [{"price": "10", "cited_ids": ["sh-1"], "extra": 1}])
    ports, spies = spy_ports(rows600, chat)
    target = rows600[200:208]
    result = await estimate_rows(
        target, ports, vd.allowance(), k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024, seed=7
    )
    assert not result.refused and len(result.rows) + sum(result.excluded.values()) == len(target)
    assert len(chat.calls) == len(target) + 1  # one invalid RAG output was retried
    spent = sum((u.cost_usd for s in spies for u in s.usages), D(0)) + D("0.01") * len(chat.calls)
    assert result.usage.cost_usd == spent == D("0.01") * len(chat.calls)
    embed_tokens = sum(u.input_tokens for u in spies[0].usages + spies[2].usages)
    assert result.usage.input_tokens >= embed_tokens > 0
    # An allowance covering three RAG calls stops the loop: 3 rows, no fourth call.
    limited = fakes.FakeChat(cost_per_call=D("0.01"))
    ports, _ = spy_ports(rows600, limited)
    refused = await estimate_rows(
        rows600[300:310], ports, vd.allowance(cost="0.035"), k=5, est_max_ratio=D("3.0"),
        rag_max_tokens=1024, seed=7,
    )  # fmt: skip
    assert refused.refused and len(limited.calls) == 3
    assert len(refused.rows) + sum(refused.excluded.values()) == 3
    assert refused.usage.refused == "cost"


async def test_s02_ac18_estimate_rows_sampling_is_seeded(rows600: list[m.SoldHistoryRow]) -> None:
    ports, spies = spy_ports(rows600, fakes.FakeChat())
    a = await estimate_rows(
        rows600[:60], ports, vd.allowance(), k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024,
        sample=10, seed=7,
    )  # fmt: skip
    ports2, _ = spy_ports(rows600, fakes.FakeChat())
    b = await estimate_rows(
        rows600[:60], ports2, vd.allowance(), k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024,
        sample=10, seed=7,
    )  # fmt: skip
    assert [r.item_id for r in a.rows] == [r.item_id for r in b.rows]
    assert len(spies[0].calls) == 10


def test_s02_w1_1_category_fallback_reasons() -> None:
    """W4-1: fallbacks are chosen out of fold on the fit (validation) rows; the holdout only
    judges the result, so a category that would fail on the holdout keeps its own weights."""
    from relay_sourcing.ml.eval_valuation import evaluate_with_fallbacks
    from relay_sourcing.ml.fit_stacker import fit_stacker

    definition, _ = load_definition(vd.FROZEN.read_bytes(), _categories())

    def cat(name: str, n: int, validation: Any, holdout: Any, start: int) -> tuple[list, list]:
        return (
            est_rows(name, n, validation, start=start),
            est_rows(name, holdout[0], holdout[1], start=start + 5000),
        )

    exact = lambda a, i: (a, a + 60, a + 60)  # noqa: E731 - specialist exact
    flipped = lambda a, i: (a + 50, a, a)  # noqa: E731 - specialist bad, others exact
    # specialist exact on even rows, RAG exact on odd rows: any blend loses to the best single
    # model row by row, out of fold as well as in sample
    alternating = lambda a, i: (a, a + 100, a + 300) if i % 2 == 0 else (a + 100, a, a + 300)  # noqa: E731
    val: list[EstimateRow] = []
    hold: list[EstimateRow] = []
    for name, n_val, n_hold, v_make, h_make, start in (
        ("phones", 40, 40, exact, flipped, 0),  # good out of fold; bad holdout no longer matters
        ("cameras", 40, 40, alternating, exact, 100),  # own weights fail out of fold
        ("tools_outdoor", 25, 40, exact, exact, 200),  # own weights, but n < 30 to judge them
        ("audio", 10, 40, exact, exact, 300),  # fewer than min_n fit rows
    ):
        v, h = cat(name, n_val, v_make, (n_hold, h_make), start)
        val += v
        hold += h
    fit = fit_stacker(val, 20)
    assert fit.fallback_reasons == {"audio": "fit_small"}
    report, pruned = evaluate_with_fallbacks(val, hold, fit, definition)
    assert (
        report.fallbacks
        == {
            "audio": "fit_small",
            "cameras": "gate_failed",
            "tools_outdoor": "validation_small",
        }
        == pruned.fallback_reasons
    )
    assert set(pruned.weights) == {GLOBAL_KEY, "phones"}
    assert pruned.fallback_categories == ("audio", "cameras", "tools_outdoor")
    assert report.categories["cameras"].fallback == "gate_failed"
    assert report.categories["phones"].fallback is None
    # the holdout report is computed on the pruned weights, and phones fails there honestly
    assert report.categories["phones"].gate is not None
    assert not report.categories["phones"].gate.passed
    assert "fallback=gate_failed" in render_report(report)
    # the holdout plays no part: any holdout gives the same choice
    other, _ = evaluate_with_fallbacks(
        val, [r for r in hold if r.category != "phones"], fit, definition
    )
    assert other.fallbacks == report.fallbacks


def test_s02_w4_1_out_of_fold_report_is_deterministic_and_never_in_sample() -> None:
    from relay_sourcing.ml.eval_valuation import evaluate, out_of_fold_report
    from relay_sourcing.ml.fit_stacker import fit_stacker

    definition, _ = load_definition(vd.FROZEN.read_bytes(), _categories())
    alternating = lambda a, i: (a, a + 100, a + 300) if i % 2 == 0 else (a + 100, a, a + 300)  # noqa: E731
    rows = est_rows("cameras", 40, alternating)
    a = out_of_fold_report(rows, 20, definition)
    b = out_of_fold_report(list(reversed(rows)), 20, definition)
    assert a == b  # folds come from item_id order, not input order
    in_sample = evaluate(rows, fit_stacker(rows, 20).weights, definition)
    oof, fitted = a.categories["cameras"].models["stacker"], in_sample.categories["cameras"]
    assert oof.mean >= fitted.models["stacker"].mean  # never better than in sample
