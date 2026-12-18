"""XGBoost classical pricer served from a local, trusted artifact directory (SPEC-02, ARCH-04).

Loads `<dir>/classical/<version>.ubj` plus its `.json` sidecar, verifies the ubj sha256 and never
unpickles anything. Embedding text is `domain.valuation.embed_text`, shared with training
(train/serve parity). It imports `domain`, `ports`, numpy and xgboost only, never `ml`.
"""

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

import numpy as np
import xgboost as xgb
from pydantic import JsonValue

from relay_sourcing.domain.ids import sha256_hex
from relay_sourcing.domain.models import (
    Allowance,
    ClassicalEstimate,
    EmbeddingMismatch,
    NormalisedOffer,
    Usage,
)
from relay_sourcing.domain.valuation import FeatureVocab, classical_features, offer_embed_text
from relay_sourcing.ports import Embedder

_VERSION = re.compile(r"^xgb-[0-9a-f]{8}$")
_CENT = Decimal("0.01")
CACHE_LIMIT = 5000
LATEST = "latest.json"


class ClassicalArtifactError(Exception):
    """The classical artifact is missing, malformed or fails its checksum (no paths in text)."""


def _classical_dir(artifact_dir: Path) -> Path:
    return Path(artifact_dir) / "classical"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def save_artifact(
    artifact_dir: Path, *, version: str, ubj: bytes, metadata: Mapping[str, JsonValue]
) -> None:
    """Write the model and its sidecar atomically. Takes primitives, never `ml` types."""
    if not _VERSION.match(version):
        raise ValueError("invalid classical model version")
    directory = _classical_dir(artifact_dir)
    sidecar = {**metadata, "version": version, "ubj_sha256": hashlib.sha256(ubj).hexdigest()}
    _atomic_write(directory / f"{version}.ubj", ubj)
    _atomic_write(directory / f"{version}.json", json.dumps(sidecar, sort_keys=True).encode())


def write_latest(artifact_dir: Path, version: str) -> None:
    if not _VERSION.match(version):
        raise ValueError("invalid classical model version")
    _atomic_write(_classical_dir(artifact_dir) / LATEST, json.dumps({"version": version}).encode())


def read_latest(artifact_dir: Path) -> str | None:
    path = _classical_dir(artifact_dir) / LATEST
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and _VERSION.match(value) else None


def read_verified(artifact_dir: Path, version: str, dims: int) -> tuple[bytes, dict[str, Any]]:
    """The model bytes and sidecar, after the version, checksum and width checks."""
    if not _VERSION.match(version):
        raise ClassicalArtifactError("invalid classical model version")
    directory = _classical_dir(artifact_dir)
    try:
        ubj = (directory / f"{version}.ubj").read_bytes()
        metadata = json.loads((directory / f"{version}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ClassicalArtifactError("classical artifact missing or unreadable") from None
    if (
        not isinstance(metadata, dict)
        or metadata.get("ubj_sha256") != hashlib.sha256(ubj).hexdigest()
        or metadata.get("version") != version
    ):
        raise ClassicalArtifactError("classical artifact checksum mismatch")
    if metadata.get("dims") != dims:
        raise ClassicalArtifactError("classical artifact width differs from the settings")
    return ubj, metadata


def verify_artifact(artifact_dir: Path, version: str, dims: int) -> None:
    read_verified(artifact_dir, version, dims)


def _matrix(features: tuple[float | None, ...]) -> "np.ndarray":
    return np.asarray([[np.nan if x is None else x for x in features]], dtype=np.float32)


class XgbPricer:
    """`ClassicalPricer` over a loaded booster."""

    def __init__(
        self,
        booster: Any,
        metadata: Mapping[str, Any],
        version: str,
        embedder: Embedder,
        dims: int,
    ) -> None:
        self._booster = booster
        self._vocab = FeatureVocab.from_json([str(b) for b in metadata["brands"]])
        self._version = version
        self._embedder = embedder
        self._dims = dims
        self._cache: dict[str, tuple[tuple[float, ...], str]] = {}

    @classmethod
    def load(cls, artifact_dir: Path, version: str, embedder: Embedder, dims: int) -> "XgbPricer":
        ubj, metadata = read_verified(artifact_dir, version, dims)
        booster = xgb.Booster()
        try:
            booster.load_model(bytearray(ubj))
        except xgb.core.XGBoostError:
            raise ClassicalArtifactError("classical artifact is not a model") from None
        return cls(booster, metadata, version, embedder, dims)

    @property
    def version(self) -> str:
        return self._version

    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> ClassicalEstimate:
        text = offer_embed_text(offer)
        key = sha256_hex(text)
        cached = self._cache.get(key)
        if cached is not None:
            vector, model = cached
            usage = Usage.zero(model)
        else:
            embedded = await self._embedder.embed([text], allowance)
            if embedded.vectors is None:
                return ClassicalEstimate(
                    price=None, classical_model_version=self._version, usage=embedded.usage
                )
            vector, usage = embedded.vectors[0], embedded.usage
            if len(vector) != self._dims or not all(math.isfinite(x) for x in vector):
                raise EmbeddingMismatch("embedding width or value invalid", "embedder")
            if len(self._cache) >= CACHE_LIMIT:
                self._cache.clear()
            self._cache[key] = (vector, embedded.model)
        features = classical_features(
            vector, offer.category, offer.brand, offer.condition, offer.release_year, self._vocab
        )
        raw = float(np.expm1(self._booster.predict(xgb.DMatrix(_matrix(features)))[0]))
        price = max(_CENT, Decimal(repr(raw)).quantize(_CENT, rounding=ROUND_HALF_EVEN))
        return ClassicalEstimate(price=price, classical_model_version=self._version, usage=usage)
