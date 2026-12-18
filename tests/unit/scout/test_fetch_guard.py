"""The guarded fetcher (T3): S01-AC-4, S01-AC-5, S01-AC-6, S01-AC-7."""

import gzip
from collections.abc import Sequence
from typing import Any

import httpcore2
import pytest

from relay_sourcing.adapters.fetch import (
    FetchOk,
    GuardedFetcher,
    PinnedBackend,
    PinnedHttpTransport,
)
from relay_sourcing.domain.models import FeedError, SourceConfig

from ._scripted import GLOBAL_IP, HOST, Resp, ScriptedResolver, ScriptedTransport, source

URL = f"https://{HOST}/feed.xml"
SRC: SourceConfig = source()


def fetcher(
    transport: ScriptedTransport,
    resolver: ScriptedResolver | None = None,
    **kwargs: Any,
) -> GuardedFetcher:
    options: dict[str, Any] = {"max_bytes": 1 << 20, "timeout_s": 5}
    options.update(kwargs)
    return GuardedFetcher(
        lambda _source: transport,
        resolver or ScriptedResolver({HOST: [GLOBAL_IP]}),
        robots=None,
        rate_limiter=None,
        **options,
    )


def ok_transport(url: str = URL) -> ScriptedTransport:
    return ScriptedTransport({url: Resp(content_type="application/rss+xml", body=b"<rss/>")})


async def test_s01_ac4_fetch_ok_baseline() -> None:
    transport = ok_transport()
    result = await fetcher(transport).fetch(SRC, URL, "list")
    assert isinstance(result, FetchOk) and result.body == b"<rss/>"
    assert transport.opens == [(URL, GLOBAL_IP)]


@pytest.mark.parametrize(
    "url",
    [
        "https://10.0.0.1/",
        "https://[::ffff:10.0.0.1]/",
        "https://2130706433/",
        "https://0177.0.0.1/",
        "https://0x7f.1/",
        f"https://user@{HOST}/",
        f"https://{HOST}:8443/",
        f"http://{HOST}/",
        "https://elsewhere.relay-fixtures.test/",
    ],
)
async def test_s01_ac4_refuses_static_url_forms(url: str) -> None:
    transport = ok_transport(url)
    resolver = ScriptedResolver({HOST: [GLOBAL_IP]})
    result = await fetcher(transport, resolver).fetch(SRC, url, "page")
    assert result == FeedError(error="url_refused")
    assert transport.opens == [] and resolver.calls == []


@pytest.mark.parametrize(
    "answer",
    [
        ["127.0.0.1"],
        ["169.254.169.254"],
        ["100.64.0.1"],
        ["224.0.0.1"],
        ["::"],
        ["0.0.0.0"],  # noqa: S104 - an address under test
        ["240.0.0.1"],
        ["255.255.255.255"],
        ["::1"],
        ["fe80::1"],
        ["fd00::1"],
        ["64:ff9b::a00:1"],
        ["2001:0:4136:e378:8000:63bf:3fff:fdd2"],
        ["8.8.8.8", "::1"],
        [],
    ],
)
async def test_s01_ac4_resolver_answers_refused(answer: Sequence[str]) -> None:
    transport = ok_transport()
    resolver = ScriptedResolver({HOST: list(answer)})
    result = await fetcher(transport, resolver).fetch(SRC, URL, "list")
    assert result == FeedError(error="url_refused")
    assert transport.opens == []


async def test_s01_ac4_refuses_private_ip_and_unspecified() -> None:
    for ip in ("10.0.0.5", "::ffff:10.0.0.1", "2002:0a00:0001::"):
        transport = ok_transport()
        result = await fetcher(transport, ScriptedResolver({HOST: [ip]})).fetch(SRC, URL, "list")
        assert result == FeedError(error="url_refused") and transport.opens == []


def _redirect(to: str, status: int = 302) -> Resp:
    return Resp(status=status, content_type=None, headers={"location": to})


async def test_s01_ac5_redirect_to_metadata_ip_refused() -> None:
    transport = ScriptedTransport({URL: _redirect("https://169.254.169.254/latest")})
    result = await fetcher(transport).fetch(SRC, URL, "list")
    assert result == FeedError(error="url_refused")
    assert [u for u, _ in transport.opens] == [URL]


async def test_s01_ac5_https_to_http_refused() -> None:
    transport = ScriptedTransport({URL: _redirect(f"http://{HOST}/feed.xml")})
    assert await fetcher(transport).fetch(SRC, URL, "list") == FeedError(error="url_refused")
    assert len(transport.opens) == 1


async def test_s01_ac5_fourth_redirect_refused() -> None:
    urls = [f"https://{HOST}/r{n}" for n in range(6)]
    answers: dict[str, Any] = {urls[n]: _redirect(urls[n + 1]) for n in range(5)}
    # three redirects then a final page: allowed
    ok = ScriptedTransport(
        {
            urls[0]: _redirect(urls[1]),
            urls[1]: _redirect(urls[2]),
            urls[2]: _redirect(urls[3]),
            urls[3]: Resp(content_type="text/html", body=b"done"),
        }
    )
    result = await fetcher(ok).fetch(SRC, urls[0], "page")
    assert isinstance(result, FetchOk) and result.body == b"done"
    # the fourth redirect is refused
    bad = ScriptedTransport(answers)
    assert await fetcher(bad).fetch(SRC, urls[0], "page") == FeedError(error="url_refused")
    assert len(bad.opens) == 4


