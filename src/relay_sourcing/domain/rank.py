"""Rank score, ordering and the per-category shortlist (SPEC-03). Pure."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from relay_sourcing.domain.models import (
    Category,
    CriticVerdict,
    MarginBreakdown,
    RankPolicy,
    Valuation,
)

_TWO = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Scored:
    offer_id: str
    category: Category
    score: Decimal
    expected_margin_total: Decimal


@dataclass(frozen=True, slots=True)
class Placement:
    scored: Scored
    position: int | None
    reason: Literal["category_cap", "below_shortlist"] | None


def flag_kinds(verdict: CriticVerdict) -> int:
    """Distinct flag kinds; an unavailable verdict counts as one."""
    if verdict.status == "unavailable":
        return 1
    return len({f.flag for f in verdict.flags})


def rank_score(
    margin: MarginBreakdown, valuation: Valuation, verdict: CriticVerdict, penalty: Decimal
) -> Decimal:
    raw = margin.expected_margin_total * valuation.confidence * penalty ** flag_kinds(verdict)
    return raw.quantize(_TWO, rounding=ROUND_HALF_EVEN)


def order_candidates(items: Sequence[Scored]) -> list[Scored]:
    """Score descending, then total margin descending, then `offer_id` ascending."""
    return sorted(items, key=lambda s: (-s.score, -s.expected_margin_total, s.offer_id))


def shortlist(ordered: Sequence[Scored], policy: RankPolicy) -> list[Placement]:
    """Walk in order: `category_cap` first, then `below_shortlist`; flags never exclude."""
    per_category: dict[str, int] = {}
    admitted = 0
    placements: list[Placement] = []
    for scored in ordered:
        if per_category.get(scored.category, 0) >= policy.category_cap:
            placements.append(Placement(scored, None, "category_cap"))
        elif admitted >= policy.shortlist_n:
            placements.append(Placement(scored, None, "below_shortlist"))
        else:
            admitted += 1
            per_category[scored.category] = per_category.get(scored.category, 0) + 1
            placements.append(Placement(scored, admitted, None))
    return placements
