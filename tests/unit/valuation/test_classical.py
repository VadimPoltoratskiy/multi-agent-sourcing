"""P02-T5: classical pricer training and serving (S02-AC-2, S02-AC-24)."""

import hashlib
import json
from functools import cache
from pathlib import Path

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.xgb_pricer import (
    ClassicalArtifactError,
    XgbPricer,
    read_latest,
    save_artifact,
    write_latest,
)
from relay_sourcing.config import load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.ml.eval_valuation import load_definition, offer_from_row, slice_of
from relay_sourcing.ml.train_xgb import ClassicalModel, predict_rows, train_classical

from . import valuation_data as vd


@cache
def _train_rows() -> tuple[m.SoldHistoryRow, ...]:
    definition = load_definition(
        vd.FROZEN.read_bytes(), load_categories(vd.ROOT / "config/categories.yaml")
    )[0]
    return tuple(r for r in vd.synth_600() if slice_of(r.sold_at, definition.split) == "train")


@cache
def _model(seed: int = 7) -> ClassicalModel:
    return train_classical(list(_train_rows()), seed)


def test_s02_ac2_classical_train_only() -> None:
    train_ids = {r.sold_id for r in _train_rows()}
    model = _model()
    assert set(model.fit_ids) | set(model.eval_ids) == train_ids
    assert not set(model.fit_ids) & set(model.eval_ids)
    by_id = {r.sold_id: r for r in _train_rows()}
    latest_fit = max(by_id[i].sold_at for i in model.fit_ids)
    assert all(by_id[i].sold_at >= latest_fit for i in model.eval_ids)  # latest ~10% early-stops
    assert model.metadata["n_eval"] == len(model.eval_ids) == max(1, int(len(train_ids) * 0.10))
    expected = "sha256:" + hashlib.sha256("\n".join(sorted(train_ids)).encode()).hexdigest()
    assert model.metadata["training_rows_hash"] == expected
    with pytest.raises(ValueError, match="too few"):
        train_classical(list(_train_rows())[:5], 7)


def test_s02_ac24_classical_deterministic() -> None:
    again = train_classical(list(_train_rows()), 7)
    first = _model()
    assert again.bytes_ubj == first.bytes_ubj and again.version == first.version
    rows = list(_train_rows())[:25]
    assert predict_rows(again, rows) == predict_rows(first, rows)
    assert first.version.startswith("xgb-") and len(first.version) == 12
    other = train_classical(list(_train_rows()), 8)
    assert other.version != first.version


async def test_s02_ac24_train_serve_parity(tmp_path: Path) -> None:
    model = _model()
    save_artifact(tmp_path, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata)
    write_latest(tmp_path, model.version)
    assert read_latest(tmp_path) == model.version
    pricer = XgbPricer.load(tmp_path, model.version, fakes.HashingEmbedder(), 1536)
    rows = list(_train_rows())[:12] + [r for r in vd.synth_600() if r.release_year is None][:4]
    assert any(r.release_year is None for r in rows)
    expected = predict_rows(model, rows)
    for row, price in zip(rows, expected, strict=True):
        estimate = await pricer.price(offer_from_row(row), vd.allowance())
        assert estimate.price == price and estimate.classical_model_version == model.version


async def test_s02_ac24_serving_cache_and_refusal(tmp_path: Path) -> None:
    model = _model()
    save_artifact(tmp_path, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata)
    embedder = fakes.HashingEmbedder()
    pricer = XgbPricer.load(tmp_path, model.version, embedder, 1536)
    offer = offer_from_row(_train_rows()[0])
    first = await pricer.price(offer, vd.allowance())
    second = await pricer.price(offer, vd.allowance())
    assert first.price == second.price and len(embedder.calls) == 1  # the embedding is cached
    assert first.usage.input_tokens > 0 and second.usage.input_tokens == 0
    fresh = XgbPricer.load(tmp_path, model.version, embedder, 1536)
    refused = await fresh.price(vd.normalised(9), vd.allowance(tokens=1))
    assert refused.price is None and refused.usage.refused == "tokens"


async def test_s02_ac24_unknown_category_bucket(tmp_path: Path) -> None:
    model = _model()
    save_artifact(tmp_path, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata)
    pricer = XgbPricer.load(tmp_path, model.version, fakes.HashingEmbedder(), 1536)
    odd = vd.normalised(7, category="other", brand="Brand Nobody Knows", release_year=None)
    estimate = await pricer.price(odd, vd.allowance())
    assert estimate.price is not None and estimate.price > 0


def test_s02_ac24_sha_mismatch_refused(tmp_path: Path) -> None:
    model = _model()
    save_artifact(tmp_path, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata)
    ubj = tmp_path / "classical" / f"{model.version}.ubj"
    ubj.write_bytes(ubj.read_bytes()[:-1] + b"\x00")
    with pytest.raises(ClassicalArtifactError, match="checksum"):
        XgbPricer.load(tmp_path, model.version, fakes.HashingEmbedder(), 1536)
    with pytest.raises(ClassicalArtifactError):
        XgbPricer.load(tmp_path, "xgb-deadbeef", fakes.HashingEmbedder(), 1536)
    with pytest.raises(ClassicalArtifactError, match="invalid"):
        XgbPricer.load(tmp_path, "../../etc/passwd", fakes.HashingEmbedder(), 1536)
    sidecar = tmp_path / "classical" / f"{model.version}.json"
    data = json.loads(sidecar.read_text())
    data["dims"] = 768
    sidecar.write_text(json.dumps(data))
    ubj.write_bytes(model.bytes_ubj)
    with pytest.raises(ClassicalArtifactError):
        XgbPricer.load(tmp_path, model.version, fakes.HashingEmbedder(), 1536)


def test_s02_ac24_save_artifact_is_atomic_and_primitive(tmp_path: Path) -> None:
    save_artifact(tmp_path, version="xgb-00000001", ubj=b"abc", metadata={"dims": 1536})
    names = sorted(p.name for p in (tmp_path / "classical").iterdir())
    assert names == ["xgb-00000001.json", "xgb-00000001.ubj"]
    with pytest.raises(ValueError):
        save_artifact(tmp_path, version="../evil", ubj=b"", metadata={})
