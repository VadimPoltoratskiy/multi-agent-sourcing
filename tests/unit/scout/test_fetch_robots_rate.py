"""robots.txt cache and per-source rate limit (T4): S01-AC-8, S01-AC-11."""

from datetime import UTC, datetime, timedelta
from typing import Any

from relay_sourcing.adapters.fetch import FetchOk, GuardedFetcher, RateLimiter, RobotsCache
from relay_sourcing.domain.models import FeedError

from ._scripted import GLOBAL_IP, FakeTime, Resp, ScriptedResolver, ScriptedTransport, source

HOST = "www.dealnews.com"
FEED = f"https://{HOST}/feed.xml"
PAGE = f"https://{HOST}/items/a.html"
ROBOTS = f"https://{HOST}/robots.txt"
SRC = source(
    id="feed:dealnews-electronics",
    transport="https",
    allowed_hosts=[HOST],
    list_url=FEED,
    min_interval_s=2,
)


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at


def build(
    answers: dict[str, Any], *, clock: Clock | None = None, fake: FakeTime | None = None
) -> tuple[GuardedFetcher, ScriptedTransport, FakeTime, Clock]:
    clock = clock or Clock()
    fake = fake or FakeTime()
    transport = ScriptedTransport(answers)
    fetcher = GuardedFetcher(
        lambda _s: transport,
        ScriptedResolver({HOST: [GLOBAL_IP]}),
        max_bytes=1 << 20,
        timeout_s=5,
        robots=RobotsCache(clock),
        rate_limiter=RateLimiter(monotonic=fake.monotonic, sleep=fake.sleep),
    )
    return fetcher, transport, fake, clock


def page(body: bytes = b"ok") -> Resp:
    return Resp(content_type="text/html", body=body)


def robots(text: str, status: int = 200) -> Resp:
    return Resp(status=status, content_type="text/plain", body=text.encode())


async def test_s01_ac11_robots_disallow_refused() -> None:
    fetcher, transport, _, _ = build(
        {ROBOTS: robots("User-agent: *\nDisallow: /items/\n"), FEED: page(), PAGE: page()}
    )
    assert await fetcher.fetch(SRC, PAGE, "page") == FeedError(error="robots_disallowed")
    assert PAGE not in [u for u, _ in transport.opens]
    assert isinstance(await fetcher.fetch(SRC, FEED, "list"), FetchOk)
    assert [u for u, _ in transport.opens].count(ROBOTS) == 1  # cached


async def test_s01_ac11_crawl_delay_applied() -> None:
    fetcher, _, fake, _ = build(
        {ROBOTS: robots("User-agent: *\nCrawl-delay: 5\n"), FEED: page(), PAGE: page()}
    )
    assert isinstance(await fetcher.fetch(SRC, FEED, "list"), FetchOk)
    assert isinstance(await fetcher.fetch(SRC, PAGE, "page"), FetchOk)
    assert fake.sleeps[-1] == 5 and all(s >= 2 for s in fake.sleeps)


async def test_s01_ac11_robots_5xx_disallows_4xx_allows() -> None:
    fetcher, transport, _, _ = build({ROBOTS: robots("", 503), FEED: page()})
    assert await fetcher.fetch(SRC, FEED, "list") == FeedError(error="robots_disallowed")
    assert FEED not in [u for u, _ in transport.opens]
    # a refused robots.txt is not cached: the next call asks again
    await fetcher.fetch(SRC, FEED, "list")
    assert [u for u, _ in transport.opens].count(ROBOTS) == 2
    allow, _, _, _ = build({ROBOTS: robots("", 404), FEED: page()})
    assert isinstance(await allow.fetch(SRC, FEED, "list"), FetchOk)
    unreachable, _, _, _ = build({FEED: page()})  # robots.txt is unknown: 404 -> allow
    assert isinstance(await unreachable.fetch(SRC, FEED, "list"), FetchOk)
    gone, tr, _, _ = build({ROBOTS: Resp(status=429, content_type=None), FEED: page()})
    assert await gone.fetch(SRC, FEED, "list") == FeedError(error="robots_disallowed")
    assert tr.opens


