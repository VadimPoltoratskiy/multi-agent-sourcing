"""S03-AC-17 and S03-AC-19 (pure part): rank score, ordering and the shortlist."""

from decimal import Decimal

from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.domain.rank import Scored, order_candidates, rank_score, shortlist

from ._builders import make_item, make_verdict, policies

FEES = policies().margin_risk.fees
PENALTY = Decimal("0.8")


def score(*flags: str, status: str = "ok") -> Decimal:
    item = make_item(1)  # margin total 200.10, confidence 0.8235
    margin = compute_margin(item.offer, item.normalised, item.valuation, FEES)
    return rank_score(margin, item.valuation, make_verdict(*flags, status=status), PENALTY)


def test_s03_ac17_hand_computed_scores() -> None:
    assert score("bundle") == Decimal("131.83")  # 200.10 x 0.8235 x 0.8
    assert score() == Decimal("164.78")  # 164.78235
    assert score("bundle", "region_locked") == Decimal("105.46")  # x 0.64
    assert score("bundle", "region_locked", "parts_only") == Decimal("84.37")  # x 0.512
    assert score("bundle", "bundle") == score("bundle")  # duplicate kinds count once
    assert score(status="unavailable") == score("bundle")  # unavailable counts as one flag


def test_s03_ac17_ordering_ties() -> None:
    def scored(name: str, score_: str, total: str) -> Scored:
        return Scored(name, "audio", Decimal(score_), Decimal(total))

    ordered = order_candidates(
        [
            scored("c", "100.00", "50.00"),
            scored("b", "100.00", "70.00"),
            scored("a", "100.00", "50.00"),
            scored("z", "120.00", "10.00"),
        ]
    )
    assert [s.offer_id for s in ordered] == ["z", "b", "a", "c"]


def _candidates() -> list[Scored]:
    # audio A1 > phones P1 > A2 > A3 > P2 > A4 > P3
    spec = [("A1", "audio", 700), ("P1", "phones", 650), ("A2", "audio", 600), ("A3", "audio", 550)]
    spec += [("P2", "phones", 500), ("A4", "audio", 450), ("P3", "phones", 400)]
    return [Scored(n, c, Decimal(s), Decimal(s)) for n, c, s in spec]  # type: ignore[arg-type]


def _policy(n: int, cap: int = 2) -> m.RankPolicy:
    return m.RankPolicy(shortlist_n=n, category_cap=cap, critic_flag_penalty=PENALTY)


def test_s03_ac19_category_cap() -> None:
    placements = shortlist(order_candidates(_candidates()), _policy(5))
    admitted = [p.scored.offer_id for p in placements if p.position is not None]
    assert admitted == ["A1", "P1", "A2", "P2"]
    assert [p.position for p in placements if p.position is not None] == [1, 2, 3, 4]
    left = {p.scored.offer_id: p.reason for p in placements if p.position is None}
    assert left == {"A3": "category_cap", "A4": "category_cap", "P3": "category_cap"}


def test_s03_ac19_precedence_when_shortlist_is_full() -> None:
    placements = shortlist(order_candidates(_candidates()), _policy(3))
    assert [p.scored.offer_id for p in placements if p.position is not None] == ["A1", "P1", "A2"]
    left = {p.scored.offer_id: p.reason for p in placements if p.position is None}
    # category_cap wins when the category already holds the cap; else below_shortlist.
    assert left == {
        "A3": "category_cap",
        "P2": "below_shortlist",
        "A4": "category_cap",
        "P3": "below_shortlist",
    }
