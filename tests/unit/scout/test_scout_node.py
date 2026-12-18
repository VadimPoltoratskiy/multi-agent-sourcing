"""Scout node (T7), called directly with FakeFeedsClient, FakeChat and make_ctx."""

import dataclasses
import inspect
import logging
import subprocess
import sys
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat, FakeFeedsClient
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import offer_id
from relay_sourcing.graph.deps import ScoutDeps
from relay_sourcing.graph.nodes.scout import make_scout
from relay_sourcing.ports import ChatModel, FeedsClient

from ._scripted import (
    HOST,
    NOW,
    RUN,
    SRC_ID,
    allowance,
    extraction,
    item,
    listing,
    make_ctx,
    scout_policy,
    source,
)

STATE: Any = {"run_id": RUN, "source": SRC_ID}


def rig(
    *items: m.FeedItem,
    outputs: list[Any] | None = None,
    policy: m.ScoutPolicy | None = None,
    chat: FakeChat | None = None,
    feeds: FakeFeedsClient | None = None,
) -> tuple[Any, FakeChat, FakeFeedsClient, m.ScoutPolicy]:
    chat = chat or FakeChat(mode="scripted")
    if outputs is not None:
        chat.script("small", m.ScoutExtraction, outputs)
    feeds = feeds or FakeFeedsClient({SRC_ID: listing(*items)})
    policy = policy or scout_policy()
    return make_scout(ScoutDeps(feeds, chat), policy), chat, feeds, policy


async def run(node: Any, *, ctx: Any = None, state: Any = STATE) -> dict[str, Any]:
    update: dict[str, Any] = await node(state, ctx or make_ctx())
    return update


def reasons(update: dict[str, Any]) -> list[str]:
    return [d.reason for d in update.get("dropped", [])]


async def test_ac03_scout_emits_only_valid_offers() -> None:
    node, chat, _, _ = rig(
        item("a", "TV", "New TV for $199.00"),
        item("b", "Phone", "Used phone $99.00"),
        outputs=[extraction("199.00"), extraction("99.00", condition="used")],
    )
    update = await run(node)
    assert [o.price for o in update["offers"]] == [Decimal("199.00"), Decimal("99.00")]
    for offer in update["offers"]:
        assert m.Offer.model_validate(offer.model_dump()) == offer
    assert update["usage"].models == {"fake/small": 2} and len(chat.calls) == 2


async def test_ac03_invalid_output_dropped_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    bad = {"offer": {"title": "x", "surprise": 1}}
    node, chat, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[bad, bad])
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["schema_invalid"]
    assert len(chat.calls) == 2
    assert any("reason=schema_invalid" in r.getMessage() for r in caplog.records)


async def test_ac03_scout_uses_only_feeds_tools() -> None:
    feeds = FakeFeedsClient({SRC_ID: listing(item("a", "TV", "TV $5.00"))})
    node, _, _, _ = rig(outputs=[extraction("5.00")], feeds=feeds)
    await run(node)
    assert {call[0] for call in feeds.calls} <= {"list_items", "fetch_page", "read_pricelist"}


async def test_ac04_discount_only_not_emitted() -> None:
    node, _, _, _ = rig(item("a", "Laptop", "Save $50 off today"), outputs=[extraction("50.00")])
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["price_discount_only"]


async def test_ac04_unclear_price_not_emitted() -> None:
    node, _, _, _ = rig(item("a", "Vacuum", "From $199 and up"), outputs=[extraction("199.00")])
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["price_unclear"]


def test_s01_ac2_scout_deps_are_feeds_and_chat_only() -> None:
    fields = {f.name: f.type for f in dataclasses.fields(ScoutDeps)}
    assert list(fields) == ["feeds", "chat"]
    assert fields["feeds"] is FeedsClient and fields["chat"] is ChatModel
    for name, field in m.ScoutPolicy.model_fields.items():
        assert field.annotation is not None
        assert not inspect.isclass(field.annotation) or not getattr(
            field.annotation, "_is_protocol", False
        ), name
    assert set(m.ScoutPolicy.model_fields) == {
        "sources",
        "min_price",
        "max_unit_price",
        "max_quantity",
        "max_items",
        "max_fetches",
        "max_tokens",
    }


