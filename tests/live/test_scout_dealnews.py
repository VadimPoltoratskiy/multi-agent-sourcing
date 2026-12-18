"""One live DealNews RSS run through the guarded fetcher (T13, S01-AC-32).

Run only on explicit user request: `uv run pytest -q -m live tests/live/test_scout_dealnews.py`.
It makes real network requests (robots.txt, the RSS feed, and a model call when configured).
"""

import logging
import time
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking, InMemoryOfferStore
from relay_sourcing.adapters.fetch import (
    GuardedFetcher,
    PinnedHttpTransport,
    RateLimiter,
    RobotsCache,
    SystemResolver,
    TransportResponse,
)
from relay_sourcing.adapters.mcp_feeds import McpFeedsClient
from relay_sourcing.bootstrap.common import build_chat
from relay_sourcing.config import PolicySettings, load_sources
from relay_sourcing.domain import models as m
from relay_sourcing.graph.deps import DedupDeps, ScoutDeps
from relay_sourcing.graph.nodes.dedup import make_dedup
from relay_sourcing.graph.nodes.scout import make_scout
from relay_sourcing.graph.state import NodeContext
from relay_sourcing.mcp_servers.feeds import FeedsServerDeps, build_server

pytestmark = pytest.mark.live

SOURCE = "feed:dealnews-electronics"
REPO = Path(__file__).resolve().parents[2]


class TimedTransport(PinnedHttpTransport):
    """The real pinned transport, recording when each request starts."""

    def __init__(self) -> None:
        super().__init__()
        self.starts: list[float] = []

    async def get(self, url: str, **kwargs: Any) -> TransportResponse:
        self.starts.append(time.monotonic())
        return await super().get(url, **kwargs)


async def test_s01_ac32_live_real_feed_run(
    live_policy: PolicySettings, request: pytest.FixtureRequest, record_property: Any
) -> None:
    sources = load_sources(REPO / "config" / "sources.yaml")
    sources[SOURCE] = sources[SOURCE].model_copy(update={"enabled": True})
    config = sources[SOURCE]
    transport = TimedTransport()
    fetcher = GuardedFetcher(
        lambda _source: transport,
        SystemResolver(),
        max_bytes=live_policy.fetch_max_bytes,
        timeout_s=live_policy.fetch_timeout_s,
        robots=RobotsCache(lambda: datetime.now(UTC)),
        rate_limiter=RateLimiter(),
    )
    deps = FeedsServerDeps(
        sources=sources,
        fetcher=fetcher,
        page_char_cap=live_policy.page_char_cap,
        max_items_per_run=live_policy.max_items_per_run,
        logger=logging.getLogger("relay_sourcing.feeds"),
    )
    chat: Any = FakeChat(mode="heuristic")
    if live_policy.model_provider == "litellm":
        chat = build_chat(request.getfixturevalue("live_worker_settings"), live_policy)
    now = datetime.now(UTC)
    run_id = f"run:{SOURCE}:{now.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}"
    async with AsyncExitStack() as stack:
        session = await stack.enter_async_context(Client(build_server(deps)))
        feeds = McpFeedsClient(session)
        listing = await feeds.list_items(SOURCE)
        # no SEC-NET or robots.txt refusal for the feed URL
        assert isinstance(listing, m.FeedListing), listing
        assert len(transport.starts) >= 2  # robots.txt, then the feed
        assert min(b - a for a, b in zip(transport.starts, transport.starts[1:], strict=False)) >= (
            float(config.min_interval_s) - 0.05
        )
        record_property("dealnews_price_present", any("price:" in i.text for i in listing.items))
        node = make_scout(
            ScoutDeps(feeds, chat),
            m.ScoutPolicy(
                sources=sources,
                min_price=live_policy.min_price,
                max_unit_price=live_policy.max_unit_price,
                max_quantity=live_policy.max_quantity,
                max_items=min(live_policy.max_items_per_run, 10),
                max_fetches=0,
                max_tokens=live_policy.scout_max_tokens,
            ),
        )
        ctx = NodeContext(
            run_id=run_id,
            source=SOURCE,
            node="scout",
            attempt=1,
            allowance=m.Allowance(
                run_id=run_id,
                node="scout",
                remaining_tokens=200_000,
                remaining_cost_usd=Decimal("1.00"),
            ),
            now=now,
        )
        update = await node({"run_id": run_id, "source": SOURCE}, ctx)  # type: ignore[arg-type]
        assert update.get("stop_reason") is None
        links = {item.url for item in listing.items}
        for offer in update["offers"]:
            assert m.Offer.model_validate(offer.model_dump()) == offer
            assert offer.url in links  # byte for byte the feed link
        store = InMemoryOfferStore(InMemoryBacking())
        dedup = make_dedup(DedupDeps(store))
        first = await dedup({**update, "run_id": run_id, "source": SOURCE}, ctx)  # type: ignore[typeddict-item]
        assert len(first["new_offer_ids"]) == len({o.offer_id for o in update["offers"]})
