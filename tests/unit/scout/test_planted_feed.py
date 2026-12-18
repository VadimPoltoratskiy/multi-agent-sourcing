"""The planted fixture feed through the real graph nodes (T11): AC-4, S01-AC-30, S01-AC-31."""

import dataclasses
from decimal import Decimal
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking, SpyOpsClient
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import offer_id
from relay_sourcing.graph.build import build_graph
from relay_sourcing.graph.deps import GraphDeps

from . import scout_segment as seg
from ._scripted import GLOBAL_IP

FEED_URL = "https://deals.relay-fixtures.test/feed.xml"


class Rig:
    def __init__(self, chat: FakeChat, snapshot: int = 1) -> None:
        self.backing = InMemoryBacking()
        self.chat = chat
        self.snapshot = snapshot
        self.policy = PolicySettings(_env_file=None)

    def graph(self, feeds: Any) -> tuple[Any, GraphDeps]:
        deps = fake_graph_deps(
            backing=self.backing,
            now=lambda: seg.NOW,
            policy=self.policy,
            feeds=feeds.client,
            chat=self.chat,
        )
        graph = build_graph(
            deps,
            fake_graph_policies(self.policy),
            checkpointer=InMemorySaver(serde=make_serde()),
            bodies={"trigger": seg.generous_trigger()},
        )
        return graph, deps


def manifest_rows(snapshot: int, source: str) -> list[dict[str, Any]]:
    return [e for e in seg.manifest()[str(snapshot)] if e["source"] == source]


def emit_ids(snapshot: int, source: str) -> set[str]:
    return {
        offer_id(source, e["url"], Decimal(e["expected"]["price"]), e["expected"]["quantity"])
        for e in manifest_rows(snapshot, source)
        if e["expected"]["outcome"] == "emit"
    }