async def test_s01_ac2_no_chat_call_carries_tools() -> None:
    params = set(inspect.signature(ChatModel.complete_structured).parameters)
    assert not params & {"tools", "tool_choice", "functions"}
    node, chat, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[extraction("5.00")])
    await run(node)
    assert chat.calls and all(
        not set(call.kwargs) & {"tools", "tool_choice", "functions"} for call in chat.calls
    )


async def test_s01_ac8_item_cap() -> None:
    items = [item(f"i{n}", f"T{n}", f"Item $5.00 number {n}") for n in range(200)]
    node, chat, _, _ = rig(*items, outputs=[extraction("5.00")] * 60)
    update = await run(node)
    assert len(chat.calls) == 50 and len(update["offers"]) == 50
    capped = rig(
        *items[:10], outputs=[extraction("5.00")] * 10, policy=scout_policy(max_items=100)
    )[0]
    state_budget = {**STATE, "budget": _budget(max_items_per_run=3)}
    update = await run(capped, state=state_budget)
    assert len(update["offers"]) == 3


def _budget(**kw: Any) -> m.Budget:
    values: dict[str, Any] = {
        "max_tokens": 1_000_000,
        "max_cost_usd": Decimal("100"),
        "max_steps": 100,
        "started_at": NOW,
        "deadline_at": NOW.replace(year=2027),
        "max_items_per_run": 100,
        "max_fetches_per_run": 100,
    }
    values.update(kw)
    return m.Budget(**values)


async def test_s01_ac8_fetch_cap() -> None:
    items = [item(f"i{n}", f"T{n}", f"Item $5.00 number {n}") for n in range(30)]
    feeds = FakeFeedsClient({SRC_ID: listing(*items)})
    policy = scout_policy(source(fetch_pages=True), max_fetches=20)
    node, _, _, _ = rig(outputs=[extraction("5.00")] * 30, policy=policy, feeds=feeds)
    update = await run(node)
    pages = [c for c in feeds.calls if c[0] == "fetch_page"]
    assert len(pages) == 20 and len(update["offers"]) == 30
    assert [c[2] for c in pages] == [i.url for i in items[:20]]


async def test_s01_ac14_extra_offers_dropped() -> None:
    node, _, _, _ = rig(
        item("a", "TV", "TV $5.00"),
        outputs=[{"offer": [extraction()["offer"], extraction()["offer"]]}],
    )
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["extra_offers"]
    single = rig(item("a", "TV", "TV $10.00"), outputs=[{"offer": [extraction("10.00")["offer"]]}])[
        0
    ]
    assert len((await run(single))["offers"]) == 1


async def test_s01_ac15_original_url_kept() -> None:
    url = f"https://{HOST}/items/a.html?utm_source=x&ref=7"
    node, _, _, _ = rig(item("a", "TV", "TV $5.00", url=url), outputs=[extraction("5.00")])
    (offer,) = (await run(node))["offers"]
    assert offer.url == url and offer.source == SRC_ID
    assert offer.offer_id == offer_id(SRC_ID, url, Decimal("5.00"), 1)


async def test_s01_ac15_tracking_variant_same_id() -> None:
    base = f"https://{HOST}/items/a.html"
    ids = []
    for url in (base, base + "?utm_source=mail&utm_medium=x", base + "?fbclid=abc"):
        node, _, _, _ = rig(item("a", "TV", "TV $5.00", url=url), outputs=[extraction("5.00")])
        ids.append((await run(node))["offers"][0].offer_id)
    assert len(set(ids)) == 1


async def test_s01_ac15_model_url_rejected() -> None:
    forged = extraction("5.00", url="https://evil.example/x")
    node, _, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[forged, forged])
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["schema_invalid"]
    forged_id = extraction("5.00", offer_id="a" * 64)
    node2, _, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[forged_id, forged_id])
    assert reasons(await run(node2)) == ["schema_invalid"]


