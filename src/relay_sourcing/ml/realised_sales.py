"""Realised sales: import-row validation and the seeded synthetic generator (SPEC-06 S06-AC-6, 8).

ARCH-07: pure over rows; no file or database access (the CSV is read by `bootstrap/sales.py`).
The generator reads no stored estimate: `SaleCandidate` has no estimate field, and every offer
draws from its own `random.Random(f"{seed}:{offer_id}")` stream, so adding an offer changes no
other offer's sale (S06-AC-8). Prices are `Decimal`; no salted builtin hashing; no clock.
"""

import random
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, ValidationError

from relay_sourcing.domain.models import (
    Condition,
    RealisedSale,
    RowRejection,
    SaleCandidate,
)

IMPORT_COLUMNS: tuple[str, ...] = (
    "offer_id",
    "sold_at",
    "units_sold",
    "units_returned",
    "unit_sale_price",
)
REASONS: tuple[str, ...] = (
    "offer_id unknown",
    "no approve/edit decision with draft PO",
    "unit_sale_price out of range",
    "units out of range",
    "sold_at before decision",
    "sold_at after now",
    "unknown field",
    "invalid value",
)
_CENT = Decimal("0.01")
_PRICE = re.compile(r"^-?\d{1,12}(\.\d{1,6})?$")
_INT = re.compile(r"^\d{1,9}$")
_OFFER_ID = re.compile(r"^[0-9a-f]{64}$")


def batch_id(day: date, seq: int) -> str:
    """`sales-YYYY-MM-DD-NN`."""
    return f"sales-{day.isoformat()}-{seq:02d}"


