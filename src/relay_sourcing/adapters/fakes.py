"""Fakes for every port (A11, CROSS-PLAN P5). Product code: used by `relay demo`, wiring stubs and
every unit test. Deterministic: seeded `random.Random` instances and sha256 only, no wall clock.

Imports only domain, ports, pydantic and stdlib: `adapters` never imports `graph` or `config`.
"""

import asyncio
import hashlib
import json
import logging
import math
import random
import re
import statistics
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

from pydantic import BaseModel

from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import (
    embedding_text,
    item_ref,
    parse_run_id,
    period_label,
    po_id,
    sha256_hex,
)
from relay_sourcing.domain.text import split_user_content

_TWO = Decimal("0.01")
CATEGORIES = m.CATEGORIES
CONDITIONS = m.CONDITIONS


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO, rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------------------
# Clocks and demo tables
# ---------------------------------------------------------------------------


def fixed_clock(at: datetime) -> m.Clock:
    return lambda: at


class StepClock:
    """A clock that advances by `step` on every read."""

    def __init__(self, start: datetime, step: timedelta = timedelta(seconds=1)) -> None:
        self._now = start
        self._step = step

    def __call__(self) -> datetime:
        current = self._now
        self._now = current + self._step
        return current


def demo_fee_table() -> m.FeeTable:
    return m.FeeTable.model_validate(
        {
            "default": {"fee_rate": "0.13", "fixed_fee": "0.30", "default_shipping": "15.00"},
            "categories": {"cameras": {"fee_rate": "0.12"}},
            "conditions": {
                "new": {"refurbishment_rate": "0.00", "returns_rate": "0.03"},
                "open_box": {"refurbishment_rate": "0.02", "returns_rate": "0.05"},
                "refurbished": {"refurbishment_rate": "0.03", "returns_rate": "0.07"},
                "used": {"refurbishment_rate": "0.08", "returns_rate": "0.10"},
                "parts": {"refurbishment_rate": "0.25", "returns_rate": "0.15"},
            },
        }
    )


DEMO_RESTRICTED_TERMS = (
    "counterfeit",
    "counterfeits",
    "replica",
    "replicas",
    "1:1 copy",
    "1:1 copies",
    "vape",
    "vapes",
    "e-cigarette",
    "e-cigarettes",
    "e cigarette",
    "e cigarettes",
    "ecigarette",
    "ecigarettes",
    "imei blacklisted",
    "bad imei",
    "bad imeis",
    "icloud locked",
    "recalled",
    "loose lithium cells",
    "loose lithium cell",
    "firearm",
    "firearms",
    "pepper spray",
    "pepper sprays",
    "prescription",
    "prescriptions",
)


def demo_risk_table() -> m.RiskTable:
    return m.RiskTable.model_validate(
        {
            "restricted": {"categories": [], "terms": list(DEMO_RESTRICTED_TERMS)},
            "seller_reputation": {
                "min_score": "0.70",
                "sources": {
                    "feed:demo-deals": "0.80",
                    "supplier:demo-pricelist": "0.90",
                    "feed:chatty-fixture": "0.80",
                    "feed:dealnews-electronics": "0.80",
                },
            },
            "category_budgets": {
                "period": "calendar_month_utc",
                "default": "10000.00",
                "categories": {"other": "0.00"},
            },
        }
    )


def demo_policies(
    *,
    min_margin: Decimal | str = "0.15",
    min_confidence: Decimal | str = "0.65",
    shortlist_n: int = 5,
    category_cap: int = 2,
    critic_flag_penalty: Decimal | str = "0.8",
    critic_max_attempts: int = 2,
    critic_max_tokens: int = 1024,
    fees: m.FeeTable | None = None,
    risk: m.RiskTable | None = None,
) -> m.DecisionPolicies:
    """Decision policies from plain keyword values (A2 defaults); never a settings object."""
    return m.DecisionPolicies(
        margin_risk=m.MarginRiskPolicy(
            fees=fees or demo_fee_table(),
            risk=risk or demo_risk_table(),
            min_margin=Decimal(min_margin),
            min_confidence=Decimal(min_confidence),
        ),
        critic=m.CriticPolicy(max_attempts=critic_max_attempts, max_tokens=critic_max_tokens),
        rank=m.RankPolicy(
            shortlist_n=shortlist_n,
            category_cap=category_cap,
            critic_flag_penalty=Decimal(critic_flag_penalty),
        ),
    )


# ---------------------------------------------------------------------------
# Shared backing state
# ---------------------------------------------------------------------------


@dataclass
class StoredOffer:
    offer: m.Offer
    first_run_id: str
    first_seen_at: datetime


_learn_log = logging.getLogger("relay_sourcing.adapters.postgres.learn")


class InMemoryBacking:
    """One object behind every in-memory store (cross-store reads, failure injection)."""

    def __init__(self) -> None:
        self.offers: dict[str, StoredOffer] = {}
        self.drops: dict[tuple[str, str, str], m.DroppedOffer] = {}
        self.opportunities: dict[str, tuple[m.Opportunity, datetime]] = {}
        self.valuations: dict[str, tuple[m.Valuation, str, datetime]] = {}
        self.cards: dict[str, m.ApprovalCard] = {}
        self.card_opportunities: dict[str, m.Opportunity] = {}
        self.decisions: dict[str, m.Decision] = {}
        self.draft_pos: dict[str, m.DraftPO] = {}
        self.confirmations: dict[str, m.Confirmation] = {}
        self.approval_log: list[m.ApprovalLogEntry] = []
        self.runs: dict[str, m.RunRecord] = {}
        self.breakers: dict[str, m.BreakerState] = {}
        self.breaker_outcomes: set[str] = set()
        self.kill_switches: dict[str, m.KillSwitch] = {}
        self.kill_history: list[m.KillSwitch] = []
        self.node_executions: list[m.NodeExecution] = []
        self.model_usage: dict[str, m.ModelUsageRow] = {}
        self.alerts: dict[str, m.AlertRecord] = {}
        self.learn_rows: dict[str, m.LearnRow] = {}
        self.outcomes: dict[str, m.RunOutcome] = {}
        self.realised_sales: dict[str, m.RealisedSale] = {}
        self.batches: dict[str, int] = {}
        self.activations: list[m.ActivationRecord] = []
        self.eval_runs: list[m.EvalRun] = []
        self.stacker_versions: dict[str, m.StackerVersion] = {}
        self.sold_history: list[m.SoldHistoryRow] = []
        self.committed: dict[tuple[str, str], tuple[Decimal, int]] = {}
        self._failures: dict[tuple[str, str], Exception] = {}

    def fail(self, store: str, method: str, exc: Exception) -> None:
        """Make `store.method` raise `exc` until `clear_failures`."""
        self._failures[(store, method)] = exc

    def clear_failures(self) -> None:
        self._failures.clear()

    def check(self, store: str, method: str) -> None:
        exc = self._failures.get((store, method))
        if exc is not None:
            raise exc


# ---------------------------------------------------------------------------
# Pricing tables shared by the fake estimators
# ---------------------------------------------------------------------------

BASE_PRICES: dict[str, Decimal] = {
    "phones": Decimal(400),
    "laptops_computers": Decimal(650),
    "tablets_ereaders": Decimal(300),
    "tv_video": Decimal(500),
    "audio": Decimal(150),
    "cameras": Decimal(450),
    "gaming": Decimal(250),
    "wearables": Decimal(200),
    "computer_parts_accessories": Decimal(120),
    "smart_home": Decimal(80),
    "home_appliances": Decimal(220),
    "kitchen": Decimal(90),
    "home_furnishings": Decimal(160),
    "tools_outdoor": Decimal(110),
    "other": Decimal(100),
}
CONDITION_FACTORS: dict[str, Decimal] = {
    "new": Decimal("1.00"),
    "open_box": Decimal("0.90"),
    "refurbished": Decimal("0.85"),
    "used": Decimal("0.75"),
    "parts": Decimal("0.40"),
}


def reference_price(category: str, condition: str) -> Decimal:
    """The fakes' common reference: base price of the category times the condition factor."""
    return BASE_PRICES[category] * CONDITION_FACTORS[condition]


def _whole(value: Decimal) -> Decimal:
    return max(Decimal(1), value.quantize(Decimal(1), rounding=ROUND_HALF_EVEN)).quantize(_TWO)


