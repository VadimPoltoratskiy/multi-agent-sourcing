"""Slack adapter (SPEC-04, SEC-SL): the card poster and the interaction app (Block Kit + modals).

`SlackPoster` posts and updates cards (never unfurls). `build_app` returns a Bolt `AsyncApp`
whose five handlers are thin: they acknowledge first, resolve the verified `(team_id, user_id)`,
and hand the decision to the injected `decision_path` (the one decision path). Request signatures
are always verified (the 5-minute timestamp window is Bolt's); authorisation never calls Slack
(`auth.test`), the bot token is injected. Nothing from a payload except the verified identity and
the `offer_id` is trusted: button values and modal metadata are re-checked against stored rows.
Raw payloads, `trigger_id`, `response_url` and tokens are never logged.

ARCH-04: no `bootstrap` or `config` import; tokens and callbacks arrive as arguments.
"""

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from slack_bolt.async_app import AsyncAck, AsyncApp
from slack_bolt.authorization import AuthorizeResult
from slack_bolt.request.async_request import AsyncBoltRequest
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from relay_sourcing.adapters.slack_cards import (
    CardView,
    PosterError,
    edit_modal,
    reject_modal,
    to_blocks,
)
from relay_sourcing.domain.approval import BuyerRegistry, clean_reason, outcome_message
from relay_sourcing.domain.models import (
    ApprovalCard,
    ApprovalLogEntry,
    Buyer,
    Clock,
    DecisionOutcome,
    DecisionRequest,
    RefusalCode,
    StoreUnavailable,
)
from relay_sourcing.domain.text import escape_mrkdwn
from relay_sourcing.ports import DecisionStore

log = logging.getLogger("relay_sourcing.slack_app")

SLACK_API = "https://slack.com/api/"
_OFFER_ID = re.compile(r"^[0-9a-f]{64}$")
_SLACK_ID = re.compile(r"^[A-Za-z0-9]{1,32}$")
_KEPT_CODES = frozenset({"message_not_found", "cant_update_message"})
_QUIET_LOGGERS = (
    "slack_bolt",
    "slack_sdk",
    "aiohttp",
    "aiohttp.access",
    "aiohttp.client",
    "aiohttp.server",
    "aiohttp.web",
)
QUANTITY_ERROR = "Enter a whole number from 1 to {top}."
REASON_ERROR = "Give a reason (up to 500 characters)."


def quiet_slack_loggers() -> None:
    """Pin the third-party loggers at WARNING or above: their DEBUG output carries bodies."""
    for name in _QUIET_LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(max(logging.WARNING, logger.level))


# ---------------------------------------------------------------------------
# Poster
# ---------------------------------------------------------------------------


class SlackPoster:
    """`CardPoster` for ops-mcp: posts and updates cards with link and media unfurling off."""

    def __init__(self, client: AsyncWebClient, channel: str) -> None:
        self._client = client
        self._channel = channel

    @staticmethod
    def _code(exc: Exception) -> str:
        if isinstance(exc, SlackApiError):
            error = exc.response.get("error") if exc.response is not None else None
            if isinstance(error, str) and error in _KEPT_CODES:
                return error
        return "slack_unavailable"

    async def post(self, view: CardView) -> tuple[str, str]:
        text, blocks = to_blocks(view)
        failed: str | None = None
        response: Any = None
        try:
            response = await self._client.chat_postMessage(
                channel=self._channel,
                text=text,
                blocks=blocks,
                unfurl_links=False,
                unfurl_media=False,
            )
        except Exception as exc:
            failed = self._code(exc)
        if failed is not None:  # raised outside `except`: no exception chain carries the cause
            raise PosterError(failed)
        channel, ts = response.get("channel"), response.get("ts")
        if not isinstance(channel, str) or not isinstance(ts, str):
            raise PosterError("bad_response")
        return channel, ts

    async def update(self, channel: str, ts: str, view: CardView) -> None:
        text, blocks = to_blocks(view)
        failed: str | None = None
        try:
            await self._client.chat_update(
                channel=channel,
                ts=ts,
                text=text,
                blocks=blocks,
                unfurl_links=False,
                unfurl_media=False,
            )
        except Exception as exc:
            failed = self._code(exc)
        if failed is not None:
            raise PosterError(failed)


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HandlerDeps:
    decision_path: Callable[[DecisionRequest], Awaitable[DecisionOutcome]]
    decisions: DecisionStore
    buyers: BuyerRegistry
    client: AsyncWebClient
    now: Clock


