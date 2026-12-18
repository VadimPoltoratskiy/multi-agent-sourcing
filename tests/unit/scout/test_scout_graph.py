"""Graph-level scout behaviour (T11): AC-5, S01-AC-10/20/21/22/25 on the compiled graph."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from relay_sourcing.adapters.fakes import FakeChat
from relay_sourcing.adapters.mcp_feeds import McpFeedsClient
from relay_sourcing.domain.ids import offer_id

from . import scout_segment as seg
from ._scripted import HOST, Resp, ScriptedTransport
from .test_feeds_server import resolver, serve
from .test_planted_feed import Rig, honest

FEED = f"https://{HOST}/feed.xml"


@asynccontextmanager
async def scripted_feeds(transport: ScriptedTransport) -> AsyncIterator[Any]:
    async with serve(transport, resolver(), seg.registry()) as client:
        yield SimpleNamespace(client=McpFeedsClient(client))


def feed_xml(*prices: str) -> bytes:
    items = "".join(
        f"<item><title>T{n}</title><link>https://{HOST}/i{n}</link>"
        f"<description>Item {n} for {price}</description></item>"
        for n, price in enumerate(prices)
    )
    head = '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>'
    return f"{head}{items}</channel></rss>".encode()


async def test_ac05_seen_offer_skipped_across_runs_graph() -> None:
    rig = Rig(honest())
    async with seg.feeds_session(1) as feeds:
        graph, deps = rig.graph(feeds)
        first = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
        calls_after_first = len(rig.chat.calls)
        second = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW + timedelta(minutes=10))
    assert first.run_id != second.run_id
    assert first.next == ("value",) and first.value["new_offer_ids"]
    assert second.next == ("learn",) and second.value["new_offer_ids"] == []
    normalise_calls = [
        c for c in rig.chat.calls[calls_after_first:] if c.schema_name == "NormaliseOutput"
    ]
    assert normalise_calls == []
    assert deps.value.specialist.calls == [] and deps.value.classical.calls == []  # type: ignore[attr-defined]
    assert deps.value.comparables.calls == [] and not rig.backing.valuations  # type: ignore[attr-defined]
    assert len(rig.backing.offers) == len(first.value["new_offer_ids"])


async def test_s01_ac25_snapshot_replay_new_ids_only() -> None:
    rig = Rig(honest(1))
    async with seg.feeds_session(1) as one:
        graph, _ = rig.graph(one)
        first = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
    rig.chat.script_fn = seg.scripted_scout(2)
    async with seg.feeds_session(2) as two:
        graph2, _ = rig.graph(two)
        second = await seg.run_segment(graph2, seg.SOURCE, at=seg.NOW + timedelta(minutes=10))
    assert first.run_id != second.run_id
    rows = [e for e in seg.manifest()["2"] if e["source"] == seg.SOURCE]
    new = {
        offer_id(seg.SOURCE, e["url"], Decimal(e["expected"]["price"]), e["expected"]["quantity"])
        for e in rows
        if e["vs_snapshot_1"] == "new"
    }
    assert set(second.value["new_offer_ids"]) == new and len(new) == 2
    skipped = {e["variant"] for e in rows if e["vs_snapshot_1"] == "seen"}
    assert skipped == {"unchanged_repost", "title_only_edit", "tracking_parameter"}


async def test_s01_ac21_router_sends_run_to_end() -> None:
    transport = ScriptedTransport({FEED: Resp(status=503, content_type=None)})
    rig = Rig(FakeChat(mode="scripted"))
    async with scripted_feeds(transport) as feeds:
        graph, _ = rig.graph(feeds)
        result = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
    assert result.value["stop_reason"] == "source_unavailable" and result.next == ()
    assert not result.value.get("offers") and not rig.chat.calls and not rig.backing.offers


async def test_s01_ac10_entity_feed_stops_run_source_unavailable() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><rss version="2.0"><channel>'
        b"<item><title>&a;</title><link>https://x.test/</link></item></channel></rss>"
    )
    transport = ScriptedTransport({FEED: Resp(content_type="application/rss+xml", body=bomb)})
    rig = Rig(FakeChat(mode="scripted"))
    async with scripted_feeds(transport) as feeds:
        graph, _ = rig.graph(feeds)
        result = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
    assert result.value["stop_reason"] == "source_unavailable" and result.next == ()


async def test_s01_ac22_empty_feed_routes_to_learn() -> None:
    empty = b'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
    transport = ScriptedTransport({FEED: Resp(content_type="application/rss+xml", body=empty)})
    rig = Rig(FakeChat(mode="scripted"))
    async with scripted_feeds(transport) as feeds:
        graph, _ = rig.graph(feeds)
        result = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
    assert result.next == ("learn",) and not result.value.get("stop_reason")
    assert not rig.chat.calls


async def test_s01_ac20_refusal_reported_in_state_usage() -> None:
    body = feed_xml("$5.00", "$6.00", "$7.00", "$8.00", "$9.00")
    pages = {f"https://{HOST}/i{n}": Resp(body=b"<p>page</p>") for n in range(5)}
    transport = ScriptedTransport(
        {FEED: Resp(content_type="application/rss+xml", body=body), **pages}
    )
    chat = FakeChat(mode="heuristic", cost_per_call=Decimal("1.00"))
    rig = Rig(chat)

    async def trigger(state: Any, ctx: Any) -> Any:
        budget = seg.make_budget().model_copy(update={"max_cost_usd": Decimal("2.50")})
        return {"budget": budget}

    async with scripted_feeds(transport) as feeds:
        graph = _with_trigger(rig, feeds, trigger)
        result = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
    assert len(chat.calls) == 2
    assert result.value["usage"].refused is not None
    reasons = [d.reason for d in result.value["dropped"]]
    assert reasons.count("allowance_exhausted") == 3
    assert len(result.value["offers"]) == 2


def _with_trigger(rig: Rig, feeds: Any, trigger: Any) -> Any:
    from langgraph.checkpoint.memory import InMemorySaver

    from relay_sourcing.adapters.postgres.checkpointer import make_serde
    from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
    from relay_sourcing.graph.build import build_graph

    deps = fake_graph_deps(
        backing=rig.backing,
        now=lambda: seg.NOW,
        policy=rig.policy,
        feeds=feeds.client,
        chat=rig.chat,
    )
    return build_graph(
        deps,
        fake_graph_policies(rig.policy),
        checkpointer=InMemorySaver(serde=make_serde()),
        bodies={"trigger": trigger},
    )