def test_s01_ac15_offer_id_stable_across_processes() -> None:
    code = (
        "from decimal import Decimal;from relay_sourcing.domain.ids import offer_id;"
        "print(offer_id('feed:demo-deals','https://x.test/a?utm_source=q',Decimal('5.00'),3))"
    )
    outputs = set()
    for seed in ("1", "2"):
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(proc.stdout.strip())
    assert len(outputs) == 1 and len(next(iter(outputs))) == 64


async def test_s01_ac16_price_not_grounded_dropped() -> None:
    node, _, _, _ = rig(item("a", "TV", "TV for $499.00"), outputs=[extraction("599.00")])
    assert reasons(await run(node)) == ["price_not_grounded"]


async def test_s01_ac16_lot_price_grounded() -> None:
    node, _, _, _ = rig(
        item("a", "Lot", "10 units for $500"), outputs=[extraction("50.00", quantity=10)]
    )
    (offer,) = (await run(node))["offers"]
    assert offer.price == Decimal("50.00") and offer.quantity == 10


async def test_s01_ac16_price_range_unclear() -> None:
    node, _, _, _ = rig(item("a", "Vac", "Prices from $199"), outputs=[extraction("199.00")])
    assert reasons(await run(node)) == ["price_unclear"]


async def test_s01_ac16_node_quantity_without_phrase_dropped() -> None:
    node, _, _, _ = rig(
        item("a", "55-inch TV", "55-inch TV $500"), outputs=[extraction("50.00", quantity=10)]
    )
    update = await run(node)
    assert update["offers"] == [] and reasons(update) == ["price_not_grounded"]


@pytest.mark.parametrize(
    ("overrides", "price", "reason"),
    [
        ({}, "20000.01", "price_out_of_bounds"),
        ({}, "-5.00", "price_out_of_bounds"),
        ({"quantity": 0}, "5.00", "quantity_out_of_bounds"),
        ({"quantity": -3}, "5.00", "quantity_out_of_bounds"),
        ({"shipping": "-0.01"}, "5.00", "shipping_out_of_bounds"),
        ({"shipping": "20000.01"}, "5.00", "shipping_out_of_bounds"),
    ],
)
async def test_s01_ac17_bounds_drop_reasons(
    overrides: dict[str, Any], price: str, reason: str
) -> None:
    node, chat, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[extraction(price, **overrides)])
    update = await run(node)
    assert reasons(update) == [reason] and len(chat.calls) == 1


async def test_s01_ac17_negative_price_and_shipping_not_schema_invalid() -> None:
    for overrides, price, reason in (
        ({}, "-5.00", "price_out_of_bounds"),
        ({"shipping": "-0.01"}, "5.00", "shipping_out_of_bounds"),
    ):
        node, chat, _, _ = rig(
            item("a", "TV", "TV $5.00"), outputs=[extraction(price, **overrides)]
        )
        update = await run(node)
        assert reasons(update) == [reason] and "schema_invalid" not in reasons(update)
        assert len(chat.calls) == 1


async def test_s01_ac18_currency_condition_expiry_drops() -> None:
    cases = [
        (extraction("5.00", currency="EUR"), "currency_unsupported", None),
        (
            extraction("5.00", condition="unknown"),
            "condition_unclear",
            source(fetch_pages=False, default_condition=None),
        ),
        (extraction("5.00", expires_at="2026-12-17T08:59:59Z"), "expired", None),
        (extraction("5.00", expires_at="soon"), "schema_invalid", None),
    ]
    for output, reason, src in cases:
        node, _, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[output], policy=scout_policy(src))
        assert reasons(await run(node)) == [reason]
    node, _, _, _ = rig(
        item("a", "TV", "TV $5.00"), outputs=[extraction("5.00", condition="unknown")]
    )
    (offer,) = (await run(node))["offers"]
    assert offer.condition == "new"


