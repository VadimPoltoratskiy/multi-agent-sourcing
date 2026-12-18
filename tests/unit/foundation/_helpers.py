"""Shared builders for the foundation tests (underscore module: not collected)."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.domain import models as m

EXAMPLES = Path(__file__).parent / "spec_examples"
RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)


def example(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((EXAMPLES / f"{name}.json").read_text())["data"]
    return data


def opportunity() -> m.Opportunity:
    return m.Opportunity.model_validate(example("opportunity"))


def allowance(tokens: int = 1_000_000, cost: str = "10.00", run_id: str = RUN) -> m.Allowance:
    return m.Allowance(
        run_id=run_id, node="value", remaining_tokens=tokens, remaining_cost_usd=Decimal(cost)
    )


def normalised(
    category: m.Category = "phones", condition: m.Condition = "used", offer_id: str = "a" * 64
) -> m.NormalisedOffer:
    return m.NormalisedOffer(
        offer_id=offer_id,
        title="Apple iPhone 15 128GB",
        category=category,
        brand="Apple",
        condition=condition,
        summary="Unlocked iPhone 15.",
        details="Battery health 91%.",
        release_year=2023,
    )
