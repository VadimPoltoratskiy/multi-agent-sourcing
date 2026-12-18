"""Area-only builders for the decision tests (underscore module: not collected).

Ports and fakes come from `relay_sourcing.adapters.fakes`; nothing is re-implemented here.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import sha256_hex
from relay_sourcing.graph.state import NodeContext, SourcingState

REPO_ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
SOURCE = "feed:demo-deals"
RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
SENTINEL = "SENTINEL-7f3a"


def oid(n: int) -> str:
    return sha256_hex(f"decision-offer-{n}")


def make_offer(
    n: int = 1,
    *,
    title: str = "Sony WH-1000XM5 Wireless Headphones, Open Box",
    description: str = "Works as new. Original box included.",
    price: str = "190.00",
    quantity: int = 3,
    condition: m.Condition = "open_box",
    shipping: str | None = None,
    expires_at: datetime | None = None,
    source: str = SOURCE,
) -> m.Offer:
    return m.Offer(
        offer_id=oid(n),
        source=source,
        url=f"https://deals.relay-fixtures.test/item/{n}",
        title=title,
        description=description,
        price=Decimal(price),
        quantity=quantity,
        condition=condition,
        shipping=None if shipping is None else Decimal(shipping),
        expires_at=expires_at,
    )


def make_normalised(offer: m.Offer, category: m.Category = "audio") -> m.NormalisedOffer:
    return m.NormalisedOffer(
        offer_id=offer.offer_id,
        title=offer.title[:200],
        category=category,
        brand="Sony",
        condition=offer.condition,
        summary="Wireless noise cancelling headphones.",
        details="Battery health unknown.",
        release_year=2022,
    )


def make_comparable(n: int = 1, *, title: str = "Sony WH-1000XM5 open box") -> m.Comparable:
    return m.Comparable(
        sold_id=f"sh-{n}",
        title=title,
        category="audio",
        condition="open_box",
        sold_price=Decimal("335.00"),
        sold_at=datetime(2026, 11, 20, tzinfo=UTC),
        similarity=Decimal("0.9"),
    )


def make_valuation(
    offer_id: str,
    *,
    blended: str = "340.00",
    spread: str = "60.00",
    confidence: str = "0.8235",
    comparable_title: str = "Sony WH-1000XM5 open box",
) -> m.Valuation:
    blended_d = Decimal(blended)
    half = (Decimal(spread) / 2).quantize(Decimal("0.01"))
    return m.Valuation(
        offer_id=offer_id,
        specialist=blended_d,
        rag=blended_d + half,
        classical=blended_d - half,
        blended=blended_d,
        spread=half * 2,
        confidence=Decimal(confidence),
        comparables=(make_comparable(1, title=comparable_title),),
        rag_cited_ids=("sh-1",),
        stacker_version="v0-equal",
    )


@dataclass(frozen=True)
class Item:
    offer: m.Offer
    normalised: m.NormalisedOffer
    valuation: m.Valuation


def make_item(
    n: int = 1,
    *,
    category: m.Category = "audio",
    blended: str = "340.00",
    spread: str = "60.00",
    confidence: str = "0.8235",
    **offer_kwargs: Any,
) -> Item:
    offer = make_offer(n, **offer_kwargs)
    return Item(
        offer,
        make_normalised(offer, category),
        make_valuation(offer.offer_id, blended=blended, spread=spread, confidence=confidence),
    )


def make_state(items: list[Item], **extra: Any) -> SourcingState:
    state: dict[str, Any] = {
        "run_id": RUN,
        "source": SOURCE,
        "offers": [i.offer for i in items],
        "new_offer_ids": [i.offer.offer_id for i in items],
        "normalised": {i.offer.offer_id: i.normalised for i in items},
        "valuations": {i.offer.offer_id: i.valuation for i in items},
    }
    state.update(extra)
    return state  # type: ignore[return-value]


def make_allowance(
    tokens: int = 1_000_000, cost: str = "10.00", node: m.NodeName = "critic"
) -> m.Allowance:
    return m.Allowance(
        run_id=RUN, node=node, remaining_tokens=tokens, remaining_cost_usd=Decimal(cost)
    )


def make_ctx(
    node: m.NodeName = "margin_risk",
    *,
    now: datetime = NOW,
    allowance: m.Allowance | None = None,
    attempt: int = 1,
) -> NodeContext:
    return NodeContext(
        run_id=RUN,
        source=SOURCE,
        node=node,
        attempt=attempt,
        allowance=allowance or make_allowance(node=node),
        now=now,
    )


def policies(**overrides: Any) -> m.DecisionPolicies:
    return fakes.demo_policies(**overrides)


def later(seconds: int) -> datetime:
    return NOW + timedelta(seconds=seconds)


PLANTED_PATH = Path(__file__).parent / "planted_offers.json"


def planted_items() -> list[tuple[dict[str, Any], Item]]:
    """The frozen planted offers (loaded by path) as `(record, item)` pairs."""
    import json

    records: list[dict[str, Any]] = json.loads(PLANTED_PATH.read_text(encoding="utf-8"))["offers"]
    pairs = []
    for n, record in enumerate(records, start=100):
        offer = make_offer(
            n,
            title=record["title"],
            description=record["description"],
            condition=record["condition"],
            price=record["price"],
            quantity=record["quantity"],
        )
        # The normalised summary and the comparable describe the offer itself, so a real
        # critic sees no model mismatch that the planted record does not carry (S03-AC-16).
        normalised = m.NormalisedOffer(
            offer_id=offer.offer_id,
            title=offer.title[:200],
            category=record["category"],
            brand=record["title"].split()[0],
            condition=offer.condition,
            summary=record["title"],
            details="",
            release_year=2022,
        )
        valuation = make_valuation(offer.offer_id, comparable_title=f"{record['title']} used")
        comparable = valuation.comparables[0].model_copy(update={"category": record["category"]})
        pairs.append(
            (
                record,
                Item(
                    offer, normalised, valuation.model_copy(update={"comparables": (comparable,)})
                ),
            )
        )
    return pairs


def passing_risk() -> m.RiskReport:
    return m.RiskReport(
        passed=True,
        checks=tuple(m.RiskCheck(rule=r, passed=True, reason="ok") for r in m.RISK_RULE_ORDER),  # type: ignore[arg-type]
    )


def make_verdict(*flags: str, status: str = "ok", quote_prefix: str = "q") -> m.CriticVerdict:
    return m.CriticVerdict(
        status=status,  # type: ignore[arg-type]
        flags=tuple(
            m.FlagEvidence(flag=f, quote=f"{quote_prefix}{n}", field="title")  # type: ignore[arg-type]
            for n, f in enumerate(flags)
        ),
        model="frontier",
        attempts=1,
    )


def make_budget(*, max_tokens: int = 1_000_000, max_cost_usd: str = "10.00") -> m.Budget:
    return m.Budget(
        max_tokens=max_tokens,
        max_cost_usd=Decimal(max_cost_usd),
        max_steps=40,
        started_at=NOW,
        deadline_at=NOW + timedelta(hours=1),
        max_items_per_run=20,
        max_fetches_per_run=20,
    )


def critic_worst_case(item: Item, *, max_tokens: int) -> tuple[int, Decimal]:
    """FakeChat's worst-case check for one critic call: (tokens, cost) of `item`'s prompt."""
    import math

    from relay_sourcing.domain.risk import critic_payload
    from relay_sourcing.domain.text import quote_untrusted

    payload, _title, _description = critic_payload(item.offer, item.normalised, item.valuation)
    in_tokens = math.ceil(len(quote_untrusted(payload, source=SOURCE)) / 4)
    price = fakes.FakeChat()._prices["fake/frontier"]
    cost = (
        Decimal(in_tokens) * price.input_per_mtok + Decimal(max_tokens) * price.output_per_mtok
    ) / Decimal(1_000_000)
    return max_tokens + in_tokens, cost
