"""Pure scout rules (T2): AC-4, S01-AC-4/16/17/18/35/36."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from relay_sourcing.domain import scout_rules as r
from relay_sourcing.domain.models import ScoutPolicy

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
HOSTS = ("deals.relay-fixtures.test",)
D = Decimal


def policy() -> ScoutPolicy:
    return ScoutPolicy(
        sources={},
        min_price=D("1.00"),
        max_unit_price=D("20000.00"),
        max_quantity=10000,
        max_items=50,
        max_fetches=20,
        max_tokens=800,
    )


def ground(price: str, qty: int, text: str, *, row: bool = False) -> str | None:
    return r.ground_price(D(price), qty, r.find_amounts(text, pricelist_row=row), text)


def test_ac04_discount_only_rule() -> None:
    assert ground("50.00", 1, "Take $50 off today") == "price_discount_only"
    assert ground("50.00", 1, "Save $50 on this TV") == "price_discount_only"
    assert ground("199.00", 1, "TV from $199") == "price_unclear"
    assert ground("199.00", 1, "TV $199 only") is None


def test_s01_ac16_grounding_rules() -> None:
    assert ground("599.00", 1, "Great TV, $499.00 today") == "price_not_grounded"
    assert ground("50.00", 10, "10 units for $500") is None
    assert ground("199.00", 1, "Sale $199-$249") == "price_unclear"
    assert ground("249.00", 1, "Sale $199 to $249") == "price_unclear"
    assert ground("1299.00", 1, "Price: $1,299.00") is None
    assert ground("45.50", 1, "sku=A1; unit_price=45.50; qty=3", row=True) is None
    assert ground("45.50", 1, "sku=A1; unit_price=45.50", row=False) == "price_not_grounded"
    # the shipping amount is not a price
    assert ground("40.00", 1, "TV $500, $40 shipping") == "price_not_grounded"


def test_s01_ac16_quantity_needs_phrase() -> None:
    assert ground("50.00", 10, "55-inch TV $500") == "price_not_grounded"
    assert ground("50.00", 10, "lot of 10, $500") is None
    assert ground("50.00", 10, "10-pack $500") is None
    assert ground("100.00", 5, "10 units for $500") == "price_not_grounded"
    assert ground("500.00", 1, "55-inch TV $500") is None
    assert ground("50.00", 10, "Model X10 $500") == "price_not_grounded"
    assert r.find_quantities("qty=40; Qty: 3; 12 pcs; set of 4; pack of 6; 8x; x9") == {
        40,
        3,
        12,
        4,
        6,
        8,
        9,
    }


@pytest.mark.parametrize(
    ("price", "qty", "ship", "reason"),
    [
        ("0.99", 1, None, "price_out_of_bounds"),
        ("1.00", 1, None, None),
        ("20000.00", 1, None, None),
        ("20000.01", 1, None, "price_out_of_bounds"),
        ("1.005", 1, None, "price_out_of_bounds"),
        ("-5.00", 1, None, "price_out_of_bounds"),
        ("5.00", 0, None, "quantity_out_of_bounds"),
        ("5.00", 1, None, None),
        ("5.00", 10000, None, None),
        ("5.00", 10001, None, "quantity_out_of_bounds"),
        ("5.00", 1, "-0.01", "shipping_out_of_bounds"),
        ("5.00", 1, "0.00", None),
        ("5.00", 1, "20000.00", None),
        ("5.00", 1, "20000.01", "shipping_out_of_bounds"),
    ],
)
def test_s01_ac17_bounds_rule_edges(
    price: str, qty: int, ship: str | None, reason: str | None
) -> None:
    shipping = D(ship) if ship is not None else None
    assert r.check_bounds(D(price), qty, shipping, policy()) == reason


def test_s01_ac17_parse_money_strict() -> None:
    assert r.parse_money_strict("-0.01") == D("-0.01")
    assert r.parse_money_strict("12.50") == D("12.50")
    for bad in ("+1", "1e3", "NaN", "Infinity", "1,000", " 1", "1 ", "", "-", "1."):
        assert r.parse_money_strict(bad) is None


def test_s01_ac18_condition_expiry_rules() -> None:
    assert r.resolve_condition("unknown", None) is None
    assert r.resolve_condition("unknown", "new") == "new"
    assert r.resolve_condition("used", "new") == "used"
    naive = r.parse_expiry("2026-12-17T08:59:59")
    assert naive == datetime(2026, 12, 17, 8, 59, 59, tzinfo=UTC)
    assert r.is_expired(naive, NOW)
    assert r.is_expired(r.parse_expiry("2026-12-17T09:00:00Z"), NOW)
    assert not r.is_expired(r.parse_expiry("2026-12-17T09:00:01Z"), NOW)
    assert not r.is_expired(None, NOW)
    assert r.parse_expiry(None) is None
    with pytest.raises(ValueError):
        r.parse_expiry("next tuesday")


def test_s01_ac36_shipping_grounding_rule() -> None:
    text = "$40 shipping for the lot of 10"
    amounts = r.find_amounts(text, pricelist_row=False)
    assert r.ground_shipping(D("4.00"), 10, amounts, text) == D("4.00")
    assert r.ground_shipping(D("0.00"), 1, (), "no shipping words") is None
    assert r.ground_shipping(D("0.00"), 1, (), "free shipping on this") == D("0.00")
    assert r.ground_shipping(D("7.77"), 1, amounts, text) is None


def test_s01_ac35_release_year_rule() -> None:
    assert r.ground_release_year(2023, "Sony TV 2023 model", "", NOW) == 2023
    assert r.ground_release_year(2023, "Sony TV", "from 2023.", NOW) == 2023
    assert r.ground_release_year(2023, "Sony TV", "", NOW) is None
    assert r.ground_release_year(1975, "Sony TV 1975", "", NOW) is None
    assert r.ground_release_year(NOW.year + 2, f"TV {NOW.year + 2}", "", NOW) is None
    assert r.ground_release_year(NOW.year + 1, f"TV {NOW.year + 1}", "", NOW) == NOW.year + 1
    assert r.ground_release_year(2023, "Part 20231", "", NOW) is None
    assert r.ground_release_year(None, "TV 2023", "", NOW) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://10.0.0.1/deal",
        "https://2130706433/",
        "https://0177.0.0.1/",
        "https://0x7f.1/",
        "https://127.1/",
        "https://[::1]/",
        "https://user@deals.relay-fixtures.test/",
        "https://deals.relay-fixtures.test:8443/",
        "http://deals.relay-fixtures.test/",
        "https://evil.example/",
        "https://deals.relay-fixtures.test\\@evil/",
        "https://deals.relay-fixtures.test/a b",
        "https://deals.relay-fixtures.test/\x00",
        "ftp://deals.relay-fixtures.test/",
        "https://deals.relay-fixtures.test:/",
    ],
)
def test_s01_ac4_static_url_policy_rule(url: str) -> None:
    assert r.url_static_check(url, HOSTS) == "url_refused"


def test_s01_ac4_static_url_policy_accepts() -> None:
    assert r.url_static_check("https://DEALS.relay-fixtures.test./x", HOSTS) is None
    assert r.url_static_check("https://deals.relay-fixtures.test:443/x?a=1#f", HOSTS) is None


def test_s01_ac4_address_classification_rule() -> None:
    for ip in ("127.0.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "::"):
        assert not r.address_is_public(ip)
    assert not r.address_is_public("::ffff:10.0.0.1")
    assert not r.address_is_public("2002:0a00:0001::")
    assert not r.address_is_public("not-an-ip")


@pytest.mark.parametrize(
    "ip",
    [
        "0.0.0.0",  # noqa: S104 - an address under test
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "fe80::1",
        "fd00::1",
        "64:ff9b::a00:1",
        "64:ff9b::808:808",
        "64:ff9b:1::1",
        "2001:0:4136:e378:8000:63bf:3fff:fdd2",
        "::ffff:127.0.0.1",
    ],
)
def test_s01_ac4_address_is_public_table(ip: str) -> None:
    assert not r.address_is_public(ip)


def test_s01_ac4_address_is_public_accepts_global() -> None:
    assert r.address_is_public("8.8.8.8")
    assert r.address_is_public("2606:4700:4700::1111")
