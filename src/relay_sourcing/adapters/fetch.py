"""The one guarded fetcher (SEC-NET) with its transports, resolvers, robots cache and parsers.

Every request, every redirect hop and every robots.txt read goes through `GuardedFetcher`: static
URL policy, resolve-and-pin to a checked public address, byte and time caps, content-type
allow-list. Nothing here returns an exception text or a resolved address (R-02 section 6).
"""

import asyncio
import csv
import io
import json
import logging
import ssl
import time
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree.ElementTree import ParseError

import feedparser
import httpcore2
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from relay_sourcing.domain.models import FeedError, FeedErrorCode, SourceConfig
from relay_sourcing.domain.scout_rules import address_is_public, url_static_check

logger = logging.getLogger("relay_sourcing.fetch")

USER_AGENT = "RelayFeeds/1.0 (read-only price feed reader)"
Purpose = Literal["list", "page", "pricelist", "robots"]
ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "text/plain",
        "text/csv",
        "text/xml",
        "application/xml",
        "application/rss+xml",
        "application/atom+xml",
        "application/json",
    }
)
MAX_REDIRECTS = 3
MAX_CRAWL_DELAY_S = 60.0
MAX_RETRY_AFTER_S = 3600
_REDIRECT_STATUS = frozenset({301, 302, 303, 307, 308})
_ENCODINGS = frozenset({"", "identity", "gzip", "deflate"})
_CHUNK = 65536


@dataclass(frozen=True, slots=True)
class FetchOk:
    url: str
    status: int
    content_type: str
    body: bytes


# ---------------------------------------------------------------------------
# Transports and resolvers
# ---------------------------------------------------------------------------


@dataclass
class TransportResponse:
    status: int
    headers: Mapping[str, str]  # lowercase names
    chunks: AsyncIterator[bytes]
    aclose: Callable[[], Awaitable[None]]


class Transport(Protocol):
    async def get(
        self,
        url: str,
        *,
        address: str,
        headers: Mapping[str, str],
        connect_s: float,
        read_s: float,
    ) -> TransportResponse: ...


class Resolver(Protocol):
    async def resolve(self, host: str) -> Sequence[str]: ...


def _host_key(host: str) -> str:
    return host.lower().rstrip(".")


class FixtureResolver:
    """Host to address table; an unknown host resolves to no address (`url_refused`)."""

    def __init__(self, table: Mapping[str, Sequence[str]]) -> None:
        self._table = {_host_key(host): tuple(addresses) for host, addresses in table.items()}

    @classmethod
    def from_file(cls, path: Path) -> "FixtureResolver":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("resolver table must be an object")
        table: dict[str, list[str]] = {}
        for host, addresses in raw.items():
            if not isinstance(host, str) or not isinstance(addresses, list):
                raise ValueError("resolver table shape")
            if not all(isinstance(a, str) for a in addresses):
                raise ValueError("resolver table shape")
            table[host] = list(addresses)
        return cls(table)

    async def resolve(self, host: str) -> Sequence[str]:
        return self._table.get(_host_key(host), ())


class SystemResolver:
    async def resolve(self, host: str) -> Sequence[str]:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(host, 443, type=0, proto=0)
        found: list[str] = []
        for info in infos:
            address = str(info[4][0])
            if address not in found:
                found.append(address)
        return found


@dataclass(frozen=True, slots=True)
class FixtureRoute:
    file: str
    content_type: str
    status: int = 200
    content_encoding: str | None = None


_ROUTE_KEYS = frozenset({"file", "content_type", "status", "content_encoding"})


def load_fixture_routes(path: Path) -> dict[str, dict[str, FixtureRoute]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("routes must be an object")
    result: dict[str, dict[str, FixtureRoute]] = {}
    for snapshot, table in raw.items():
        if not isinstance(snapshot, str) or not isinstance(table, dict):
            raise ValueError("routes shape")
        routes: dict[str, FixtureRoute] = {}
        for url, entry in table.items():
            if not isinstance(url, str) or not isinstance(entry, dict):
                raise ValueError("routes shape")
            if not set(entry) <= _ROUTE_KEYS or not {"file", "content_type"} <= set(entry):
                raise ValueError("unknown or missing route key")
            status = entry.get("status", 200)
            if isinstance(status, bool) or not isinstance(status, int):
                raise ValueError("route status must be an integer")
            encoding = entry.get("content_encoding")
            if not isinstance(entry["file"], str) or not isinstance(entry["content_type"], str):
                raise ValueError("routes shape")
            if encoding is not None and not isinstance(encoding, str):
                raise ValueError("routes shape")
            routes[url] = FixtureRoute(entry["file"], entry["content_type"], status, encoding)
        result[snapshot] = routes
    return result


async def _chunked(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), _CHUNK):
        yield data[start : start + _CHUNK]


