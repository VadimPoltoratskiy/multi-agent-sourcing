"""P02-T3 (definition part): the frozen holdout definition and date slicing (S02-AC-2, S02-AC-3)."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.bootstrap.synth import load_holdout
from relay_sourcing.config import PolicySettings, load_categories
from relay_sourcing.ml.eval_valuation import DefinitionError, load_definition, slice_of

from . import valuation_data as vd

CATEGORIES = load_categories(vd.ROOT / "config" / "categories.yaml")


def _raw(**edits: Any) -> bytes:
    data: dict[str, Any] = json.loads(vd.FROZEN.read_text())
    for dotted, value in edits.items():
        node = data
        *path, leaf = dotted.split("__")
        for key in path:
            node = node[key]
        node[leaf] = value
    return json.dumps(data).encode()


def test_s02_ac3_definition_hash() -> None:
    raw = vd.FROZEN.read_bytes()
    definition, digest = load_definition(raw, CATEGORIES)
    assert digest == "sha256:" + hashlib.sha256(raw).hexdigest()
    assert definition.definition_id == "valuation-holdout-v1"
    assert (definition.synth.seed, definition.synth.size, definition.synth.months) == (7, 20000, 24)
    assert definition.synth.anchor_date.isoformat() == "2026-11-30"
    assert definition.metrics.mae_ci.resamples == 9999 and definition.metrics.mae_ci.min_n == 30
    assert definition.metrics.stacker_gate.tolerance_ratio == Decimal("0.02")
    assert len(definition.synth.categories) == 14 and "other" not in definition.synth.categories
    # A whitespace change is a different definition: the hash covers the file bytes.
    assert load_definition(raw + b"\n", CATEGORIES)[1] != digest


def test_s02_ac3_definition_refused_invalid_json_and_schema() -> None:
    for raw in (b"", b"{", b"[]", b'{"definition_id": "x"}'):
        with pytest.raises(DefinitionError):
            load_definition(raw, CATEGORIES)
    data = json.loads(vd.FROZEN.read_text())
    data["surprise"] = 1
    with pytest.raises(DefinitionError):
        load_definition(json.dumps(data).encode(), CATEGORIES)
    data = json.loads(vd.FROZEN.read_text())
    data["metrics"]["mae_ci"]["extra"] = 1
    with pytest.raises(DefinitionError):
        load_definition(json.dumps(data).encode(), CATEGORIES)


def test_s02_ac3_definition_refused_split_dates_not_increasing() -> None:
    with pytest.raises(DefinitionError, match="strictly increasing"):
        load_definition(_raw(split__validation_before="2026-04-01T00:00:00Z"), CATEGORIES)
    with pytest.raises(DefinitionError, match="strictly increasing"):
        load_definition(_raw(split__holdout_before="2026-08-15T00:00:00Z"), CATEGORIES)


def test_s02_ac3_definition_refused_category_mismatch() -> None:
    listed = list(json.loads(vd.FROZEN.read_text())["synth"]["categories"])
    for bad in (listed[:-1], [*listed, "other"], [*listed, listed[0]], [*listed[:-1], "toys"]):
        with pytest.raises(DefinitionError, match="categories"):
            load_definition(_raw(synth__categories=bad), CATEGORIES)
    # The order of the list is free; the set must equal the enum without `other`.
    load_definition(_raw(synth__categories=list(reversed(listed))), CATEGORIES)


def test_s02_ac3_definition_refused_missing_file(tmp_path: Path) -> None:
    policy = PolicySettings(_env_file=None, holdout_file=tmp_path / "missing.json")
    refusal = load_holdout(policy)
    assert isinstance(refusal, str) and "refused" in refusal and str(tmp_path) not in refusal
    ok = load_holdout(PolicySettings(_env_file=None))
    assert not isinstance(ok, str) and ok[0].definition_id == "valuation-holdout-v1"


def test_s02_ac2_slice_by_date() -> None:
    definition, _ = load_definition(vd.FROZEN.read_bytes(), CATEGORIES)
    split = definition.split
    second = timedelta(seconds=1)
    assert slice_of(split.train_before - second, split) == "train"
    assert slice_of(split.train_before, split) == "validation"
    assert slice_of(split.validation_before - second, split) == "validation"
    assert slice_of(split.validation_before, split) == "holdout"
    assert slice_of(split.holdout_before - second, split) == "holdout"
    assert slice_of(split.holdout_before, split) is None
    assert slice_of(datetime(2020, 1, 1, tzinfo=UTC), split) == "train"
