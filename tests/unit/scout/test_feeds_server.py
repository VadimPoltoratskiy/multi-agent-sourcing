"""feeds-mcp server (T5): S01-AC-1, 3, 8, 10, 12 and error hygiene."""

import ast
import dataclasses
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from relay_sourcing.adapters.fetch import (
    FixtureResolver,
    FixtureTransport,
    GuardedFetcher,
    RateLimiter,
    RobotsCache,
)
from relay_sourcing.domain.models import FeedItem, FeedListing, FeedPage, SourceConfig
from relay_sourcing.mcp_servers.feeds import FeedsServerDeps, build_server

from ._scripted import (
    GLOBAL_IP,
    HOST,
    NOW,
    FakeTime,
    Resp,
    ScriptedResolver,
    ScriptedTransport,
    source,
)

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "fixtures" / "feeds"
FEED = f"https://{HOST}/feed.xml"
PAGE_CAP = 8000
LOGGER = logging.getLogger("relay_sourcing.feeds.test")
TOOLS = {"list_items", "fetch_page", "read_pricelist"}


def rss(*items: tuple[str, str, str]) -> bytes:
    body = "".join(
        f"<item><title>{t}</title><link>{link}</link><description>{d}</description></item>"
        for t, link, d in items
    )
    head = '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>'
    return f"{head}{body}</channel></rss>".encode()


def feed_resp(body: bytes) -> Resp:
    return Resp(content_type="application/rss+xml", body=body)


@asynccontextmanager
async def serve(
    transport: Any,
    resolver: Any,
    sources: Mapping[str, SourceConfig] | None = None,
    *,
    robots: RobotsCache | None = None,
    limiter: RateLimiter | None = None,
    max_items: int = 50,
    timeout_s: float = 5,
) -> AsyncIterator[Client]:
    cfgs = sources or {"feed:demo-deals": source()}
    fetcher = GuardedFetcher(
        lambda _s: transport,
        resolver,
        max_bytes=1 << 20,
        timeout_s=timeout_s,
        read_s=0.1,
        robots=robots,
        rate_limiter=limiter,
    )
    deps = FeedsServerDeps(cfgs, fetcher, PAGE_CAP, max_items, LOGGER)
    async with Client(build_server(deps)) as client:
        yield client


def resolver() -> ScriptedResolver:
    return ScriptedResolver({HOST: [GLOBAL_IP], "pricelist.relay-fixtures.test": [GLOBAL_IP]})


def fixture_sources() -> dict[str, SourceConfig]:
    return {
        "feed:demo-deals": source(),
        "supplier:demo-pricelist": source(
            id="supplier:demo-pricelist",
            kind="supplier",
            list_url=None,
            pricelist_url="https://pricelist.relay-fixtures.test/acme.csv",
            allowed_hosts=["pricelist.relay-fixtures.test"],
            fetch_pages=False,
        ),
    }


@asynccontextmanager
async def fixtures_client(snapshot: int = 1) -> AsyncIterator[tuple[Client, FixtureTransport]]:
    transport = FixtureTransport(FIXTURES, snapshot)
    table = FixtureResolver.from_file(FIXTURES / "resolver.json")
    async with serve(transport, table, fixture_sources()) as client:
        yield client, transport


async def call(client: Client, tool: str, **args: Any) -> Any:
    return await client.call_tool(tool, args)


async def test_s01_ac1_feeds_server_exposes_three_read_only_tools() -> None:
    async with fixtures_client() as (client, _):
        listed = await client.list_tools()
    assert {t.name for t in listed.tools} == TOOLS and len(listed.tools) == 3
    for tool in listed.tools:
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
    assert {f.name for f in dataclasses.fields(FeedsServerDeps)} == {
        "sources",
        "fetcher",
        "page_char_cap",
        "max_items_per_run",
        "logger",
    }


def _write_mode(call_node: ast.Call) -> bool:
    mode: Any = None
    if len(call_node.args) >= 2 and isinstance(call_node.args[1], ast.Constant):
        mode = call_node.args[1].value
    for keyword in call_node.keywords:
        if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
            mode = keyword.value.value
    return isinstance(mode, str) and any(c in mode for c in "wax+")