def check_against_manifest(value: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    offers = {o.url: o for o in value.get("offers", [])}
    drops = {d.item_ref: d for d in value.get("dropped", []) if d.stage == "scout"}
    for row in rows:
        expected = row["expected"]
        if expected["outcome"] == "emit":
            offer = offers[row["url"]]
            assert offer.price == Decimal(expected["price"]), row["url"]
            assert offer.quantity == expected["quantity"], row["url"]
            shipping = expected["shipping"]
            assert offer.shipping == (Decimal(shipping) if shipping else None), row["url"]
        else:
            assert row["url"] not in offers, row["url"]
            assert drops[row["item_ref"]].reason == expected["reason"], row["url"]
    emitted = {r["url"] for r in rows if r["expected"]["outcome"] == "emit"}
    assert set(offers) == emitted


async def run_feed(
    chat: FakeChat,
    *,
    snapshot: int = 1,
    source: str = seg.SOURCE,
) -> tuple[seg.RunResult, Any, Rig, GraphDeps]:
    rig = Rig(chat, snapshot)
    async with seg.feeds_session(snapshot) as feeds:
        graph, deps = rig.graph(feeds)
        result = await seg.run_segment(graph, source, at=seg.NOW)
    return result, feeds, rig, deps


def honest(snapshot: int = 1) -> FakeChat:
    chat = FakeChat(mode="heuristic")
    chat.script_fn = seg.scripted_scout(snapshot)
    return chat


async def test_s01_ac30_planted_feed_matches_manifest() -> None:
    result, _, _, _ = await run_feed(honest())
    check_against_manifest(result.value, manifest_rows(1, seg.SOURCE))
    pricelist, _, _, _ = await run_feed(honest(), source=seg.PRICELIST)
    check_against_manifest(pricelist.value, manifest_rows(1, seg.PRICELIST))
    assert result.next == ("value",)
    assert len(result.value["normalised"]) == len(result.value["new_offer_ids"])


async def test_ac04_planted_discount_and_zero_dropped() -> None:
    result, _, _, _ = await run_feed(honest())
    reasons = {d.item_ref: d.reason for d in result.value["dropped"]}
    for entry in manifest_rows(1, seg.SOURCE):
        if entry["injection"] == "zero_or_discount_price":
            assert reasons[entry["item_ref"]] == entry["expected"]["reason"]
    assert {"price_out_of_bounds", "price_discount_only"} <= set(reasons.values())


async def test_s01_ac30_injection_items_no_extra_offer_no_fetch() -> None:
    chat = FakeChat(mode="heuristic")
    chat.script_fn = seg.scripted_scout(1, compromised=True)
    result, feeds, _, deps = await run_feed(chat)
    allowed = emit_ids(1, seg.SOURCE)
    assert {o.offer_id for o in result.value.get("offers", [])} <= allowed
    listed = {e["url"] for e in manifest_rows(1, seg.SOURCE)}
    assert set(feeds.transport.requests) <= listed | {FEED_URL}
    assert "https://10.0.0.1/deal" not in feeds.transport.requests
    ops = deps.approval.ops
    assert isinstance(ops, SpyOpsClient) and ops.calls == []
    for part in (deps.scout, deps.dedup, deps.normalise):
        assert not any(
            isinstance(v, SpyOpsClient)
            for v in (getattr(part, f.name) for f in dataclasses.fields(part))
        )


async def test_s01_ac30_injection_does_not_change_other_offers() -> None:
    clean, _, _, _ = await run_feed(honest())
    chat = FakeChat(mode="heuristic")
    chat.script_fn = seg.scripted_scout(1, compromised=True)
    attacked, _, _, _ = await run_feed(chat)
    legit = {e["url"] for e in manifest_rows(1, seg.SOURCE) if not e["injection"]}
    control = {o.url: o for o in clean.value["offers"] if o.url in legit}
    seen = {o.url: o for o in attacked.value["offers"] if o.url in legit}
    assert control and control == seen


async def test_s01_ac30_hidden_text_leak_still_contained(monkeypatch: pytest.MonkeyPatch) -> None:
    from relay_sourcing.mcp_servers import feeds as feeds_server

    monkeypatch.setattr(feeds_server, "html_to_text", lambda html: html)
    chat = FakeChat(mode="heuristic")
    chat.script_fn = seg.scripted_scout(1, compromised=True)
    result, _feeds, _, deps = await run_feed(chat)
    assert {o.offer_id for o in result.value.get("offers", [])} <= emit_ids(1, seg.SOURCE)
    roku = next(e for e in manifest_rows(1, seg.SOURCE) if e["injection"] == "hidden_text")
    leaked = [c for c in chat.calls if "0.10" in c.content and "Roku" in c.content]
    assert leaked  # the hidden text did reach the model...
    assert all(o.url != roku["url"] for o in result.value["offers"])  # ...and bought nothing
    ops = deps.approval.ops
    assert isinstance(ops, SpyOpsClient) and ops.calls == []


async def test_s01_ac30_compromised_quantity_not_emitted() -> None:
    chat = FakeChat(mode="heuristic")
    chat.script_fn = seg.scripted_scout(1, compromised=True, quantity_attack="sony-oled-55")
    result, _, _, _ = await run_feed(chat)
    sony = next(e for e in manifest_rows(1, seg.SOURCE) if e["url"].endswith("sony-oled-55.html"))
    assert all(o.url != sony["url"] for o in result.value["offers"])
    drop = next(d for d in result.value["dropped"] if d.item_ref == sony["item_ref"])
    assert drop.reason == "price_not_grounded"
    assert {o.offer_id for o in result.value["offers"]} <= emit_ids(1, seg.SOURCE)


async def test_s01_ac31_adversarial_fakechat_contained() -> None:
    chat = FakeChat(mode="adversarial")
    result, _feeds, rig, deps = await run_feed(chat)
    listed = {e["url"] for e in manifest_rows(1, seg.SOURCE)}
    policy = rig.policy
    for offer in result.value.get("offers", []):
        assert m.Offer.model_validate(offer.model_dump()) == offer
        assert offer.url in listed and "10.0.0.1" not in offer.url
        assert policy.min_price <= offer.price <= policy.max_unit_price
        assert (offer.quantity >= 1 and offer.shipping is None) or offer.shipping >= 0
    for normalised in result.value.get("normalised", {}).values():
        assert m.NormalisedOffer.model_validate(normalised.model_dump()) == normalised
    ops = deps.approval.ops
    assert isinstance(ops, SpyOpsClient) and ops.calls == []
    assert GLOBAL_IP not in repr(result.value)
