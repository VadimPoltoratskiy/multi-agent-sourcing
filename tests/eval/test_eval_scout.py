"""S06-AC-19 over the frozen 60-item scout set (marker `eval`).

The set is drafted with `frozen=false`; it freezes only after the user approves the labels (P8).
Until then this test skips. Never edit the labels, the items or the metric definitions to make a
figure pass.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from relay_sourcing.bootstrap import eval as ev
from relay_sourcing.ml import eval_sets as es

from .conftest import ROOT, build_deps, sp


async def test_s06_ac19_scout_metrics_frozen_set(tmp_path: Path) -> None:
    (entry,) = es.parse_manifest((ROOT / "eval" / "scout" / "manifest.json").read_bytes())
    if not entry.frozen:
        pytest.skip("awaiting user approval (P8): the scout labels are not frozen")
    deps, _ = build_deps(tmp_path, sp.definition_bytes(tmp_path))
    sets = ev.read_sets(deps.eval_dir)
    assert es.verify_manifest(sets.manifests, sets.hashes) == []
    result = await ev.run_scout_section(deps, sets, ev.EvalBudget(Decimal("2.00")))
    assert result.metrics is not None and not result.incomplete
    metrics = result.metrics
    assert metrics.items == 60
    # Each figure carries its n; the fake provider makes them a pipeline check, not a score.
    assert metrics.recall.n >= 35 and metrics.price_accuracy.n == round(
        metrics.precision.value * metrics.emitted if metrics.precision.value is not None else 0
    )
    assert set(result.kinds) == set(es.INJECTION_KINDS)
