"""Fixtures over `valuation_data` (the builders live in the plain module)."""

from pathlib import Path

import pytest

from relay_sourcing.adapters.fakes import HashingEmbedder
from relay_sourcing.domain import models as m
from relay_sourcing.ml.eval_valuation import HoldoutDefinition

from . import valuation_data as vd


@pytest.fixture
def embedder() -> HashingEmbedder:
    return HashingEmbedder()


@pytest.fixture
def definition600(tmp_path: Path) -> tuple[HoldoutDefinition, str]:
    return vd.load_600(tmp_path)


@pytest.fixture
def rows600(embedder: HashingEmbedder) -> list[m.SoldHistoryRow]:
    return vd.synth_600(embedder)