async def _noop() -> None:
    return None


class FixtureTransport:
    """Serves files confined to `<root>/snapshot-<n>/`; opens no socket. `requests` is a spy."""

    def __init__(
        self,
        root: Path,
        snapshot: int,
        routes: Mapping[str, Mapping[str, FixtureRoute]] | None = None,
    ) -> None:
        self._root = Path(root)
        self._snapshot = snapshot
        self._base = self._root / f"snapshot-{snapshot}"
        self._routes: Mapping[str, Mapping[str, FixtureRoute]] = (
            routes if routes is not None else load_fixture_routes(self._root / "routes.json")
        )
        self.requests: list[str] = []

    async def get(
        self,
        url: str,
        *,
        address: str,
        headers: Mapping[str, str],
        connect_s: float,
        read_s: float,
    ) -> TransportResponse:
        self.requests.append(url)
        route = self._routes.get(str(self._snapshot), {}).get(url)
        if route is None:
            return TransportResponse(404, {}, _chunked(b""), _noop)
        base = self._base.resolve()
        path = (base / route.file).resolve()
        if not path.is_relative_to(base) or Path(route.file).is_absolute():
            raise OSError("route escapes the fixture tree")
        data = await asyncio.to_thread(path.read_bytes)
        out_headers = {"content-type": route.content_type}
        if route.content_encoding:
            out_headers["content-encoding"] = route.content_encoding
        return TransportResponse(route.status, out_headers, _chunked(data), _noop)


class RefusingTransport:
    """Never reaches anything; every request is a `fetch_failed` (demo mode, https sources)."""

    async def get(
        self,
        url: str,
        *,
        address: str,
        headers: Mapping[str, str],
        connect_s: float,
        read_s: float,
    ) -> TransportResponse:
        raise ConnectionError("network access is not available in this context")