def slack_identity(body: Mapping[str, Any]) -> tuple[str, str] | None:
    """The verified `(team_id, user_id)`: `user.team_id` (fallback `team.id`) and `user.id`.

    A user whose `team_id` differs from the payload's `team.id` (an external organisation in a
    shared channel) has no identity here. Names, usernames and button values never identify.
    """
    user, team = body.get("user"), body.get("team")
    if not isinstance(user, Mapping):
        return None
    user_id = user.get("id")
    user_team = user.get("team_id")
    body_team = team.get("id") if isinstance(team, Mapping) else None
    if isinstance(user_team, str) and isinstance(body_team, str) and user_team != body_team:
        return None
    team_id = user_team if isinstance(user_team, str) else body_team
    if not isinstance(user_id, str) or not isinstance(team_id, str):
        return None
    if not (_SLACK_ID.fullmatch(user_id) and _SLACK_ID.fullmatch(team_id)):
        return None
    return team_id, user_id


def _click_offer_id(body: Mapping[str, Any]) -> str | None:
    actions = body.get("actions")
    first = actions[0] if isinstance(actions, list) and actions else None
    value = first.get("value") if isinstance(first, Mapping) else None
    return value if isinstance(value, str) and _OFFER_ID.fullmatch(value) else None


def _view(body: Mapping[str, Any]) -> Mapping[str, Any]:
    view = body.get("view")
    return view if isinstance(view, Mapping) else {}


def _submit_offer_id(view: Mapping[str, Any]) -> str | None:
    try:
        meta = json.loads(view.get("private_metadata") or "")
    except (TypeError, ValueError):
        return None
    value = meta.get("offer_id") if isinstance(meta, dict) else None
    return value if isinstance(value, str) and _OFFER_ID.fullmatch(value) else None


def _state_text(view: Mapping[str, Any], block_id: str, action_id: str) -> str | None:
    try:
        value = view["state"]["values"][block_id][action_id]["value"]
    except (KeyError, TypeError):
        return None
    return value if isinstance(value, str) else None


def _whole_number(text: str) -> bool:
    trimmed = text.strip()
    return bool(trimmed) and trimmed.isascii() and trimmed.isdigit() and int(trimmed) >= 1


def _top_quantity(view: Mapping[str, Any]) -> str:
    try:
        top = view["blocks"][0]["element"]["max_value"]
    except (KeyError, IndexError, TypeError):
        return "its maximum"
    return top if isinstance(top, str) and top.isdigit() else "its maximum"


async def _tell(deps: HandlerDeps, user_id: str | None, channel: str | None, text: str) -> None:
    """Ephemeral message to the actor in the card's channel; a DM when the channel is unknown."""
    if user_id is None:
        return
    safe = escape_mrkdwn(text)
    try:
        if channel:
            await deps.client.chat_postEphemeral(channel=channel, user=user_id, text=safe)
        else:
            await deps.client.chat_postMessage(
                channel=user_id, text=safe, unfurl_links=False, unfurl_media=False
            )
    except Exception as exc:
        log.warning("ephemeral message failed error_type=%s", type(exc).__name__)


async def _log_refusal(
    deps: HandlerDeps, offer_id: str | None, identity: tuple[str, str] | None, code: RefusalCode
) -> None:
    if offer_id is None:
        return
    actor = f"slack:{identity[0]}:{identity[1]}" if identity else "slack:unverified"
    try:
        await deps.decisions.log_event(
            ApprovalLogEntry(
                at=deps.now(),
                offer_id=offer_id,
                event="decision_refused",
                actor=actor,
                via="slack",
                code=code,
            )
        )
    except Exception as exc:
        log.warning("approval log write failed error_type=%s", type(exc).__name__)