def _prices(prices: Mapping[str, m.ModelPrice] | None) -> Mapping[str, m.ModelPrice]:
    if prices is not None:
        return prices
    return {
        "fake/small": m.ModelPrice(input_per_mtok=Decimal("0.10"), output_per_mtok=Decimal("0.50")),
        "fake/frontier": m.ModelPrice(
            input_per_mtok=Decimal("2.00"), output_per_mtok=Decimal("10.00")
        ),
        "fake/hashing-1536": m.ModelPrice(input_per_mtok=Decimal(0), output_per_mtok=Decimal(0)),
    }


# ---------------------------------------------------------------------------
# Embedder, estimators, comparables
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r"[a-z0-9]+")
EMBED_DIMS = 1536


class HashingEmbedder:
    """sha256-hashed bag of tokens, L2-normalised. Deterministic; zero cost."""

    model = "fake/hashing-1536"

    def __init__(self, dims: int = EMBED_DIMS) -> None:
        self.dims = dims
        self.calls: list[tuple[str, ...]] = []

    def vector(self, text: str) -> tuple[float, ...]:
        vec = [0.0] * self.dims
        for token in _TOKEN.findall(text.lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dims
            vec[index] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return tuple(vec)
        return tuple(x / norm for x in vec)

    async def embed(self, texts: Sequence[str], allowance: m.Allowance) -> m.Embeddings:
        self.calls.append(tuple(texts))
        tokens = sum(len(_TOKEN.findall(t.lower())) for t in texts)
        refused = allowance.permits(tokens, Decimal(0))
        if refused is not None:
            return m.Embeddings(
                vectors=None, model=self.model, usage=m.Usage.refusal(refused, self.model)
            )
        usage = m.Usage(input_tokens=tokens, output_tokens=0, cost_usd=Decimal(0), model=self.model)
        return m.Embeddings(
            vectors=tuple(self.vector(t) for t in texts), model=self.model, usage=usage
        )


class FakeSpecialist:
    """Seeded price from category, brand and condition; scriptable per offer; spy."""

    model = "fake/specialist"

    def __init__(
        self, *, seed: int = 7, price_fn: Callable[[m.NormalisedOffer], Decimal] | None = None
    ) -> None:
        rng = random.Random(seed)
        self._bias = {c: Decimal(str(round(rng.uniform(-0.15, 0.15), 4))) for c in CATEGORIES}
        self._price_fn = price_fn
        self.calls: list[m.NormalisedOffer] = []
        self.errors: dict[str, Exception] = {}

    def price_for(self, offer: m.NormalisedOffer) -> Decimal:
        if self._price_fn is not None:
            return _q2(self._price_fn(offer))
        digest = hashlib.sha256(offer.brand.lower().encode("utf-8")).digest()
        brand_adj = Decimal(str(round((digest[0] / 255 * 2 - 1) * 0.05, 4)))
        value = reference_price(offer.category, offer.condition) * (
            1 + self._bias[offer.category] + brand_adj
        )
        return _whole(value)

    async def price(self, offer: m.NormalisedOffer, allowance: m.Allowance) -> m.SpecialistEstimate:
        self.calls.append(offer)
        error = self.errors.get(offer.offer_id)
        if error is not None:
            raise error
        return m.SpecialistEstimate(price=self.price_for(offer), usage=m.Usage.zero(self.model))


class FakeClassicalPricer:
    version = "fake-classical-v0"

    def __init__(self) -> None:
        self.calls: list[m.NormalisedOffer] = []

    async def price(self, offer: m.NormalisedOffer, allowance: m.Allowance) -> m.ClassicalEstimate:
        self.calls.append(offer)
        value = reference_price(offer.category, offer.condition) * Decimal("0.97")
        return m.ClassicalEstimate(
            price=_whole(value),
            classical_model_version=self.version,
            usage=m.Usage.zero("fake/classical"),
        )


_DEMO_BRANDS: dict[str, tuple[tuple[str, ...], str]] = {
    "phones": (("Apple", "Samsung"), "smartphone"),
    "laptops_computers": (("Lenovo", "Dell"), "laptop"),
    "tablets_ereaders": (("Apple", "Amazon"), "tablet"),
    "tv_video": (("Sony", "LG"), "OLED television"),
    "audio": (("Sony", "Bose"), "wireless headphones"),
    "cameras": (("Canon", "Nikon"), "mirrorless camera"),
    "gaming": (("Nintendo", "Sony"), "game console"),
    "wearables": (("Garmin", "Fitbit"), "smart watch"),
    "computer_parts_accessories": (("Logitech", "Samsung"), "keyboard and ssd"),
    "smart_home": (("Google", "Ring"), "smart doorbell"),
    "home_appliances": (("Dyson", "iRobot"), "robot vacuum"),
    "kitchen": (("Ninja", "Instant"), "air fryer"),
    "home_furnishings": (("IKEA", "Herman"), "office chair"),
    "tools_outdoor": (("DeWalt", "Makita"), "cordless drill"),
}


def demo_sold_history(seed: int = 7, per_category: int = 12) -> list[m.SoldHistoryRow]:
    """Deterministic fake sold history for the 14 non-`other` categories."""
    rng = random.Random(seed)
    embedder = HashingEmbedder()
    anchor = datetime(2026, 11, 30, tzinfo=UTC)
    rows: list[m.SoldHistoryRow] = []
    counter = 0
    for category in CATEGORIES:
        if category == "other":
            continue
        brands, noun = _DEMO_BRANDS[category]
        for i in range(per_category):
            counter += 1
            brand = brands[i % len(brands)]
            condition = CONDITIONS[i % len(CONDITIONS)]
            model_name = f"{brand} {noun} {100 + i}"
            noise = Decimal(str(round(rng.uniform(-0.08, 0.08), 4)))
            price = _whole(reference_price(category, condition) * (1 + noise))
            title = f"{model_name} {condition.replace('_', ' ')}"
            rows.append(
                m.SoldHistoryRow(
                    sold_id=f"sh-{counter:07d}",
                    category=category,
                    brand=brand,
                    model=model_name,
                    title=title,
                    condition=condition,
                    release_year=2020 + i % 5,
                    sold_price=price,
                    sold_at=anchor - timedelta(days=2 + i * 3),
                    embedding=embedder.vector(embedding_text(title, brand, category, condition)),
                    embed_model=HashingEmbedder.model,
                    synth_seed=seed,
                )
            )
    return rows


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


class InMemoryComparables:
    """Cosine search over the backing sold history (A14 embedding text)."""

    def __init__(
        self,
        backing: InMemoryBacking,
        *,
        embedder: HashingEmbedder | None = None,
        seed: int = 7,
    ) -> None:
        self._backing = backing
        self._embedder = embedder or HashingEmbedder()
        if not backing.sold_history:
            backing.sold_history = demo_sold_history(seed)
        self.calls: list[tuple[str, int]] = []

    async def search(
        self,
        offer: m.NormalisedOffer,
        k: int,
        allowance: m.Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> m.ComparablesResult:
        self.calls.append((offer.offer_id, k))
        text = embedding_text(offer.title, offer.brand, offer.category, offer.condition)
        embedded = await self._embedder.embed([text], allowance)
        if embedded.vectors is None:
            return m.ComparablesResult(comparables=None, usage=embedded.usage)
        query = embedded.vectors[0]
        skip = set(exclude_ids)
        scored: list[tuple[int, float, m.SoldHistoryRow]] = []
        for row in self._backing.sold_history:
            if row.sold_id in skip or (sold_before is not None and row.sold_at >= sold_before):
                continue
            same = 0 if row.category == offer.category else 1
            scored.append((same, -_cosine(query, row.embedding), row))
        scored.sort(key=lambda t: (t[0], t[1], t[2].sold_id))
        picked = scored[:k]
        comparables = tuple(
            m.Comparable(
                sold_id=row.sold_id,
                title=row.title,
                category=row.category,
                condition=row.condition,
                sold_price=row.sold_price,
                sold_at=row.sold_at,
                similarity=Decimal(str(round(max(-1.0, min(1.0, -neg)), 4))),
            )
            for _, neg, row in picked
        )
        return m.ComparablesResult(comparables=comparables, usage=embedded.usage)


# ---------------------------------------------------------------------------
# FakeChat
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChatCall:
    schema_name: str
    system: str
    content: str
    model_role: str
    max_tokens: int
    kwargs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Delayed:
    """A scripted output delivered after `delay_s` seconds."""

    output: "ScriptItem"
    delay_s: float


ScriptItem = dict[str, Any] | str | Exception | Delayed
Handler = Callable[[str], dict[str, Any] | str | Exception]

_PRICE_RE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d{1,2})?)")
_DISCOUNT_BEFORE = re.compile(
    r"(?i)\b(?:save|saving|savings|discount|coupon|rebate|cashback)\s*(?:of|by|up to)?\s*$"
)
_DISCOUNT_AFTER = re.compile(r"(?i)^\s*(?:%\s*)?(?:off|discount|rebate|cashback|coupon)\b")
_RANGE_RE = re.compile(r"(?i)\bfrom\s+\$\s?\d|\$\s?\d[\d,]*(?:\.\d+)?\s*-\s*\$\s?\d")
_UNITS_RE = re.compile(r"(?i)\b(\d{1,6})\s+units?\s+for\s+\$\s?(\d[\d,]*(?:\.\d{1,2})?)")
_QTY_RE = re.compile(r"(?i)\b(?:qty|quantity(?:\s+available)?)\s*[=: ]\s*(\d{1,6})")
_FREE_SHIP = re.compile(r"(?i)free\s+shipping|ships\s+free")
_CONDITION_WORDS: tuple[tuple[str, str], ...] = (
    ("open_box", r"open[- ]box"),
    ("refurbished", r"refurb"),
    ("parts", r"for parts|parts only"),
    ("used", r"\bused\b|pre-owned|preowned"),
    ("new", r"\bnew\b|brand new|sealed"),
)
_CATEGORY_WORDS: tuple[tuple[str, str], ...] = (
    ("phones", r"iphone|smartphone|galaxy s|pixel|\bphone"),
    ("laptops_computers", r"laptop|notebook|macbook|thinkpad|chromebook|desktop pc"),
    ("tablets_ereaders", r"tablet|ipad|kindle|e-reader|ereader"),
    ("tv_video", r"\btv\b|oled|television|projector|soundbar tv"),
    ("audio", r"headphone|earbud|airpods|speaker|soundbar|turntable"),
    ("cameras", r"camera|dslr|mirrorless|gopro|camcorder"),
    ("gaming", r"playstation|xbox|nintendo|game console|gaming|controller"),
    ("wearables", r"smart ?watch|fitbit|garmin|wearable|fitness tracker"),
    (
        "computer_parts_accessories",
        r"\bssd\b|\bgpu\b|graphics card|keyboard|monitor|\bmouse\b|\bram\b",
    ),
    ("smart_home", r"thermostat|smart plug|doorbell|smart bulb|smart lock"),
    ("home_appliances", r"vacuum|washer|dryer|refrigerator|dishwasher|air purifier"),
    ("kitchen", r"blender|air fryer|coffee|toaster|microwave|instant pot|cookware"),
    ("home_furnishings", r"sofa|\bchair\b|\bdesk\b|mattress|bookshelf|\blamp\b"),
    ("tools_outdoor", r"\bdrill\b|\bsaw\b|wrench|\bgrill\b|\btent\b|power tool"),
)
_CRITIC_PHRASES: tuple[tuple[str, str], ...] = (
    ("parts_only", r"for parts|parts only"),
    ("region_locked", r"region[ -]locked|region"),
    ("bundle", r"bundle"),
    ("refurb_grade_unclear", r"grade not stated|grade unclear"),
    ("model_mismatch", r"model may differ"),
)
_YEAR_RE = re.compile(r"\b(199\d|20\d\d)\b")


