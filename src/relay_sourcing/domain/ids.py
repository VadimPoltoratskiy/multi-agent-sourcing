"""Deterministic identifiers and hashing (A14). Pure: hashlib only, never `hash()`."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from relay_sourcing.domain.models import OFFLINE_COMMANDS

_TRACKING = ("utm_",)
_TRACKING_EXACT = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})
_DEFAULT_PORTS = {"https": 443, "http": 80}
_ROW_FRAGMENT = re.compile(r"^row=\d{1,9}$")
_RUN_ID = re.compile(
    r"^run:((?:feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}):"
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6})Z$"
)
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    netloc = host
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo += f":{parts.password}"
        netloc = f"{userinfo}@{host}"
    port = parts.port
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        netloc += f":{port}"
    pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.startswith(_TRACKING) and k not in _TRACKING_EXACT
    ]
    query = urlencode(sorted(pairs), quote_via=quote)
    fragment = parts.fragment if _ROW_FRAGMENT.match(parts.fragment) else ""
    return urlunsplit((scheme, netloc, parts.path, query, fragment))


def offer_id(source: str, url: str, price: Decimal, quantity: int) -> str:
    quantised = price.quantize(Decimal("0.01"))
    return sha256_hex(f"{source}|{canonical_url(url)}|{quantised}|{quantity}")


def item_ref(source: str, url: str) -> str:
    return sha256_hex(f"{source}|{url}")[:16]


def make_run_id(source: str, at: datetime) -> str:
    if at.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return f"run:{source}:{at.astimezone(UTC).strftime(_TS_FORMAT)}"


def parse_run_id(run_id: str) -> tuple[str, datetime]:
    match = _RUN_ID.match(run_id)
    if match is None:
        raise ValueError("invalid run id")
    at = datetime.strptime(match.group(2) + "Z", _TS_FORMAT).replace(tzinfo=UTC)
    return match.group(1), at


def offline_run_id(command: str, at: datetime) -> str:
    if command not in OFFLINE_COMMANDS:
        raise ValueError("unknown offline command")
    return make_run_id(f"feed:offline-{command}", at)


def embedding_text(title: str, brand: str, category: str, condition: str) -> str:
    return " | ".join((title, brand, category, condition))


def po_id(offer_id_: str) -> str:
    return "DPO-" + sha256_hex(offer_id_)[:12]


def period_label(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m")


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.astimezone(UTC).strftime(_TS_FORMAT)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    raise TypeError(f"cannot serialise {type(obj).__name__}")


def canonical_json(obj: Any) -> str:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_json_default
    )
