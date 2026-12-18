"""AC-7 and S03-AC-1/2: the margin breakdown, `margin_from` and `realised_margin`."""

import json
import random
from decimal import Decimal

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin, margin_from, realised_margin

from ._builders import make_item

FEES = fakes.demo_fee_table()
CENT = Decimal("0.01")


def test_ac07_worked_example() -> None:
    item = make_item(1, price="190.00", quantity=3, condition="open_box", shipping=None)
    margin = compute_margin(item.offer, item.normalised, item.valuation, FEES)
    assert json.loads(margin.model_dump_json()) == {
        "resale": "340.00",
        "price": "190.00",
        "shipping": "15.00",
        "shipping_source": "category_default",
        "fees": "44.50",
        "fee_rate": "0.1300",
        "fixed_fee": "0.30",
        "refurbishment": "6.80",
        "returns_reserve": "17.00",
        "condition": "open_box",
        "category": "audio",
        "expected_margin": "66.70",
        "margin_ratio": "0.1962",
        "quantity": 3,
        "expected_margin_total": "200.10",
        "landed_cost_total": "615.00",
    }


@pytest.mark.parametrize(
    ("shipping", "unit", "source"),
    [(None, "15.00", "category_default"), ("4.99", "4.99", "offer"), ("0.00", "0.00", "offer")],
)
def test_s03_ac1_shipping_source(shipping: str | None, unit: str, source: str) -> None:
    item = make_item(1, shipping=shipping)
    margin = compute_margin(item.offer, item.normalised, item.valuation, FEES)
    assert margin.shipping == Decimal(unit)
    assert margin.shipping_source == source


def test_s03_ac2_condition_rows_and_category_override() -> None:
    for condition in m.CONDITIONS:
        item = make_item(1, condition=condition, blended="400.00", price="100.00", quantity=1)
        margin = compute_margin(item.offer, item.normalised, item.valuation, FEES)
        rates = FEES.conditions[condition]
        assert margin.refurbishment == (rates.refurbishment_rate * 400).quantize(CENT)
        assert margin.returns_reserve == (rates.returns_rate * 400).quantize(CENT)
    camera = make_item(2, category="cameras", blended="400.00", price="100.00", quantity=1)
    margin = compute_margin(camera.offer, camera.normalised, camera.valuation, FEES)
    assert margin.fee_rate == Decimal("0.1200")
    assert margin.fees == (Decimal("0.12") * 400 + Decimal("0.30")).quantize(CENT)


def _generated(count: int = 1000) -> list[tuple[m.Offer, m.NormalisedOffer, m.Valuation]]:
    rng = random.Random(7)
    out = []
    for n in range(count):
        resale = Decimal(rng.randint(1000, 90000)) / 100
        price = Decimal(rng.randint(100, 80000)) / 100
        shipping = None if rng.random() < 0.3 else str(Decimal(rng.randint(0, 5000)) / 100)
        item = make_item(
            n,
            category=rng.choice(m.CATEGORIES),  # type: ignore[arg-type]
            blended=f"{resale:.2f}",
            spread="0.00",
            price=f"{price:.2f}",
            quantity=rng.randint(1, 20),
            condition=rng.choice(m.CONDITIONS),  # type: ignore[arg-type]
            shipping=shipping,
        )
        out.append((item.offer, item.normalised, item.valuation))
    return out


def test_s03_ac2_identity_and_exponents_over_generated_offers() -> None:
    for offer, normalised, valuation in _generated():
        margin = compute_margin(offer, normalised, valuation, FEES)
        assert (
            margin.resale
            - margin.price
            - margin.shipping
            - margin.fees
            - margin.refurbishment
            - margin.returns_reserve
            == margin.expected_margin
        )
        for name in (
            "resale",
            "price",
            "shipping",
            "fees",
            "refurbishment",
            "returns_reserve",
            "expected_margin",
            "expected_margin_total",
            "landed_cost_total",
        ):
            assert getattr(margin, name).as_tuple().exponent == -2, name
        assert margin.margin_ratio.as_tuple().exponent == -4


def test_s03_ac2_margin_from_overrides() -> None:
    for offer, normalised, valuation in _generated():
        assert compute_margin(offer, normalised, valuation, FEES) == margin_from(
            valuation.blended,
            offer.price,
            offer.shipping,
            normalised.category,
            offer.condition,
            offer.quantity,
            FEES,
        )
    base = margin_from(Decimal("340.00"), Decimal("190.00"), None, "audio", "open_box", 3, FEES)
    changed = margin_from(
        Decimal("340.00"),
        Decimal("190.00"),
        None,
        "audio",
        "open_box",
        3,
        FEES,
        returns_rate=Decimal("0.25"),
    )
    assert changed.returns_reserve == Decimal("85.00")
    assert changed.expected_margin == base.expected_margin - Decimal("68.00")
    unchanged = {"resale", "price", "shipping", "fees", "refurbishment", "fee_rate", "quantity"}
    for name in unchanged:
        assert getattr(changed, name) == getattr(base, name)
    assert changed.expected_margin_total == changed.expected_margin * 3
    resale_override = margin_from(
        Decimal("300.00"), Decimal("190.00"), None, "audio", "open_box", 3, FEES
    )
    # q(0.13 x 300.00 + fixed_fee 0.30); the 15.00 in the plan is the default shipping.
    assert resale_override.fees == Decimal("39.30")
    for bad in ("-0.01", "1.01"):
        with pytest.raises(ValueError):
            margin_from(
                Decimal("340.00"),
                Decimal("190.00"),
                None,
                "audio",
                "open_box",
                3,
                FEES,
                returns_rate=Decimal(bad),
            )
    edge = margin_from(
        Decimal("340.00"), Decimal("190.00"), None, "audio", "open_box", 3, FEES,
        returns_rate=Decimal(1),
    )  # fmt: skip
    assert edge.returns_reserve == Decimal("340.00")
    with pytest.raises(ValueError):
        margin_from(Decimal("0.00"), Decimal("1.00"), None, "audio", "new", 1, FEES)


def test_s03_ac2_realised_margin_matches_prediction_inputs() -> None:
    cases = [*_generated(), (*(lambda i: (i.offer, i.normalised, i.valuation))(make_item(1)),)]
    for offer, normalised, valuation in cases:
        predicted = compute_margin(offer, normalised, valuation, FEES)
        rate = FEES.conditions[offer.condition].returns_rate
        assert (
            realised_margin(
                predicted, unit_sale_price=predicted.resale, returns_rate=rate, fees=FEES
            )
            == predicted
        )
    item = make_item(1)
    predicted = compute_margin(item.offer, item.normalised, item.valuation, FEES)
    changed = FEES.model_copy(
        update={
            "default": m.FeeRow(
                fee_rate=Decimal("0.30"), fixed_fee=Decimal("9.00"), default_shipping=Decimal(40)
            )
        }
    )
    again = realised_margin(
        predicted,
        unit_sale_price=predicted.resale,
        returns_rate=FEES.conditions["open_box"].returns_rate,
        fees=changed,
    )
    assert (again.fee_rate, again.fixed_fee, again.shipping) == (
        predicted.fee_rate,
        predicted.fixed_fee,
        predicted.shipping,
    )
    assert again == predicted
