"""Plain builders for the valuation tests (no `test_` prefix, no fixtures; TEST-01).

Integration files under `tests/integration/` load this module by path
(`importlib.util.spec_from_file_location`) and never import a `conftest`.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from relay_sourcing.adapters.fakes import HashingEmbedder
from relay_sourcing.config import load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import GLOBAL_KEY, embed_text
from relay_sourcing.graph.state import NodeContext
from relay_sourcing.ml.eval_valuation import HoldoutDefinition, load_definition
from relay_sourcing.ml.synth_sold_history import generate, to_sold_history_row

ROOT = Path(__file__).resolve().parents[3]
FROZEN = ROOT / "eval" / "valuation" / "holdout-v1.json"
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
SOURCE = "feed:demo-deals"


def allowance(tokens: int = 1_000_000, cost: str = "10.00", run_id: str = RUN) -> m.Allowance:
    return m.Allowance(
        run_id=run_id, node="value", remaining_tokens=tokens, remaining_cost_usd=Decimal(cost)
    )


def node_ctx(
    now: datetime = NOW, *, tokens: int = 1_000_000, cost: str = "10.00", attempt: int = 1
) -> NodeContext:
    return NodeContext(RUN, SOURCE, "value", attempt, allowance(tokens, cost), now)


def offer_id(n: int = 1) -> str:
    return f"{n:064x}"


def normalised(
    n: int = 1,
    *,
    category: str = "phones",
    brand: str = "Apple",
    condition: str = "used",
    title: str = "Apple iPhone 15 128GB",
    summary: str = "Unlocked iPhone 15.",
    details: str = "Battery health 91%.",
    release_year: int | None = 2023,
) -> m.NormalisedOffer:
    return m.NormalisedOffer(
        offer_id=offer_id(n),
        title=title,
        category=category,  # type: ignore[arg-type]
        brand=brand,
        condition=condition,  # type: ignore[arg-type]
        summary=summary,
        details=details,
        release_year=release_year,
    )


def offer(n: int = 1, *, price: str = "300.00", title: str = "Apple iPhone 15 128GB") -> m.Offer:
    return m.Offer(
        offer_id=offer_id(n),
        source=SOURCE,
        url=f"https://deals.example.test/items/{n}",
        title=title,
        description="",
        price=Decimal(price),
        quantity=1,
        condition="used",
    )


def comparable(
    n: int = 1, *, category: str = "phones", price: str = "250.00", similarity: str = "0.9000"
) -> m.Comparable:
    return m.Comparable(
        sold_id=f"sh-{n:07d}",
        title=f"Apple iPhone 14 variant {n}",
        category=category,  # type: ignore[arg-type]
        condition="used",
        sold_price=Decimal(price),
        sold_at=datetime(2026, 11, 1, tzinfo=UTC),
        similarity=Decimal(similarity),
    )


def comparables(count: int = 5, *, category: str = "phones") -> tuple[m.Comparable, ...]:
    return tuple(comparable(i + 1, category=category) for i in range(count))


def definition_600(path: Path) -> Path:
    """A 600-row definition derived from the frozen one (size 600, 999 resamples)."""
    data: dict[str, Any] = json.loads(FROZEN.read_text())
    data["synth"]["size"] = 600
    data["metrics"]["mae_ci"]["resamples"] = 999
    target = path / "holdout-600.json" if path.is_dir() else path
    target.write_text(json.dumps(data, indent=2))
    return target


def load_600(path: Path) -> tuple[HoldoutDefinition, str]:
    file = definition_600(path)
    return load_definition(file.read_bytes(), load_categories(ROOT / "config" / "categories.yaml"))


@cache
def _rows_600() -> tuple[m.SoldHistoryRow, ...]:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        definition, _ = load_600(Path(tmp))
    embedder = HashingEmbedder()
    return tuple(
        to_sold_history_row(
            r,
            embedder.vector(embed_text(r.title, r.brand, r.category, r.condition)),
            embedder.model,
        )
        for r in generate(definition)
    )


def synth_600(embedder: HashingEmbedder | None = None) -> list[m.SoldHistoryRow]:
    """600 seeded rows embedded by the hashing fake (cached; rows are immutable)."""
    return list(_rows_600())


def weights(a: str, b: str, c: str) -> m.CategoryWeights:
    return m.CategoryWeights(specialist=Decimal(a), rag=Decimal(b), classical=Decimal(c))


def stacker_version(n: int, *, status: str = "fitted") -> m.StackerVersion:
    return m.StackerVersion(
        stacker_version=f"stk-{n:012x}",
        status=status,  # type: ignore[arg-type]
        fitted_at=datetime(2026, 12, 1, tzinfo=UTC),
        data_window=m.DataWindow.model_validate({"from": "2026-05-01", "to": "2026-08-14"}),
        rows=m.StackerRows(validation_slice=100, realised=0, per_category={"phones": 60}),
        min_n=50,
        fallback_categories=(),
        weights={
            GLOBAL_KEY: weights("0.3", "0.3", "0.4"),
            "phones": weights("0.5", "0.25", "0.25"),
        },
        weights_hash=f"sha256:{n:064x}",
        holdout_definition_hash="sha256:" + "a" * 64,
        sold_history_hash="sha256:" + "b" * 64,
        classical_model_version="xgb-00000001",
        gate=m.StackerGate(
            metric="mae_diff_vs_best_single",
            ci95=(Decimal("-3.10"), Decimal("0.42")),
            tolerance_ratio=Decimal("0.02"),
            passed=True,
        ),
        metrics={"row_counts": {"train": 10}},
    )


def valuation(n: int, version: str, blended: str = "300.00") -> m.Valuation:
    return m.Valuation(
        offer_id=offer_id(n),
        specialist=Decimal("290.00"),
        rag=Decimal("310.00"),
        classical=Decimal("300.00"),
        blended=Decimal(blended),
        spread=Decimal("20.00"),
        confidence=Decimal("0.9333"),
        comparables=comparables(2),
        rag_cited_ids=("sh-0000001",),
        stacker_version=version,
    )
