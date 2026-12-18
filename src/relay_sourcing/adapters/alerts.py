"""Operator alerts (A7 `Alerts`, SPEC-05): one row per key, a log line, an optional Slack post.

`detail` is validated against a closed schema (enums, ids, counts, tokens, money, node names,
`blocked_offer_ids`): free text never reaches the table, the log or Slack (SEC-TRACE). A Slack
failure never changes the run and never un-records the alert (S05-AC-26, S05-AC-27).
"""

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol, cast, get_args

from relay_sourcing.domain.models import (
    AlertKind,
    AlertRecord,
    Clock,
    FailureReason,
    NodeName,
    StopReason,
)
from relay_sourcing.domain.text import escape_mrkdwn
from relay_sourcing.ports import OpsState

_log = logging.getLogger(__name__)

_SOURCE = re.compile(r"^(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}$")
_OFFER = re.compile(r"^[0-9a-f]{64}$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")
_ACTOR = re.compile(r"^os:[A-Za-z0-9_.-]{1,60}$")
_DECIMAL = re.compile(r"^\d{1,12}(\.\d{1,6})?$")
_AMOUNT_KEYS = frozenset(
    {"cost_usd", "max_cost_usd", "input_tokens", "output_tokens", "tokens", "max_tokens"}
)
_MAX_BLOCKED = 200


class AlertPoster(Protocol):
    async def post_text(self, channel: str, text: str) -> None: ...


def _enum(values: tuple[Any, ...]) -> Callable[[object], bool]:
    return lambda value: isinstance(value, str) and value in values


def _pattern(regex: re.Pattern[str]) -> Callable[[object], bool]:
    return lambda value: isinstance(value, str) and regex.match(value) is not None


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _amounts(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    for key, amount in value.items():
        if key not in _AMOUNT_KEYS:
            return False
        if isinstance(amount, bool):
            return False
        if isinstance(amount, int):
            if amount < 0:
                return False
        elif not (isinstance(amount, str) and _DECIMAL.match(amount)):
            return False
    return True


def _offer_ids(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= _MAX_BLOCKED
        and all(isinstance(item, str) and _OFFER.match(item) for item in value)
    )


_SCHEMA: dict[str, Callable[[object], bool]] = {
    "stop_reason": _enum(get_args(StopReason)),
    "failure_reason": _enum(get_args(FailureReason)),
    "node": _enum(get_args(NodeName)),
    "scope": _enum(("global", "source")),
    "source": _pattern(_SOURCE),
    "set_by": _pattern(_ACTOR),
    "failures": _count,
    "opened_at": _pattern(_STAMP),
    "cooldown_until": _pattern(_STAMP),
    "consumed": _amounts,
    "limit": _amounts,
    "blocked_offer_ids": _offer_ids,
}


def clean_detail(detail: Mapping[str, object]) -> dict[str, Any]:
    """Keep only schema-valid entries; every rejected key is logged by name (never its value)."""
    clean: dict[str, Any] = {}
    for key, value in detail.items():
        check = _SCHEMA.get(key)
        if check is None or not check(value):
            _log.warning("alert detail entry dropped: key=%s", key if key in _SCHEMA else "?")
            continue
        clean[key] = value
    return clean


def _amount(detail: Mapping[str, Any], group: str, key: str) -> str:
    value = detail.get(group)
    if isinstance(value, dict) and key in value:
        return str(value[key])
    return "?"


def alert_text(
    kind: AlertKind, run_id: str | None, source: str | None, detail: Mapping[str, Any]
) -> str:
    """The plain-text Slack template (mrkdwn-escaped, no blocks)."""
    where = f"{source or '-'} run {run_id}" if run_id else f"{source or '-'}"
    if kind == "budget":
        text = (
            f"[relay] budget stop: {where}\n"
            f"stop_reason={detail.get('stop_reason', '-')} consumed "
            f"{_amount(detail, 'consumed', 'cost_usd')}/{_amount(detail, 'limit', 'cost_usd')} "
            f"USD at node {detail.get('node', '-')}"
        )
    elif kind == "kill":
        text = (
            f"[relay] kill: {where}\n"
            f"stop_reason={detail.get('stop_reason', '-')} scope={detail.get('scope', '-')} "
            f"node={detail.get('node', '-')} blocked_offers="
            f"{len(detail.get('blocked_offer_ids', []))}"
        )
    elif kind == "breaker":
        text = (
            f"[relay] breaker open: {where}\n"
            f"failures={detail.get('failures', '-')} until {detail.get('cooldown_until', '-')}"
        )
    else:
        text = f"[relay] run failed: {where}\nfailure_reason={detail.get('failure_reason', '-')}"
    return escape_mrkdwn(text)


class OpsAlerts:
    def __init__(
        self,
        store: OpsState,
        *,
        now: Clock,
        poster: AlertPoster | None,
        channel: str | None,
    ) -> None:
        self._store = store
        self._now = now
        self._poster = poster
        self._channel = channel

    async def alert(
        self,
        kind: AlertKind,
        key: str,
        run_id: str | None,
        source: str | None,
        detail: Mapping[str, object],
    ) -> bool:
        clean = clean_detail(detail)
        record = AlertRecord(
            alert_key=key,
            kind=kind,
            run_id=run_id,
            source=source,
            detail=clean,
            raised_at=self._now(),
            delivered=("log", "table"),
        )
        if not await self._store.record_alert(record):
            return False
        _log.info(
            "alert kind=%s key=%s run_id=%s source=%s stop_reason=%s node=%s",
            kind,
            key,
            run_id,
            source,
            clean.get("stop_reason", "-"),
            clean.get("node", "-"),
        )
        if self._poster is not None and self._channel:
            try:
                await self._poster.post_text(self._channel, alert_text(kind, run_id, source, clean))
                await self._store.mark_alert_delivered(key, "slack")
            except Exception as exc:
                _log.warning("alert slack delivery failed: %s", type(exc).__name__)
        return True


class _SlackPoster:
    def __init__(self, client: Any) -> None:
        self._client = client

    async def post_text(self, channel: str, text: str) -> None:
        await self._client.chat_postMessage(
            channel=channel, text=text, unfurl_links=False, unfurl_media=False
        )


def slack_poster(token: str, base_url: str = "https://slack.com/api/") -> AlertPoster:
    """A poster over `slack_sdk` (lazy import: unit tests never load a network client)."""
    from slack_sdk.web.async_client import AsyncWebClient

    return cast(AlertPoster, _SlackPoster(AsyncWebClient(token=token, base_url=base_url)))