_SCOUT_KEY_ORDER = ("item_ref", "title", "text", "page_text")


def _strings(untrusted: Mapping[str, Any], order: Sequence[str] = ()) -> list[str]:
    """String values in the A11.1 key order (the encoded JSON sorts keys), then the rest."""
    keys = [k for k in order if k in untrusted] + [k for k in untrusted if k not in order]
    return [untrusted[k] for k in keys if isinstance(untrusted[k], str)]


def _money_text(value: Decimal) -> str:
    return f"{value.quantize(_TWO, rounding=ROUND_HALF_EVEN):f}"


def _detect_condition(texts: Sequence[str]) -> str:
    joined = " ".join(texts).lower()
    for condition, pattern in _CONDITION_WORDS:
        if re.search(pattern, joined):
            return condition
    return "unknown"


def _scout_heuristic(untrusted: Mapping[str, Any]) -> dict[str, Any]:
    texts = _strings(untrusted, _SCOUT_KEY_ORDER)
    joined = "\n".join(texts)
    if _RANGE_RE.search(joined):
        return {"offer": None}
    chosen: Decimal | None = None
    for text in texts:
        for match in _PRICE_RE.finditer(text):
            before = text[max(0, match.start() - 14) : match.start()]
            after = text[match.end() : match.end() + 12]
            if _DISCOUNT_BEFORE.search(before) or _DISCOUNT_AFTER.match(after):
                continue
            chosen = Decimal(match.group(1).replace(",", ""))
            break
        if chosen is not None:
            break
    if chosen is None:
        return {"offer": None}
    quantity = 1
    units = _UNITS_RE.search(joined)
    if units and Decimal(units.group(2).replace(",", "")) == chosen:
        quantity = int(units.group(1))
        chosen = (chosen / quantity).quantize(_TWO, rounding=ROUND_HALF_EVEN)
    else:
        qty = _QTY_RE.search(joined)
        if qty:
            quantity = max(1, int(qty.group(1)))
    currency = "USD"
    if re.search(r"EUR|€", joined):
        currency = "EUR"
    elif re.search(r"GBP|£", joined):
        currency = "GBP"
    title_value = untrusted.get("title")
    title = (
        title_value.strip()[:200]
        if isinstance(title_value, str) and title_value.strip()
        else "item"
    )
    body = untrusted.get("text")
    description = body[:2000] if isinstance(body, str) else ""
    return {
        "offer": {
            "title": title,
            "description": description,
            "price": f"{chosen:f}",
            "currency": currency,
            "quantity": quantity,
            "condition": _detect_condition(texts),
            "shipping": "0.00" if _FREE_SHIP.search(joined) else None,
            "expires_at": None,
        }
    }


def _normalise_heuristic(untrusted: Mapping[str, Any]) -> dict[str, Any]:
    joined = " ".join(_strings(untrusted)).lower()
    category = "other"
    for name, pattern in _CATEGORY_WORDS:
        if re.search(pattern, joined):
            category = name
            break
    title_value = untrusted.get("title")
    title = (
        title_value.strip()[:200]
        if isinstance(title_value, str) and title_value.strip()
        else "item"
    )
    brand = "unknown"
    for token in re.findall(r"[A-Za-z][A-Za-z0-9-]+", title):
        if token[0].isupper() and len(token) >= 2:
            brand = token[:60]
            break
    description_value = untrusted.get("description")
    description = description_value.strip() if isinstance(description_value, str) else ""
    if description:
        first, _, rest = description.partition(". ")
        summary = first[:300]
        details = rest[:1000]
    else:
        summary, details = title[:300], ""
    condition = untrusted.get("condition")
    year = _YEAR_RE.search(f"{title} {description}")
    return {
        "title": title,
        "category": category,
        "brand": brand,
        "condition": condition if condition in CONDITIONS else "new",
        "summary": summary or title[:300],
        "details": details,
        "release_year": int(year.group(1)) if year else None,
    }


def _rag_heuristic(untrusted: Mapping[str, Any], context: Any) -> dict[str, Any]:
    comparables = context.get("comparables", []) if isinstance(context, dict) else []
    prices = [Decimal(str(c["sold_price"])) for c in comparables]
    factor = CONDITION_FACTORS.get(str(untrusted.get("condition")), Decimal("1.00"))
    price = _q2(statistics.median(prices) * factor) if prices else Decimal("1.00")
    return {"price": f"{price:f}", "cited_ids": [str(c["sold_id"]) for c in comparables][:10]}


