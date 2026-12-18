"""ops-mcp (DESIGN 3.3, ADR-010, SPEC-04 C7): the only outward-acting server.

Four tools, called by graph code only, never bound to a model: `post_approval_card`,
`update_card`, `create_draft_po` and `post_confirmation`. Every handler re-validates its arguments
(mcp 2.x does not), checks the stored decision server-side for the gated tools (INV-AC10) and
returns the C7 error shape `{"error": {"code", "offer_id"}}`: never SQL, a stack trace, a token or
Slack's raw error. stdout is the protocol channel: logging and console cards go to stderr only.
`main` reads only `OpsSettings` (A13.6) with `_env_file=None` (a child never reads a `.env`).
"""

import asyncio
import json
import logging
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO, runtime_checkable

import yaml
from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ValidationError

from relay_sourcing.adapters.console_slack import ConsolePoster
from relay_sourcing.adapters.postgres.approval import PostgresOpsStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.slack_cards import (
    CardView,
    PosterError,
    build_card_view,
    final_view,
)
from relay_sourcing.config import OpsSettings, load_categories
from relay_sourcing.domain.approval import (
    BuyerRegistry,
    BuyersFileError,
    draft_po_quantity,
    effective_expiry,
    landed_cost,
    parse_buyers,
    po_value,
    within_max_po,
)
from relay_sourcing.domain.ids import po_id
from relay_sourcing.domain.models import (
    ApprovalCard,
    ApprovalLogEntry,
    CardRef,
    CardStatus,
    CardUpdate,
    Clock,
    Confirmation,
    Decision,
    DraftPO,
    Opportunity,
    OpsErrorCode,
    StoreUnavailable,
)

log = logging.getLogger("relay_sourcing.ops_mcp")

ACTOR = "ops-mcp"
TOOL_NAMES = ("post_approval_card", "update_card", "create_draft_po", "post_confirmation")
_OFFER_ID = re.compile(r"^[0-9a-f]{64}$")
_CHANNEL = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_TS = re.compile(r"^\d{1,12}\.\d{6}$")
_UPDATE_STATUSES = ("rejected", "expired", "po_refused")
_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
_MESSAGES: dict[str, str] = {
    "unknown_offer": "no such offer",
    "no_card": "no card for this offer",
    "not_approved": "the offer has no approve or edit decision",
    "quantity_exceeds_offer": "the quantity exceeds the offer quantity",
    "exceeds_max_po": "the PO value exceeds the buyer limit",
    "no_draft_po": "no draft PO exists for this offer",
    "slack_unavailable": "the card could not be posted",
    "store_unavailable": "the store is unavailable",
    "invalid_argument": "the arguments are invalid",
}

PlanDraftPO = Callable[[Decision, Opportunity], DraftPO | OpsErrorCode]


@runtime_checkable
class OpsStore(Protocol):
    """Domain-typed store used by the tools; implementations match it structurally."""

    async def load_opportunity(self, offer_id: str) -> Opportunity | None: ...

    async def get_card(self, offer_id: str) -> ApprovalCard | None: ...

    async def insert_card(self, card: ApprovalCard) -> ApprovalCard: ...

    async def set_card_status(self, offer_id: str, status: CardStatus) -> bool: ...

    async def get_decision(self, offer_id: str) -> Decision | None: ...

    async def get_draft_po(self, offer_id: str) -> DraftPO | None: ...

    async def create_draft_po(
        self, offer_id: str, plan: PlanDraftPO
    ) -> tuple[DraftPO, bool] | OpsErrorCode: ...

    async def claim_confirmation(self, offer_id: str, at: datetime) -> bool: ...

    async def release_confirmation(self, offer_id: str) -> None: ...

    async def append_log(self, entry: ApprovalLogEntry) -> None: ...


@runtime_checkable
class CardPoster(Protocol):
    async def post(self, view: CardView) -> tuple[str, str]: ...

    async def update(self, channel: str, ts: str, view: CardView) -> None: ...


