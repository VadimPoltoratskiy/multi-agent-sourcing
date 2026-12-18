"""Pure scout rules (ARCH-01, CROSS-PLAN P9): grounding, bounds, drops and URL policy.

Decisions about untrusted text and model output live here, never in the model (SEC-Q3). No I/O,
no clock reads: `now` and the limits are arguments.
"""

import ipaddress
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal
from urllib.parse import urlsplit

from relay_sourcing.domain.models import Condition, ExtractedCondition, ScoutPolicy

_TWO = Decimal("0.01")
_MONEY_RE = re.compile(r"-?\d{1,12}(?:\.\d{1,6})?")
_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
_CUR = r"(?:US\$|USD|\$)"
_PREFIX_RE = re.compile(rf"{_CUR}\s?{_NUM}")
_SUFFIX_RE = re.compile(rf"(?<![\w.,$]){_NUM}\s?(?:USD|US\$|\$)(?!\w)")
_BARE_RE = re.compile(rf"(?i)\b(?:unit_price|price|cost)\s*[=:]\s*{_NUM}")
_DISCOUNT_BEFORE = re.compile(
    r"(?i)\b(?:save|saving|savings|discount|coupon|rebate|cashback|take)\s*(?:of|by|up to)?\s*$"
)
_DISCOUNT_AFTER = re.compile(r"(?i)^\s*(?:%\s*)?(?:off|discount|rebate|cashback|coupon)\b")
_DISCOUNT_PHRASE = re.compile(
    r"(?i)\b(?:\d+\s*%\s*off|off|save|savings|discount|coupon|rebate|cashback)\b"
)
_RANGE_BEFORE = re.compile(r"(?i)\bfrom\s*$")
_RANGE_AFTER = re.compile(rf"(?i)^\s*(?:-|\u2013|\u2014|to)\s*{_CUR}\s?\d")
_RANGE_PREV = re.compile(rf"(?i){_CUR}\s?\d[\d,]*(?:\.\d+)?\s*(?:-|\u2013|\u2014|to)\s*$")
_SHIP_AFTER = re.compile(r"(?i)^\s*(?:for\s+)?(?:shipping|delivery|handling|s&h|ship\b)")
_SHIP_BEFORE = re.compile(r"(?i)\b(?:shipping|delivery|handling)\s*(?:cost|fee|of|is|[:=])?\s*$")
_FREE_SHIP = re.compile(r"(?i)\bfree\s+(?:shipping|delivery)\b|\bships\s+free\b")
_QTY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(?<![\w.$,-])(\d{1,6})\s*(?:units?|pcs|pieces?|items?|pack|count|ct)\b"),
    re.compile(r"(?i)(?<![\w.$,])(\d{1,6})-pack\b"),
    re.compile(r"(?i)\b(?:lot|set|pack|case|box) of (\d{1,6})\b"),
    re.compile(r"(?<![\w.$,])(\d{1,6})\s?[x\u00d7](?![\w])"),
    re.compile(r"(?<![\w])[x\u00d7]\s?(\d{1,6})(?![\w.])"),
    re.compile(r"(?i)\bqty(?:\s+available)?[:.=]?\s*(\d{1,6})\b"),
    re.compile(r"(?i)\b(?:quantity|qty)(?:\s+available)?[:=]?\s*(\d{1,6})\b"),
)
_NUMERIC_HOST = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*$")
_BAD_URL_CHARS = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_TEREDO = ipaddress.ip_network("2001::/32")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_MAX_URL = 2048


@dataclass(frozen=True, slots=True)
class Amount:
    value: Decimal
    kind: Literal["plain", "range", "discount"]
    shipping: bool = False


def q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO, rounding=ROUND_HALF_EVEN)


def parse_money_strict(text: str) -> Decimal | None:
    """Plain decimal with an optional leading `-`; no exponent, NaN, `+`, spaces or commas."""
    if not _MONEY_RE.fullmatch(text):
        return None
    return Decimal(text)


def _more_than_two_places(value: Decimal) -> bool:
    exponent = value.normalize().as_tuple().exponent
    return isinstance(exponent, int) and exponent < -2


def check_bounds(
    price: Decimal, quantity: int, shipping: Decimal | None, policy: ScoutPolicy
) -> str | None:
    if price < policy.min_price or price > policy.max_unit_price or _more_than_two_places(price):
        return "price_out_of_bounds"
    if quantity < 1 or quantity > policy.max_quantity:
        return "quantity_out_of_bounds"
    if shipping is not None and (
        shipping < 0 or shipping > policy.max_unit_price or _more_than_two_places(shipping)
    ):
        return "shipping_out_of_bounds"
    return None