class RealisedSaleIn(BaseModel):
    """One import row after typing; `extra="forbid"` rejects an unknown field."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    offer_id: str
    sold_at: datetime
    units_sold: int
    units_returned: int
    unit_sale_price: Decimal


def _parse_row(raw: Mapping[str | None, object]) -> RealisedSaleIn | str:
    """The typed row, or a rejection reason (`unknown field` or `invalid value`)."""
    if None in raw or set(raw) - set(IMPORT_COLUMNS):
        return "unknown field"
    cells: dict[str, str] = {}
    for column in IMPORT_COLUMNS:
        value = raw.get(column)
        if not isinstance(value, str) or not value.strip():
            return "invalid value"
        cells[column] = value.strip()
    if not _OFFER_ID.match(cells["offer_id"]):
        return "invalid value"
    if not (_INT.match(cells["units_sold"]) and _INT.match(cells["units_returned"])):
        return "invalid value"
    if not _PRICE.match(cells["unit_sale_price"]):  # rejects NaN, Infinity and exponents
        return "invalid value"
    try:
        sold_at = datetime.fromisoformat(cells["sold_at"].replace("Z", "+00:00"))
        price = Decimal(cells["unit_sale_price"])
        row = RealisedSaleIn(
            offer_id=cells["offer_id"],
            sold_at=sold_at,
            units_sold=int(cells["units_sold"]),
            units_returned=int(cells["units_returned"]),
            unit_sale_price=price,
        )
    except (ValueError, InvalidOperation, ValidationError):
        return "invalid value"
    if row.sold_at.tzinfo is None or row.sold_at.utcoffset() is None:
        return "invalid value"  # a zone-less date is rejected, never assumed UTC
    return row


def validate_rows(
    raw_rows: Sequence[Mapping[str | None, object]],
    candidates: Mapping[str, SaleCandidate],
    now: datetime,
    max_unit_price: Decimal,
    batch: str,
    imported_at: datetime,
    *,
    known_offer_ids: Collection[str] = (),
) -> tuple[list[RealisedSale], list[RowRejection]]:
    """Validate typed rows; each failing row gets exactly one reason (S06-AC-6).

    `candidates` maps `offer_id` to its approve/edit + draft PO facts; `known_offer_ids` are the
    ids that exist as offers (so an offer without a PO is told apart from an unknown id).
    `row` in a rejection is the 1-based data-row number.
    """
    accepted: list[RealisedSale] = []
    rejected: list[RowRejection] = []
    for position, raw in enumerate(raw_rows, start=1):
        parsed = _parse_row(raw)
        if isinstance(parsed, str):
            offer = raw.get("offer_id")
            rejected.append(
                RowRejection(
                    row=position,
                    offer_id=offer if isinstance(offer, str) and _OFFER_ID.match(offer) else None,
                    reason=parsed,
                )
            )
            continue
        reason = _reason(parsed, candidates, known_offer_ids, now, max_unit_price)
        if reason is not None:
            rejected.append(RowRejection(row=position, offer_id=parsed.offer_id, reason=reason))
            continue
        price = parsed.unit_sale_price.quantize(_CENT, rounding=ROUND_HALF_EVEN)
        accepted.append(
            RealisedSale(
                offer_id=parsed.offer_id,
                sold_at=parsed.sold_at,
                units_sold=parsed.units_sold,
                units_returned=parsed.units_returned,
                unit_sale_price=price,
                origin="import",
                imported_at=imported_at,
                batch_id=batch,
            )
        )
    return accepted, rejected


def _reason(
    row: RealisedSaleIn,
    candidates: Mapping[str, SaleCandidate],
    known: Collection[str],
    now: datetime,
    max_unit_price: Decimal,
) -> str | None:
    candidate = candidates.get(row.offer_id)
    if candidate is None:
        return (
            "no approve/edit decision with draft PO"
            if row.offer_id in known
            else "offer_id unknown"
        )
    price = row.unit_sale_price.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    if not Decimal(0) < price <= max_unit_price:
        return "unit_sale_price out of range"
    quantity = candidate.quantity
    if (
        row.units_sold > quantity
        or row.units_returned > quantity
        or row.units_sold + row.units_returned > quantity
    ):
        return "units out of range"
    if row.sold_at < candidate.decided_at:
        return "sold_at before decision"
    if row.sold_at > now:
        return "sold_at after now"
    return None


@dataclass(frozen=True)
class SynthResult:
    rows: list[RealisedSale]
    skipped_not_due: int
    skipped_category: int


DrawPrice = Callable[[SaleCandidate, datetime, random.Random], Decimal]


def synth_sales(
    candidates: Sequence[SaleCandidate],
    seed: int,
    now: datetime,
    lag_min_days: int,
    lag_max_days: int,
    returns_rates: Mapping[Condition, Decimal],
    draw_price: DrawPrice,
    batch: str,
    imported_at: datetime,
) -> SynthResult:
    """Seeded synthetic sales for approved offers (never reads a stored estimate).

    Per offer, in sorted `offer_id` order, one stream: the lag, then one price draw, then one
    draw per unit for returns. A sale due after `now` is skipped and counted; category `other`
    is skipped before any draw.
    """
    rows: list[RealisedSale] = []
    not_due = skipped_category = 0
    low, high = sorted((lag_min_days, lag_max_days))
    for candidate in sorted(candidates, key=lambda c: c.offer_id):
        if candidate.category == "other":
            skipped_category += 1
            continue
        rng = random.Random(f"{seed}:{candidate.offer_id}")  # noqa: S311 - seeded, not crypto
        lag_seconds = int(rng.uniform(low * 86400, high * 86400))
        sold_at = candidate.decided_at + timedelta(seconds=lag_seconds)
        if sold_at > now:
            not_due += 1
            continue
        price = draw_price(candidate, sold_at, rng)
        rate = returns_rates[candidate.condition]
        returned = sum(1 for _ in range(candidate.quantity) if Decimal(repr(rng.random())) < rate)
        rows.append(
            RealisedSale(
                offer_id=candidate.offer_id,
                sold_at=sold_at,
                units_sold=candidate.quantity - returned,
                units_returned=returned,
                unit_sale_price=price,
                origin="synthetic",
                imported_at=imported_at,
                batch_id=batch,
            )
        )
    return SynthResult(rows=rows, skipped_not_due=not_due, skipped_category=skipped_category)