@dataclass(frozen=True)
class OpsServerDeps:
    store: OpsStore
    poster: CardPoster
    buyers: BuyerRegistry
    now: Clock
    ttl_h: int
    demo_decisions_allowed: bool


def _error(code: OpsErrorCode, offer_id: str | None = None) -> CallToolResult:
    payload: dict[str, Any] = {"error": {"code": code, "offer_id": offer_id}}
    return CallToolResult(
        is_error=True,
        content=[TextContent(type="text", text=_MESSAGES[code])],
        structured_content=payload,
    )


def _ok(model: BaseModel) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=model.model_dump(mode="json"),
    )


def _valid_offer_id(value: Any) -> str | None:
    return value if isinstance(value, str) and _OFFER_ID.fullmatch(value) else None


def build_server(deps: OpsServerDeps) -> MCPServer:
    server = MCPServer("ops-mcp")
    store = deps.store

    async def record(
        offer_id: str, event: Any, *, code: str | None = None, via: Any = None
    ) -> None:
        await store.append_log(
            ApprovalLogEntry(
                at=deps.now(), offer_id=offer_id, event=event, actor=ACTOR, via=via, code=code
            )
        )

    async def guarded(
        offer_id: str | None, work: Callable[[], Awaitable[CallToolResult]]
    ) -> CallToolResult:
        try:
            return await work()
        except StoreUnavailable:
            return _error("store_unavailable", offer_id)
        except PosterError as exc:
            log.warning("card poster failed code=%s", exc.code)
            return _error("slack_unavailable", offer_id)

    async def post_approval_card(
        opportunity: Any = None, run_id: Any = None, thread_id: Any = None
    ) -> CallToolResult:
        try:
            parsed = Opportunity.model_validate_json(json.dumps(opportunity), strict=True)
        except (ValidationError, TypeError, ValueError):
            return _error("invalid_argument")
        offer_id = parsed.offer.offer_id
        if not (run_id == thread_id == parsed.run_id):
            return _error("invalid_argument", offer_id)

        async def work() -> CallToolResult:
            existing = await store.get_card(offer_id)
            if existing is not None and existing.message_ts:
                await record(offer_id, "card_reused")
                return _ok(_card_ref(existing, reused=True))
            stored = await store.load_opportunity(offer_id)
            if stored is None:
                return _error("unknown_offer", offer_id)
            now = deps.now()
            expires = effective_expiry(stored.offer.expires_at, now, deps.ttl_h)
            channel, ts = await deps.poster.post(build_card_view(stored, expires))
            if not _CHANNEL.fullmatch(channel) or not _TS.fullmatch(ts):
                log.warning("card poster returned a malformed reference")
                return _error("slack_unavailable", offer_id)
            card = ApprovalCard(
                offer_id=offer_id,
                run_id=stored.run_id,
                thread_id=stored.run_id,
                category=stored.category,
                channel=channel,
                message_ts=ts,
                posted_at=now,
                effective_expires_at=expires,
                status="pending",
                offer_quantity=stored.offer.quantity,
                unit_price=stored.offer.price,
                unit_shipping=stored.margin.shipping,
            )
            kept = await store.insert_card(card)
            if kept != card:  # another process recorded a card first: its reference wins
                await record(offer_id, "card_reused")
                return _ok(_card_ref(kept, reused=True))
            await record(offer_id, "card_posted")
            return _ok(_card_ref(kept, reused=False))

        return await guarded(offer_id, work)

    async def create_draft_po(offer_id: Any = None) -> CallToolResult:
        oid = _valid_offer_id(offer_id)
        if oid is None:
            return _error("invalid_argument")

        def plan(decision: Decision, opportunity: Opportunity) -> DraftPO | OpsErrorCode:
            if decision.action not in ("approve", "edit"):
                return "not_approved"
            offer = opportunity.offer
            quantity = draft_po_quantity(decision, offer.quantity)
            if quantity > offer.quantity:
                return "quantity_exceeds_offer"
            value = po_value(quantity, offer.price)
            buyer = deps.buyers.by_id(decision.buyer_id)
            if buyer is not None:
                if not within_max_po(value, buyer.max_po):
                    return "exceeds_max_po"
            elif not (decision.via == "demo" and deps.demo_decisions_allowed):
                return "exceeds_max_po"
            shipping = opportunity.margin.shipping
            action = "approve" if decision.action == "approve" else "edit"
            return DraftPO(
                offer_id=oid,
                po_id=po_id(oid),
                buyer_id=decision.buyer_id,
                decision_action=action,
                quantity=quantity,
                unit_price=offer.price,
                unit_shipping=shipping,
                po_value=value,
                landed_cost=landed_cost(quantity, offer.price, shipping),
                category=opportunity.category,
                source=offer.source,
                url=offer.url,
                status="draft",
                created_at=deps.now(),
            )

        async def work() -> CallToolResult:
            result = await store.create_draft_po(oid, plan)
            if isinstance(result, str):
                await record(oid, "draft_po_refused", code=result)
                return _error(result, oid)
            po, created = result
            await record(oid, "draft_po_created", code=None if created else "reused")
            return _ok(po)

        return await guarded(oid, work)

    async def post_confirmation(offer_id: Any = None) -> CallToolResult:
        oid = _valid_offer_id(offer_id)
        if oid is None:
            return _error("invalid_argument")

        async def work() -> CallToolResult:
            decision = await store.get_decision(oid)
            if decision is None or decision.action not in ("approve", "edit"):
                return _error("not_approved", oid)
            po = await store.get_draft_po(oid)
            if po is None:
                return _error("no_draft_po", oid)
            card = await store.get_card(oid)
            opportunity = await store.load_opportunity(oid)
            if card is None:
                return _error("no_card", oid)
            if opportunity is None:
                return _error("unknown_offer", oid)
            if not await store.claim_confirmation(oid, deps.now()):
                return _ok(Confirmation(offer_id=oid, posted=False, reused=True))
            view = final_view(
                opportunity,
                card.effective_expires_at,
                state="approved",
                buyer_id=decision.buyer_id,
                po=po,
            )
            try:
                await deps.poster.update(card.channel, card.message_ts, view)
            except PosterError as exc:
                await store.release_confirmation(oid)
                log.warning("confirmation post failed code=%s", exc.code)
                return _error("slack_unavailable", oid)
            await store.set_card_status(oid, "confirmed")
            await record(oid, "confirmation_posted", via=decision.via)
            return _ok(Confirmation(offer_id=oid, posted=True, reused=False))

        return await guarded(oid, work)

    async def update_card(
        offer_id: Any = None, status: Any = None, code: Any = None
    ) -> CallToolResult:
        oid = _valid_offer_id(offer_id)
        if oid is None or status not in _UPDATE_STATUSES:
            return _error("invalid_argument", oid)
        if code is not None and not (isinstance(code, str) and re.fullmatch(r"[a-z_]{1,64}", code)):
            return _error("invalid_argument", oid)

        async def work() -> CallToolResult:
            card = await store.get_card(oid)
            if card is None:
                return _error("no_card", oid)
            opportunity = await store.load_opportunity(oid)
            if opportunity is None:
                return _error("unknown_offer", oid)
            decision = await store.get_decision(oid)
            changed = card.status != status
            note: str | None = code if status == "po_refused" else status
            if changed:
                view = final_view(
                    opportunity,
                    card.effective_expires_at,
                    state=status,
                    buyer_id=decision.buyer_id if decision else None,
                    reason=decision.reason if decision else None,
                    code=code,
                )
                try:
                    await deps.poster.update(card.channel, card.message_ts, view)
                except PosterError as exc:
                    if exc.code not in ("message_not_found", "cant_update_message"):
                        raise
                    note = exc.code  # the message is gone: record the status, no retry loop
                await store.set_card_status(oid, status)
            await record(oid, "card_updated", code=note)
            return _ok(CardUpdate(offer_id=oid, status=status, updated=changed))

        return await guarded(oid, work)

    for fn in (post_approval_card, update_card, create_draft_po, post_confirmation):
        server.add_tool(fn, name=fn.__name__, annotations=_ANNOTATIONS)
    return server


