"""S02-AC-9 (live, user request only): the real frontier RAG estimate prices one unit of a lot.

Run only on explicit request: `uv run pytest -q -m live tests/live/test_valuation_rag_live.py`.
Two frontier calls, capped at 0.20 USD by the allowance. Found live: the RAG estimate priced the
demo feed's "lot of 10" listings as whole lots, and the estimate bound dropped both offers.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from relay_sourcing.bootstrap.common import build_chat
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import RAG_SYSTEM_PROMPT, check_rag, rag_content

pytestmark = pytest.mark.live

# The two lot listings of the frozen demo feed (fixtures/feeds/snapshot-1), verbatim.
LOTS = [
    ("Apple AirPods Pro earbuds, lot of 10", "Apple", "New in box. 10 units for $500 total."),
    ("Bose QuietComfort headphones, lot of 10", "Bose", "New. 10 units for $800."),
]
SOLD = [("Apple AirPods Pro earbuds", "150.00"), ("Bose QuietComfort headphones", "156.00")]


def _comparables() -> tuple[m.Comparable, ...]:
    return tuple(
        m.Comparable(
            sold_id=f"sh-{n}",
            title=f"{title} {condition.replace('_', ' ')}",
            category="audio",
            condition=condition,
            sold_price=Decimal(price) - (0 if condition == "new" else 20),
            sold_at=datetime(2026, 11, 20, tzinfo=UTC),
            similarity=Decimal("0.9"),
        )
        for n, (title, price, condition) in enumerate(
            (t, p, c) for t, p in SOLD for c in ("new", "used")
        )
    )


async def test_s02_ac9_live_rag_prices_one_unit_of_a_lot(
    live_worker_settings: WorkerSettings, live_policy: PolicySettings
) -> None:
    chat = build_chat(
        live_worker_settings, live_policy.model_copy(update={"model_provider": "litellm"})
    )
    comparables = _comparables()
    top = max(c.sold_price for c in comparables)
    allowance = m.Allowance(
        run_id="run:feed:live-rag:2026-12-18T00:00:00.000000Z",
        node="value",
        remaining_tokens=50_000,
        remaining_cost_usd=Decimal("0.20"),
    )
    for n, (title, brand, details) in enumerate(LOTS):
        offer = m.NormalisedOffer(
            offer_id=f"{n:064x}",
            title=title,
            category="audio",
            brand=brand,
            condition="new",
            summary=title,
            details=details,
            release_year=2023,
        )
        completion = await chat.complete_structured(
            m.RagOutput,
            RAG_SYSTEM_PROMPT,
            rag_content(offer, comparables),
            "frontier",
            allowance,
            max_tokens=live_policy.rag_max_tokens,
        )
        allowance = allowance.after(completion.usage)
        assert completion.value is not None, title
        check = check_rag(completion.value, [c.sold_id for c in comparables], len(comparables))
        print(f"{title}: rag={check.price} top_comparable={top} failure={check.failure}")
        assert check.ok and check.price is not None, (title, check.failure)
        # one unit: within the single-unit comparables' scale, far below a 10-unit lot value
        assert check.price <= 2 * top, (title, check.price)