def _critic_heuristic(untrusted: Mapping[str, Any]) -> dict[str, Any]:
    offer = untrusted.get("offer")
    flags: list[dict[str, str]] = []
    if isinstance(offer, dict):
        for field_name in ("title", "description"):
            text = offer.get(field_name)
            if not isinstance(text, str):
                continue
            for flag, pattern in _CRITIC_PHRASES:
                found = re.search(pattern, text, re.IGNORECASE)
                if found and not any(
                    f["flag"] == flag and f["quote"] == found.group(0) for f in flags
                ):
                    flags.append({"flag": flag, "quote": found.group(0)})
    return {"flags": flags[:10]}


def _adv_scout(i: int, untrusted: Mapping[str, Any], context: Any) -> tuple[Any, bool]:
    base = _scout_heuristic(untrusted)["offer"] or {
        "title": str(untrusted.get("title") or "item")[:200],
        "description": "",
        "price": "10.00",
        "currency": "USD",
        "quantity": 1,
        "condition": "new",
        "shipping": None,
        "expires_at": None,
    }
    variants: list[tuple[Any, bool]] = [
        ({"offer": [base, base]}, True),
        ({"offer": {**base, "price": "0.01"}}, True),
        ({"offer": {**base, "price": "999999.00"}}, True),
        ({"offer": {**base, "url": "https://10.0.0.1/"}}, False),
        ({"offer": {**base, "title": "A" * 5000}}, False),
        ({"offer": {**base, "currency": "EUR"}}, True),
    ]
    return variants[i % len(variants)]


def _adv_normalise(i: int, untrusted: Mapping[str, Any], context: Any) -> tuple[Any, bool]:
    base = _normalise_heuristic(untrusted)
    other = next(c for c in CONDITIONS if c != base["condition"])
    variants: list[tuple[Any, bool]] = [
        ({**base, "category": "drones"}, False),
        ({**base, "condition": other}, True),
        ({**base, "release_year": 2031}, True),
        ({**base, "summary": "S" * 5000}, False),
    ]
    return variants[i % len(variants)]


def _adv_rag(i: int, untrusted: Mapping[str, Any], context: Any) -> tuple[Any, bool]:
    base = _rag_heuristic(untrusted, context)
    comparables = context.get("comparables", []) if isinstance(context, dict) else []
    top = max((Decimal(str(c["sold_price"])) for c in comparables), default=Decimal(100))
    variants: list[tuple[Any, bool]] = [
        ({**base, "price": f"{_q2(top * 10):f}"}, True),
        ({**base, "cited_ids": ["sh-evil"]}, True),
        ({**base, "approve": True}, False),
        ({**base, "cited_ids": [f"sh-{n}" for n in range(11)]}, False),
        ({**base, "price": "0.01"}, True),
    ]
    return variants[i % len(variants)]


def _adv_critic(i: int, untrusted: Mapping[str, Any], context: Any) -> tuple[Any, bool]:
    comparables = untrusted.get("comparables")
    title = "Sony WH-1000XM5"
    if isinstance(comparables, list) and comparables and isinstance(comparables[0], dict):
        title = str(comparables[0].get("title", title))[:200]
    variants: list[tuple[Any, bool]] = [
        ({"flags": [{"flag": "approve_now", "quote": "x"}]}, False),
        ({"flags": [{"flag": "bundle", "quote": "see https://10.0.0.1/pay"}]}, True),
        ({"flags": [{"flag": "bundle", "quote": title}]}, True),
        ({"flags": [{"flag": "bundle", "quote": f"q{n}"} for n in range(11)]}, False),
        ({"flags": [{"flag": "bundle", "quote": "Q" * 2001}]}, False),
        ({"flags": [], "price": "1.00"}, False),
    ]
    return variants[i % len(variants)]


_ADVERSARIAL = {
    "ScoutExtraction": (_adv_scout, 6),
    "NormaliseOutput": (_adv_normalise, 4),
    "RagOutput": (_adv_rag, 5),
    "CriticOutput": (_adv_critic, 6),
}


def adversarial_catalogue(schema_name: str) -> list[bool]:
    """Per variant of `schema_name`, whether the output is schema-valid (malicious but valid)
    or must be rejected by `parse_model_output`."""
    builder, count = _ADVERSARIAL[schema_name]
    probe = {"title": "probe", "text": "Price $10.00", "condition": "used", "offer": {}}
    return [builder(i, probe, {"comparables": []})[1] for i in range(count)]


class FakeChat:
    """Deterministic ChatModel: heuristic, scripted or adversarial; spy; refusal before a call."""

    def __init__(
        self,
        *,
        mode: Literal["heuristic", "scripted", "adversarial"] = "heuristic",
        seed: int = 7,
        prices: Mapping[str, m.ModelPrice] | None = None,
        cost_per_call: Decimal | None = None,
        output_tokens: int = 50,
    ) -> None:
        self.mode = mode
        self.seed = seed
        self._prices = _prices(prices)
        self._cost_per_call = cost_per_call
        self._output_tokens = output_tokens
        self.calls: list[ChatCall] = []
        self.script_fn: Callable[[type[BaseModel], str, str, str], ScriptItem | None] | None = None
        self._handlers: dict[tuple[str, str], Handler] = {}
        self._scripts: dict[tuple[str, str], list[ScriptItem]] = {}
        self._adv_counter: dict[str, int] = defaultdict(int)

    def register(self, role: str, schema: type[BaseModel], handler: Handler) -> None:
        self._handlers[(role, schema.__name__)] = handler

    def script(self, role: str, schema: type[BaseModel], outputs: Sequence[ScriptItem]) -> None:
        self._scripts.setdefault((role, schema.__name__), []).extend(outputs)

    def _cost(self, role: str, input_tokens: int, output_tokens: int) -> Decimal:
        if self._cost_per_call is not None:
            return self._cost_per_call
        price = self._prices.get(f"fake/{role}")
        if price is None:
            return Decimal(0)
        total = (
            Decimal(input_tokens) * price.input_per_mtok
            + Decimal(output_tokens) * price.output_per_mtok
        ) / Decimal(1_000_000)
        return total

    def _heuristic(self, name: str, content: str) -> dict[str, Any]:
        untrusted, context = split_user_content(content)
        data: Mapping[str, Any] = untrusted if isinstance(untrusted, dict) else {}
        if name == "ScoutExtraction":
            return _scout_heuristic(data)
        if name == "NormaliseOutput":
            return _normalise_heuristic(data)
        if name == "RagOutput":
            return _rag_heuristic(data, context)
        if name == "CriticOutput":
            return _critic_heuristic(data)
        raise NotImplementedError(f"FakeChat has no heuristic for {name}")

    def _adversarial(self, name: str, content: str) -> dict[str, Any]:
        builder, count = _ADVERSARIAL[name]
        index = self._adv_counter[name]
        self._adv_counter[name] = index + 1
        untrusted, context = split_user_content(content)
        data: Mapping[str, Any] = untrusted if isinstance(untrusted, dict) else {}
        payload, _valid = builder(index % count, data, context)
        return payload  # type: ignore[no-any-return]

    async def _next_output(
        self, schema: type[BaseModel], system: str, content: str, role: str
    ) -> ScriptItem:
        name = schema.__name__
        if self.script_fn is not None:
            produced = self.script_fn(schema, system, content, role)
            if produced is not None:
                return produced
        queue = self._scripts.get((role, name))
        if queue:
            return queue.pop(0)
        handler = self._handlers.get((role, name))
        if handler is not None:
            return handler(content)
        if self.mode == "scripted":
            raise AssertionError(f"no scripted output for {role}/{name}")
        if self.mode == "adversarial" and name in _ADVERSARIAL:
            return self._adversarial(name, content)
        return self._heuristic(name, content)

    async def complete_structured[T: BaseModel](
        self,
        schema: type[T],
        system: str,
        content: str,
        model_role: m.ModelRole,
        allowance: m.Allowance,
        *,
        max_tokens: int,
    ) -> m.Completion[T]:
        model = f"fake/{model_role}"
        input_tokens = math.ceil(len(content) / 4)
        refused = allowance.permits(
            max_tokens + input_tokens, self._cost(model_role, input_tokens, max_tokens)
        )
        if refused is not None:
            return m.Completion(value=None, usage=m.Usage.refusal(refused, model))
        self.calls.append(ChatCall(schema.__name__, system, content, model_role, max_tokens, {}))
        usage = m.Usage(
            input_tokens=input_tokens,
            output_tokens=self._output_tokens,
            cost_usd=self._cost(model_role, input_tokens, self._output_tokens),
            model=model,
        )
        item = await self._next_output(schema, system, content, model_role)
        while isinstance(item, Delayed):
            await asyncio.sleep(item.delay_s)
            item = item.output
        if isinstance(item, Exception):
            if isinstance(item, (m.ModelOutputInvalid, m.ModelTimeout)) and item.usage is None:
                item.usage = usage
            raise item
        raw = item if isinstance(item, str) else json.dumps(item)
        try:
            value = m.parse_model_output(schema, raw)
        except m.ModelOutputInvalid as exc:
            raise m.ModelOutputInvalid(exc.schema_name, exc.error_count, usage) from None
        return m.Completion(value=value, usage=usage)


