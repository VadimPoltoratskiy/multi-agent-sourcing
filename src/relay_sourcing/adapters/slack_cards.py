"""Approval card rendering (SPEC-04 C6): one pure `CardView`, rendered to Block Kit and to console.

Every string derived from a feed, model, comparable or buyer goes through `text.sanitise` (strip
controls and bidi characters, cap) and then `text.escape_mrkdwn` exactly once, so mentions,
channel pings and links in that text render literally (S04-AC-6). Both renderers read the same
view, so the Slack card and the console card carry identical content (S04-AC-28). Money is
formatted from `Decimal`, never float.
"""

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlsplit

from relay_sourcing.domain.approval import po_value, stamp
from relay_sourcing.domain.models import DraftPO, Opportunity
from relay_sourcing.domain.text import escape_mrkdwn, sanitise

ViewState = Literal["pending", "approved", "rejected", "expired", "po_refused"]

HEADER_CAP = 150
COMPARABLE_TITLE_CAP = 80
QUOTE_CAP = 120
DESCRIPTION_CAP = 300
MAX_COMPARABLES = 5
MAX_FIELDS = 10
_FIELD_CAP = 2000
_TEXT_CAP = 3000
_ONE_DECIMAL = Decimal("0.1")
_X = "\N{MULTIPLICATION SIGN}"


class PosterError(Exception):
    """A card post or update failed; `code` is a closed, secret-free reason (never Slack text)."""

    def __init__(self, code: str) -> None:
        self.code = code[:64]
        super().__init__(f"card poster failed: {self.code}")


def _safe(text: str, cap: int) -> str:
    """Sanitise, cap (code points), then escape once."""
    cleaned, _ = sanitise(text, cap)
    return escape_mrkdwn(cleaned)


def _quote(text: str) -> str:
    cleaned, _ = sanitise(text, 10_000)
    shown = cleaned if len(cleaned) <= QUOTE_CAP else cleaned[:QUOTE_CAP] + "…"
    return escape_mrkdwn(shown)


def _usd(value: Decimal) -> str:
    return f"${value:.2f}"


