"""Margin breakdown and fee-table loading (SPEC-03). Pure: Decimal money, no I/O, no clock."""

from collections.abc import Collection, Mapping
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from pydantic import ValidationError

from relay_sourcing.domain.models import (
    CONDITIONS,
    Category,
    Condition,
    DecisionConfigError,
    FeeTable,
    MarginBreakdown,
    NormalisedOffer,
    Offer,
    ShippingSource,
    Valuation,
)

_TWO = Decimal("0.01")
_FOUR = Decimal("0.0001")

_FEE_ROW_KEYS = ("fee_rate", "fixed_fee", "default_shipping")
_CONDITION_KEYS = ("refurbishment_rate", "returns_rate")
_RATE_KEYS = frozenset({"fee_rate", "refurbishment_rate", "returns_rate"})


def _q(value: Decimal, step: Decimal = _TWO) -> Decimal:
    return value.quantize(step, rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------------------
# Fee table loader (plain mapping in, FeeTable out; parsing YAML is bootstrap's job)
# ---------------------------------------------------------------------------


def _fail(field: str, detail: str) -> DecisionConfigError:
    return DecisionConfigError("fees", field, detail)


def _number(path: str, key: str, value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str):
        raise _fail(path, "must be a quoted decimal string")
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        raise _fail(path, "must be a quoted decimal string") from None
    if not number.is_finite():
        raise _fail(path, "must be a quoted decimal string")
    if key in _RATE_KEYS:
        if not 0 <= number < 1:
            raise _fail(path, "must be in [0, 1)")
    elif number < 0:
        raise _fail(path, "must be >= 0")
    return number


def _mapping(path: str, value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _fail(path, "must be a mapping")
    return value


def _row(path: str, value: object, keys: tuple[str, ...], *, required: bool) -> dict[str, Decimal]:
    row = _mapping(path, value)
    out: dict[str, Decimal] = {}
    for key in row:
        if key not in keys:
            raise _fail(f"{path}.{key}", "unknown field")
    for key in keys:
        if key not in row:
            if required:
                raise _fail(f"{path}.{key}", "missing")
            continue
        out[key] = _number(f"{path}.{key}", key, row[key])
    return out


def load_fee_table(data: Mapping[str, object], categories: Collection[str]) -> FeeTable:
    """Validate the fee mapping first (exact dotted path on the first violation), then build."""
    for key in data:
        if key not in ("default", "categories", "conditions"):
            raise _fail(str(key), "unknown field")
    if "default" not in data:
        raise _fail("default", "missing")
    default = _row("default", data["default"], _FEE_ROW_KEYS, required=True)
    overrides: dict[str, dict[str, Decimal]] = {}
    raw_categories = data.get("categories", {})
    for key, value in _mapping("categories", raw_categories).items():
        if key not in categories:
            raise _fail(f"categories.{key}", "unknown category")
        overrides[key] = _row(f"categories.{key}", value, _FEE_ROW_KEYS, required=False)
    if "conditions" not in data:
        raise _fail("conditions", "missing")
    raw_conditions = _mapping("conditions", data["conditions"])
    for key in raw_conditions:
        if key not in CONDITIONS:
            raise _fail(f"conditions.{key}", "unknown condition")
    conditions: dict[str, dict[str, Decimal]] = {}
    for condition in CONDITIONS:
        if condition not in raw_conditions:
            raise _fail(f"conditions.{condition}", "missing")
        conditions[condition] = _row(
            f"conditions.{condition}", raw_conditions[condition], _CONDITION_KEYS, required=True
        )
    try:
        return FeeTable.model_validate(
            {"default": default, "categories": overrides, "conditions": conditions}
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise _fail(".".join(str(p) for p in first["loc"]), str(first["msg"])) from None


# ---------------------------------------------------------------------------
# Margin arithmetic: one private helper, two public callers
# ---------------------------------------------------------------------------


def _breakdown(
    resale: Decimal,
    price: Decimal,
    shipping: Decimal,
    shipping_source: ShippingSource,
    fee_rate: Decimal,
    fixed_fee: Decimal,
    refurbishment_rate: Decimal,
    returns_rate: Decimal,
    category: Category,
    condition: Condition,
    quantity: int,
) -> MarginBreakdown:
    if resale <= 0:
        raise ValueError("resale must be > 0")
    if not 0 <= returns_rate <= 1:
        raise ValueError("returns_rate must be in [0, 1]")
    fees = _q(fee_rate * resale + fixed_fee)
    refurbishment = _q(refurbishment_rate * resale)
    returns_reserve = _q(returns_rate * resale)
    expected = resale - price - shipping - fees - refurbishment - returns_reserve
    return MarginBreakdown(
        resale=resale,
        price=price,
        shipping=shipping,
        fees=fees,
        refurbishment=refurbishment,
        returns_reserve=returns_reserve,
        expected_margin=expected,
        shipping_source=shipping_source,
        fee_rate=_q(fee_rate, _FOUR),
        fixed_fee=fixed_fee,
        condition=condition,
        category=category,
        margin_ratio=_q(expected / resale, _FOUR),
        quantity=quantity,
        expected_margin_total=expected * quantity,
        landed_cost_total=(price + shipping) * quantity,
    )


def margin_from(
    resale: Decimal,
    price: Decimal,
    shipping: Decimal | None,
    category: Category,
    condition: Condition,
    quantity: int,
    fees: FeeTable,
    *,
    returns_rate: Decimal | None = None,
) -> MarginBreakdown:
    """The SPEC-03 cost model with an explicit resale (and optionally returns-rate) override."""
    row = fees.row_for(category)
    rates = fees.conditions[condition]
    source: ShippingSource = "offer" if shipping is not None else "category_default"
    return _breakdown(
        resale,
        price,
        shipping if shipping is not None else row.default_shipping,
        source,
        row.fee_rate,
        row.fixed_fee,
        rates.refurbishment_rate,
        rates.returns_rate if returns_rate is None else returns_rate,
        category,
        condition,
        quantity,
    )


def compute_margin(
    offer: Offer, normalised: NormalisedOffer, valuation: Valuation, fees: FeeTable
) -> MarginBreakdown:
    return margin_from(
        valuation.blended,
        offer.price,
        offer.shipping,
        normalised.category,
        offer.condition,
        offer.quantity,
        fees,
    )


def realised_margin(
    predicted: MarginBreakdown,
    *,
    unit_sale_price: Decimal,
    returns_rate: Decimal,
    fees: FeeTable,
) -> MarginBreakdown:
    """Realised per-unit margin (P06): the predicted costs with the realised sale and returns."""
    rates = fees.conditions[predicted.condition]
    return _breakdown(
        unit_sale_price,
        predicted.price,
        predicted.shipping,
        predicted.shipping_source,
        predicted.fee_rate,
        predicted.fixed_fee,
        rates.refurbishment_rate,
        returns_rate,
        predicted.category,
        predicted.condition,
        predicted.quantity,
    )