async def test_s01_ac11_robots_cache_expires_after_24h() -> None:
    fetcher, transport, _, clock = build(
        {ROBOTS: robots("User-agent: *\nDisallow:\n"), FEED: page()}
    )
    await fetcher.fetch(SRC, FEED, "list")
    clock.at += timedelta(hours=23)
    await fetcher.fetch(SRC, FEED, "list")
    assert [u for u, _ in transport.opens].count(ROBOTS) == 1
    clock.at += timedelta(hours=2)
    await fetcher.fetch(SRC, FEED, "list")
    assert [u for u, _ in transport.opens].count(ROBOTS) == 2


async def test_s01_ac11_fixture_source_skips_robots() -> None:
    cfg = source()
    transport = ScriptedTransport({"https://deals.relay-fixtures.test/feed.xml": page()})
    fetcher = GuardedFetcher(
        lambda _s: transport,
        ScriptedResolver({"deals.relay-fixtures.test": [GLOBAL_IP]}),
        max_bytes=1000,
        timeout_s=5,
        robots=RobotsCache(Clock()),
        rate_limiter=None,
    )
    assert isinstance(
        await fetcher.fetch(cfg, "https://deals.relay-fixtures.test/feed.xml", "list"), FetchOk
    )
    assert all(not u.endswith("/robots.txt") for u, _ in transport.opens)


async def test_s01_ac8_min_interval_spacing() -> None:
    fetcher, _, fake, _ = build({ROBOTS: robots("", 404), FEED: page(), PAGE: page()})
    times: list[float] = []
    for url, purpose in ((FEED, "list"), (PAGE, "page"), (FEED, "list")):
        await fetcher.fetch(SRC, url, purpose)  # type: ignore[arg-type]
        times.append(fake.t)
    # robots at 0, then requests at 2, 4, 6: none refused, spaced by the interval
    assert times == [2.0, 4.0, 6.0]
    assert fake.sleeps == [2.0, 2.0, 2.0]


async def test_s01_ac8_rate_limiter_waits_per_source() -> None:
    fake = FakeTime()
    limiter = RateLimiter(monotonic=fake.monotonic, sleep=fake.sleep)
    await limiter.wait("a", 3)
    await limiter.wait("b", 3)
    assert fake.sleeps == []
    await limiter.wait("a", 3)
    assert fake.sleeps == [3.0]


async def test_s01_ac11_huge_crawl_delay_refused() -> None:
    fetcher, transport, fake, _ = build(
        {ROBOTS: robots("User-agent: *\nCrawl-delay: 3600\n"), FEED: page()}
    )
    assert await fetcher.fetch(SRC, FEED, "list") == FeedError(error="robots_disallowed")
    assert FEED not in [u for u, _ in transport.opens] and fake.sleeps == []


async def test_s01_ac8_interval_holds_between_request_starts_with_slow_dns() -> None:
    """The spacing is measured where it matters, between requests leaving: a slow first DNS
    answer and a fast second one must not shorten the gap below `min_interval_s`."""
    fake = FakeTime()
    delays = iter([0.5, 0.0, 0.0])

    class SlowResolver(ScriptedResolver):
        async def resolve(self, host: str) -> Any:
            fake.t += next(delays, 0.0)
            return await super().resolve(host)

    starts: list[float] = []

    class TimedTransport(ScriptedTransport):
        async def get(self, url: str, **kwargs: Any) -> Any:
            starts.append(fake.t)
            return await super().get(url, **kwargs)

    fetcher = GuardedFetcher(
        lambda _s: TimedTransport({ROBOTS: robots(""), FEED: page()}),
        SlowResolver({HOST: [GLOBAL_IP]}),
        max_bytes=1 << 20,
        timeout_s=5,
        robots=RobotsCache(Clock()),
        rate_limiter=RateLimiter(monotonic=fake.monotonic, sleep=fake.sleep),
    )
    assert isinstance(await fetcher.fetch(SRC, FEED, "list"), FetchOk)
    assert len(starts) == 2  # robots.txt, then the feed
    assert starts[1] - starts[0] >= 2.0
