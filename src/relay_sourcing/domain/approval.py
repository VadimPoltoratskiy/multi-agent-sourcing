"""Pure approval rules (SPEC-04, ARCH-01): buyers registry, bounds, expiry, spend, message texts.

Stdlib and pydantic only; no YAML, no I/O, no clock reads (time is always an argument). Money is
`Decimal`, quantised to two places before any comparison.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from pydantic import ValidationError

from relay_sourcing.domain.ids import period_label, sha256_hex
from relay_sourcing.domain.models import (
    SYSTEM_PREFIX,
    ApprovalCard,
    Buyer,
    Category,
    CommittedSpend,
    Decision,
    DecisionAction,
    DecisionOutcomeKind,
    DraftPO,
    RefusalCode,
)
from relay_sourcing.domain.text import sanitise

_TWO = Decimal("0.01")
REASON_MAX = 500
MESSAGE_MAX = 300
_DIGITS = re.compile(r"[0-9]+")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO, rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------------------
# Buyers registry (S04-AC-25)
# ---------------------------------------------------------------------------


class BuyersFileError(Exception):
    """The buyers file is invalid. Names the entry and field, never the file contents."""

    def __init__(self, entry: str, field: str, detail: str) -> None:
        self.entry = entry[:64]
        self.field = field[:64]
        self.detail = detail[:120]
        super().__init__(f"buyers file invalid: entry {self.entry}: {self.field}: {self.detail}")


@dataclass(frozen=True)
class BuyerRegistry:
    buyers: tuple[Buyer, ...] = ()

    def by_slack(self, team_id: str, user_id: str) -> Buyer | None:
        for buyer in self.buyers:
            if buyer.slack.team_id == team_id and buyer.slack.user_id == user_id:
                return buyer
        return None

    def by_id(self, buyer_id: str) -> Buyer | None:
        for buyer in self.buyers:
            if buyer.buyer_id == buyer_id:
                return buyer
        return None


def _entry_name(raw: object, index: int) -> str:
    if isinstance(raw, Mapping):
        name = raw.get("buyer_id")
        if isinstance(name, str) and name:
            return name
    return f"#{index}"


def parse_buyers(data: object, categories: Sequence[Category]) -> BuyerRegistry:
    """Validate the parsed YAML value (a list, or a mapping with a `buyers` list)."""
    entries: object = data.get("buyers") if isinstance(data, Mapping) else data
    if not isinstance(entries, list):
        raise BuyersFileError("-", "buyers", "must be a list")
    known = set(categories)
    seen_ids: set[str] = set()
    seen_slack: set[tuple[str, str]] = set()
    buyers: list[Buyer] = []
    for index, raw in enumerate(entries):
        name = _entry_name(raw, index)
        if isinstance(raw, Mapping):
            candidate = raw.get("buyer_id")
            if isinstance(candidate, str) and candidate.startswith(SYSTEM_PREFIX):
                raise BuyersFileError(name, "buyer_id", "reserved prefix system:")
            if "max_po" not in raw:
                raise BuyersFileError(name, "max_po", "missing")
        try:
            buyer = Buyer.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "?"
            raise BuyersFileError(name, where, str(first["type"])) from None
        for category in buyer.categories:
            if category not in known:
                raise BuyersFileError(name, "categories", f"unknown category {category}")
        if buyer.buyer_id in seen_ids:
            raise BuyersFileError(name, "buyer_id", "duplicate")
        pair = (buyer.slack.team_id, buyer.slack.user_id)
        if pair in seen_slack:
            raise BuyersFileError(name, "slack", "duplicate (team_id, user_id)")
        seen_ids.add(buyer.buyer_id)
        seen_slack.add(pair)
        buyers.append(buyer)
    return BuyerRegistry(tuple(buyers))


# ---------------------------------------------------------------------------
# Expiry, quantity, reason, money (S04-AC-16, 17, 19)
# ---------------------------------------------------------------------------


def effective_expiry(expires_at: datetime | None, posted_at: datetime, ttl_h: int) -> datetime:
    limit = posted_at + timedelta(hours=ttl_h)
    return limit if expires_at is None else min(expires_at, limit)


def parse_quantity(text: str | None, offer_quantity: int) -> int | None:
    """An integer from 1 to the stored offer quantity, else None."""
    if text is None:
        return None
    trimmed = text.strip()
    if not trimmed or not trimmed.isascii() or _DIGITS.fullmatch(trimmed) is None:
        return None
    value = int(trimmed)
    return value if 1 <= value <= offer_quantity else None


def clean_reason(text: str | None, *, required: bool) -> str | None:
    """Trim, strip control and bidi characters; 1..500 when required, up to 500 otherwise."""
    if text is None:
        return None
    cleaned, _ = sanitise(text, max(len(text), 1))
    cleaned = cleaned.strip()
    if len(cleaned) > REASON_MAX:
        return None
    if required and not cleaned:
        return None
    return cleaned or None


def po_value(quantity: int, unit_price: Decimal) -> Decimal:
    """Quantity times unit price; shipping is excluded (S04-AC-17)."""
    return _q2(unit_price * quantity)


def landed_cost(quantity: int, unit_price: Decimal, unit_shipping: Decimal) -> Decimal:
    return _q2((unit_price + unit_shipping) * quantity)


def within_max_po(value: Decimal, max_po: Decimal) -> bool:
    return _q2(value) <= _q2(max_po)


@dataclass(frozen=True)
class BoundsResult:
    refusal: RefusalCode | None
    quantity: int | None
    reason: str | None
    value: Decimal | None = None


def check_bounds(
    action: DecisionAction,
    quantity_text: str | None,
    reason_text: str | None,
    card: ApprovalCard,
    max_po: Decimal | None,
) -> BoundsResult:
    """Quantity, reason and `max_po` checks on the stored offer (`max_po=None` skips)."""
    quantity: int | None = None
    reason: str | None = None
    if action == "edit":
        quantity = parse_quantity(quantity_text, card.offer_quantity)
        if quantity is None:
            return BoundsResult("quantity", None, None)
        if reason_text is not None and reason_text.strip():
            reason = clean_reason(reason_text, required=False)
            if reason is None:
                return BoundsResult("reason", quantity, None)
    elif action == "reject":
        reason = clean_reason(reason_text, required=True)
        if reason is None:
            return BoundsResult("reason", None, None)
    elif action == "expired":
        return BoundsResult(None, None, clean_reason(reason_text, required=False))
    units = card.offer_quantity if action == "approve" else quantity
    value: Decimal | None = None
    if action in ("approve", "edit") and units is not None:
        value = po_value(units, card.unit_price)
        if max_po is not None and not within_max_po(value, max_po):
            return BoundsResult("max_po", quantity, reason, value)
    return BoundsResult(None, quantity, reason, value)


def draft_po_quantity(decision: Decision, offer_quantity: int) -> int:
    """Approve: the offer quantity; edit: the decision quantity."""
    if decision.action == "edit" and decision.quantity is not None:
        return decision.quantity
    return offer_quantity


def committed_spend_from(
    draft_pos: Sequence[DraftPO], category: Category, period: str
) -> CommittedSpend:
    chosen = [
        po for po in draft_pos if po.category == category and period_label(po.created_at) == period
    ]
    total = sum((po.landed_cost for po in chosen), Decimal(0))
    return CommittedSpend(
        category=category, period=period, committed_landed_cost=_q2(total), draft_pos=len(chosen)
    )


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------


def console_message_ts(offer_id: str) -> str:
    digest = sha256_hex(offer_id)
    seconds = int(digest[:8], 16) % 1_000_000_000 + 1_000_000_000
    micros = int(digest[8:14], 16) % 1_000_000
    return f"{seconds}.{micros:06d}"


def stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def expired_reason(effective_expires_at: datetime) -> str:
    return f"effective expiry {stamp(effective_expires_at)} passed"


@dataclass(frozen=True)
class Limits:
    """Numbers an outcome text may quote (all optional)."""

    po_value: Decimal | None = None
    max_po: Decimal | None = None


_REFUSALS: dict[str, str] = {
    "unknown_buyer": "You are not registered as a Relay buyer.",
    "reason": "Give a reason (up to 500 characters).",
    "no_pending_card": "This offer is not awaiting a decision.",
    "mode": "relay decide works only with RELAY_SLACK_MODE=console",
    "demo_not_allowed": "Demo decisions are not allowed here.",
}


def outcome_message(
    outcome: DecisionOutcomeKind,
    refusal: RefusalCode | None,
    decision: Decision | None,
    *,
    card: ApprovalCard | None,
    limits: Limits | None = None,
) -> str:
    """The C8 texts: plain, at most 300 characters (Slack escapes them at render)."""
    limits = limits or Limits()
    text: str
    if outcome == "recorded":
        action = decision.action if decision else "decision"
        text = f"Decision recorded: {action}."
    elif outcome == "already_decided":
        if decision is None:
            text = "Already decided."
        else:
            text = (
                f"Already decided: {decision.action} by {decision.buyer_id} "
                f"at {stamp(decision.decided_at)}."
            )
    elif outcome == "recorded_run_stopped":
        text = (
            "Decision recorded; this run was stopped by an operator, "
            "so no draft PO will be created."
        )
    elif outcome == "recorded_resume_pending":
        text = "Decision recorded; processing will complete shortly."
    elif outcome == "store_unavailable":
        text = "Could not record your decision; please try again."
    elif refusal == "category":
        text = f"You are not authorised for category {card.category if card else 'unknown'}."
    elif refusal == "quantity":
        top = card.offer_quantity if card else 1
        text = f"Enter a whole number from 1 to {top}."
    elif refusal == "max_po":
        value = f"{limits.po_value:.2f}" if limits.po_value is not None else "?"
        cap = f"{limits.max_po:.2f}" if limits.max_po is not None else "?"
        text = f"PO value ${value} exceeds your limit of ${cap}."
    elif refusal == "expired":
        when = stamp(card.effective_expires_at) if card else "?"
        text = f"This offer expired at {when}."
    elif refusal is not None:
        text = _REFUSALS.get(refusal, "Decision refused.")
    else:
        text = "Decision refused."
    return text[:MESSAGE_MAX]