async def test_s01_ac19_retry_once_then_drop() -> None:
    node, chat, _, _ = rig(
        item("a", "TV", "TV $5.00"),
        outputs=[m.ModelOutputInvalid("ScoutExtraction", 1), m.ModelTimeout()],
    )
    update = await run(node)
    assert reasons(update) == ["model_error"] and len(chat.calls) == 2
    assert (
        chat.calls[0].system == chat.calls[1].system
        and chat.calls[0].content == chat.calls[1].content
    )
    ok, chat2, _, _ = rig(
        item("a", "TV", "TV $5.00"), outputs=[m.ModelTimeout(), extraction("5.00")]
    )
    assert len((await run(ok))["offers"]) == 1 and len(chat2.calls) == 2


async def test_s01_ac19_other_items_continue() -> None:
    node, chat, _, _ = rig(
        item("a", "A", "A $5.00"),
        item("b", "B", "B $6.00"),
        item("c", "C", "C $7.00"),
        outputs=[
            extraction("5.00"),
            m.ModelTimeout(),
            m.ModelUnavailable("down"),
            extraction("7.00"),
        ],
    )
    update = await run(node)
    assert [o.price for o in update["offers"]] == [Decimal("5.00"), Decimal("7.00")]
    assert reasons(update) == ["model_error"] and len(chat.calls) == 4
    dropped = update["dropped"][0]
    assert dropped.item_ref == item("b").item_ref


async def test_s01_ac20_allowance_refusal_stops_extraction() -> None:
    chat = FakeChat(mode="scripted", cost_per_call=Decimal("1.00"))
    items = [item(f"i{n}", f"T{n}", f"Item $5.00 {n}") for n in range(5)]
    node, chat, _, _ = rig(*items, outputs=[extraction("5.00")] * 5, chat=chat)
    ctx = make_ctx(allowance(tokens=1_000_000, cost="2.50"))
    update = await run(node, ctx=ctx)
    assert len(chat.calls) == 2 and len(update["offers"]) == 2
    assert reasons(update) == ["allowance_exhausted"] * 3
    assert update["usage"].refused is not None


async def test_s01_ac20_refusal_reported_in_state_usage() -> None:
    chat = FakeChat(mode="scripted", cost_per_call=Decimal("1.00"))
    node, _, _, _ = rig(item("a", "T", "T $5.00"), outputs=[extraction("5.00")], chat=chat)
    update = await run(node, ctx=make_ctx(allowance(cost="0.50")))
    assert update["offers"] == [] and update["usage"].refused == "cost"
    assert reasons(update) == ["allowance_exhausted"]


@pytest.mark.parametrize("code", ["fetch_failed", "rate_limited", "too_large", "parse_failed"])
async def test_s01_ac21_list_failure_sets_source_unavailable(code: str) -> None:
    feeds = FakeFeedsClient({SRC_ID: m.FeedError(error=code)})  # type: ignore[arg-type]
    node, chat, _, _ = rig(feeds=feeds)
    update = await run(node)
    assert update == {"offers": [], "stop_reason": "source_unavailable"} and not chat.calls


async def test_s01_ac22_empty_feed_no_model_call() -> None:
    node, chat, _, _ = rig()
    update = await run(node)
    assert update["offers"] == [] and "stop_reason" not in update and not chat.calls


async def test_s01_ac23_drop_record_fields() -> None:
    node, _, _, _ = rig(item("a", "TV", "TV"), outputs=[{"offer": None}])
    (drop,) = (await run(node))["dropped"]
    assert drop.run_id == RUN and drop.source == SRC_ID and drop.stage == "scout"
    assert drop.item_ref == item("a").item_ref and drop.offer_id is None
    assert drop.reason == "no_offer" and len(drop.detail) <= 200 and drop.dropped_at == NOW