def test_s01_ac1_feeds_modules_have_no_write_paths() -> None:
    forbidden = ("psycopg", "slack_", "smtplib", "relay_sourcing.adapters.postgres")
    for name in ("mcp_servers/feeds.py", "adapters/fetch.py", "adapters/mcp_feeds.py"):
        tree = ast.parse((REPO / "src" / "relay_sourcing" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                assert not module.startswith(forbidden), (name, module)
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "open":
                    assert not _write_mode(node), name
                if isinstance(func, ast.Attribute):
                    assert func.attr not in {"write_text", "write_bytes"}, name
                    if func.attr == "open":
                        assert not _write_mode(node), name


async def test_s01_ac1_list_items_returns_feed_items_with_provenance() -> None:
    async with fixtures_client() as (client, transport):
        result = await call(client, "list_items", source="feed:demo-deals")
    assert not result.is_error
    listing = FeedListing.model_validate(result.structured_content)
    assert len(listing.items) == 20 and listing.omitted_items == 0
    assert all(isinstance(i, FeedItem) and i.provenance == "untrusted" for i in listing.items)
    assert transport.requests == [FEED]


async def test_s01_ac3_fetch_refuses_url_not_listed() -> None:
    async with fixtures_client() as (client, transport):
        before = await call(client, "fetch_page", source="feed:demo-deals", url=FEED)
        assert before.structured_content == {"error": "url_not_listed", "retry_after_s": None}
        listing = await call(client, "list_items", source="feed:demo-deals")
        urls = {i["url"] for i in listing.structured_content["items"]}
        # a URL that appears only in page text is not listed
        offlist = "https://deals.relay-fixtures.test/other.html"
        assert offlist not in urls
        refused = await call(client, "fetch_page", source="feed:demo-deals", url=offlist)
        assert refused.structured_content["error"] == "url_not_listed"
        okay = await call(
            client,
            "fetch_page",
            source="feed:demo-deals",
            url="https://deals.relay-fixtures.test/items/sony-oled-55.html",
        )
        page = FeedPage.model_validate(okay.structured_content)
        assert "499.00" in page.text and "Deals | Coupons" in page.text
    assert transport.requests == [FEED, "https://deals.relay-fixtures.test/items/sony-oled-55.html"]


async def test_s01_ac3_listed_set_replaced_by_latest_list() -> None:
    a, b = f"https://{HOST}/a", f"https://{HOST}/b"
    transport = ScriptedTransport(
        {
            FEED: [feed_resp(rss(("A", a, "one $5.00"))), feed_resp(rss(("B", b, "two $6.00")))],
            a: Resp(body=b"<p>a</p>"),
            b: Resp(body=b"<p>b</p>"),
        }
    )
    async with serve(transport, resolver()) as client:
        await call(client, "list_items", source="feed:demo-deals")
        assert not (await call(client, "fetch_page", source="feed:demo-deals", url=a)).is_error
        await call(client, "list_items", source="feed:demo-deals")
        stale = await call(client, "fetch_page", source="feed:demo-deals", url=a)
        assert stale.structured_content["error"] == "url_not_listed"
        assert not (await call(client, "fetch_page", source="feed:demo-deals", url=b)).is_error
    assert [u for u, _ in transport.opens].count(a) == 1


async def test_s01_ac3_pricelist_url_allowed() -> None:
    async with fixtures_client() as (client, transport):
        url = "https://pricelist.relay-fixtures.test/acme.csv"
        page = await call(client, "fetch_page", source="supplier:demo-pricelist", url=url)
        assert not page.is_error and "AC-1200" in page.structured_content["text"]
        rows = await call(client, "read_pricelist", source="supplier:demo-pricelist")
        listing = FeedListing.model_validate(rows.structured_content)
        assert len(listing.items) == 6
        assert listing.items[0].url == f"{url}#row=1" and listing.items[0].title == "Row 1"
    assert transport.requests == [url, url]


async def test_s01_ac3_tool_must_match_source_kind() -> None:
    async with fixtures_client() as (client, _):
        a = await call(client, "list_items", source="supplier:demo-pricelist")
        b = await call(client, "read_pricelist", source="feed:demo-deals")
        c = await call(client, "list_items", source="feed:nope")
        d = await call(client, "list_items", source="not a source")
    for res in (a, b, c, d):
        assert res.structured_content == {"error": "unknown_source", "retry_after_s": None}


async def test_s01_ac10_feed_with_entities_refused() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        b'<rss version="2.0"><channel><item><title>&b;</title><link>https://x/</link></item>'
        b"</channel></rss>"
    )
    transport = ScriptedTransport({FEED: feed_resp(bomb)})
    async with serve(transport, resolver()) as client:
        result = await call(client, "list_items", source="feed:demo-deals")
    assert result.is_error and result.structured_content["error"] == "parse_failed"


async def test_s01_ac12_controls_stripped_and_capped(caplog: pytest.LogCaptureFixture) -> None:
    dirty = "Great\u0085 TV‮ ​\u009d" + "x" * 9000
    link = f"https://{HOST}/dirty"
    transport = ScriptedTransport({FEED: feed_resp(rss(("T", link, dirty)))})
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    async with serve(transport, resolver()) as client:
        result = await call(client, "list_items", source="feed:demo-deals")
    item = result.structured_content["items"][0]
    assert item["truncated"] is True and len(item["text"]) == PAGE_CAP
    assert not any(ch in item["text"] for ch in ("\u0085", "‮", "​", "\u009d"))
    records = [r for r in caplog.records if hasattr(r, "truncated_items")]
    assert records and records[0].truncated_items == 1


async def test_s01_ac12_truncation_flag_and_count() -> None:
    csv = b'sku,desc\nA-1,"hi\x01there\xe2\x80\xae"\n'
    transport = ScriptedTransport(
        {"https://pricelist.relay-fixtures.test/acme.csv": Resp(content_type="text/csv", body=csv)}
    )
    async with serve(transport, resolver(), fixture_sources()) as client:
        result = await call(client, "read_pricelist", source="supplier:demo-pricelist")
    item = result.structured_content["items"][0]
    assert item["text"] == "sku=A-1; desc=hithere" and item["truncated"] is False


async def test_s01_ac8_server_item_cap_omitted_count() -> None:
    items = [(f"T{n}", f"https://{HOST}/i{n}", f"Item {n} $5.00") for n in range(200)]
    transport = ScriptedTransport({FEED: feed_resp(rss(*items))})
    async with serve(transport, resolver()) as client:
        result = await call(client, "list_items", source="feed:demo-deals")
    listing = FeedListing.model_validate(result.structured_content)
    assert len(listing.items) == 50 and listing.omitted_items == 150
    assert listing.items[0].title == "T0" and listing.items[-1].title == "T49"


async def test_s01_ac8_per_source_cap_and_skipped_entries() -> None:
    items = [
        ("no link", "", "x"),
        ("http", "http://deals.relay-fixtures.test/a", "x"),
        ("ok1", f"https://{HOST}/1", "x"),
        ("ok2", f"https://{HOST}/2", "x"),
        ("ok3", f"https://{HOST}/3", "x"),
    ]
    transport = ScriptedTransport({FEED: feed_resp(rss(*items))})
    cfgs = {"feed:demo-deals": source(max_items_per_run=2)}
    async with serve(transport, resolver(), cfgs) as client:
        result = await call(client, "list_items", source="feed:demo-deals")
    listing = FeedListing.model_validate(result.structured_content)
    assert [i.title for i in listing.items] == ["ok1", "ok2"] and listing.omitted_items == 1


async def test_error_codes_hygiene() -> None:
    """Each closed error code is produced by a scripted case; payloads never leak details."""
    seen: dict[str, Any] = {}
    page = f"https://{HOST}/p"

    async def run(
        name: str,
        answers: dict[str, Any],
        *,
        res: ScriptedResolver | None = None,
        cfgs: Mapping[str, SourceConfig] | None = None,
        robots: bool = False,
        tool: str = "list_items",
        timeout_s: float = 5,
        **args: Any,
    ) -> None:
        transport = ScriptedTransport(answers)
        robots_cache = RobotsCache(lambda: NOW) if robots else None
        fake = FakeTime()
        limiter = RateLimiter(monotonic=fake.monotonic, sleep=fake.sleep)
        async with serve(
            transport,
            res or resolver(),
            cfgs,
            robots=robots_cache,
            limiter=limiter,
            timeout_s=timeout_s,
        ) as client:
            if tool == "fetch_page":
                await call(client, "list_items", source="feed:demo-deals")
            result = await call(client, tool, source=args.pop("src", "feed:demo-deals"), **args)
        assert result.is_error
        seen[name] = result.structured_content
        text = repr(result.structured_content) + repr(result.content)
        assert GLOBAL_IP not in text and "Traceback" not in text and "10.0.0.1" not in text

    good_feed = feed_resp(rss(("A", page, "x")))
    await run("unknown_source", {}, src="feed:nope")
    await run("source_disabled", {}, cfgs={"feed:demo-deals": source(enabled=False)})
    await run("url_not_listed", {FEED: good_feed}, tool="fetch_page", url=f"https://{HOST}/zzz")
    await run(
        "url_refused",
        {FEED: feed_resp(rss(("A", "https://10.0.0.1/deal", "x")))},
        tool="fetch_page",
        url="https://10.0.0.1/deal",
    )
    await run(
        "robots_disallowed",
        {
            f"https://{HOST}/robots.txt": Resp(
                content_type="text/plain", body=b"User-agent: *\nDisallow: /\n"
            )
        },
        cfgs={"feed:demo-deals": source(transport="https")},
        robots=True,
    )
    await run("rate_limited", {FEED: Resp(status=429, content_type=None)})
    await run("fetch_failed", {FEED: Resp(status=503, content_type=None)})
    await run("too_large", {FEED: Resp(content_type="text/xml", body=b"x" * (2 << 20))})
    await run("unsupported_content_type", {FEED: Resp(content_type="image/png", body=b"x")})
    await run(
        "timeout",
        {FEED: Resp(content_type="text/xml", body=b"x" * 10, chunk=5, stall_after=0)},
        timeout_s=0.2,
    )
    await run("parse_failed", {FEED: Resp(content_type="text/xml", body=b"not a feed")})
    assert {k: v["error"] for k, v in seen.items()} == {k: k for k in seen}
    assert set(seen) == {
        "unknown_source",
        "source_disabled",
        "url_not_listed",
        "url_refused",
        "robots_disallowed",
        "rate_limited",
        "fetch_failed",
        "too_large",
        "unsupported_content_type",
        "timeout",
        "parse_failed",
    }
