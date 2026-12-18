"""Scout wiring (T10): S01-AC-2, S01-AC-9, SEC-SECRET."""

import dataclasses
import json
import socket
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking, InMemoryOfferStore
from relay_sourcing.adapters.mcp_feeds import McpFeedsClient
from relay_sourcing.bootstrap.common import WireContext
from relay_sourcing.bootstrap.wire_scout import open_fixture_feeds, provide
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings, load_sources
from relay_sourcing.domain import models as m
from relay_sourcing.graph.nodes.scout import make_scout
from relay_sourcing.ports import ChatModel, FeedsClient, OfferStore

from ._scripted import GLOBAL_IP, NOW, RUN, make_ctx
from .test_feeds_server import fixtures_client

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "fixtures" / "feeds"


def context(
    settings: Any,
    policy: PolicySettings,
    *,
    mode: str = "demo",
    stack: AsyncExitStack,
    spawn: Any = None,
    sources: Mapping[str, m.SourceConfig] | None = None,
) -> WireContext:
    async def no_spawn(kind: str, extra: Mapping[str, str]) -> Any:
        raise AssertionError("unexpected spawn")

    backing = InMemoryBacking()
    return WireContext(
        mode=mode,  # type: ignore[arg-type]
        settings=settings,
        policy=policy,
        now=lambda: NOW,
        seed=policy.seed,
        sources=dict(sources or load_sources(REPO / "config" / "sources.yaml")),
        categories=m.CATEGORIES,  # type: ignore[arg-type]
        chat=FakeChat(),
        offers=InMemoryOfferStore(backing),
        backing=backing,
        stack=stack,
        pools=None,
        spawn=spawn or no_spawn,
    )


@pytest.fixture
def worker(settings_factory: Callable[..., Any]) -> WorkerSettings:
    result: WorkerSettings = settings_factory(WorkerSettings)
    return result


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []

    def spy(self: Any, address: Any) -> None:
        seen.append(address)
        raise OSError("blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", spy)
    return seen


async def test_s01_ac2_wired_scout_deps_exact(
    worker: WorkerSettings, policy: PolicySettings
) -> None:
    async with AsyncExitStack() as stack:
        wiring = await provide(context(worker, policy, stack=stack))
    scout = wiring.scout
    assert [f.name for f in dataclasses.fields(scout)] == ["feeds", "chat"]
    assert isinstance(scout.feeds, McpFeedsClient) and isinstance(scout.feeds, FeedsClient)
    assert isinstance(scout.chat, ChatModel) and not isinstance(
        scout.feeds, (ChatModel, OfferStore)
    )
    reachable = [scout.feeds, scout.chat, *vars(scout.feeds).values()]
    assert not any(hasattr(obj, "post_approval_card") for obj in reachable)
    assert not any(hasattr(obj, "seen") for obj in reachable)  # no OfferStore
    assert not any(hasattr(obj, "search") for obj in reachable)  # no Comparables
    assert wiring.dedup.offers is not None and wiring.normalise.offers is wiring.dedup.offers


async def test_s01_ac9_demo_wiring_no_socket(
    worker: WorkerSettings, policy: PolicySettings, connects: list[Any]
) -> None:
    sources = load_sources(REPO / "config" / "sources.yaml")
    enabled = {
        **sources,
        "feed:dealnews-electronics": sources["feed:dealnews-electronics"].model_copy(
            update={"enabled": True}
        ),
    }
    async with AsyncExitStack() as stack:
        wiring = await provide(context(worker, policy, stack=stack, sources=enabled))
        node = make_scout(wiring.scout, wiring.scout_policy)
        update = await node(
            {"run_id": RUN, "source": "feed:demo-deals"}, make_ctx(source_id="feed:demo-deals")
        )
        assert update["offers"] and "stop_reason" not in update
        refused = await wiring.scout.feeds.list_items("feed:dealnews-electronics")
        assert refused == m.FeedError(error="fetch_failed")
    assert connects == []


async def test_s01_ac9_open_fixture_feeds_root_and_log(tmp_path: Path, connects: list[Any]) -> None:
    host = "x.relay-fixtures.test"
    (tmp_path / "snapshot-1").mkdir()
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
        f"<item><title>A</title><link>https://{host}/a</link><description>$5.00</description></item>"
        "</channel></rss>"
    )
    (tmp_path / "snapshot-1" / "feed.xml").write_text(feed)
    (tmp_path / "snapshot-1" / "a.html").write_text("<p>page $5.00</p>")
    routes = {
        "1": {
            f"https://{host}/feed.xml": {"file": "feed.xml", "content_type": "text/xml"},
            f"https://{host}/a": {"file": "a.html", "content_type": "text/html"},
        }
    }
    (tmp_path / "routes.json").write_text(json.dumps(routes))
    src = m.SourceConfig.model_validate(
        {
            "id": "feed:x-deals",
            "transport": "fixture",
            "enabled": True,
            "list_url": f"https://{host}/feed.xml",
            "allowed_hosts": [host],
            "currency": "USD",
            "schedule": {"every_s": 300},
        }
    )
    async with AsyncExitStack() as stack:
        feeds = await open_fixture_feeds(
            stack,
            sources={"feed:x-deals": src},
            root=tmp_path,
            snapshot=1,
            page_char_cap=8000,
            max_items_per_run=50,
            fetch_max_bytes=1 << 20,
            fetch_timeout_s=5,
            resolver_table={host: [GLOBAL_IP]},
        )
        listing = await feeds.client.list_items("feed:x-deals")
        assert isinstance(listing, m.FeedListing) and listing.items[0].url == f"https://{host}/a"
        page = await feeds.client.fetch_page("feed:x-deals", f"https://{host}/a")
        assert isinstance(page, m.FeedPage) and page.text == "page $5.00"
    assert feeds.transport.requests == [f"https://{host}/feed.xml", f"https://{host}/a"]
    assert connects == []


async def test_secret_worker_spawns_feeds_once_in_provide(
    worker: WorkerSettings, policy: PolicySettings
) -> None:
    calls: list[tuple[str, dict[str, str]]] = []
    async with fixtures_client() as (client, _):

        async def spawn(kind: str, extra: Mapping[str, str]) -> Any:
            calls.append((kind, dict(extra)))
            return client

        async with AsyncExitStack() as stack:
            wiring = await provide(context(worker, policy, mode="worker", stack=stack, spawn=spawn))
            assert calls == [("feeds", {})]  # spawned in provide(), in the runtime task
            first = await wiring.scout.feeds.list_items("feed:demo-deals")
            second = await wiring.scout.feeds.list_items("feed:demo-deals")
    assert isinstance(first, m.FeedListing) and isinstance(second, m.FeedListing)
    assert calls == [("feeds", {})]


async def test_s01_ac2_policies_from_policy_settings(
    settings_factory: Callable[..., Any],
) -> None:
    slack = settings_factory(SlackSettings)
    custom = settings_factory(PolicySettings, min_price=Decimal("2.00"), scout_max_tokens=500)
    async with AsyncExitStack() as stack:
        wiring = await provide(context(slack, custom, mode="decider", stack=stack))
    assert wiring.scout_policy.min_price == Decimal("2.00")
    assert wiring.scout_policy.max_tokens == 500
    assert wiring.normalise_policy.max_tokens == custom.normalise_max_tokens