async def _authorise_click(
    deps: HandlerDeps, body: Mapping[str, Any]
) -> tuple[Buyer, ApprovalCard, str] | tuple[None, None, str]:
    """Permission check for a click that opens a modal: `(buyer, card, offer_id)` or a refusal.

    On refusal the third element is the message for the actor (an ephemeral text, never a modal).
    """
    offer_id = _click_offer_id(body)
    identity = slack_identity(body)
    buyer = deps.buyers.by_slack(*identity) if identity else None
    if buyer is None:
        await _log_refusal(deps, offer_id, identity, "unknown_buyer")
        return None, None, outcome_message("refused", "unknown_buyer", None, card=None)
    try:
        card = await deps.decisions.card(offer_id) if offer_id else None
    except StoreUnavailable:
        return None, None, outcome_message("store_unavailable", None, None, card=None)
    if card is None or card.status != "pending":
        await _log_refusal(deps, offer_id, identity, "no_pending_card")
        return None, None, outcome_message("refused", "no_pending_card", None, card=None)
    if card.category not in buyer.categories:
        await _log_refusal(deps, offer_id, identity, "category")
        return None, None, outcome_message("refused", "category", None, card=card)
    return buyer, card, card.offer_id


def _channel_of(body: Mapping[str, Any]) -> str | None:
    channel = body.get("channel")
    value = channel.get("id") if isinstance(channel, Mapping) else None
    return value if isinstance(value, str) and _SLACK_ID.fullmatch(value) else None


async def on_approve(deps: HandlerDeps, ack: AsyncAck, body: Mapping[str, Any]) -> None:
    await ack()
    identity = slack_identity(body)
    offer_id = _click_offer_id(body)
    user_id = identity[1] if identity else None
    if offer_id is None:
        await _tell(
            deps,
            user_id,
            _channel_of(body),
            outcome_message("refused", "no_pending_card", None, card=None),
        )
        return
    request = DecisionRequest(
        offer_id=offer_id,
        action="approve",
        via="slack",
        slack_team_id=identity[0] if identity else None,
        slack_user_id=user_id,
    )
    outcome = await deps.decision_path(request)
    await _tell(deps, user_id, _channel_of(body), outcome.message)


async def _open_modal(
    deps: HandlerDeps,
    ack: AsyncAck,
    body: Mapping[str, Any],
    build: Callable[[ApprovalCard], dict[str, Any]],
) -> None:
    await ack()
    _, card, text = await _authorise_click(deps, body)
    identity = slack_identity(body)
    user_id = identity[1] if identity else None
    if card is None:
        await _tell(deps, user_id, _channel_of(body), text)
        return
    trigger = body.get("trigger_id")
    if not isinstance(trigger, str):
        return
    try:
        await deps.client.views_open(trigger_id=trigger, view=build(card))
    except Exception as exc:
        log.warning("views_open failed error_type=%s", type(exc).__name__)


async def on_edit_click(deps: HandlerDeps, ack: AsyncAck, body: Mapping[str, Any]) -> None:
    await _open_modal(deps, ack, body, lambda card: edit_modal(card.offer_id, card.offer_quantity))


async def on_reject_click(deps: HandlerDeps, ack: AsyncAck, body: Mapping[str, Any]) -> None:
    await _open_modal(deps, ack, body, lambda card: reject_modal(card.offer_id))


async def _submit(
    deps: HandlerDeps,
    body: Mapping[str, Any],
    offer_id: str | None,
    action: str,
    *,
    quantity: str | None = None,
    reason: str | None = None,
) -> None:
    identity = slack_identity(body)
    user_id = identity[1] if identity else None
    card = None
    if offer_id is not None:
        try:
            card = await deps.decisions.card(offer_id)
        except StoreUnavailable:
            card = None
    channel = card.channel if card is not None else None
    if offer_id is None:
        await _tell(
            deps, user_id, channel, outcome_message("refused", "no_pending_card", None, card=None)
        )
        return
    outcome = await deps.decision_path(
        DecisionRequest(
            offer_id=offer_id,
            action=action,
            via="slack",
            slack_team_id=identity[0] if identity else None,
            slack_user_id=user_id,
            quantity=quantity,
            reason=reason,
        )
    )
    await _tell(deps, user_id, channel, outcome.message)


