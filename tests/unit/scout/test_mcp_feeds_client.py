"""McpFeedsClient (T6): S01-AC-12, S01-AC-21, S01-AC-37 and the tool allow-list."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from relay_sourcing.adapters.fetch import GuardedFetcher
from relay_sourcing.adapters.mcp_feeds import SCOUT_TOOLS, McpFeedsClient
from relay_sourcing.domain.models import FeedError, FeedListing, FeedPage, FeedsUnavailable
from relay_sourcing.mcp_servers.feeds import FeedsServerDeps, build_server

from ._scripted import GLOBAL_IP, HOST, Resp, ScriptedResolver, ScriptedTransport, source
from .test_feeds_server import LOGGER, feed_resp, rss

FEED = f"https://{HOST}/feed.xml"
ITEM_REF = "0123456789abcdef"


def tool(name: str) -> Tool:
    return Tool(name=name, input_schema={"type": "object"})


class FakeSession:
    def __init__(
        self,
        names: tuple[str, ...] = tuple(SCOUT_TOOLS),
        answer: Callable[[str, dict[str, Any]], Awaitable[CallToolResult]] | None = None,
    ) -> None:
        self.names = names
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> ListToolsResult:
        return ListToolsResult(tools=[tool(n) for n in self.names])

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        self.calls.append((name, arguments))
        assert self.answer is not None
        return await self.answer(name, arguments)


def listing_payload(**item: Any) -> dict[str, Any]:
    base = {
        "item_ref": ITEM_REF,
        "url": f"https://{HOST}/a",
        "title": "T",
        "text": "x",
        "published_at": None,
        "truncated": False,
        "provenance": "untrusted",
    }
    base.update(item)
    return {"source": "feed:demo-deals", "items": [base], "omitted_items": 0}


def result(payload: dict[str, Any], *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[], structured_content=payload, is_error=is_error)


def answering(payload: dict[str, Any], is_error: bool = False) -> FakeSession:
    async def answer(name: str, args: dict[str, Any]) -> CallToolResult:
        return result(payload, is_error=is_error)

    return FakeSession(answer=answer)


async def test_s01_ac21_error_result_mapped_to_feed_error() -> None:
    transport = ScriptedTransport({FEED: Resp(status=429, content_type=None)})
    fetcher = GuardedFetcher(
        lambda _s: transport,
        ScriptedResolver({HOST: [GLOBAL_IP]}),
        max_bytes=1 << 20,
        timeout_s=5,
        robots=None,
        rate_limiter=None,
    )
    deps = FeedsServerDeps({"feed:demo-deals": source()}, fetcher, 8000, 50, LOGGER)
    async with Client(build_server(deps)) as session:
        client = McpFeedsClient(session)
        assert await client.list_items("feed:demo-deals") == FeedError(error="rate_limited")


async def test_s01_ac21_list_and_page_over_real_server() -> None:
    link = f"https://{HOST}/a"
    transport = ScriptedTransport(
        {FEED: feed_resp(rss(("T", link, "$5.00"))), link: Resp(body=b"<p>page $5.00</p>")}
    )
    fetcher = GuardedFetcher(
        lambda _s: transport,
        ScriptedResolver({HOST: [GLOBAL_IP]}),
        max_bytes=1 << 20,
        timeout_s=5,
        robots=None,
        rate_limiter=None,
    )
    deps = FeedsServerDeps({"feed:demo-deals": source()}, fetcher, 8000, 50, LOGGER)
    async with Client(build_server(deps)) as session:
        client = McpFeedsClient(session)
        listing = await client.list_items("feed:demo-deals")
        assert isinstance(listing, FeedListing) and listing.items[0].url == link
        page = await client.fetch_page("feed:demo-deals", link)
        assert isinstance(page, FeedPage) and page.text == "page $5.00"
        refused = await client.fetch_page("feed:demo-deals", f"https://{HOST}/zzz")
        assert refused == FeedError(error="url_not_listed")


async def test_s01_ac37_session_failure_raises() -> None:
    server = MCPServer("closed")

    @server.tool()
    async def list_items(source: str) -> str:
        return source

    async with Client(server) as session:
        pass
    closed = McpFeedsClient(session)
    with pytest.raises(FeedsUnavailable):
        await closed.list_items("feed:demo-deals")

    async def slow(name: str, args: dict[str, Any]) -> CallToolResult:
        await asyncio.sleep(5)
        return result({})

    sleeper = McpFeedsClient(FakeSession(answer=slow), call_timeout_s=0.05)
    with pytest.raises(FeedsUnavailable):
        await sleeper.list_items("feed:demo-deals")

    extra = McpFeedsClient(answering({**listing_payload(), "surprise": 1}))
    with pytest.raises(FeedsUnavailable):
        await extra.list_items("feed:demo-deals")

    broken = McpFeedsClient(answering({"oops": True}, is_error=True))
    with pytest.raises(FeedsUnavailable):
        await broken.list_items("feed:demo-deals")

    none_payload = McpFeedsClient(FakeSession(answer=lambda n, a: _none_result()))
    with pytest.raises(FeedsUnavailable):
        await none_payload.list_items("feed:demo-deals")


async def _none_result() -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text="x")], is_error=False)


async def test_s01_ac37_factory_failure_raises() -> None:
    async def boom() -> Any:
        raise OSError("cannot start")

    with pytest.raises(FeedsUnavailable):
        await McpFeedsClient(boom).list_items("feed:demo-deals")


async def test_s01_ac12_client_resanitises() -> None:
    payload = listing_payload(title="Ti‮tle", text="te\u0085xt​" + "y" * 10)
    client = McpFeedsClient(answering(payload))
    listing = await client.list_items("feed:demo-deals")
    assert isinstance(listing, FeedListing)
    assert listing.items[0].title == "Title" and listing.items[0].text == "text" + "y" * 10
    page_payload = {
        "source": "feed:demo-deals",
        "url": f"https://{HOST}/a",
        "final_url": f"https://{HOST}/a",
        "content_type": "text/html",
        "text": "pa‮ge",
        "truncated": False,
        "provenance": "untrusted",
    }
    page = await McpFeedsClient(answering(page_payload)).fetch_page(
        "feed:demo-deals", f"https://{HOST}/a"
    )
    assert isinstance(page, FeedPage) and page.text == "page"


async def test_s01_ac21_tools_allow_list_only() -> None:
    server = MCPServer("four")
    seen: list[str] = []

    @server.tool()
    async def list_items(source: str) -> CallToolResult:
        seen.append("list_items")
        return result(listing_payload())

    @server.tool()
    async def fetch_page(source: str, url: str) -> CallToolResult:
        return result({})

    @server.tool()
    async def read_pricelist(source: str) -> CallToolResult:
        return result({})

    @server.tool()
    async def secret_tool(source: str) -> CallToolResult:
        seen.append("secret_tool")
        return result({})

    async with Client(server) as session:
        client = McpFeedsClient(session)
        assert isinstance(await client.list_items("feed:demo-deals"), FeedListing)
        with pytest.raises(PermissionError):
            await client._call("secret_tool", {"source": "x"}, FeedListing)
    assert seen == ["list_items"]
    missing = McpFeedsClient(FakeSession(names=("list_items", "fetch_page")))
    with pytest.raises(FeedsUnavailable):
        await missing.read_pricelist("supplier:demo-pricelist")
    assert {"list_items", "fetch_page", "read_pricelist"} == SCOUT_TOOLS


async def test_s01_ac21_result_attribute_names_pinned() -> None:
    res = CallToolResult(content=[], structured_content={"a": 1}, is_error=True)
    assert res.is_error is True and res.structured_content == {"a": 1}
