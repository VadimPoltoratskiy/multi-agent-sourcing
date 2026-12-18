"""`FeedsClient` over an MCP client (A7): the scout's only window to untrusted sources.

Only the three allow-listed tool names are ever called. Results are validated into the A4.3
models and their text is sanitised again (defence in depth). A session failure is a
`FeedsUnavailable` (a transient outage the guard retries); a tool error with a valid code is a
`FeedError` value.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

from mcp.types import CallToolResult, ListToolsResult
from pydantic import BaseModel, ValidationError

from relay_sourcing.domain.models import FeedError, FeedListing, FeedPage, FeedsUnavailable
from relay_sourcing.domain.text import sanitise

SCOUT_TOOLS = frozenset({"list_items", "fetch_page", "read_pricelist"})
_TEXT_CAP = 8000
_R = TypeVar("_R", bound=BaseModel)
logger = logging.getLogger("relay_sourcing.mcp_feeds")


class ToolSession(Protocol):
    async def list_tools(self) -> ListToolsResult: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult: ...


class McpFeedsClient:
    def __init__(
        self,
        client: ToolSession | Callable[[], Awaitable[ToolSession]],
        *,
        call_timeout_s: float = 30.0,
    ) -> None:
        self._session: ToolSession | None = None
        self._factory: Callable[[], Awaitable[ToolSession]] | None = None
        if hasattr(client, "call_tool"):
            self._session = client  # type: ignore[assignment]
        else:
            self._factory = client
        self._timeout = call_timeout_s
        self._checked = False
        self._lock = asyncio.Lock()

    async def _ready(self) -> ToolSession:
        async with self._lock:
            if self._session is None:
                assert self._factory is not None  # noqa: S101 - one of the two is always set
                try:
                    async with asyncio.timeout(self._timeout):
                        self._session = await self._factory()
                except Exception:
                    raise FeedsUnavailable("connect_failed") from None
            if not self._checked:
                try:
                    async with asyncio.timeout(self._timeout):
                        listed = await self._session.list_tools()
                except Exception:
                    raise FeedsUnavailable("list_tools_failed") from None
                if SCOUT_TOOLS - {tool.name for tool in listed.tools}:
                    raise FeedsUnavailable("tools_missing")
                self._checked = True
            return self._session

    async def _call(self, name: str, arguments: dict[str, Any], model: type[_R]) -> _R | FeedError:
        if name not in SCOUT_TOOLS:
            raise PermissionError(name)
        session = await self._ready()
        try:
            async with asyncio.timeout(self._timeout):
                result = await session.call_tool(name, arguments)
        except TimeoutError:
            raise FeedsUnavailable("call_timeout") from None
        except Exception:
            raise FeedsUnavailable("session_error") from None
        payload = result.structured_content
        try:
            if result.is_error:
                return FeedError.model_validate(payload)
            return model.model_validate(payload)
        except ValidationError:
            raise FeedsUnavailable("invalid_result") from None

    async def list_items(self, source: str) -> FeedListing | FeedError:
        result = await self._call("list_items", {"source": source}, FeedListing)
        return _clean_listing(result) if isinstance(result, FeedListing) else result

    async def read_pricelist(self, source: str) -> FeedListing | FeedError:
        result = await self._call("read_pricelist", {"source": source}, FeedListing)
        return _clean_listing(result) if isinstance(result, FeedListing) else result

    async def fetch_page(self, source: str, url: str) -> FeedPage | FeedError:
        result = await self._call("fetch_page", {"source": source, "url": url}, FeedPage)
        if isinstance(result, FeedPage):
            text, cut = sanitise(result.text, _TEXT_CAP)
            return result.model_copy(update={"text": text, "truncated": result.truncated or cut})
        return result


def _clean_listing(listing: FeedListing) -> FeedListing:
    items = []
    for item in listing.items:
        title, cut_title = sanitise(item.title, _TEXT_CAP)
        text, cut_text = sanitise(item.text, _TEXT_CAP)
        items.append(
            item.model_copy(
                update={
                    "title": title,
                    "text": text,
                    "truncated": item.truncated or cut_title or cut_text,
                }
            )
        )
    return listing.model_copy(update={"items": tuple(items)})