async def test_s01_ac23_no_item_text_in_drop_or_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    marker = "ZXQ-PLANTED-MARKER-9917"
    node, _, _, _ = rig(
        item("a", f"{marker} deal", f"{marker} text $5.00"),
        item("b", f"{marker} b", f"{marker} nothing"),
        outputs=[extraction("999.00", title=marker), {"offer": None}],
    )
    update = await run(node)
    assert len(update["dropped"]) == 2
    assert all(
        marker not in d.detail and marker not in d.model_dump_json() for d in update["dropped"]
    )
    assert all(marker not in record.getMessage() for record in caplog.records)
    assert any(r.getMessage().startswith("scout.summary") for r in caplog.records)


async def test_s01_ac36_lot_shipping_per_unit() -> None:
    node, _, _, _ = rig(
        item("a", "Lot", "10 units for $800. $40 shipping for the lot of 10."),
        outputs=[extraction("80.00", quantity=10, shipping="4.00")],
    )
    (offer,) = (await run(node))["offers"]
    assert offer.shipping == Decimal("4.00")
    free = rig(
        item("a", "TV", "TV $5.00. Free shipping."), outputs=[extraction("5.00", shipping="0.00")]
    )[0]
    assert (await run(free))["offers"][0].shipping == Decimal("0.00")


async def test_s01_ac36_ungrounded_shipping_null() -> None:
    node, _, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[extraction("5.00", shipping="0.00")])
    (offer,) = (await run(node))["offers"]
    assert offer.shipping is None


async def test_s01_ac37_feeds_unreachable_fails_node_without_stop_reason() -> None:
    feeds = FakeFeedsClient({SRC_ID: listing(item("a", "TV", "TV $5.00"))})
    feeds.unavailable = m.FeedsUnavailable("down")
    node, chat, _, _ = rig(feeds=feeds)
    with pytest.raises(m.FeedsUnavailable):
        await run(node)
    assert not chat.calls


async def test_s01_ac30_offer_url_off_allowlist_dropped() -> None:
    bad = item("x", "Xbox", "New. $249.00", url="https://10.0.0.1/deal")
    node, chat, _, _ = rig(bad, outputs=[extraction("249.00")])
    update = await run(node)
    assert update["offers"] == []
    (drop,) = update["dropped"]
    assert drop.reason == "fetch_refused" and drop.detail == "url_refused"
    assert not chat.calls  # nothing is spent on an item the policy will refuse


async def test_s01_ac30_fetch_refused_detail_combines_codes() -> None:
    feeds = FakeFeedsClient({SRC_ID: listing(item("a", "TV", "no price here"))})
    feeds.pages = {}
    node, _, _, _ = rig(
        outputs=[{"offer": None}], policy=scout_policy(source(fetch_pages=True)), feeds=feeds
    )
    # the fake serves the listed page: no fetch error, plain no_offer
    assert reasons(await run(node)) == ["no_offer"]

    class RefusingFeeds(FakeFeedsClient):
        async def fetch_page(self, source: str, url: str) -> Any:
            return m.FeedError(error="robots_disallowed")

    refusing = RefusingFeeds({SRC_ID: listing(item("a", "TV", "no price here"))})
    node2, _, _, _ = rig(
        outputs=[{"offer": None}], policy=scout_policy(source(fetch_pages=True)), feeds=refusing
    )
    (drop,) = (await run(node2))["dropped"]
    assert drop.reason == "fetch_refused" and drop.detail == "robots_disallowed; no_offer"
    ok_feeds = RefusingFeeds({SRC_ID: listing(item("a", "TV", "TV $5.00"))})
    node3, _, _, _ = rig(
        outputs=[extraction("5.00")], policy=scout_policy(source(fetch_pages=True)), feeds=ok_feeds
    )
    assert len((await run(node3))["offers"]) == 1  # list text alone is enough


async def test_s01_ac15_model_text_sanitised() -> None:
    dirty = extraction("5.00", title="Ti‮tle​", description="de\u0085sc⁦")
    node, _, _, _ = rig(item("a", "TV", "TV $5.00"), outputs=[dirty])
    (offer,) = (await run(node))["offers"]
    assert offer.title == "Title" and offer.description == "desc"
