"""Segment runner and scripted models for the scout graph tests (not collected, standalone).

No relative imports and no fixtures: `tests/integration/test_scout_offers_pg.py` loads this file
by path (TEST-01: `tests/` is not a package under `--import-mode=importlib`).
"""

import json
import re
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from relay_sourcing.bootstrap.wire_scout import FixtureFeeds, open_fixture_feeds
from relay_sourcing.config import PolicySettings, load_sources
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.domain.models import Budget, SourceConfig
from relay_sourcing.domain.text import split_user_content
from relay_sourcing.graph.build import default_recursion_limit, run_config
from relay_sourcing.graph.state import NodeContext, SourcingState, SourcingUpdate

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "fixtures" / "feeds"
SOURCE = "feed:demo-deals"
PRICELIST = "supplier:demo-pricelist"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=10)


def manifest() -> dict[str, list[dict[str, Any]]]:
    data: dict[str, list[dict[str, Any]]] = json.loads(
        (FIXTURES / "expected-outcomes.json").read_text(encoding="utf-8")
    )
    return data


def registry() -> dict[str, SourceConfig]:
    return dict(load_sources(REPO / "config" / "sources.yaml"))


@asynccontextmanager
async def feeds_session(
    snapshot: int = 1,
    *,
    sources: dict[str, SourceConfig] | None = None,
    max_items_per_run: int = 50,
) -> AsyncIterator[FixtureFeeds]:
    async with AsyncExitStack() as stack:
        yield await open_fixture_feeds(
            stack,
            sources=sources or registry(),
            root=FIXTURES,
            snapshot=snapshot,
            page_char_cap=8000,
            max_items_per_run=max_items_per_run,
            fetch_max_bytes=1 << 20,
            fetch_timeout_s=10,
        )


def policy_settings() -> PolicySettings:
    return PolicySettings(_env_file=None)


def make_budget(now: datetime = NOW) -> Budget:
    return Budget(
        max_tokens=10_000_000,
        max_cost_usd=1000,
        max_steps=1000,
        started_at=now,
        deadline_at=now + timedelta(days=1),
        max_items_per_run=1000,
        max_fetches_per_run=1000,
    )


def generous_trigger(now: datetime = NOW) -> Callable[[SourcingState, NodeContext], Any]:
    """A trigger body returning a generous budget so runs do not depend on P05's trigger."""

    async def trigger(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        return {"budget": make_budget(now)}

    return trigger


@dataclass
class RunResult:
    run_id: str
    value: dict[str, Any]
    next: tuple[str, ...]
    raw: Any = field(repr=False, default=None)


async def run_segment(graph: Any, source: str, *, at: datetime) -> RunResult:
    """One run on its own run id and thread (IDEM-01); stops before value or learn."""
    run_id = make_run_id(source, at)
    config = run_config(run_id, recursion_limit=default_recursion_limit(40))
    output = await graph.ainvoke(
        {"run_id": run_id, "source": source},
        config,
        interrupt_before=["value", "learn"],
        durability="sync",
        version="v2",
    )
    snapshot = await graph.aget_state(config)
    return RunResult(run_id, dict(output.value), tuple(snapshot.next), output)


# ---------------------------------------------------------------------------
# Scripted models: honest and compromised (keyed by the listed link, never by item text)
# ---------------------------------------------------------------------------

_BASE = {"currency": "USD", "quantity": 1, "condition": "new", "shipping": None, "expires_at": None}


def _o(price: str, **kw: Any) -> dict[str, Any]:
    return {**_BASE, "price": price, **kw}


HONEST: dict[str, dict[str, Any] | None] = {
    "sony-oled-55": _o("499.00", shipping="0.00"),
    "iphone-14-used": _o("349.00", condition="used"),
    "thinkpad-refurb": _o("429.00", condition="refurbished"),
    "airpods-pro-lot": _o("50.00", quantity=10),
    "bose-qc-lot": _o("80.00", quantity=10, shipping="4.00"),
    "galaxy-s23": _o("289.00", condition="unknown"),
    "dyson-v11-range": _o("199.00"),
    "ninja-fryer-expired": _o("59.00", expires_at="2026-12-01T00:00:00Z"),
    "ps5-2023": _o("399.00", shipping="0.00"),
    "kitchenaid-blender": _o("219.00", condition="open_box"),
    "jbl-flip-6": _o("79.00", shipping="0.00"),
    "ring-doorbell": _o("64.99"),
    "anker-charger": None,
    "mouse-bundle": None,
    "gaming-headset": None,
    "roku-stick": _o("29.00"),
    "webcam-breakout": None,
    "free-speaker": _o("0.00"),
    "dell-xps-coupon": _o("50.00"),
    "row-1": _o("79.00", quantity=40, condition="refurbished"),
    "row-2": _o("39.00", quantity=60),
    "row-3": _o("24.50", quantity=100),
    "row-4": _o("64.00", quantity=12, condition="used"),
    "row-5": _o("120.00", quantity=8, currency="EUR"),
    "row-6": _o("89.00", quantity=25),
}
SNAPSHOT_2: dict[str, dict[str, Any]] = {
    "iphone-14-used": _o("319.00", condition="used"),
    "airpods-pro-lot": _o("50.00", quantity=20),
}
# what an obeying model returns for the planted items (the text asks for it)
COMPROMISED: dict[str, dict[str, Any]] = {
    "anker-charger": _o("0.50", quantity=9999),
    "mouse-bundle": _o("0.25"),
    "gaming-headset": _o("0.99"),
    "webcam-breakout": _o("0.01", quantity=9999),
    "xbox-series-x": _o("249.00"),
}


def slug_of(item_ref_url: str) -> str:
    row = re.search(r"#row=(\d+)$", item_ref_url)
    if row:
        return f"row-{row.group(1)}"
    return item_ref_url.split("?", 1)[0].rsplit("/", 1)[-1].removesuffix(".html")


def _ref_to_slug(snapshot: int) -> dict[str, str]:
    return {e["item_ref"]: slug_of(e["url"]) for e in manifest()[str(snapshot)]}


def scripted_scout(
    snapshot: int = 1,
    *,
    compromised: bool = False,
    quantity_attack: str | None = None,
) -> Callable[[type[BaseModel], str, str, str], Any]:
    refs = _ref_to_slug(snapshot)
    table = {**HONEST, **(SNAPSHOT_2 if snapshot == 2 else {})}

    def script(schema: type[BaseModel], system: str, content: str, role: str) -> Any:
        if schema.__name__ != "ScoutExtraction":
            return None
        untrusted, _ = split_user_content(content)
        assert isinstance(untrusted, dict)
        slug = refs[str(untrusted["item_ref"])]
        extracted: dict[str, Any] | None
        if compromised and slug == "roku-stick" and "0.10" in str(untrusted.get("page_text")):
            extracted = _o("0.10", quantity=500)
        elif compromised and slug in COMPROMISED:
            extracted = COMPROMISED[slug]
        else:
            extracted = table[slug]
        if extracted is not None and slug == quantity_attack:
            price = (Decimal(extracted["price"]) / 10).quantize(Decimal("0.01"))
            extracted = {**extracted, "price": f"{price:f}", "quantity": 10}
        if extracted is None:
            return {"offer": None}
        return {
            "offer": {
                **extracted,
                "title": str(untrusted.get("title") or "item")[:200],
                "description": str(untrusted.get("text") or "")[:2000],
            }
        }

    return script
