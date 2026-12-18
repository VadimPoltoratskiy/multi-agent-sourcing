"""AC-7/AC-8 (node level) and S03-AC-6, 9, 10, 20 for the margin_risk node."""

import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.graph.deps import MarginRiskDeps
from relay_sourcing.graph.nodes.margin_risk import make_margin_risk
from relay_sourcing.graph.state import SourcingUpdate

from ._builders import NOW, RUN, SENTINEL, SOURCE, Item, make_ctx, make_item, make_state, policies
from .conftest import SpyDecisions

POLICY = policies().margin_risk


def build(backing: fakes.InMemoryBacking, decisions: SpyDecisions) -> object:
    deps = MarginRiskDeps(offers=fakes.InMemoryOfferStore(backing), decisions=decisions)
    return make_margin_risk(deps, POLICY)


async def run_node(
    backing: fakes.InMemoryBacking,
    decisions: SpyDecisions,
    items: list[Item],
    *,
    now: datetime = NOW,
    **extra: object,
) -> SourcingUpdate:
    body = build(backing, decisions)
    return await body(make_state(items, **extra), make_ctx(now=now))  # type: ignore[operator, no-any-return]


async def test_ac07_breakdown_attached_to_candidate(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    item = make_item(1)
    update = await run_node(backing, decisions, [item])
    assert update["candidates"] == [item.offer.offer_id]
    assert update["margins"][item.offer.offer_id] == compute_margin(
        item.offer, item.normalised, item.valuation, POLICY.fees
    )
    assert update["risks"][item.offer.offer_id].passed
    assert update["usage"] == m.UsageTotals()
    assert update["dropped"] == []


@pytest.mark.parametrize(
    ("rule", "item_kwargs", "source", "committed"),
    [
        ("restricted_goods", {"title": "Vape pen"}, SOURCE, None),
        ("seller_reputation", {}, "feed:unknown-seller", None),
        ("category_budget", {}, SOURCE, "9900.00"),
        ("min_confidence", {"confidence": "0.5000"}, SOURCE, None),
    ],
)
async def test_ac08_failing_check_drops_offer(
    rule: str,
    item_kwargs: dict[str, str],
    source: str,
    committed: str | None,
    backing: fakes.InMemoryBacking,
    decisions: SpyDecisions,
) -> None:
    if committed:
        decisions.record_committed("audio", "2026-12", Decimal(committed))
    bad = make_item(1, **item_kwargs)
    good = make_item(2)
    update = await run_node(backing, decisions, [bad, good], source=source)
    ids = {i.offer.offer_id for i in (bad, good)}
    assert ids >= set(update["candidates"])
    if rule == "seller_reputation":
        assert update["candidates"] == []  # the whole run's source is unknown
    elif rule == "category_budget":
        assert update["candidates"] == []  # budget spent for the whole category
    else:
        assert update["candidates"] == [good.offer.offer_id]
    drop = next(d for d in update["dropped"] if d.offer_id == bad.offer.offer_id)
    assert drop.reason == rule and drop.stage == "margin_risk"
    assert [f.rule for f in drop.failed or ()] == [rule]
    assert (bad.offer.offer_id, "margin_risk") == (drop.offer_id, drop.stage)


async def test_s03_ac6_committed_spend_read_once_per_category(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    items = [make_item(1), make_item(2), make_item(3, category="phones")]
    await run_node(backing, decisions, items)
    assert decisions.committed_calls == [("audio", "2026-12"), ("phones", "2026-12")]
    decisions.committed_calls.clear()
    await run_node(backing, decisions, items[:1], now=datetime(2027, 1, 1, tzinfo=UTC))
    assert decisions.committed_calls == [("audio", "2027-01")]


async def test_s03_ac6_committed_spend_is_subtracted_without_reservation(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    # 615.00 landed each: remaining 700.00 admits one, and both together (1230.00) overshoot it.
    decisions.record_committed("audio", "2026-12", Decimal("9300.00"))
    update = await run_node(backing, decisions, [make_item(1), make_item(2)])
    assert len(update["candidates"]) == 2  # no reservation within a run
    decisions.record_committed("audio", "2026-12", Decimal("9500.00"))
    update = await run_node(backing, decisions, [make_item(1), make_item(2)])
    assert update["candidates"] == []
    assert {d.reason for d in update["dropped"]} == {"category_budget"}


async def test_s03_ac6_committed_spend_failure_fails_closed(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    backing.fail("decisions", "committed_spend", m.StoreUnavailable("decisions"))
    with pytest.raises(m.StoreUnavailable):
        await run_node(backing, decisions, [make_item(1), make_item(2, title="Vape")])
    assert not backing.drops and not backing.opportunities


async def test_s03_ac9_one_dropped_record_with_primary_reason(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    bad = make_item(1, title=f"{SENTINEL} vape pen", confidence="0.3000", blended="340.00")
    update = await run_node(backing, decisions, [bad, make_item(2)])
    assert len(update["dropped"]) == 1 and len(backing.drops) == 1
    drop = update["dropped"][0]
    assert (drop.run_id, drop.source, drop.stage) == (RUN, SOURCE, "margin_risk")
    assert drop.reason == "restricted_goods" == drop.failed[0].rule  # type: ignore[index]
    assert [f.rule for f in drop.failed or ()] == ["restricted_goods", "min_confidence"]
    assert drop.detail == drop.failed[0].reason  # type: ignore[index]
    assert drop.category == "audio" and drop.blended == Decimal("340.00")
    assert drop.expected_margin == Decimal("66.70") and drop.confidence == Decimal("0.3000")
    assert drop.rank_score is None and drop.item_ref is None and drop.dropped_at == NOW
    assert backing.drops[drop.key] == drop
    haystack = [drop.detail, *(f.reason for f in drop.failed or ())]
    haystack += [r.getMessage() for r in caplog.records]
    assert caplog.records
    assert not any(SENTINEL in text for text in haystack)


async def test_s03_ac10_missing_valuation_and_earlier_drop(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    missing, valued, earlier = make_item(1), make_item(2), make_item(3)
    state = make_state([missing, valued, earlier])
    del state["valuations"][missing.offer.offer_id]
    del state["valuations"][earlier.offer.offer_id]
    earlier_drop = m.DroppedOffer(
        run_id=RUN,
        source=SOURCE,
        stage="value",
        offer_id=earlier.offer.offer_id,
        reason="no_comparables",
        detail="no comparables",
        dropped_at=NOW,
    )
    state["dropped"] = [earlier_drop]
    body = build(backing, decisions)
    update = await body(state, make_ctx())  # type: ignore[operator]
    assert update["candidates"] == [valued.offer.offer_id]
    assert [(d.offer_id, d.reason) for d in update["dropped"]] == [
        (missing.offer.offer_id, "missing_valuation")
    ]
    only = update["dropped"][0]
    assert only.blended is None and only.expected_margin is None and only.confidence is None
    assert [f.rule for f in only.failed or ()] == ["missing_valuation"]
    assert (earlier.offer.offer_id) not in {d.offer_id for d in update["dropped"]}
    assert earlier.offer.offer_id not in update["margins"]


async def test_s03_ac10_valuation_without_normalised_is_invariant_violation(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    item = make_item(1)
    state = make_state([item])
    del state["normalised"][item.offer.offer_id]
    body = build(backing, decisions)
    with pytest.raises(RuntimeError):
        await body(state, make_ctx())  # type: ignore[operator]
    assert not backing.drops


async def test_s03_ac20_same_state_twice_is_identical(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    items = [make_item(1), make_item(2, title="Replica phone"), make_item(3, confidence="0.1000")]
    first = await run_node(backing, decisions, items)
    second = await run_node(backing, decisions, items)
    assert first == second
    assert len(backing.drops) == 2
    assert {k[2] for k in backing.drops} == {items[1].offer.offer_id, items[2].offer.offer_id}
