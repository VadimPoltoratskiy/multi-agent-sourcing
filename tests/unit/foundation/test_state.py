"""S00-AC-21: state reducers (A8.1)."""

from decimal import Decimal

from relay_sourcing.domain import models as m
from relay_sourcing.graph import state

from ._helpers import example


def _drop(run: str, stage: str, offer_id: str, reason: str) -> m.DroppedOffer:
    base = example("dropped_offer_scout")
    return m.DroppedOffer.model_validate(
        base
        | {"run_id": run, "stage": stage, "offer_id": offer_id, "item_ref": None, "reason": reason}
    )


def test_s00_ac21_reducers() -> None:
    a = _drop("run:feed:demo-deals:2026-12-17T09:00:00.000000Z", "scout", "a" * 64, "no_offer")
    a_again = a.model_copy(update={"detail": "second writer"})
    b = _drop(
        "run:feed:demo-deals:2026-12-17T09:00:00.000000Z", "normalise", "b" * 64, "model_error"
    )
    merged = state.add_dropped([a], [a_again, b])
    assert [d.detail for d in merged] == [a.detail, b.detail]  # keeps the first
    assert state.add_dropped(None, None) == []
    # Dict merges: the right side wins.
    assert state.merge_by_key({"x": 1, "y": 2}, {"y": 3}) == {"x": 1, "y": 3}
    assert state.merge_by_key(None, {"y": 3}) == {"y": 3}
    # Usage sums and merges `models` by key; the first non-null `refused` is kept.
    left = m.UsageTotals(input_tokens=1, output_tokens=2, cost_usd=Decimal("0.1"), models={"a": 1})
    right = m.UsageTotals(
        input_tokens=3,
        output_tokens=4,
        cost_usd=Decimal("0.2"),
        refused="cost",
        models={"a": 2, "b": 1},
    )
    total = state.add_usage(left, right)
    assert (total.input_tokens, total.output_tokens, total.cost_usd) == (4, 6, Decimal("0.3"))
    assert total.models == {"a": 3, "b": 1} and total.refused == "cost"
    assert state.add_usage(None, left) == left
    later = m.UsageTotals(refused="tokens")
    assert state.add_usage(right, later).refused == "cost"
    # steps add; stop_reason: the first non-null wins.
    assert state.SourcingState.__annotations__["steps"].__metadata__[0](2, 3) == 5
    assert state.first_non_null(None, "budget_cost") == "budget_cost"
    assert state.first_non_null("killed_global", "budget_cost") == "killed_global"
    assert state.first_non_null(None, None) is None


def test_s00_ac21_reducers_wired_on_every_parallel_key() -> None:
    hints = state.SourcingState.__annotations__
    for key in ("normalised", "valuations", "margins", "risks", "verdicts", "decisions"):
        assert hints[key].__metadata__[0] is state.merge_by_key
    assert hints["dropped"].__metadata__[0] is state.add_dropped
    assert hints["usage"].__metadata__[0] is state.add_usage
    assert hints["stop_reason"].__metadata__[0] is state.first_non_null
