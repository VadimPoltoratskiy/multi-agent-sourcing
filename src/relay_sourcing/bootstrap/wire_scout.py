"""wire_scout (T10): feeds client, shared chat and offer store, and the scout policies.

Demo mode reads the fixture tree through an in-process feeds-mcp session and never opens a
socket; worker and decider modes spawn the stdio feeds-mcp child on first use (SEC-SECRET).
"""

import logging
from collections.abc import Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import Client

from relay_sourcing.adapters.fetch import (
    FixtureResolver,
    FixtureRoute,
    FixtureTransport,
    GuardedFetcher,
    RefusingTransport,
    Transport,
)
from relay_sourcing.adapters.mcp_feeds import McpFeedsClient
from relay_sourcing.bootstrap.common import (
    ScoutWiring,
    WireContext,
    normalise_policy,
    scout_policy,
)
from relay_sourcing.domain.models import FeedsUnavailable, SourceConfig
from relay_sourcing.graph.deps import DedupDeps, NormaliseDeps, ScoutDeps
from relay_sourcing.mcp_servers.feeds import FeedsServerDeps, build_server

# Never connected to: https sources are served by `RefusingTransport` in fixture contexts, but
# the SEC-NET guard still needs a globally routable answer to reach it (`fetch_failed`).
_PLACEHOLDER_ADDRESS = "93.184.216.34"


@dataclass(frozen=True)
class FixtureFeeds:
    client: McpFeedsClient
    transport: FixtureTransport


class _DemoResolver:
    """Fixture table first; https sources' hosts resolve to a placeholder (never connected)."""

    def __init__(self, table: FixtureResolver, https_hosts: frozenset[str]) -> None:
        self._table = table
        self._https_hosts = https_hosts

    async def resolve(self, host: str) -> Sequence[str]:
        found = await self._table.resolve(host)
        if found:
            return found
        if host.lower().rstrip(".") in self._https_hosts:
            return (_PLACEHOLDER_ADDRESS,)
        return ()


async def open_fixture_feeds(
    stack: AsyncExitStack,
    *,
    sources: Mapping[str, SourceConfig],
    root: Path,
    snapshot: int,
    page_char_cap: int,
    max_items_per_run: int,
    fetch_max_bytes: int,
    fetch_timeout_s: int,
    routes: Mapping[str, Mapping[str, FixtureRoute]] | None = None,
    resolver_table: Mapping[str, Sequence[str]] | None = None,
) -> FixtureFeeds:
    """In-process feeds-mcp session over a fixture tree; no socket, whatever the registry says."""
    transport = FixtureTransport(root, snapshot, routes)
    refusing = RefusingTransport()
    table = (
        FixtureResolver(resolver_table)
        if resolver_table is not None
        else FixtureResolver.from_file(Path(root) / "resolver.json")
    )
    https_hosts = frozenset(
        host.lower()
        for cfg in sources.values()
        if cfg.transport == "https"
        for host in cfg.allowed_hosts
    )

    def transport_for(source: SourceConfig) -> Transport:
        return transport if source.transport == "fixture" else refusing

    fetcher = GuardedFetcher(
        transport_for,
        _DemoResolver(table, https_hosts),
        max_bytes=fetch_max_bytes,
        timeout_s=fetch_timeout_s,
        robots=None,
        rate_limiter=None,
    )
    server = build_server(
        FeedsServerDeps(
            sources=sources,
            fetcher=fetcher,
            page_char_cap=page_char_cap,
            max_items_per_run=max_items_per_run,
            logger=logging.getLogger("relay_sourcing.feeds"),
        )
    )
    session = await stack.enter_async_context(Client(server))
    return FixtureFeeds(client=McpFeedsClient(session), transport=transport)


class _ClosedFeeds:
    """Decider processes never scout: every call is refused (no child, no network)."""

    async def list_tools(self) -> Any:
        raise FeedsUnavailable("decider_no_feeds")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        raise FeedsUnavailable("decider_no_feeds")


async def provide(ctx: WireContext) -> ScoutWiring:
    policy = ctx.policy
    feeds: McpFeedsClient
    if ctx.mode == "demo":
        feeds = (
            await open_fixture_feeds(
                ctx.stack,
                sources=ctx.sources,
                root=policy.fixtures_dir,
                snapshot=policy.fixture_snapshot,
                page_char_cap=policy.page_char_cap,
                max_items_per_run=policy.max_items_per_run,
                fetch_max_bytes=policy.fetch_max_bytes,
                fetch_timeout_s=policy.fetch_timeout_s,
            )
        ).client
    elif ctx.mode == "worker":
        # Spawned here, in the runtime's own task: the exit stack closes the client in this task
        # (anyio refuses to close a scope entered in a graph node task).
        feeds = McpFeedsClient(await ctx.spawn("feeds", {}))
    else:  # decider: the scout never runs there
        feeds = McpFeedsClient(_ClosedFeeds())
    return ScoutWiring(
        scout=ScoutDeps(feeds=feeds, chat=ctx.chat),
        dedup=DedupDeps(offers=ctx.offers),
        normalise=NormaliseDeps(chat=ctx.chat, offers=ctx.offers),
        scout_policy=scout_policy(policy, ctx.sources),
        normalise_policy=normalise_policy(policy, ctx.categories),
    )
