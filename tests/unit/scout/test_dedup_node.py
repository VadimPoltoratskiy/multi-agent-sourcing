"""Dedup node (T8): AC-5, S01-AC-23..28, S01-AC-33."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking, InMemoryOfferStore
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import make_run_id, offer_id
from relay_sourcing.graph.deps import DedupDeps, NormaliseDeps
from relay_sourcing.graph.nodes.dedup import make_dedup
from relay_sourcing.graph.nodes.normalise import make_normalise
from relay_sourcing.graph.state import NodeContext

from ._scripted import HOST, NOW, SRC_ID, allowance

RUN1 = make_run_id(SRC_ID, NOW)
RUN2 = make_run_id(SRC_ID, NOW + timedelta(minutes=10))


def offer(
    slug: str = "a", price: str = "10.00", quantity: int = 1, title: str = "Widget"
) -> m.Offer:
    url = f"https://{HOST}/items/{slug}.html"
    return m.Offer(
        offer_id=offer_id(SRC_ID, url, Decimal(price), quantity),
        source=SRC_ID,
        url=url,
        title=title,
        description="d",
        price=Decimal(price),
        quantity=quantity,
        condition="new",
    )


def ctx(run_id: str) -> NodeContext:
    return NodeContext(
        run_id=run_id, source=SRC_ID, node="dedup", attempt=1, allowance=allowance(), now=NOW
    )


def scout_drop(run_id: str, ref: str = "0123456789abcdef") -> m.DroppedOffer:
    return m.DroppedOffer(
        run_id=run_id,
        source=SRC_ID,
        stage="scout",
        item_ref=ref,
        reason="no_offer",
        detail="x",
        dropped_at=NOW,
    )


def rig() -> tuple[Any, InMemoryBacking, InMemoryOfferStore]:
    backing = InMemoryBacking()
    store = InMemoryOfferStore(backing)
    return make_dedup(DedupDeps(store)), backing, store


async def dedup(node: Any, run_id: str, offers: list[m.Offer], drops: Any = ()) -> list[str]:
    state: Any = {"run_id": run_id, "source": SRC_ID, "offers": offers, "dropped": list(drops)}
    update = await node(state, ctx(run_id))
    ids: list[str] = update["new_offer_ids"]
    return ids


async def test_ac05_seen_offer_skipped_across_runs() -> None:
    node, backing, _ = rig()
    offers = [offer("a"), offer("b")]
    assert RUN1 != RUN2
    assert await dedup(node, RUN1, offers) == [o.offer_id for o in offers]
    assert await dedup(node, RUN2, offers) == []
    assert {s.first_run_id for s in backing.offers.values()} == {RUN1}


async def test_ac05_seen_offer_not_normalised_or_valued() -> None:
    node, _, store = rig()
    chat = FakeChat(mode="scripted")
    normalise = make_normalise(
        NormaliseDeps(chat, store),
        m.NormalisePolicy(categories=m.CATEGORIES, max_tokens=600),  # type: ignore[arg-type]
    )
    offers = [offer("a")]
    await dedup(node, RUN1, offers)
    ids = await dedup(node, RUN2, offers)
    state: Any = {"run_id": RUN2, "source": SRC_ID, "offers": offers, "new_offer_ids": ids}
    update = await normalise(state, ctx(RUN2))
    assert update["normalised"] == {} and not chat.calls


async def test_s01_ac23_drop_record_idempotent_by_key() -> None:
    node, backing, _ = rig()
    drops = [scout_drop(RUN1)]
    await dedup(node, RUN1, [], drops)
    await dedup(node, RUN1, [], drops)
    assert len(backing.drops) == 1
    other = [
        m.DroppedOffer(
            **{
                **drops[0].model_dump(),
                "stage": "normalise",
                "offer_id": "a" * 64,
                "item_ref": None,
                "reason": "normalise_invalid",
            }
        )
    ]
    await dedup(node, RUN1, [], [*drops, *other])
    assert [k[1] for k in backing.drops] == ["scout"]  # only scout drops are dedup's to persist


async def test_s01_ac24_in_run_duplicates_collapsed() -> None:
    node, backing, _ = rig()
    first, same = offer("a"), offer("a", title="Edited")
    assert first.offer_id == same.offer_id
    assert await dedup(node, RUN1, [first, same, offer("b")]) == [
        first.offer_id,
        offer("b").offer_id,
    ]
    assert len(backing.offers) == 2


async def test_s01_ac25_price_drop_new_offer() -> None:
    node, _, _ = rig()
    await dedup(node, RUN1, [offer("a", "10.00")])
    assert await dedup(node, RUN2, [offer("a", "9.00")]) == [offer("a", "9.00").offer_id]


async def test_s01_ac25_quantity_change_new_offer() -> None:
    node, _, _ = rig()
    await dedup(node, RUN1, [offer("a", "10.00", 5)])
    assert await dedup(node, RUN2, [offer("a", "10.00", 6)]) == [offer("a", "10.00", 6).offer_id]


async def test_s01_ac25_unchanged_repost_skipped() -> None:
    node, _, _ = rig()
    await dedup(node, RUN1, [offer("a")])
    assert await dedup(node, RUN2, [offer("a", title="Title only edit")]) == []


async def test_s01_ac26_dedup_rerun_same_run_still_new() -> None:
    node, _, _ = rig()
    offers = [offer("a"), offer("b")]
    first = await dedup(node, RUN1, offers)
    again = await dedup(node, RUN1, offers)
    assert first == again == [o.offer_id for o in offers]


async def test_s01_ac27_store_error_fails_closed() -> None:
    node, backing, _ = rig()
    backing.fail("offers", "seen", m.StoreUnavailable("offers"))
    spy_calls: list[Any] = []
    original = backing.check

    def spy(store: str, method: str) -> None:
        spy_calls.append((store, method))
        original(store, method)

    backing.check = spy  # type: ignore[method-assign]
    with pytest.raises(m.StoreUnavailable):
        await dedup(node, RUN1, [offer("a")], [scout_drop(RUN1)])
    assert ("offers", "record_offers") not in spy_calls and not backing.offers and not backing.drops


async def test_s01_ac28_new_offer_recorded_once() -> None:
    node, backing, store = rig()
    o = offer("a")
    await dedup(node, RUN1, [o])
    await store.record_offers(RUN2, [o], NOW + timedelta(hours=1))
    assert len(backing.offers) == 1
    assert backing.offers[o.offer_id].first_run_id == RUN1


async def test_s01_ac33_recorded_offer_seen_after_later_drop() -> None:
    node, backing, store = rig()
    o = offer("a")
    await dedup(node, RUN1, [o])
    # run 1 later dropped the offer at normalise: the record of the offer stays
    drop = m.DroppedOffer(
        run_id=RUN1, source=SRC_ID, stage="normalise", offer_id=o.offer_id,
        reason="normalise_invalid", detail="invalid", dropped_at=NOW,
    )  # fmt: skip
    await store.record_dropped([drop])
    assert await dedup(node, RUN2, [o]) == []
    assert o.offer_id in backing.offers


async def test_s01_ac33_offer_from_stopped_run_not_revalued() -> None:
    node, backing, store = rig()
    o = offer("a")
    await dedup(node, RUN1, [o])  # run 1 then stopped on budget before value: nothing valued
    assert not backing.valuations
    chat = FakeChat(mode="scripted")
    ids = await dedup(node, RUN2, [o])
    normalise = make_normalise(
        NormaliseDeps(chat, store),
        m.NormalisePolicy(categories=m.CATEGORIES, max_tokens=600),  # type: ignore[arg-type]
    )
    update = await normalise(
        {"run_id": RUN2, "source": SRC_ID, "offers": [o], "new_offer_ids": ids},
        ctx(RUN2),  # type: ignore[arg-type]
    )
    assert ids == [] and update["normalised"] == {} and not chat.calls and not backing.valuations