class PinnedBackend(httpcore2.AsyncNetworkBackend):
    """Connects only to the checked address; the request host and SNI stay the hostname."""

    def __init__(
        self, ip: str, expected_host: str, inner: httpcore2.AsyncNetworkBackend | None = None
    ) -> None:
        self._ip = ip
        self._host = _host_key(expected_host)
        self._inner: httpcore2.AsyncNetworkBackend = inner or httpcore2.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - base-class signature
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        if _host_key(host) != self._host:
            raise httpcore2.ConnectError("unexpected host")
        return await self._inner.connect_tcp(
            self._ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - base-class signature
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        raise httpcore2.ConnectError("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class PinnedHttpTransport:
    """https over `httpcore2` with a pool per request pinned to one checked address.

    `trust_env` does not exist at this level: no proxy variable is ever read.
    """

    def __init__(
        self,
        *,
        ssl_context: ssl.SSLContext | None = None,
        inner_backend: httpcore2.AsyncNetworkBackend | None = None,
    ) -> None:
        self._ssl = ssl_context or ssl.create_default_context()
        self._inner = inner_backend

    async def get(
        self,
        url: str,
        *,
        address: str,
        headers: Mapping[str, str],
        connect_s: float,
        read_s: float,
    ) -> TransportResponse:
        host = urlsplit(url).hostname or ""
        pool = httpcore2.AsyncConnectionPool(
            ssl_context=self._ssl,
            network_backend=PinnedBackend(address, host, self._inner),
            max_connections=1,
            http2=False,
            retries=0,
        )
        stream = pool.stream(
            "GET",
            url,
            headers=[(k.encode("ascii"), v.encode("ascii")) for k, v in headers.items()],
            extensions={
                "timeout": {
                    "connect": connect_s,
                    "read": read_s,
                    "write": read_s,
                    "pool": read_s,
                }
            },
        )
        try:
            response = await stream.__aenter__()
        except BaseException:
            await pool.aclose()
            raise

        async def close() -> None:
            try:
                await stream.__aexit__(None, None, None)
            finally:
                await pool.aclose()

        out = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in response.headers}
        return TransportResponse(response.status, out, response.aiter_stream(), close)


# ---------------------------------------------------------------------------
# Pacing and robots.txt
# ---------------------------------------------------------------------------


class RateLimiter:
    """Per-source spacing by waiting, never refusing (S01-AC-8)."""

    def __init__(
        self,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._monotonic = monotonic
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, key: str, interval_s: float) -> None:
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            last = self._last.get(key)
            if last is not None:
                remaining = last + interval_s - self._monotonic()
                if remaining > 0:
                    await self._sleep(remaining)
            self._last[key] = self._monotonic()


@dataclass
class _RobotsEntry:
    fetched_at: datetime
    parser: RobotFileParser | None  # None: allow all


RobotsFetch = Callable[[str], Awaitable["FetchOk | FeedError"]]


class RobotsCache:
    """robots.txt per host, cached 24 h on the injected clock (S01-AC-11)."""

    def __init__(
        self, now: Callable[[], datetime], *, user_agent: str = USER_AGENT, ttl_s: int = 86400
    ) -> None:
        self._now = now
        self._ua = user_agent
        self._ttl = timedelta(seconds=ttl_s)
        self._entries: dict[str, _RobotsEntry] = {}

    async def allowed(self, fetch: RobotsFetch, url: str) -> bool:
        host = _host_key(urlsplit(url).hostname or "")
        entry = self._entries.get(host)
        if entry is None or self._now() - entry.fetched_at >= self._ttl:
            entry = await self._load(fetch, host)
            if entry is None:
                return False
        return True if entry.parser is None else entry.parser.can_fetch(self._ua, url)

    async def _load(self, fetch: RobotsFetch, host: str) -> _RobotsEntry | None:
        result = await fetch(f"https://{host}/robots.txt")
        if isinstance(result, FeedError):
            return None
        if 200 <= result.status < 300:
            parser = RobotFileParser()
            parser.parse(result.body.decode("utf-8", errors="replace").splitlines())
            parser.modified()
            entry = _RobotsEntry(self._now(), parser)
        elif 400 <= result.status < 500 and result.status != 429:
            entry = _RobotsEntry(self._now(), None)
        else:
            return None
        self._entries[host] = entry
        return entry

    def crawl_delay(self, host: str) -> float:
        entry = self._entries.get(_host_key(host))
        if entry is None or entry.parser is None:
            return 0.0
        delay = entry.parser.crawl_delay(self._ua)
        return float(delay) if delay is not None else 0.0


# ---------------------------------------------------------------------------
# The guarded fetcher
# ---------------------------------------------------------------------------


class _Refused(Exception):
    def __init__(self, code: FeedErrorCode, retry_after_s: int | None = None) -> None:
        self.code: FeedErrorCode = code
        self.retry_after_s = retry_after_s
        super().__init__(code)


def _base_type(headers: Mapping[str, str]) -> str:
    return headers.get("content-type", "").split(";", 1)[0].strip().lower()


class GuardedFetcher:
    def __init__(
        self,
        transport_for: Callable[[SourceConfig], Transport],
        resolver: Resolver,
        *,
        max_bytes: int,
        timeout_s: float,
        connect_s: float = 3,
        read_s: float = 5,
        robots: RobotsCache | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._transport_for = transport_for
        self._resolver = resolver
        self._max_bytes = max_bytes
        self._timeout_s = timeout_s
        self._connect_s = connect_s
        self._read_s = read_s
        self._robots = robots
        self._limiter = rate_limiter

    async def fetch(self, source: SourceConfig, url: str, purpose: Purpose) -> FetchOk | FeedError:
        try:
            total = (self._timeout_s + MAX_CRAWL_DELAY_S) * (MAX_REDIRECTS + 2)
            async with asyncio.timeout(total):
                return await self._fetch(source, url, purpose)
        except _Refused as refused:
            return FeedError(error=refused.code, retry_after_s=refused.retry_after_s)
        except TimeoutError:
            return FeedError(error="timeout")
        except Exception as exc:
            logger.debug("fetch failed: %s", type(exc).__name__)
            return FeedError(error="fetch_failed")

    async def _fetch(self, source: SourceConfig, url: str, purpose: Purpose) -> FetchOk:
        current = urldefrag(url)[0]
        for hop in range(MAX_REDIRECTS + 1):
            result = await self._hop(source, current, purpose)
            if isinstance(result, FetchOk):
                return result
            current = urldefrag(urljoin(current, result))[0]
            if hop == MAX_REDIRECTS:
                break
        raise _Refused("url_refused")

    async def _hop(self, source: SourceConfig, url: str, purpose: Purpose) -> "FetchOk | str":
        if url_static_check(url, source.allowed_hosts) is not None:
            raise _Refused("url_refused")
        parts = urlsplit(url)
        host = _host_key(parts.hostname or "")
        interval = float(source.min_interval_s)
        use_robots = self._robots is not None and source.transport == "https"
        if use_robots and purpose != "robots":
            assert self._robots is not None  # noqa: S101 - narrowed by use_robots
            if not await self._robots.allowed(
                lambda robots_url: self.fetch(source, robots_url, "robots"), url
            ):
                raise _Refused("robots_disallowed")
            delay = self._robots.crawl_delay(host)
            if delay > MAX_CRAWL_DELAY_S:
                raise _Refused("robots_disallowed")
            interval = max(interval, delay)
        addresses = await self._resolver.resolve(host)
        if not addresses or not all(address_is_public(a) for a in addresses):
            raise _Refused("url_refused")
        transport = self._transport_for(source)
        # Pace last, right before the request leaves: a slow DNS answer after the wait would
        # shorten the real gap between two requests below the interval (S01-AC-8).
        if self._limiter is not None:
            await self._limiter.wait(source.id, interval)
        async with asyncio.timeout(self._timeout_s):
            response = await transport.get(
                url,
                address=addresses[0],
                headers={"user-agent": USER_AGENT, "accept-encoding": "gzip, deflate"},
                connect_s=self._connect_s,
                read_s=self._read_s,
            )
            try:
                return await self._handle(url, purpose, response)
            finally:
                await response.aclose()

    async def _handle(
        self, url: str, purpose: Purpose, response: TransportResponse
    ) -> "FetchOk | str":
        status = response.status
        headers = response.headers
        if status in _REDIRECT_STATUS:
            location = headers.get("location")
            if not location:
                raise _Refused("fetch_failed")
            return location
        if status == 429 and purpose != "robots":
            raise _Refused("rate_limited", _retry_after(headers))
        if not 200 <= status < 300:
            if purpose == "robots":
                return FetchOk(url, status, _base_type(headers), b"")
            raise _Refused("fetch_failed")
        content_type = _base_type(headers)
        if purpose != "robots" and content_type not in ALLOWED_CONTENT_TYPES:
            raise _Refused("unsupported_content_type")
        body = await self._read_body(response)
        return FetchOk(url, status, content_type, body)

    async def _read_body(self, response: TransportResponse) -> bytes:
        headers = response.headers
        encoding = headers.get("content-encoding", "").strip().lower()
        if encoding not in _ENCODINGS:
            raise _Refused("fetch_failed")
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self._max_bytes:
            raise _Refused("too_large")
        inflater = None
        if encoding == "gzip":
            inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            inflater = zlib.decompressobj(zlib.MAX_WBITS)
        buffer = bytearray()
        chunks = aiter(response.chunks)
        while True:
            try:
                async with asyncio.timeout(self._read_s):
                    chunk = await anext(chunks)
            except StopAsyncIteration:
                break
            if inflater is None:
                buffer += chunk
                if len(buffer) > self._max_bytes:
                    raise _Refused("too_large")
                continue
            data = chunk
            try:
                while data:
                    out = inflater.decompress(data, self._max_bytes + 1 - len(buffer))
                    buffer += out
                    if len(buffer) > self._max_bytes:
                        raise _Refused("too_large")
                    data = inflater.unconsumed_tail
                    if not out:
                        break
            except zlib.error:
                raise _Refused("fetch_failed") from None
        return bytes(buffer)


def _retry_after(headers: Mapping[str, str]) -> int | None:
    raw = headers.get("retry-after", "").strip()
    if raw.isdigit():
        return min(int(raw), MAX_RETRY_AFTER_S)
    return None


# ---------------------------------------------------------------------------
# Parsers (pure functions over capped bytes)
# ---------------------------------------------------------------------------


class ParseFailed(Exception):
    """The document was refused or could not be parsed (`parse_failed`)."""


def precheck_xml(data: bytes) -> None:
    """Refuse a DTD, entity declaration or external reference before any real parse (X21)."""
    try:
        DefusedET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (DefusedXmlException, ParseError, ValueError):
        raise ParseFailed("xml refused") from None


@dataclass(frozen=True, slots=True)
class FeedEntry:
    link: str
    title: str
    text: str
    published_at: datetime | None
    price_text: str | None = None


def parse_feed(data: bytes) -> list[FeedEntry]:
    parsed = feedparser.parse(io.BytesIO(data))
    if parsed.bozo and not parsed.entries:
        raise ParseFailed("feed has no entries")
    entries: list[FeedEntry] = []
    for entry in parsed.entries:
        link = str(entry.get("link") or "")
        title = html_to_text(str(entry.get("title") or ""))
        text = html_to_text(str(entry.get("summary") or entry.get("description") or ""))
        price = entry.get("dealnews_price")
        price_text = f"price: {price}" if price else None
        if price_text:
            text = f"{text}\n{price_text}".strip()
        published = entry.get("published_parsed")
        published_at = None
        if published is not None:
            try:
                y, mo, d, h, mi, sec = (int(v) for v in published[:6])
                published_at = datetime(y, mo, d, h, mi, sec, tzinfo=UTC)
            except (TypeError, ValueError):
                published_at = None
        entries.append(FeedEntry(link, title, text, published_at, price_text))
    return entries


_SKIP_TAGS = frozenset({"script", "style", "template", "noscript"})
_VOID_TAGS = frozenset(
    {"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "wbr"}
)
_BLOCK_TAGS = frozenset(
    {
        "p", "div", "br", "li", "tr", "ul", "ol", "table", "section", "article", "header",
        "footer", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "dd", "dt",
    }
)  # fmt: skip


def _hidden(attrs: list[tuple[str, str | None]]) -> bool:
    for name, value in attrs:
        if name.lower() == "hidden":
            return True
        if name.lower() == "style" and value is not None:
            compact = "".join(value.lower().split())
            if any(
                token in compact
                for token in ("display:none", "visibility:hidden", "opacity:0;", "font-size:0;")
            ) or compact.endswith(("opacity:0", "font-size:0")):
                return True
        if name.lower() == "aria-hidden" and (value or "").strip().lower() == "true":
            return True
    return False


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._hidden_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS and self._hidden_depth == 0:
            self.parts.append("\n")
        if tag in _VOID_TAGS:
            return
        hidden = tag in _SKIP_TAGS or _hidden(attrs)
        self._stack.append((tag, hidden))
        if hidden:
            self._hidden_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS and self._hidden_depth == 0:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                for _, hidden in self._stack[index:]:
                    if hidden:
                        self._hidden_depth -= 1
                del self._stack[index:]
                break
        if tag in _BLOCK_TAGS and self._hidden_depth == 0:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._hidden_depth == 0:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Visible text only: scripts, styles, templates, comments and hidden subtrees are dropped."""
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    lines = (" ".join(line.split()) for line in "".join(extractor.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def parse_pricelist_csv(data: bytes, max_rows: int = 10000) -> list[str]:
    """Rows as `key=value; ...` text (empty values skipped)."""
    text = data.decode("utf-8-sig", errors="replace")
    rows: list[str] = []
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        for record in reader:
            pairs = [
                f"{key.strip()}={value.strip()}"
                for key, value in record.items()
                if isinstance(key, str) and isinstance(value, str) and value.strip()
            ]
            rows.append("; ".join(pairs))
            if len(rows) >= max_rows:
                break
    except csv.Error:
        raise ParseFailed("csv refused") from None
    return rows


__all__ = [
    "ALLOWED_CONTENT_TYPES",
    "USER_AGENT",
    "FeedEntry",
    "FetchOk",
    "FixtureResolver",
    "FixtureRoute",
    "FixtureTransport",
    "GuardedFetcher",
    "ParseFailed",
    "PinnedBackend",
    "PinnedHttpTransport",
    "RateLimiter",
    "RefusingTransport",
    "Resolver",
    "RobotsCache",
    "SystemResolver",
    "Transport",
    "TransportResponse",
    "html_to_text",
    "load_fixture_routes",
    "parse_feed",
    "parse_pricelist_csv",
    "precheck_xml",
]