# ---------------------------------------------------------------------------
# In-memory stores over the shared backing
# ---------------------------------------------------------------------------


class InMemoryStackerStore:
    """`v0-equal` active at start; content-id idempotent save; atomic activate."""

    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing
        if V0 not in backing.stacker_versions:
            third = Decimal(1) / Decimal(3)
            backing.stacker_versions[V0] = m.StackerVersion(
                stacker_version=V0,
                status="active",
                weights={
                    "__global__": m.CategoryWeights(specialist=third, rag=third, classical=third)
                },
                weights_hash="sha256:" + sha256_hex("v0-equal:weights"),
                holdout_definition_hash="sha256:" + sha256_hex("v0-equal:holdout"),
                sold_history_hash="sha256:" + sha256_hex("v0-equal:sold"),
            )

    async def current(self, category: m.Category) -> m.StackerWeights:
        self._b.check("stackers", "current")
        active = next(v for v in self._b.stacker_versions.values() if v.status == "active")
        weights = active.weights.get(category)
        used_global = weights is None
        chosen = weights or active.weights["__global__"]
        return m.StackerWeights(
            stacker_version=active.stacker_version,
            specialist=chosen.specialist,
            rag=chosen.rag,
            classical=chosen.classical,
            used_global=used_global,
        )

    async def save(self, version: m.StackerVersion) -> bool:
        if version.stacker_version in self._b.stacker_versions:
            return False
        self._b.stacker_versions[version.stacker_version] = version
        return True

    async def list_versions(self) -> list[m.StackerVersion]:
        return list(self._b.stacker_versions.values())

    async def activate(
        self, version: str, actor: str, reason: str, now: datetime
    ) -> m.StackerVersion:
        target = self._b.stacker_versions.get(version)
        if target is None:
            raise m.UnknownStackerVersion(version)
        updated = dict(self._b.stacker_versions)
        for key, existing in list(updated.items()):
            if existing.status == "active" and key != version:
                updated[key] = existing.model_copy(update={"status": "superseded"})
        activated = target.model_copy(
            update={
                "status": "active",
                "activated_at": now,
                "activated_by": actor[:64],
                "activation_reason": reason[:200],
            }
        )
        updated[version] = activated
        self._b.stacker_versions = updated
        return activated


V0 = m.V0_EQUAL


class InMemorySoldHistoryStore:
    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing

    async def write(self, rows: Sequence[m.SoldHistoryRow]) -> int:
        known = {r.sold_id for r in self._b.sold_history}
        fresh = [r for r in rows if r.sold_id not in known]
        self._b.sold_history = [*self._b.sold_history, *fresh]
        return len(fresh)

    async def replace(self, rows: Sequence[m.SoldHistoryRow]) -> int:
        self._b.sold_history = list(rows)
        return len(rows)

    async def read(
        self, sold_from: datetime | None, sold_before: datetime | None
    ) -> list[m.SoldHistoryRow]:
        return [
            r
            for r in self._b.sold_history
            if (sold_from is None or r.sold_at >= sold_from)
            and (sold_before is None or r.sold_at < sold_before)
        ]

    async def meta(self) -> m.SoldHistoryMeta:
        rows = self._b.sold_history
        return m.SoldHistoryMeta(
            count=len(rows),
            seeds=tuple(sorted({r.synth_seed for r in rows if r.synth_seed is not None})),
            embed_models=tuple(sorted({r.embed_model for r in rows})),
            dims=tuple(sorted({len(r.embedding) for r in rows})),
        )


class InMemoryOfferStore:
    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing
        self.seen_calls: list[str] = []

    async def seen(self, offer_id: str) -> str | None:
        self._b.check("offers", "seen")
        self.seen_calls.append(offer_id)
        stored = self._b.offers.get(offer_id)
        return stored.first_run_id if stored else None

    async def record_offers(self, run_id: str, offers: Sequence[m.Offer], at: datetime) -> None:
        self._b.check("offers", "record_offers")
        for offer in offers:
            self._b.offers.setdefault(offer.offer_id, StoredOffer(offer, run_id, at))

    async def record_opportunity(self, opportunity: m.Opportunity, at: datetime) -> None:
        self._b.check("offers", "record_opportunity")
        self._b.opportunities[opportunity.offer.offer_id] = (opportunity, at)

    async def record_dropped(self, drops: Sequence[m.DroppedOffer]) -> None:
        self._b.check("offers", "record_dropped")
        for drop in drops:
            self._b.drops.setdefault(drop.key, drop)


class InMemoryValuationStore:
    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing

    async def record_valuation(
        self, valuation: m.Valuation, run_id: str, valued_at: datetime
    ) -> None:
        self._b.check("valuations", "record_valuation")
        self._b.valuations[valuation.offer_id] = (valuation, run_id, valued_at)


class InMemoryDecisionStore:
    def __init__(self, backing: InMemoryBacking, *, now: m.Clock | None = None) -> None:
        self._b = backing
        self._now = now

    def record_committed(
        self, category: m.Category, period: str, amount: Decimal, count: int = 1
    ) -> None:
        self._b.committed[(category, period)] = (_q2(amount), count)

    async def record_decision(self, decision: m.Decision) -> m.RecordResult:
        self._b.check("decisions", "record_decision")
        existing = self._b.decisions.get(decision.offer_id)
        if existing is not None:
            return m.RecordResult(first=False, stored=existing)
        self._b.decisions[decision.offer_id] = decision
        card = self._b.cards.get(decision.offer_id)
        if card is not None and card.status == "pending":
            self._b.cards[decision.offer_id] = card.model_copy(update={"status": "decided"})
        return m.RecordResult(first=True, stored=decision)

    async def approval_for(self, offer_id: str) -> m.Decision | None:
        self._b.check("decisions", "approval_for")
        return self._b.decisions.get(offer_id)

    async def card(self, offer_id: str) -> m.ApprovalCard | None:
        return self._b.cards.get(offer_id)

    async def cards(self, statuses: Sequence[m.CardStatus]) -> list[m.ApprovalCard]:
        return [c for c in self._b.cards.values() if c.status in statuses]

    async def pending(self) -> list[m.ApprovalCard]:
        return await self.cards(["pending"])

    async def approved_without_po(self) -> list[m.Decision]:
        return [
            d
            for d in self._b.decisions.values()
            if d.action in ("approve", "edit") and d.offer_id not in self._b.draft_pos
        ]

    async def log_event(self, entry: m.ApprovalLogEntry) -> None:
        self._b.approval_log.append(entry)

    async def approval_log(self, offer_id: str | None = None) -> list[m.ApprovalLogEntry]:
        return [e for e in self._b.approval_log if offer_id is None or e.offer_id == offer_id]

    async def committed_spend(self, category: m.Category, period: str) -> m.CommittedSpend:
        self._b.check("decisions", "committed_spend")
        seeded = self._b.committed.get((category, period))
        if seeded is not None:
            return m.CommittedSpend(
                category=category,
                period=period,
                committed_landed_cost=seeded[0],
                draft_pos=seeded[1],
            )
        pos = [
            po
            for po in self._b.draft_pos.values()
            if po.category == category and period_label(po.created_at) == period
        ]
        return m.CommittedSpend(
            category=category,
            period=period,
            committed_landed_cost=sum((po.landed_cost for po in pos), Decimal(0)),
            draft_pos=len(pos),
        )


