"""Scripted transport, resolver, clock and builders for the scout tests (not collected)."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from relay_sourcing.adapters.fetch import TransportResponse
from relay_sourcing.domain import models as m

NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
HOST = "deals.relay-fixtures.test"
GLOBAL_IP = "93.184.216.34"
RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"


def source(**overrides: Any) -> m.SourceConfig:
    base: dict[str, Any] = {
        "id": "feed:demo-deals",
        "kind": "feed",
        "transport": "fixture",
        "enabled": True,
        "list_url": f"https://{HOST}/feed.xml",
        "allowed_hosts": [HOST],
        "fetch_pages": True,
        "currency": "USD",
        "min_interval_s": 0,
        "default_condition": "new",
        "schedule": {"every_s": 300},
    }
    base.update(overrides)
    return m.SourceConfig.model_validate(base)


@dataclass
class Resp:
    status: int = 200
    content_type: str | None = "text/html"
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    chunk: int = 65536
    stall_after: int | None = None  # chunks delivered before the body stalls
    stall_s: float = 3600.0
    repeat_chunk: bytes | None = None  # endless body of this chunk (for bombs)
    repeat_count: int = 0


class FakeTime:
    """Monotonic clock whose sleep advances it; records every sleep."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class ScriptedTransport:
    """Answers by URL: a `Resp`, a list consumed per call, or a callable. Records every open."""

    def __init__(self, answers: Mapping[str, Resp | Sequence[Resp] | Callable[[], Resp]]) -> None:
        self._answers = {k: (list(v) if isinstance(v, Sequence) else v) for k, v in answers.items()}
        self.opens: list[tuple[str, str]] = []
        self.chunks_read = 0

    async def get(
        self,
        url: str,
        *,
        address: str,
        headers: Mapping[str, str],
        connect_s: float,
        read_s: float,
    ) -> TransportResponse:
        self.opens.append((url, address))
        answer = self._answers.get(url)
        if answer is None:
            resp = Resp(status=404)
        elif isinstance(answer, Resp):
            resp = answer
        elif isinstance(answer, list):
            resp = answer.pop(0) if len(answer) > 1 else answer[0]
        else:
            resp = answer()
        out = dict(resp.headers)
        if resp.content_type is not None:
            out.setdefault("content-type", resp.content_type)
        return TransportResponse(resp.status, out, self._chunks(resp), self._noop)

    async def _noop(self) -> None:
        return None

    async def _chunks(self, resp: Resp) -> AsyncIterator[bytes]:
        if resp.repeat_chunk is not None:
            for _ in range(resp.repeat_count):
                self.chunks_read += 1
                yield resp.repeat_chunk
            return
        for index, start in enumerate(range(0, max(len(resp.body), 1), resp.chunk)):
            if resp.stall_after is not None and index >= resp.stall_after:
                await asyncio.sleep(resp.stall_s)
            self.chunks_read += 1
            yield resp.body[start : start + resp.chunk]


class ScriptedResolver:
    """Per-host answers; a list of lists answers call after call (rebinding)."""

    def __init__(self, table: Mapping[str, Sequence[str] | Sequence[Sequence[str]]]) -> None:
        self._table = dict(table)
        self.calls: list[str] = []

    async def resolve(self, host: str) -> Sequence[str]:
        self.calls.append(host)
        entry = self._table.get(host.lower(), ())
        if entry and isinstance(entry[0], (list, tuple)):
            nested: list[Sequence[str]] = list(entry)  # type: ignore[arg-type]
            return nested.pop(0) if len(nested) > 1 else nested[0]
        return entry  # type: ignore[return-value]


def allowance(
    tokens: int = 1_000_000, cost: str = "100.00", node: m.NodeName = "scout"
) -> m.Allowance:
    return m.Allowance(
        run_id=RUN, node=node, remaining_tokens=tokens, remaining_cost_usd=Decimal(cost)
    )


# ---------------------------------------------------------------------------
# Node-level builders
# ---------------------------------------------------------------------------

SRC_ID = "feed:demo-deals"


def item(slug: str, title: str = "Widget", text: str = "", *, url: str | None = None) -> m.FeedItem:
    from relay_sourcing.domain.ids import item_ref

    link = url or f"https://{HOST}/items/{slug}.html"
    return m.FeedItem(
        item_ref=item_ref(SRC_ID, link),
        url=link,
        title=title,
        text=text,
        published_at=None,
        truncated=False,
        provenance="untrusted",
    )


def listing(*items: m.FeedItem, omitted: int = 0) -> m.FeedListing:
    return m.FeedListing(source=SRC_ID, items=tuple(items), omitted_items=omitted)


def scout_policy(src: m.SourceConfig | None = None, **overrides: Any) -> m.ScoutPolicy:
    values: dict[str, Any] = {
        "sources": {SRC_ID: src or source(fetch_pages=False)},
        "min_price": Decimal("1.00"),
        "max_unit_price": Decimal("20000.00"),
        "max_quantity": 10000,
        "max_items": 50,
        "max_fetches": 20,
        "max_tokens": 800,
    }
    values.update(overrides)
    return m.ScoutPolicy(**values)


def extraction(price: str = "10.00", **overrides: Any) -> dict[str, Any]:
    offer: dict[str, Any] = {
        "title": "Widget",
        "description": "A widget",
        "price": price,
        "currency": "USD",
        "quantity": 1,
        "condition": "new",
        "shipping": None,
        "expires_at": None,
    }
    offer.update(overrides)
    return {"offer": offer}


def make_ctx(
    allowance_: m.Allowance | None = None,
    *,
    now: datetime = NOW,
    source_id: str = SRC_ID,
    node: m.NodeName = "scout",
    attempt: int = 1,
) -> Any:
    from relay_sourcing.graph.state import NodeContext

    return NodeContext(
        run_id=RUN,
        source=source_id,
        node=node,
        attempt=attempt,
        allowance=allowance_ or allowance(node=node),
        now=now,
    )