def _to_decimal(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def find_amounts(text: str, *, pricelist_row: bool) -> tuple[Amount, ...]:
    spans: list[tuple[int, int, Decimal]] = []
    for match in _PREFIX_RE.finditer(text):
        spans.append((match.start(), match.end(), _to_decimal(match.group(1))))
    for match in _SUFFIX_RE.finditer(text):
        if not any(s < match.end() and match.start() < e for s, e, _ in spans):
            spans.append((match.start(), match.end(), _to_decimal(match.group(1))))
    if pricelist_row:
        for match in _BARE_RE.finditer(text):
            if not any(s < match.end() and match.start() < e for s, e, _ in spans):
                spans.append((match.start(), match.end(), _to_decimal(match.group(1))))
    spans.sort()
    amounts: list[Amount] = []
    for start, end, value in spans:
        before = text[max(0, start - 24) : start]
        after = text[end : end + 24]
        if _DISCOUNT_BEFORE.search(before) or _DISCOUNT_AFTER.match(after):
            amounts.append(Amount(value, "discount"))
        elif (
            _RANGE_BEFORE.search(before) or _RANGE_AFTER.match(after) or _RANGE_PREV.search(before)
        ):
            amounts.append(Amount(value, "range"))
        else:
            shipping = bool(_SHIP_AFTER.match(after) or _SHIP_BEFORE.search(before))
            amounts.append(Amount(value, "plain", shipping))
    return tuple(amounts)


def find_quantities(text: str) -> frozenset[int]:
    found: set[int] = set()
    for pattern in _QTY_PATTERNS:
        for match in pattern.finditer(text):
            found.add(int(match.group(1)))
    return frozenset(found)


def _matches_amount(price: Decimal, quantity: int, value: Decimal) -> bool:
    return price == q2(value) or (quantity > 1 and price == q2(value / quantity))


def ground_price(
    price: Decimal, quantity: int, amounts: tuple[Amount, ...], text: str
) -> str | None:
    """None when the price is grounded in the item text, else the drop reason (AC-4, S01-AC-16)."""
    plain = [a for a in amounts if a.kind == "plain" and not a.shipping]
    ranges = [a for a in amounts if a.kind == "range"]
    discounts = [a for a in amounts if a.kind == "discount"]
    if not plain and not ranges and (discounts or _DISCOUNT_PHRASE.search(text)):
        return "price_discount_only"
    if quantity > 1 and quantity not in find_quantities(text):
        return "price_not_grounded"
    if any(_matches_amount(price, quantity, a.value) for a in plain):
        return None
    if any(_matches_amount(price, quantity, a.value) for a in ranges) or (ranges and not plain):
        return "price_unclear"
    return "price_not_grounded"


def ground_shipping(
    shipping: Decimal, quantity: int, amounts: tuple[Amount, ...], text: str
) -> Decimal | None:
    """Per-unit shipping kept only when the text states it; otherwise None (S01-AC-36)."""
    value = q2(shipping)
    if value == 0 and _FREE_SHIP.search(text):
        return value
    for amount in amounts:
        if amount.kind == "plain" and _matches_amount(value, quantity, amount.value):
            return value
    return None


def resolve_condition(extracted: ExtractedCondition, default: Condition | None) -> Condition | None:
    if extracted != "unknown":
        return extracted
    return default


def parse_expiry(text: str | None) -> datetime | None:
    """ISO-8601 to aware UTC; zone-less reads as UTC. Raises ValueError when unparsable."""
    if text is None:
        return None
    parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def is_expired(expires_at: datetime | None, now: datetime) -> bool:
    return expires_at is not None and expires_at <= now


def url_static_check(url: str, allowed_hosts: tuple[str, ...]) -> Literal["url_refused"] | None:
    """The static half of SEC-NET, shared by the fetcher (per hop) and the scout emission rule."""
    if len(url) > _MAX_URL or _BAD_URL_CHARS.search(url) or url[:8].lower() != "https://":
        return "url_refused"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "url_refused"
    netloc = parts.netloc
    if "@" in netloc or netloc.startswith("[") or netloc.endswith(":"):
        return "url_refused"
    if port is not None and port != 443:
        return "url_refused"
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or ":" in host or _NUMERIC_HOST.fullmatch(host):
        return "url_refused"
    try:
        ascii_host = host.encode("idna").decode("ascii")
        allowed = {h.lower().rstrip(".").encode("idna").decode("ascii") for h in allowed_hosts}
    except UnicodeError:
        return "url_refused"
    return None if ascii_host in allowed else "url_refused"


def address_is_public(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None or address.sixtofour is not None:
            return False
        if address in _TEREDO or any(address in net for net in _NAT64):
            return False
    elif address in _CGNAT:
        return False
    return (
        not (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        )
        and address.is_global
    )


def ground_release_year(
    year: int | None, title: str, description: str, now: datetime
) -> int | None:
    if year is None or year < 1990 or year > now.year + 1:
        return None
    pattern = re.compile(rf"(?<!\d){year}(?!\d)")
    if pattern.search(title) or pattern.search(description):
        return year
    return None