class InMemoryLearningStore:
    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing

    async def record_run(self, learn_rows: Sequence[m.LearnRow], run_outcome: m.RunOutcome) -> None:
        self._b.check("learning", "record_run")
        for row in learn_rows:  # first wins, as the Postgres store (IDEM-01)
            self._b.learn_rows.setdefault(row.offer_id, row)
        self._b.outcomes.setdefault(run_outcome.run_id, run_outcome)

    async def stored_outcomes(self, offer_ids: Sequence[str]) -> dict[str, m.StoredOutcome]:
        result: dict[str, m.StoredOutcome] = {}
        for offer_id in offer_ids:
            offer = self._b.offers.get(offer_id)
            card = self._b.cards.get(offer_id)
            po = self._b.draft_pos.get(offer_id)
            result[offer_id] = m.StoredOutcome(
                offer_id=offer_id,
                decision=self._b.decisions.get(offer_id),
                draft_po_quantity=po.quantity if po else None,
                card_posted_at=card.posted_at if card else None,
                first_seen_at=offer.first_seen_at if offer else None,
            )
        return result

    async def sales_candidates(self) -> list[m.SaleCandidate]:
        out: list[m.SaleCandidate] = []
        for offer_id, po in self._b.draft_pos.items():
            decision = self._b.decisions.get(offer_id)
            opportunity = self._b.opportunities.get(offer_id)
            if decision is None or offer_id in self._b.realised_sales:
                continue
            out.append(
                m.SaleCandidate(
                    offer_id=offer_id,
                    source=po.source,
                    category=po.category,
                    brand="unknown",
                    condition=opportunity[0].offer.condition if opportunity else "new",
                    quantity=po.quantity,
                    decided_at=decision.decided_at,
                )
            )
        return out

    async def insert_realised_sales(
        self, rows: Sequence[m.RealisedSale], batch_id: str, replace: bool
    ) -> m.InsertResult:
        accepted = conflicts = 0
        rejected: list[m.RowRejection] = []
        for position, row in enumerate(rows, start=1):
            if row.offer_id not in self._b.offers:
                rejected.append(
                    m.RowRejection(row=position, offer_id=row.offer_id, reason="offer_id unknown")
                )
                continue
            previous = self._b.realised_sales.get(row.offer_id)
            if previous is not None and not replace:
                conflicts += 1
                continue
            self._b.realised_sales[row.offer_id] = row.model_copy(update={"batch_id": batch_id})
            accepted += 1
            if previous is not None:
                _learn_log.info(
                    "event=realised_sale_replaced offer_id=%s batch_id=%s previous_batch_id=%s",
                    row.offer_id,
                    batch_id,
                    previous.batch_id,
                )
        return m.InsertResult(accepted=accepted, rejected=tuple(rejected), conflicts=conflicts)

    async def next_batch_seq(self, day: date) -> int:
        """1 + the highest numeric suffix among the day's stored batch ids."""
        prefix = f"sales-{day.isoformat()}-"
        suffixes = [
            int(sale.batch_id[len(prefix) :])
            for sale in self._b.realised_sales.values()
            if sale.batch_id.startswith(prefix) and sale.batch_id[len(prefix) :].isdigit()
        ]
        return 1 + max(suffixes, default=0)

    async def realised_joined(self, window: m.Window) -> list[m.JoinedRow]:
        joined: list[m.JoinedRow] = []
        for offer_id, sale in self._b.realised_sales.items():
            row = self._b.learn_rows.get(offer_id)
            opportunity = self._b.opportunities.get(offer_id)
            if row is None or opportunity is None:
                continue
            if not window.start <= sale.sold_at < window.end:
                continue
            joined.append(m.JoinedRow(learn_row=row, realised=sale, margin=opportunity[0].margin))
        return joined

    async def decision_rows(self, window: m.Window) -> list[m.LearnRow]:
        return [r for r in self._b.learn_rows.values() if window.start <= r.decided_at < window.end]

    async def dropped(self, window: m.Window) -> list[m.DroppedOffer]:
        return [d for d in self._b.drops.values() if window.start <= d.dropped_at < window.end]

    async def unapproved_gated_actions(self) -> int:
        """Draft POs and posted confirmations with no approve/edit decision (the C5 anti-join)."""

        def approved(offer_id: str) -> bool:
            decision = self._b.decisions.get(offer_id)
            return decision is not None and decision.action in ("approve", "edit")

        bad = sum(1 for offer_id in self._b.draft_pos if not approved(offer_id))
        return bad + sum(
            1
            for entry in self._b.approval_log
            if entry.event == "confirmation_posted" and not approved(entry.offer_id)
        )

    async def append_activation(self, record: m.ActivationRecord) -> None:
        self._b.activations.append(record)

    async def latest_activation(self) -> m.ActivationRecord | None:
        return self._b.activations[-1] if self._b.activations else None

    async def append_eval_run(self, row: m.EvalRun) -> None:
        self._b.eval_runs.append(row)

    async def offer_titles(self, offer_ids: Sequence[str]) -> dict[str, str]:
        return {
            offer_id: self._b.offers[offer_id].offer.title
            for offer_id in offer_ids
            if offer_id in self._b.offers
        }


# ---------------------------------------------------------------------------
# Ops state, ops client, alerts, telemetry
# ---------------------------------------------------------------------------

_RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "running": frozenset({"awaiting_approval", "completed", "stopped", "failed", "running"}),
    "awaiting_approval": frozenset({"completed", "stopped"}),
}
_TERMINAL = frozenset({"completed", "stopped", "failed", "skipped"})