async def test_s01_ac6_rebinding_via_fake_resolver_refused() -> None:
    transport = ok_transport()
    resolver = ScriptedResolver({HOST: [[GLOBAL_IP], ["10.0.0.9"]]})
    result = await fetcher(transport, resolver).fetch(SRC, URL, "list")
    assert isinstance(result, FetchOk)
    assert transport.opens == [(URL, GLOBAL_IP)]
    assert resolver.calls == [HOST]  # one resolution, one checked address, one open
    mixed = ScriptedResolver({HOST: [GLOBAL_IP, "10.0.0.9"]})
    transport2 = ok_transport()
    assert await fetcher(transport2, mixed).fetch(SRC, URL, "list") == FeedError(
        error="url_refused"
    )
    assert transport2.opens == []


class _Recording(httpcore2.AsyncNetworkBackend):
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - base-class signature
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        self.calls.append((host, port))
        raise httpcore2.ConnectError("recorded")


async def test_s01_ac6_pinned_backend_connects_to_checked_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:9")
    inner = _Recording()
    transport = PinnedHttpTransport(inner_backend=inner)
    with pytest.raises(httpcore2.ConnectError):
        await transport.get(
            URL, address=GLOBAL_IP, headers={"user-agent": "t"}, connect_s=1, read_s=1
        )
    assert inner.calls == [(GLOBAL_IP, 443)]
    # a different host than the pinned one is refused before any connect
    backend = PinnedBackend(GLOBAL_IP, HOST, inner)
    with pytest.raises(httpcore2.ConnectError):
        await backend.connect_tcp("other.example", 443)
    assert inner.calls == [(GLOBAL_IP, 443)]


async def test_s01_ac6_pinned_transport_error_is_fetch_failed() -> None:
    inner = _Recording()
    pinned = PinnedHttpTransport(inner_backend=inner)
    guarded = GuardedFetcher(
        lambda _s: pinned,
        ScriptedResolver({HOST: [GLOBAL_IP]}),
        max_bytes=1000,
        timeout_s=2,
        robots=None,
        rate_limiter=None,
    )
    assert await guarded.fetch(SRC, URL, "list") == FeedError(error="fetch_failed")
    assert inner.calls == [(GLOBAL_IP, 443)]


async def test_s01_ac7_oversize_aborted() -> None:
    body = b"a" * (2 << 20)
    transport = ScriptedTransport({URL: Resp(content_type="text/html", body=body)})
    assert await fetcher(transport).fetch(SRC, URL, "page") == FeedError(error="too_large")
    declared = ScriptedTransport(
        {URL: Resp(content_type="text/html", body=b"x", headers={"content-length": str(5 << 20)})}
    )
    assert await fetcher(declared).fetch(SRC, URL, "page") == FeedError(error="too_large")
    assert declared.chunks_read == 0


async def test_s01_ac7_zip_bomb_aborted() -> None:
    bomb = gzip.compress(bytes(50 << 20))
    transport = ScriptedTransport(
        {
            URL: Resp(
                content_type="text/html",
                body=bomb,
                headers={"content-encoding": "gzip"},
                chunk=4096,
            )
        }
    )
    result = await fetcher(transport, max_bytes=1 << 20).fetch(SRC, URL, "page")
    assert result == FeedError(error="too_large")
    assert transport.chunks_read <= 2  # aborted on the first inflated megabyte
    odd = ScriptedTransport(
        {URL: Resp(content_type="text/html", body=b"x", headers={"content-encoding": "br"})}
    )
    assert await fetcher(odd).fetch(SRC, URL, "page") == FeedError(error="fetch_failed")


async def test_s01_ac7_gzip_ok_and_slow_body_times_out() -> None:
    page = ScriptedTransport(
        {
            URL: Resp(
                content_type="text/html; charset=utf-8",
                body=gzip.compress(b"hello"),
                headers={"content-encoding": "gzip"},
            )
        }
    )
    result = await fetcher(page).fetch(SRC, URL, "page")
    assert (
        isinstance(result, FetchOk)
        and result.body == b"hello"
        and result.content_type == "text/html"
    )
    slow = ScriptedTransport(
        {URL: Resp(content_type="text/html", body=b"x" * 10, chunk=5, stall_after=1)}
    )
    guarded = fetcher(slow, timeout_s=0.2, read_s=0.1)
    assert await guarded.fetch(SRC, URL, "page") == FeedError(error="timeout")


async def test_s01_ac7_slow_body_times_out() -> None:
    slow = ScriptedTransport(
        {URL: Resp(content_type="text/html", body=b"x" * 10, chunk=5, stall_after=0)}
    )
    guarded = fetcher(slow, timeout_s=0.2, read_s=0.1)
    assert await guarded.fetch(SRC, URL, "page") == FeedError(error="timeout")


async def test_s01_ac7_content_type_refused() -> None:
    transport = ScriptedTransport({URL: Resp(content_type="application/octet-stream", body=b"x")})
    result = await fetcher(transport).fetch(SRC, URL, "page")
    assert result == FeedError(error="unsupported_content_type")
    assert transport.chunks_read == 0


async def test_s01_ac7_status_mapping() -> None:
    limited = ScriptedTransport(
        {URL: Resp(status=429, content_type=None, headers={"retry-after": "99999"})}
    )
    assert await fetcher(limited).fetch(SRC, URL, "list") == FeedError(
        error="rate_limited", retry_after_s=3600
    )
    for status in (404, 500, 503):
        transport = ScriptedTransport({URL: Resp(status=status, content_type=None)})
        assert await fetcher(transport).fetch(SRC, URL, "list") == FeedError(error="fetch_failed")