def _day(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d")


def short_id(offer_id: str) -> str:
    return offer_id[:12]


def _https_url(url: str) -> str | None:
    if any(ch in url for ch in " |<>\n\r\t") or not url.startswith("https://"):
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and parts.hostname else None


@dataclass(frozen=True)
class CardView:
    """The rendered content of one card; every text is already escaped."""

    offer_id: str
    state: ViewState
    fallback: str
    header: str
    context: str
    status: str | None
    fields: tuple[str, ...]
    margin: str
    comparables: str
    critic: str
    description: str
    link: str
    footer: str
    quantity: int
    total: Decimal
    actions: bool

    def items(self) -> tuple[str, ...]:
        """Every text item in render order (the Slack text content, item by item)."""
        head = (self.header, self.context)
        status = (self.status,) if self.status is not None else ()
        return (
            *head,
            *status,
            *self.fields,
            self.margin,
            self.comparables,
            self.critic,
            self.description,
            self.link,
            self.footer,
        )


def build_card_view(opportunity: Opportunity, effective_expires_at: datetime) -> CardView:
    offer = opportunity.offer
    valuation = opportunity.valuation
    margin = opportunity.margin
    verdict = opportunity.critic
    total = po_value(offer.quantity, offer.price)
    spread_pct = (
        (valuation.spread / valuation.blended * 100).quantize(_ONE_DECIMAL)
        if valuation.blended
        else Decimal(0)
    )
    fields = (
        f"*Price*\n{_usd(offer.price)} {_X} {offer.quantity} = {_usd(total)} "
        f"(landed {_usd(margin.landed_cost_total)})",
        f"*Blended*\n{_usd(valuation.blended)} (confidence {valuation.confidence})",
        f"*Expected margin*\n{_usd(margin.expected_margin)} per unit, "
        f"{_usd(margin.expected_margin_total)} total",
        f"*Spread*\n{_usd(valuation.spread)} ({spread_pct}% of blended)",
        f"*Specialist*\n{_usd(valuation.specialist)}",
        f"*RAG*\n{_usd(valuation.rag)}",
        f"*Classical*\n{_usd(valuation.classical)}",
        f"*Stacker*\n{_safe(valuation.stacker_version, 40)}",
    )
    source_label = "offer" if margin.shipping_source == "offer" else "category default"
    margin_text = "\n".join(
        (
            "*Margin per unit*",
            f"resale {_usd(margin.resale)}",
            f"price {_usd(margin.price)}",
            f"shipping {_usd(margin.shipping)} ({source_label})",
            f"fees {_usd(margin.fees)}",
            f"refurbishment {_usd(margin.refurbishment)}",
            f"returns reserve {_usd(margin.returns_reserve)}",
            f"expected margin {_usd(margin.expected_margin)}",
        )
    )
    comparables = "\n".join(
        ["*Comparables*"]
        + [
            f"• {_safe(c.title, COMPARABLE_TITLE_CAP)}: sold {_usd(c.sold_price)} "
            f"on {_day(c.sold_at)} ({c.condition})"
            for c in valuation.comparables[:MAX_COMPARABLES]
        ]
    )
    if verdict.status == "unavailable":
        critic = "*Critic*\nCritic unavailable"
    elif not verdict.flags:
        critic = "*Critic*\nNo critic flags"
    else:
        critic = "\n".join(
            ["*Critic*"] + [f"• {flag.flag}: “{_quote(flag.quote)}”" for flag in verdict.flags]
        )
    description = f"*Description*\n{_safe(offer.description, DESCRIPTION_CAP)}"
    safe_url = _https_url(offer.url)
    link = (
        f"<{escape_mrkdwn(safe_url)}|Open offer>"
        if safe_url is not None
        else f"Open offer: {_safe(offer.url, 200)}"
    )
    context = " · ".join(
        (
            _safe(offer.source, 80),
            offer.condition,
            opportunity.category,
            f"expires {stamp(effective_expires_at)}",
        )
    )
    footer = " · ".join(
        (short_id(offer.offer_id), _safe(offer.source, 80), _safe(opportunity.run_id, 120))
    )
    return CardView(
        offer_id=offer.offer_id,
        state="pending",
        fallback=f"Approval needed: {_safe(offer.title, HEADER_CAP)}",
        header=_safe(offer.title, HEADER_CAP),
        context=context,
        status=None,
        fields=fields,
        margin=margin_text,
        comparables=comparables,
        critic=critic,
        description=description,
        link=link,
        footer=footer,
        quantity=offer.quantity,
        total=total,
        actions=True,
    )


def final_view(
    opportunity: Opportunity,
    effective_expires_at: datetime,
    *,
    state: Literal["approved", "rejected", "expired", "po_refused"],
    buyer_id: str | None = None,
    reason: str | None = None,
    po: DraftPO | None = None,
    code: str | None = None,
) -> CardView:
    """The card after resume: the same content, no actions block, one status line."""
    base = build_card_view(opportunity, effective_expires_at)
    buyer = _safe(buyer_id or "unknown", 64)
    if state == "approved" and po is not None:
        status = (
            f"Draft PO `{_safe(po.po_id, 20)}` created: {po.quantity} {_X} {_usd(po.unit_price)} = "
            f"{_usd(po.po_value)}, by `{buyer}`. Nothing was sent to the supplier."
        )
    elif state == "approved":
        status = f"Approved by `{buyer}`. Nothing was sent to the supplier."
    elif state == "rejected":
        status = f"Rejected by `{buyer}`: `{_safe(reason or 'no reason', 500)}`"
    elif state == "expired":
        status = f"Expired at `{stamp(effective_expires_at)}` (no decision)"
    else:
        status = f"Approved by `{buyer}`, draft PO refused: `{_safe(code or 'refused', 64)}`"
    return replace(
        base,
        state=state,
        status=status,
        actions=False,
        fallback=f"Approval closed: {base.header}",
    )


def _button(action_id: str, label: str, offer_id: str, style: str | None = None) -> dict[str, Any]:
    button: dict[str, Any] = {
        "type": "button",
        "action_id": action_id,
        "text": {"type": "plain_text", "text": label, "emoji": False},
        "value": offer_id,
    }
    if style is not None:
        button["style"] = style
    return button


def to_blocks(view: CardView) -> tuple[str, list[dict[str, Any]]]:
    """`(fallback text, blocks)`. Button values carry only the `offer_id`."""

    def mrkdwn(text: str, cap: int = _TEXT_CAP) -> dict[str, str]:
        return {"type": "mrkdwn", "text": text[:cap]}

    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": view.header, "emoji": False}},
        {"type": "context", "elements": [mrkdwn(view.context)]},
    ]
    if view.status is not None:
        blocks.append({"type": "section", "text": mrkdwn(view.status)})
    blocks.append(
        {"type": "section", "fields": [mrkdwn(f, _FIELD_CAP) for f in view.fields[:MAX_FIELDS]]}
    )
    for text in (view.margin, view.comparables, view.critic, view.description, view.link):
        blocks.append({"type": "section", "text": mrkdwn(text)})
    if view.actions:
        approve = _button("approve", "Approve", view.offer_id, "primary")
        approve["confirm"] = {
            "title": {"type": "plain_text", "text": "Create draft PO?"},
            "text": {
                "type": "plain_text",
                "text": (
                    f"Create a draft PO for {view.quantity} units, total {_usd(view.total)}? "
                    "Nothing is sent to the supplier."
                ),
            },
            "confirm": {"type": "plain_text", "text": "Create draft PO"},
            "deny": {"type": "plain_text", "text": "Cancel"},
        }
        blocks.append(
            {
                "type": "actions",
                "block_id": f"actions_{short_id(view.offer_id)}",
                "elements": [
                    approve,
                    _button("edit_quantity", "Edit quantity", view.offer_id),
                    _button("reject", "Reject", view.offer_id, "danger"),
                ],
            }
        )
    blocks.append({"type": "context", "elements": [mrkdwn(view.footer)]})
    return view.fallback, blocks