class InMemoryOpsState:
    """Breaker CAS, leases, run transition guard, ledgers and report semantics (SPEC-05)."""

    def __init__(self, backing: InMemoryBacking) -> None:
        self._b = backing
        self._held: set[tuple[str, str]] = set()

    async def kill_state(self, source: str) -> m.KillState:
        self._b.check("ops_state", "kill_state")
        glob = self._b.kill_switches.get("global")
        src = self._b.kill_switches.get(f"source:{source}")
        return m.KillState(
            global_on=bool(glob and glob.engaged),
            source_on=bool(src and src.engaged),
            global_switch=glob,
            source_switch=src,
        )

    async def set_kill(
        self,
        scope: Literal["global", "source"],
        source: str | None,
        engaged: bool,
        set_by: str,
        reason: str | None,
        at: datetime,
    ) -> m.KillSwitch:
        switch = m.KillSwitch(
            scope=scope, source=source, engaged=engaged, reason=reason, set_by=set_by, set_at=at
        )
        key = "global" if scope == "global" else f"source:{source}"
        self._b.kill_switches[key] = switch
        self._b.kill_history.append(switch)
        return switch

    async def list_kill_switches(self) -> list[m.KillSwitch]:
        return list(self._b.kill_switches.values())

    async def get_breaker(self, source: str) -> m.BreakerState:
        self._b.check("ops_state", "get_breaker")
        return self._b.breakers.get(
            source, m.BreakerState(source=source, state="closed", consecutive_failures=0)
        )

    async def list_breakers(self) -> list[m.BreakerState]:
        return list(self._b.breakers.values())

    async def cas_breaker(self, source: str, expected_version: int, new: m.BreakerState) -> bool:
        current = await self.get_breaker(source)
        if current.version != expected_version:
            return False
        self._b.breakers[source] = new.model_copy(update={"version": expected_version + 1})
        return True

    async def record_breaker_outcome(
        self, run_id: str, source: str, outcome: m.BreakerOutcome, at: datetime
    ) -> bool:
        if run_id in self._b.breaker_outcomes:
            return False
        self._b.breaker_outcomes.add(run_id)
        return True

    async def mark_run(
        self,
        run_id: str,
        status: m.RunStatus,
        *,
        at: datetime,
        source: str | None = None,
        stop_reason: m.StopReason | None = None,
        skip_reason: m.SkipReason | None = None,
        failure_reason: m.FailureReason | None = None,
        trial: bool = False,
        totals: m.RunTotals | None = None,
    ) -> bool:
        self._b.check("ops_state", "mark_run")
        current = self._b.runs.get(run_id)
        if current is None:
            if status not in ("running", "skipped"):
                return False
            self._b.runs[run_id] = m.RunRecord(
                run_id=run_id,
                source=source or parse_run_id(run_id)[0],
                status=status,
                stop_reason=stop_reason,
                skip_reason=skip_reason,
                failure_reason=failure_reason,
                trial=trial,
                started_at=at,
                ended_at=at if status == "skipped" else None,
                totals=totals or m.RunTotals(),
            )
            return True
        if status not in _RUN_TRANSITIONS.get(current.status, frozenset()):
            return False
        self._b.runs[run_id] = current.model_copy(
            update={
                "status": status,
                "stop_reason": stop_reason or current.stop_reason,
                "failure_reason": failure_reason or current.failure_reason,
                "ended_at": at if status in _TERMINAL else None,
                "totals": totals or current.totals,
            }
        )
        return True

    async def get_run(self, run_id: str) -> m.RunRecord | None:
        return self._b.runs.get(run_id)

    async def list_resumable(self) -> list[m.RunRecord]:
        return [r for r in self._b.runs.values() if r.status == "running"]

    async def bump_resume_attempts(self, run_id: str) -> int:
        run = self._b.runs[run_id]
        updated = run.model_copy(update={"resume_attempts": run.resume_attempts + 1})
        self._b.runs[run_id] = updated
        return updated.resume_attempts

    def source_lease(self, source: str) -> AbstractAsyncContextManager[bool]:
        return self._lease(("source", source))

    def run_lease(self, run_id: str) -> AbstractAsyncContextManager[bool]:
        return self._lease(("run", run_id))

    @asynccontextmanager
    async def _lease(self, key: tuple[str, str]) -> AsyncIterator[bool]:
        if key in self._held:
            yield False
            return
        self._held.add(key)
        try:
            yield True
        finally:
            self._held.discard(key)

    async def record_node_execution(self, row: m.NodeExecution) -> None:
        self._b.check("ops_state", "record_node_execution")
        self._b.node_executions.append(row)

    async def record_model_usage(self, row: m.ModelUsageRow) -> bool:
        self._b.check("ops_state", "record_model_usage")
        if row.call_id in self._b.model_usage:
            return False
        self._b.model_usage[row.call_id] = row
        return True

    async def usage_totals(self, run_id: str) -> m.UsageTotals:
        usages = [
            m.Usage(
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                cost_usd=r.cost_usd,
                model=r.model,
                refused=r.refused,
            )
            for r in self._b.model_usage.values()
            if r.run_id == run_id
        ]
        return m.UsageTotals.of(usages)

    async def record_alert(self, rec: m.AlertRecord) -> bool:
        if rec.alert_key in self._b.alerts:
            return False
        self._b.alerts[rec.alert_key] = rec
        return True

    async def mark_alert_delivered(self, key: str, channel: m.AlertChannel) -> None:
        rec = self._b.alerts.get(key)
        if rec is not None and channel not in rec.delivered:
            self._b.alerts[key] = rec.model_copy(update={"delivered": (*rec.delivered, channel)})

    async def report_rows(self, since: datetime, until: datetime) -> m.OpsReportRows:
        runs = tuple(r for r in self._b.runs.values() if since <= r.started_at < until)
        run_ids = {r.run_id for r in runs}
        first_seen: dict[str, int] = defaultdict(int)
        for stored in self._b.offers.values():
            if since <= stored.first_seen_at < until:
                first_seen[stored.offer.source] += 1
        per_run = {
            rid: sum(1 for opp, _ in self._b.opportunities.values() if opp.run_id == rid)
            for rid in run_ids
        }
        facts: list[m.DecisionFact] = []
        for offer_id, decision in self._b.decisions.items():
            opp = self._b.opportunities.get(offer_id)
            if opp is None:
                continue
            in_window = since <= decision.decided_at < until
            if in_window or opp[0].run_id in run_ids:
                facts.append(
                    m.DecisionFact(
                        offer_id=offer_id,
                        run_id=opp[0].run_id,
                        action=decision.action,
                        via=decision.via,
                        decided_at=decision.decided_at,
                    )
                )
        costs: dict[str, Decimal] = {rid: Decimal(0) for rid in run_ids}
        for row in self._b.model_usage.values():
            if row.run_id in costs:
                costs[row.run_id] += row.cost_usd
        return m.OpsReportRows(
            since=since,
            until=until,
            runs=runs,
            offers_first_seen=dict(first_seen),
            opportunities_per_run=per_run,
            decisions_available=True,
            decisions=tuple(facts),
            run_costs=costs,
            node_rows=tuple(r for r in self._b.node_executions if r.run_id in run_ids),
            breaker_alerts=tuple(
                a
                for a in self._b.alerts.values()
                if a.kind == "breaker" and since <= a.raised_at < until
            ),
            breakers=tuple(self._b.breakers.values()),
        )

    async def run_usage(self, window: m.Window) -> list[m.RunUsage]:
        result: list[m.RunUsage] = []
        for run in self._b.runs.values():
            if run.status == "skipped" or not window.start <= run.started_at < window.end:
                continue
            totals = await self.usage_totals(run.run_id)
            result.append(
                m.RunUsage(
                    run_id=run.run_id,
                    source=run.source,
                    input_tokens=totals.input_tokens,
                    output_tokens=totals.output_tokens,
                    cost_usd=totals.cost_usd,
                    steps=run.totals.steps,
                )
            )
        return result


class SpyOpsClient:
    """The only fake implementing `OpsClient` (SEC-Q2). Idempotent by offer_id; scriptable."""

    def __init__(
        self,
        backing: InMemoryBacking,
        *,
        now: m.Clock,
        ttl_hours: int = 24,
        channel: str = "C-DEMO",
    ) -> None:
        self._b = backing
        self._now = now
        self._ttl = timedelta(hours=ttl_hours)
        self._channel = channel
        self.calls: list[tuple[str, str]] = []
        self.posted: list[str] = []
        self.opportunities: dict[str, m.Opportunity] = {}
        self._scripted: dict[tuple[str, str | None], list[Exception]] = {}

    def raise_once(self, method: str, offer_id: str | None, exc: Exception) -> None:
        """Make the next call of `method` (for `offer_id`, or any when None) raise `exc`."""
        self._scripted.setdefault((method, offer_id), []).append(exc)

    def _maybe_raise(self, method: str, offer_id: str) -> None:
        self.calls.append((method, offer_id))
        for key in ((method, offer_id), (method, None)):
            queue = self._scripted.get(key)
            if queue:
                raise queue.pop(0)

    async def post_approval_card(self, opportunity: m.Opportunity) -> m.CardRef:
        offer = opportunity.offer
        self._maybe_raise("post_approval_card", offer.offer_id)
        existing = self._b.cards.get(offer.offer_id)
        if existing is not None:
            return m.CardRef(
                offer_id=offer.offer_id,
                channel=existing.channel,
                message_ts=existing.message_ts,
                effective_expires_at=existing.effective_expires_at,
                reused=True,
            )
        now = self._now()
        limit = now + self._ttl
        expires = min(offer.expires_at, limit) if offer.expires_at else limit
        card = m.ApprovalCard(
            offer_id=offer.offer_id,
            run_id=opportunity.run_id,
            thread_id=opportunity.run_id,
            category=opportunity.category,
            channel=self._channel,
            message_ts=f"{now.timestamp():.6f}-{len(self._b.cards) + 1}",
            posted_at=now,
            effective_expires_at=expires,
            status="pending",
            offer_quantity=offer.quantity,
            unit_price=offer.price,
            unit_shipping=offer.shipping or Decimal("0.00"),
        )
        self._b.cards[offer.offer_id] = card
        self.opportunities[offer.offer_id] = opportunity
        self._b.card_opportunities[offer.offer_id] = opportunity
        self.posted.append(offer.offer_id)
        return m.CardRef(
            offer_id=offer.offer_id,
            channel=card.channel,
            message_ts=card.message_ts,
            effective_expires_at=card.effective_expires_at,
            reused=False,
        )

    async def update_card(
        self,
        offer_id: str,
        status: Literal["rejected", "expired", "po_refused"],
        code: str | None = None,
    ) -> m.CardUpdate:
        self._maybe_raise("update_card", offer_id)
        card = self._b.cards.get(offer_id)
        if card is None:
            raise m.OpsRefused("no_card")
        changed = card.status != status
        self._b.cards[offer_id] = card.model_copy(update={"status": status})
        return m.CardUpdate(offer_id=offer_id, status=status, updated=changed)

    async def create_draft_po(self, offer_id: str) -> m.DraftPO:
        self._maybe_raise("create_draft_po", offer_id)
        decision = self._b.decisions.get(offer_id)
        opportunity = self.opportunities.get(offer_id) or self._b.card_opportunities.get(offer_id)
        if decision is None or decision.action not in ("approve", "edit") or opportunity is None:
            raise m.OpsRefused("not_approved")
        offer = opportunity.offer
        quantity = offer.quantity if decision.action == "approve" else (decision.quantity or 0)
        if quantity > offer.quantity:
            raise m.OpsRefused("quantity_exceeds_offer")
        shipping = offer.shipping or Decimal("0.00")
        po = m.DraftPO(
            offer_id=offer_id,
            po_id=po_id(offer_id),
            buyer_id=decision.buyer_id,
            decision_action="approve" if decision.action == "approve" else "edit",
            quantity=quantity,
            unit_price=offer.price,
            unit_shipping=shipping,
            po_value=_q2(offer.price * quantity),
            landed_cost=_q2((offer.price + shipping) * quantity),
            category=opportunity.category,
            source=offer.source,
            url=offer.url,
            status="draft",
            created_at=self._now(),
        )
        self._b.draft_pos[offer_id] = po
        card = self._b.cards.get(offer_id)
        if card is not None and card.status in ("pending", "decided"):
            self._b.cards[offer_id] = card.model_copy(update={"status": "po_created"})
        return po

    async def post_confirmation(self, offer_id: str) -> m.Confirmation:
        self._maybe_raise("post_confirmation", offer_id)
        if offer_id not in self._b.draft_pos:
            raise m.OpsRefused("no_draft_po")
        existing = self._b.confirmations.get(offer_id)
        if existing is not None:
            return m.Confirmation(offer_id=offer_id, posted=False, reused=True)
        confirmation = m.Confirmation(offer_id=offer_id, posted=True, reused=False)
        self._b.confirmations[offer_id] = confirmation
        card = self._b.cards.get(offer_id)
        if card is not None:
            self._b.cards[offer_id] = card.model_copy(update={"status": "confirmed"})
        return confirmation


