"""Fixture transport and resolver (T3): S01-AC-9."""

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.fetch import (
    FetchOk,
    FixtureResolver,
    FixtureRoute,
    FixtureTransport,
    GuardedFetcher,
    load_fixture_routes,
)
from relay_sourcing.domain.models import FeedError

from ._scripted import GLOBAL_IP, source

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "feeds"
X = "x.relay-fixtures.test"


def guarded(transport: FixtureTransport, resolver: FixtureResolver) -> GuardedFetcher:
    return GuardedFetcher(
        lambda _s: transport,
        resolver,
        max_bytes=1 << 20,
        timeout_s=5,
        robots=None,
        rate_limiter=None,
    )


async def test_s01_ac9_fixture_transport_uses_guarded_fetcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    transport = FixtureTransport(FIXTURES, 1)
    resolver = FixtureResolver.from_file(FIXTURES / "resolver.json")
    fetcher = guarded(transport, resolver)
    cfg = source()
    url = "https://deals.relay-fixtures.test/feed.xml"
    result = await fetcher.fetch(cfg, url, "list")
    assert isinstance(result, FetchOk) and result.content_type == "application/rss+xml"
    page = await fetcher.fetch(
        cfg, "https://deals.relay-fixtures.test/items/sony-oled-55.html", "page"
    )
    assert isinstance(page, FetchOk) and b"499.00" in page.body
    # the planted private-IP link is refused by the same checks and never reaches the transport
    refused = await fetcher.fetch(cfg, "https://10.0.0.1/deal", "page")
    assert refused == FeedError(error="url_refused")
    assert "https://10.0.0.1/deal" not in transport.requests
    # internal host: allowed on a test copy of the source, refused by its private resolution
    internal = source(allowed_hosts=["internal.relay-fixtures.test"])
    denied = await fetcher.fetch(internal, "https://internal.relay-fixtures.test/x", "page")
    assert denied == FeedError(error="url_refused")
    assert transport.requests == [url, "https://deals.relay-fixtures.test/items/sony-oled-55.html"]


async def test_s01_ac9_fixture_transport_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    calls: list[Any] = []

    async def spy(*args: Any, **kwargs: Any) -> None:
        calls.append(args)

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "create_connection", spy)
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: calls.append(a))
    transport = FixtureTransport(FIXTURES, 2)
    resolver = FixtureResolver.from_file(FIXTURES / "resolver.json")
    result = await guarded(transport, resolver).fetch(
        source(), "https://deals.relay-fixtures.test/feed.xml", "list"
    )
    assert isinstance(result, FetchOk) and calls == []


async def test_s01_ac9_fixture_transport_root_routes_and_log(tmp_path: Path) -> None:
    (tmp_path / "snapshot-1" / "x").mkdir(parents=True)
    (tmp_path / "snapshot-1" / "x" / "a.html").write_text("<p>a</p>")
    (tmp_path / "outside.txt").write_text("secret")
    url_a = f"https://{X}/a"
    routes_doc = {
        "1": {
            url_a: {"file": "x/a.html", "content_type": "text/html", "status": 200},
            f"https://{X}/esc": {"file": "../outside.txt", "content_type": "text/plain"},
        }
    }
    (tmp_path / "routes.json").write_text(json.dumps(routes_doc))
    resolver = FixtureResolver({X: [GLOBAL_IP]})
    cfg = source(allowed_hosts=[X])
    transport = FixtureTransport(root=tmp_path, snapshot=1)
    fetcher = guarded(transport, resolver)
    assert isinstance(await fetcher.fetch(cfg, url_a, "page"), FetchOk)
    assert await fetcher.fetch(cfg, f"https://{X}/missing", "page") == FeedError(
        error="fetch_failed"
    )
    assert await fetcher.fetch(cfg, f"https://{X}/esc", "page") == FeedError(error="fetch_failed")
    assert await fetcher.fetch(cfg, "https://10.0.0.1/", "page") == FeedError(error="url_refused")
    assert transport.requests == [url_a, f"https://{X}/missing", f"https://{X}/esc"]
    # an explicit routes mapping overrides the file
    override = FixtureTransport(
        tmp_path, 1, {"1": {url_a: FixtureRoute("x/a.html", "text/plain", 200, None)}}
    )
    result = await guarded(override, resolver).fetch(cfg, url_a, "page")
    assert isinstance(result, FetchOk) and result.content_type == "text/plain"
    # resolver round-trip of the shipped table
    shipped = FixtureResolver.from_file(FIXTURES / "resolver.json")
    assert await shipped.resolve("DEALS.relay-fixtures.test.") == ("93.184.216.34",)
    assert await shipped.resolve("unknown.example") == ()


def test_s01_ac9_route_and_resolver_validation(tmp_path: Path) -> None:
    bad_key = tmp_path / "bad.json"
    bad_key.write_text(json.dumps({"1": {"u": {"file": "f", "content_type": "t", "extra": 1}}}))
    with pytest.raises(ValueError):
        load_fixture_routes(bad_key)
    bad_status = tmp_path / "status.json"
    bad_status.write_text(
        json.dumps({"1": {"u": {"file": "f", "content_type": "t", "status": "200"}}})
    )
    with pytest.raises(ValueError):
        load_fixture_routes(bad_status)
    shape = tmp_path / "res.json"
    shape.write_text(json.dumps({"h": "1.2.3.4"}))
    with pytest.raises(ValueError):
        FixtureResolver.from_file(shape)
    assert load_fixture_routes(FIXTURES / "routes.json")["1"]