def block_texts(blocks: list[dict[str, Any]]) -> list[str]:
    """The text content of `blocks` in order (headers, contexts, section text and fields)."""
    texts: list[str] = []
    for block in blocks:
        kind = block["type"]
        if kind == "header":
            texts.append(block["text"]["text"])
        elif kind == "context":
            texts.extend(element["text"] for element in block["elements"])
        elif kind == "section":
            if "text" in block:
                texts.append(block["text"]["text"])
            texts.extend(field["text"] for field in block.get("fields", []))
    return texts


def to_console_lines(view: CardView) -> list[str]:
    """The same items as the Slack card, one multi-line item per entry, then the button labels."""
    lines = list(view.items())
    if view.actions:
        lines.append(f"Actions: Approve | Edit quantity | Reject (offer {short_id(view.offer_id)})")
    return lines


def edit_modal(offer_id: str, max_quantity: int) -> dict[str, Any]:
    return {
        "type": "modal",
        "callback_id": "edit_submit",
        "private_metadata": json.dumps({"offer_id": offer_id}),
        "title": {"type": "plain_text", "text": "Edit quantity"},
        "submit": {"type": "plain_text", "text": "Approve edit"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "quantity_block",
                "label": {"type": "plain_text", "text": f"Units (1 to {max_quantity})"},
                "element": {
                    "type": "number_input",
                    "action_id": "quantity",
                    "is_decimal_allowed": False,
                    "min_value": "1",
                    "max_value": str(max_quantity),
                },
            }
        ],
    }


def reject_modal(offer_id: str) -> dict[str, Any]:
    return {
        "type": "modal",
        "callback_id": "reject_submit",
        "private_metadata": json.dumps({"offer_id": offer_id}),
        "title": {"type": "plain_text", "text": "Reject offer"},
        "submit": {"type": "plain_text", "text": "Reject"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "reason_block",
                "label": {"type": "plain_text", "text": "Reason (up to 500 characters)"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "reason",
                    "multiline": True,
                    "max_length": 500,
                },
            }
        ],
    }
