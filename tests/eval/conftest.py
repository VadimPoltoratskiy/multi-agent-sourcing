"""Fixtures for the evaluation-marker tests (slow; run with `-m eval`)."""

import importlib.util
import shutil
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.bootstrap import eval as ev
from relay_sourcing.config import PolicySettings, load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.ml.eval_valuation import EstimatorPorts

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "learn_support_eval", ROOT / "tests" / "unit" / "learn" / "_support.py"
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if str(item.path).startswith(str(ROOT / "tests" / "eval")):
            item.add_marker(pytest.mark.eval)


def abs_policy() -> PolicySettings:
    return PolicySettings(
        _env_file=None,
        sources_file=ROOT / "config" / "sources.yaml",
        categories_file=ROOT / "config" / "categories.yaml",
        fee_table_file=ROOT / "config" / "fees.yaml",
        risk_file=ROOT / "config" / "risk.yaml",
        buyers_file=ROOT / "config" / "buyers.yaml",
        fixtures_dir=ROOT / "fixtures" / "feeds",
    )


def build_deps(
    tmp_path: Path, definition_bytes: bytes
) -> tuple[ev.EvalDeps, fakes.InMemoryBacking]:
    backing = fakes.InMemoryBacking()
    eval_dir = tmp_path / "eval"
    shutil.copytree(ROOT / "eval", eval_dir)
    chat = fakes.FakeChat()

    @asynccontextmanager
    async def ports(rows: Sequence[m.SoldHistoryRow]) -> AsyncIterator[EstimatorPorts]:
        embedder = fakes.HashingEmbedder()
        yield EstimatorPorts(
            comparables=NumpyComparables(rows, embedder, 1536),
            specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
            classical=fakes.FakeClassicalPricer(),
            chat=chat,
        )

    deps = ev.EvalDeps(
        learning=fakes.InMemoryLearningStore(backing),
        ops_state=fakes.InMemoryOpsState(backing),
        stackers=fakes.InMemoryStackerStore(backing),
        sold_history=fakes.InMemorySoldHistoryStore(backing),
        ports=ports,
        chat=chat,
        now=lambda: sp.NOW,
        policy=abs_policy(),
        values=ev.EvalValues(30, 20, Decimal("2.00"), 80, 30, 7),
        definition_bytes=definition_bytes,
        categories=load_categories(ROOT / "config" / "categories.yaml"),
        fees=fakes.demo_fee_table(),
        eval_dir=eval_dir,
        provider="fake",
        models={"small": "fake/small", "frontier": "fake/frontier"},
        specialist_provider="fake",
        pipeline_check=True,
        history_synthetic=True,
    )
    return deps, backing


@pytest.fixture
def stack() -> Any:
    return AsyncExitStack()