async def on_edit_submit(deps: HandlerDeps, ack: AsyncAck, body: Mapping[str, Any]) -> None:
    view = _view(body)
    quantity = _state_text(view, "quantity_block", "quantity")
    if quantity is None or not _whole_number(quantity):
        await ack(
            response_action="errors",
            errors={"quantity_block": QUANTITY_ERROR.format(top=_top_quantity(view))},
        )
        return
    await ack()
    await _submit(deps, body, _submit_offer_id(view), "edit", quantity=quantity)


async def on_reject_submit(deps: HandlerDeps, ack: AsyncAck, body: Mapping[str, Any]) -> None:
    view = _view(body)
    reason = _state_text(view, "reason_block", "reason")
    if reason is None or clean_reason(reason, required=True) is None:
        await ack(response_action="errors", errors={"reason_block": REASON_ERROR})
        return
    await ack()
    await _submit(deps, body, _submit_offer_id(view), "reject", reason=reason)


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------


def _static_authorize(token: str | None) -> Callable[..., Awaitable[AuthorizeResult]]:
    """Authorise every request with the injected bot token: no `auth.test` call (SEC-SL)."""

    async def authorize(
        enterprise_id: str | None, team_id: str | None, user_id: str | None
    ) -> AuthorizeResult:
        return AuthorizeResult(
            enterprise_id=enterprise_id, team_id=team_id, bot_token=token, user_id=user_id
        )

    return authorize


def build_app(
    *,
    decision_path: Callable[[DecisionRequest], Awaitable[DecisionOutcome]],
    decisions: DecisionStore,
    buyers: BuyerRegistry,
    client: AsyncWebClient,
    signing_secret: str | None,
    process_before_response: bool,
    now: Clock | None = None,
) -> AsyncApp:
    """The interaction app. Request verification is never disabled."""
    quiet_slack_loggers()
    pinned = logging.getLogger("relay_sourcing.slack_bolt")
    pinned.setLevel(logging.WARNING)
    deps = HandlerDeps(
        decision_path=decision_path,
        decisions=decisions,
        buyers=buyers,
        client=client,
        now=now or (lambda: datetime.now(UTC)),
    )
    app = AsyncApp(
        logger=pinned,
        client=client,
        authorize=_static_authorize(client.token),
        signing_secret=signing_secret,
        request_verification_enabled=True,
        process_before_response=process_before_response,
        url_verification_enabled=False,
        ssl_check_enabled=False,
    )

    async def approve(ack: AsyncAck, body: dict[str, Any]) -> None:
        await on_approve(deps, ack, body)

    async def edit_quantity(ack: AsyncAck, body: dict[str, Any]) -> None:
        await on_edit_click(deps, ack, body)

    async def reject(ack: AsyncAck, body: dict[str, Any]) -> None:
        await on_reject_click(deps, ack, body)

    async def edit_submit(ack: AsyncAck, body: dict[str, Any]) -> None:
        await on_edit_submit(deps, ack, body)

    async def reject_submit(ack: AsyncAck, body: dict[str, Any]) -> None:
        await on_reject_submit(deps, ack, body)

    app.action("approve")(approve)
    app.action("edit_quantity")(edit_quantity)
    app.action("reject")(reject)
    app.view("edit_submit")(edit_submit)
    app.view("reject_submit")(reject_submit)
    return app


async def dispatch_http(
    app: AsyncApp, raw_body: bytes, headers: Mapping[str, str]
) -> tuple[int, str]:
    """Drive Bolt's full HTTP path (signature middleware included); `(status, body)`.

    A body that does not parse at all never reaches a handler: `(400, "")`.
    """
    try:
        request = AsyncBoltRequest(
            body=raw_body.decode("utf-8"), headers={k.lower(): v for k, v in headers.items()}
        )
    except (ValueError, UnicodeDecodeError):
        return 400, ""
    response = await app.async_dispatch(request)
    return response.status, response.body