def _card_ref(card: ApprovalCard, *, reused: bool) -> CardRef:
    return CardRef(
        offer_id=card.offer_id,
        channel=card.channel,
        message_ts=card.message_ts,
        effective_expires_at=card.effective_expires_at,
        reused=reused,
    )


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------


def make_poster(settings: OpsSettings, *, console_stream: TextIO | None = None) -> CardPoster:
    """Slack in socket/http mode, else the console poster on `console_stream` (default: the
    current `sys.stderr`; stdout is the protocol channel and is never used)."""
    if settings.slack_mode == "console":
        return ConsolePoster(console_stream if console_stream is not None else sys.stderr)
    if settings.slack_bot_token is None or not settings.slack_channel:
        raise ValueError("RELAY_SLACK_BOT_TOKEN and RELAY_SLACK_CHANNEL are required")
    from slack_sdk.web.async_client import AsyncWebClient

    from relay_sourcing.adapters.slack_app import SlackPoster, quiet_slack_loggers

    quiet_slack_loggers()  # their DEBUG output carries request bodies and tokens
    client = AsyncWebClient(
        token=settings.slack_bot_token.get_secret_value(), base_url="https://slack.com/api/"
    )
    return SlackPoster(client, settings.slack_channel)


def demo_decisions_allowed(settings: OpsSettings) -> bool:
    """`via=demo` may skip `max_po` only when this server itself runs on fake providers."""
    return settings.model_provider == "fake" and settings.specialist_provider == "fake"


