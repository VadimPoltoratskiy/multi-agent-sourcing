"""P02-T11: the full run on the frozen 20,000-row definition with the P00 fakes (marker `eval`).

Never edit the definition, the metric parameters or the tolerance to make these pass (P8): a
failing gate is a finding for the fake error profiles, not something to tune here.
"""

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import synth, train
from relay_sourcing.config import load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.ml import eval_valuation as ev

from . import valuation_data as vd
from .test_train_cli import Setup

pytestmark = pytest.mark.eval


async def _full(tmp: Path) -> tuple[ev.ValuationReport, list[str], int]:
    raw = vd.FROZEN.read_bytes()
    definition, _ = ev.load_definition(raw, load_categories(vd.ROOT / "config/categories.yaml"))
    setup = Setup(tmp, rows=[])
    allowance = m.offline_allowance("synth", vd.NOW, max_tokens=10**12, max_cost_usd=Decimal(10))
    code = await synth.run_synth(
        setup.sold, fakes.HashingEmbedder(), definition, False, allowance, lambda _line: None
    )
    assert code == 0 and len(setup.backing.sold_history) == 20000
    captured: dict[str, Any] = {}
    real = train.evaluate_with_fallbacks

    def spy(selection: Any, rows: Any, fit: Any, d: Any) -> Any:
        result = real(selection, rows, fit, d)
        captured["report"] = result[0]
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(train, "evaluate_with_fallbacks", spy)
        exit_code = await setup.run(definition_bytes=raw)
    stored = next(
        v for v in await setup.stackers.list_versions() if v.stacker_version != m.V0_EQUAL
    )
    assert stored.metrics is not None
    # `run_train` stamps the definition hash on the report it stores and prints.
    report = captured["report"].model_copy(
        update={"definition_hash": stored.metrics["definition_hash"]}
    )
    return report, setup.lines, exit_code


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> tuple[ev.ValuationReport, list[str], int]:
    return asyncio.run(_full(tmp_path_factory.mktemp("full")))


def test_s02_ac21_full_report(full: tuple[ev.ValuationReport, list[str], int]) -> None:
    report, _, _ = full
    assert len(report.categories) == 14 and report.min_n == 30
    assert report.definition_id == "valuation-holdout-v1" and report.definition_hash
    assert report.overall.n > 1000
    for category in (*report.categories.values(), report.overall):
        assert set(category.models) == {"specialist", "rag", "classical", "stacker"}
        for ci in category.models.values():
            assert ci.n == category.n and ci.lo is not None and ci.hi is not None
            assert ci.lo <= ci.mean <= ci.hi
        assert category.flagged_low_n == (category.n < 30)


def test_s02_ac22_full_gate_passes(full: tuple[ev.ValuationReport, list[str], int]) -> None:
    """Amendment W1-1 (revised W4-1): the overall gate on the frozen holdout is hard; categories
    that fail out of fold on the validation rows fall back to the global weights. The holdout
    did not choose them, so a kept category may still fall short on it, and is reported so."""
    report, lines, exit_code = full
    assert report.overall.gate is not None and report.overall.gate.passed and report.gate_passed
    assert exit_code == 0 and lines[-1].startswith("stacker_version stk-")
    for name, category in report.categories.items():
        if category.fallback is None:
            assert (category.gate is None) == (category.n < 30), name  # judged, pass or fail
        else:
            assert category.fallback in ("gate_failed", "validation_small", "fit_small")
    assert set(report.fallbacks) == {n for n, c in report.categories.items() if c.fallback}
    assert any(c.fallback is not None for c in report.categories.values())
    assert any("global weights used for" in line for line in lines)


def test_s02_ac23_full_calibration(full: tuple[ev.ValuationReport, list[str], int]) -> None:
    report, _, _ = full
    calibration = report.overall.calibration
    assert calibration.spearman is not None and calibration.spearman > 0
    assert (
        len(calibration.deciles) >= 5 and sum(d.n for d in calibration.deciles) == report.overall.n
    )
    assert all(c.calibration.deciles for c in report.categories.values() if c.n >= 30)
