"""Seeded synthetic sold history (ADR-007, SPEC-02 S02-AC-1). ARCH-07.

Only `random.Random(seed)` is used: no unseeded numpy, no `set` iteration order, no `hash()`.
The price model lives in `domain.valuation.reference_price`; `draw_price` adds the monthly drift
and one seeded log-normal factor, and is the single price definition (`generate` calls it; P06's
`relay sales synth` binds it per offer).
"""

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from statistics import NormalDist

from relay_sourcing.domain.ids import canonical_json, sha256_hex
from relay_sourcing.domain.models import CONDITIONS, Condition, SoldHistoryRow
from relay_sourcing.domain.valuation import (
    CATALOGUE,
    CATEGORY_NOUN,
    SYNTH_CATEGORIES,
    reference_price,
)
from relay_sourcing.ml.eval_valuation import HoldoutDefinition

_CENT = Decimal("0.01")
DRAWS_PER_PRICE = 1
NOISE_SIGMA = 0.10
DRIFT_PER_MONTH = 0.003
_NORMAL = NormalDist()
_DAYS_PER_MONTH = 30.4375

CATEGORY_SHARE: dict[str, int] = {
    "phones": 11,
    "laptops_computers": 10,
    "tablets_ereaders": 6,
    "tv_video": 8,
    "audio": 9,
    "cameras": 5,
    "gaming": 7,
    "wearables": 6,
    "computer_parts_accessories": 8,
    "smart_home": 6,
    "home_appliances": 7,
    "kitchen": 7,
    "home_furnishings": 5,
    "tools_outdoor": 5,
}
CONDITION_SHARE: tuple[int, ...] = (30, 12, 18, 35, 5)  # new, open_box, refurbished, used, parts
_CONDITION_LABEL = {
    "new": "new",
    "open_box": "open box",
    "refurbished": "refurbished",
    "used": "used",
    "parts": "for parts",
}
_CODE_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"


@dataclass(frozen=True)
class SynthRow:
    sold_id: str
    category: str
    brand: str
    model: str
    title: str
    condition: str
    release_year: int | None
    sold_price: Decimal
    sold_at: datetime
    synth_seed: int


def window(definition: HoldoutDefinition) -> tuple[datetime, datetime]:
    """First instant and last whole second of the sale window ending at `anchor_date`."""
    anchor = definition.synth.anchor_date
    index = anchor.year * 12 + (anchor.month - 1) - definition.synth.months + 1
    start = datetime(index // 12, index % 12 + 1, 1, tzinfo=UTC)
    end = datetime(anchor.year, anchor.month, anchor.day, 23, 59, 59, tzinfo=UTC)
    return start, end


def draw_price(
    category: str,
    brand: str,
    condition: Condition,
    sold_at: datetime,
    rng: random.Random,
    definition: HoldoutDefinition,
    *,
    release_year: int | None = None,
) -> Decimal:
    """Price of one synthetic sale: reference x monthly drift x one log-normal noise factor.

    Consumes exactly `DRAWS_PER_PRICE` (1) call of `rng.random()`, so a caller's per-offer stream
    stays reproducible. Reads no estimate, store or clock; category `other` raises ValueError.
    """
    if category not in SYNTH_CATEGORIES:
        raise ValueError("draw_price needs a synthetic category (not other)")
    anchor = definition.synth.anchor_date
    reference = reference_price(category, brand, condition, release_year, anchor.year)
    _, end = window(definition)
    months = max(0.0, (end - sold_at).total_seconds() / 86400 / _DAYS_PER_MONTH)
    unit = min(max(rng.random(), 1e-9), 1 - 1e-9)
    factor = (1 + DRIFT_PER_MONTH * months) * math.exp(NOISE_SIGMA * _NORMAL.inv_cdf(unit))
    value = reference * Decimal(repr(round(factor, 6)))
    return max(_CENT, value.quantize(_CENT, rounding=ROUND_HALF_EVEN))


def generate(definition: HoldoutDefinition, size: int | None = None) -> list[SynthRow]:
    """`size` rows (default: the definition's) in generation order; no embeddings."""
    spec = definition.synth
    total = spec.size if size is None else size
    rng = random.Random(spec.seed)  # noqa: S311 - seeded generation, not cryptographic
    categories = list(spec.categories)
    shares = [CATEGORY_SHARE.get(c, 5) for c in categories]
    start, end = window(definition)
    seconds = int((end - start).total_seconds()) + 1
    anchor_year = spec.anchor_date.year
    rows: list[SynthRow] = []
    for index in range(total):
        category = rng.choices(categories, weights=shares)[0]
        brand = rng.choice(list(CATALOGUE[category]))
        condition: Condition = rng.choices(CONDITIONS, weights=CONDITION_SHARE)[0]  # type: ignore[assignment]
        null_year = rng.random() < 0.10
        year = anchor_year - rng.randint(0, 8)
        release_year = None if null_year else year
        code = f"{rng.choice(_CODE_LETTERS)}{rng.randint(100, 999)}"
        sold_at = start + timedelta(seconds=rng.randrange(seconds))
        price = draw_price(
            category, brand, condition, sold_at, rng, definition, release_year=release_year
        )
        roll = rng.random()
        magnitude = rng.random()
        if roll < spec.outlier_share:
            multiplier = (
                0.15 + 0.30 * (magnitude * 2)
                if magnitude < 0.5
                else 2.2 + 1.3 * (magnitude - 0.5) * 2
            )
            price = max(
                _CENT,
                (price * Decimal(repr(round(multiplier, 4)))).quantize(
                    _CENT, rounding=ROUND_HALF_EVEN
                ),
            )
        model = f"{brand} {CATEGORY_NOUN[category]} {code}"
        rows.append(
            SynthRow(
                sold_id=f"sh-{index + 1:07d}",
                category=category,
                brand=brand,
                model=model,
                title=f"{model} {_CONDITION_LABEL[condition]}",
                condition=condition,
                release_year=release_year,
                sold_price=price,
                sold_at=sold_at,
                synth_seed=spec.seed,
            )
        )
    return rows


def _canonical(row: SynthRow | SoldHistoryRow) -> str:
    return canonical_json(
        {
            "sold_id": row.sold_id,
            "category": row.category,
            "brand": row.brand,
            "model": row.model,
            "title": row.title,
            "condition": row.condition,
            "release_year": row.release_year,
            "sold_price": row.sold_price,
            "sold_at": row.sold_at,
            "synth_seed": row.synth_seed,
        }
    )


def canonical_lines(rows: Sequence[SynthRow | SoldHistoryRow]) -> list[str]:
    return [_canonical(r) for r in sorted(rows, key=lambda r: r.sold_id)]


def content_hash(rows: Sequence[SynthRow | SoldHistoryRow]) -> str:
    """sha256 over canonical JSON lines of every field except `embedding` and `embed_model`."""
    return "sha256:" + sha256_hex("\n".join(canonical_lines(rows)))


def to_sold_history_row(
    row: SynthRow, embedding: Sequence[float], embed_model: str
) -> SoldHistoryRow:
    return SoldHistoryRow(
        sold_id=row.sold_id,
        category=row.category,
        brand=row.brand,
        model=row.model,
        title=row.title,
        condition=row.condition,
        release_year=row.release_year,
        sold_price=row.sold_price,
        sold_at=row.sold_at,
        embedding=tuple(embedding),
        embed_model=embed_model,
        synth_seed=row.synth_seed,
    )