def _refuse(message: str) -> int:
    print(f"ops-mcp: {message}", file=sys.stderr)
    return 1


def _clock(settings: OpsSettings) -> Clock:
    fixed = settings.now
    return (lambda: fixed) if fixed is not None else (lambda: datetime.now(UTC))


def _load_buyers(settings: OpsSettings) -> BuyerRegistry:
    categories = load_categories(Path(settings.categories_file))
    return parse_buyers(
        yaml.safe_load(Path(settings.buyers_file).read_text(encoding="utf-8")), categories
    )


async def _serve(settings: OpsSettings, buyers: BuyerRegistry, poster: CardPoster) -> int:
    if settings.database_url is None:
        return _refuse("setting RELAY_DATABASE_URL is required")
    pool = await open_pool(settings.database_url, name="ops")
    try:
        server = build_server(
            OpsServerDeps(
                store=PostgresOpsStore(pool),
                poster=poster,
                buyers=buyers,
                now=_clock(settings),
                ttl_h=settings.approval_ttl_h,
                demo_decisions_allowed=demo_decisions_allowed(settings),
            )
        )
        await server.run_stdio_async()
        return 0
    finally:
        await pool.close()


def main() -> int:
    settings = OpsSettings(_env_file=None)
    logging.basicConfig(stream=sys.stderr, level=settings.log_level.upper())
    if settings.database_url is None:
        return _refuse("setting RELAY_DATABASE_URL is required")
    try:
        buyers = _load_buyers(settings)
    except BuyersFileError as exc:
        return _refuse(f"buyers file invalid: entry {exc.entry}: {exc.field}")
    except Exception as exc:
        return _refuse(f"configuration unreadable ({type(exc).__name__})")
    try:
        poster = make_poster(settings)
    except ValueError as exc:
        return _refuse(str(exc))
    return asyncio.run(_serve(settings, buyers, poster))


if __name__ == "__main__":
    raise SystemExit(main())