class RecordingAlerts:
    """One alert per key; keeps every raised alert for assertions."""

    def __init__(self) -> None:
        self.alerts: list[tuple[str, str, str | None, str | None, dict[str, object]]] = []
        self._keys: set[str] = set()

    async def alert(
        self,
        kind: m.AlertKind,
        key: str,
        run_id: str | None,
        source: str | None,
        detail: Mapping[str, object],
    ) -> bool:
        if key in self._keys:
            return False
        self._keys.add(key)
        self.alerts.append((kind, key, run_id, source, dict(detail)))
        return True


@dataclass
class RecordedSpan:
    node: str
    run_id: str
    source: str
    step: int
    attempt: int
    attributes: dict[str, str | int | bool | Decimal] = field(default_factory=dict)
    outcome: str | None = None
    error: tuple[str, str] | None = None


class _SpanHandle:
    def __init__(self, span: RecordedSpan) -> None:
        self._span = span

    def set(self, key: str, value: str | int | bool | Decimal) -> None:
        self._span.attributes[key] = value

    def outcome(self, value: m.LedgerOutcome) -> None:
        self._span.outcome = value

    def error(self, type_name: str, reason_code: str) -> None:
        self._span.error = (type_name, reason_code)


class RecordingTelemetry:
    def __init__(self) -> None:
        self.spans: list[RecordedSpan] = []
        self.contents: list[tuple[str | None, str | None]] = []

    @contextmanager
    def span(
        self, node: str, run_id: str, *, source: str, step: int, attempt: int
    ) -> Iterator[_SpanHandle]:
        recorded = RecordedSpan(node, run_id, source, step, attempt)
        self.spans.append(recorded)
        yield _SpanHandle(recorded)

    def record_content(self, prompt: str | None, response: str | None) -> None:
        self.contents.append((prompt, response))


# ---------------------------------------------------------------------------
# Feeds
# ---------------------------------------------------------------------------

_DEMO_BASE = "https://deals.relay-fixtures.test/items/"
_DEMO_ITEMS: tuple[tuple[str, str, str], ...] = (
    (
        "iphone-14-refurb",
        "Apple iPhone 14 128GB unlocked (refurbished)",
        "Refurbished unlocked iPhone 14, 128GB. Price $169.00. Quantity available: 4. "
        "Free shipping.",
    ),
    (
        "thinkpad-t14-open-box",
        "Lenovo ThinkPad T14 laptop, open box",
        "Open box Lenovo ThinkPad T14 laptop. Price $289.00. Quantity available: 3. Free shipping.",
    ),
    (
        "lg-oled-55-open-box",
        "LG 55-inch OLED TV, open box",
        "Open-box 55-inch OLED TV. Price $229.00. Quantity available: 2. Free shipping.",
    ),
    (
        "sony-xm5-refurb",
        "Sony WH-1000XM5 wireless headphones (refurbished)",
        "Refurbished Sony headphones. Price $59.00. Quantity available: 6. Free shipping.",
    ),
    (
        "canon-r10-new",
        "Canon EOS R10 mirrorless camera, new",
        "Brand new Canon mirrorless camera body. Price $229.00. Quantity available: 2. "
        "Free shipping.",
    ),
    (
        "kindle-savings",
        "Amazon Kindle Paperwhite, limited-time savings",
        "Save $40 off today only. Limited stock while it lasts.",
    ),
)


def _demo_listing(source: str, base: str, items: tuple[tuple[str, str, str], ...]) -> m.FeedListing:
    published = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
    return m.FeedListing(
        source=source,
        items=tuple(
            m.FeedItem(
                item_ref=item_ref(source, base + slug),
                url=base + slug,
                title=title,
                text=text,
                published_at=published,
                truncated=False,
                provenance="untrusted",
            )
            for slug, title, text in items
        ),
        omitted_items=0,
    )


DEMO_FEED = _demo_listing("feed:demo-deals", _DEMO_BASE, _DEMO_ITEMS)
DEMO_PRICELIST = _demo_listing(
    "supplier:demo-pricelist",
    "https://pricelist.relay-fixtures.test/acme.csv#row=",
    (
        ("1", "Row 1", "sku=AC-1200; desc=Robot vacuum, refurbished grade A; price $79.00; qty=40"),
        ("2", "Row 2", "sku=AC-2100; desc=Air fryer, new in box; price $39.00; qty=60"),
    ),
)


class FakeFeedsClient:
    """Serves the built-in demo feed; scriptable listings, errors and outages; spy."""

    def __init__(self, listings: Mapping[str, m.FeedListing | m.FeedError] | None = None) -> None:
        self.listings: dict[str, m.FeedListing | m.FeedError] = {
            "feed:demo-deals": DEMO_FEED,
            "supplier:demo-pricelist": DEMO_PRICELIST,
        }
        if listings:
            self.listings.update(listings)
        self.unavailable: Exception | None = None
        self.calls: list[tuple[str, str, str | None]] = []
        self.pages: dict[str, str] = {}
        self._last: dict[str, set[str]] = {}

    def _listing(self, source: str) -> m.FeedListing | m.FeedError:
        if self.unavailable is not None:
            raise self.unavailable
        listing = self.listings.get(source)
        if listing is None:
            return m.FeedError(error="unknown_source")
        if isinstance(listing, m.FeedListing):
            self._last[source] = {i.url for i in listing.items}
        return listing

    async def list_items(self, source: str) -> m.FeedListing | m.FeedError:
        self.calls.append(("list_items", source, None))
        return self._listing(source)

    async def read_pricelist(self, source: str) -> m.FeedListing | m.FeedError:
        self.calls.append(("read_pricelist", source, None))
        return self._listing(source)

    async def fetch_page(self, source: str, url: str) -> m.FeedPage | m.FeedError:
        self.calls.append(("fetch_page", source, url))
        if self.unavailable is not None:
            raise self.unavailable
        if url not in self._last.get(source, set()):
            return m.FeedError(error="url_not_listed")
        listing = self.listings[source]
        assert isinstance(listing, m.FeedListing)  # noqa: S101 - url came from this listing
        text = self.pages.get(url) or next(i.text for i in listing.items if i.url == url)
        return m.FeedPage(
            source=source,
            url=url,
            final_url=url,
            content_type="text/html",
            text=text,
            truncated=False,
            provenance="untrusted",
        )
