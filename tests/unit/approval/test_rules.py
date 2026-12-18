"""P04-T1: the pure approval rules (S04-AC-16, 17, 19, 25, 37)."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from relay_sourcing.config import load_categories
from relay_sourcing.domain import approval as ap
from relay_sourcing.domain import models as m

from ._support import NOW, oid

ROOT = Path(__file__).resolve().parents[3]
CATEGORIES = load_categories(ROOT / "config" / "categories.yaml")


def entry(buyer_id: str = "b-x", **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "buyer_id": buyer_id,
        "slack": {"team_id": "T1", "user_id": f"U-{buyer_id}"},
        "categories": ["phones"],
        "max_po": "100.00",
    }
    base.update(overrides)
    return base


def test_s04_ac25_shipped_buyers_file_parses() -> None:
    data = yaml.safe_load((ROOT / "config" / "buyers.yaml").read_text(encoding="utf-8"))
    registry = ap.parse_buyers(data, CATEGORIES)
    assert [b.buyer_id for b in registry.buyers] == ["b-anna", "b-ben"]
    assert registry.by_id("b-anna") is not None and registry.by_id("nobody") is None
    anna = registry.by_slack("T0000ANNA", "U0000ANNA")
    assert anna is not None and anna.max_po == Decimal("5000.00")
    assert registry.by_slack("T0000ANNA", "UNKNOWN") is None
    assert all("other" not in b.categories for b in registry.buyers)


@pytest.mark.parametrize(
    ("entries", "named", "field"),
    [
        ([entry("b-a"), entry("b-a", slack={"team_id": "T2", "user_id": "U2"})], "b-a", "buyer_id"),
        ([entry("b-a"), entry("b-b", slack={"team_id": "T1", "user_id": "U-b-a"})], "b-b", "slack"),
        ([entry("b-a", categories=["toys"])], "b-a", "categories"),
        ([entry("b-a", categories=["other"])], "b-a", "categories"),
        ([entry("b-a", max_po="0")], "b-a", "max_po"),
        ([entry("b-a", max_po="-5.00")], "b-a", "max_po"),
        ([{k: v for k, v in entry("b-a").items() if k != "max_po"}], "b-a", "max_po"),
        ([entry("system:expiry")], "system:expiry", "buyer_id"),
        ([entry("system:demo")], "system:demo", "buyer_id"),
        ([entry("system:x")], "system:x", "buyer_id"),
        ([entry("b-ok"), {"buyer_id": "b-bad", "max_po": "5.00"}], "b-bad", "slack"),
    ],
)
def test_s04_ac25_buyers_file_validation(entries: list[Any], named: str, field: str) -> None:
    with pytest.raises(ap.BuyersFileError) as caught:
        ap.parse_buyers({"buyers": entries}, CATEGORIES)
    assert caught.value.entry == named and caught.value.field.startswith(field)
    assert named in str(caught.value)


def test_s04_ac25_not_a_list_and_known_subset() -> None:
    with pytest.raises(ap.BuyersFileError):
        ap.parse_buyers({"buyers": "nope"}, CATEGORIES)
    with pytest.raises(ap.BuyersFileError) as caught:
        ap.parse_buyers([entry("b-a", categories=["audio"])], ["phones"])  # not in the given list
    assert caught.value.field == "categories"
    assert ap.parse_buyers([], CATEGORIES).buyers == ()  # an empty registry is valid
    shared = [entry("b-a"), entry("b-b")]  # several buyers may share a category
    assert len(ap.parse_buyers(deepcopy(shared), CATEGORIES).buyers) == 2


def test_s04_ac19_effective_expiry_min_rule() -> None:
    card_time = NOW
    limit = card_time + timedelta(hours=24)
    assert ap.effective_expiry(card_time + timedelta(hours=2), card_time, 24) == (
        card_time + timedelta(hours=2)
    )
    assert ap.effective_expiry(card_time + timedelta(hours=40), card_time, 24) == limit
    assert ap.effective_expiry(None, card_time, 24) == limit
    assert ap.effective_expiry(limit, card_time, 24) == limit


@pytest.mark.parametrize("text", ["0", "-1", "2.5", "abc", "13", "", "  ", "1e1", "+5", "٣", None])
def test_s04_ac16_quantity_bounds(text: str | None) -> None:
    assert ap.parse_quantity(text, 12) is None


def test_s04_ac16_quantity_accepted() -> None:
    assert ap.parse_quantity(" 8 ", 12) == 8
    assert ap.parse_quantity("12", 12) == 12 and ap.parse_quantity("1", 12) == 1


def test_s04_ac16_reason_bounds() -> None:
    assert ap.clean_reason("", required=True) is None
    assert ap.clean_reason("   ", required=True) is None
    assert ap.clean_reason(None, required=True) is None
    assert ap.clean_reason("x" * 501, required=True) is None
    assert ap.clean_reason("x" * 501, required=False) is None
    assert ap.clean_reason("x" * 500, required=True) == "x" * 500
    assert ap.clean_reason("  hi\x07 there‮  ", required=True) == "hi there"
    assert ap.clean_reason("line one\nline two", required=True) == "line one\nline two"
    assert ap.clean_reason("   ", required=False) is None
    assert ap.clean_reason(None, required=False) is None
    assert ap.clean_reason("\x07‮", required=True) is None  # only controls: empty


def card(**overrides: Any) -> m.ApprovalCard:
    base: dict[str, Any] = {
        "offer_id": oid(1),
        "run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
        "thread_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
        "category": "laptops_computers",
        "channel": "C1",
        "message_ts": "1.0",
        "posted_at": NOW,
        "effective_expires_at": NOW + timedelta(hours=24),
        "status": "pending",
        "offer_quantity": 12,
        "unit_price": "270.00",
        "unit_shipping": "3.75",
    }
    base.update(overrides)
    return m.ApprovalCard.model_validate(base)


def test_s04_ac16_check_bounds_refusals() -> None:
    c = card()
    for text in ("0", "-1", "2.5", "abc", "13"):
        assert ap.check_bounds("edit", text, None, c, Decimal("99999")).refusal == "quantity"
    assert ap.check_bounds("edit", None, None, c, None).refusal == "quantity"
    for text in ("", "   ", "x" * 501, None):
        assert ap.check_bounds("reject", None, text, c, None).refusal == "reason"
    assert ap.check_bounds("edit", "3", "x" * 501, c, None).refusal == "reason"
    ok = ap.check_bounds("reject", "99", "  bad battery\x07 ", c, None)
    assert (ok.refusal, ok.reason, ok.quantity) == (None, "bad battery", None)
    edited = ap.check_bounds("edit", " 8 ", "  ", c, Decimal("5000.00"))
    assert (edited.refusal, edited.quantity, edited.reason) == (None, 8, None)
    approved = ap.check_bounds("approve", "5", "ignored", c, Decimal("5000.00"))
    assert (approved.refusal, approved.quantity, approved.reason) == (None, None, None)


def test_s04_ac17_max_po_refused() -> None:
    c = card()  # 12 x 270.00 = 3240.00; shipping 3.75 is excluded
    assert ap.po_value(12, Decimal("270.00")) == Decimal("3240.00")
    assert ap.landed_cost(12, Decimal("270.00"), Decimal("3.75")) == Decimal("3285.00")
    assert ap.check_bounds("approve", None, None, c, Decimal("3240.00")).refusal is None
    over = ap.check_bounds("approve", None, None, c, Decimal("3239.99"))
    assert over.refusal == "max_po" and over.value == Decimal("3240.00")
    assert ap.check_bounds("approve", None, None, c, None).refusal is None  # system buyer
    assert ap.check_bounds("edit", "8", None, c, Decimal("2160.00")).refusal is None
    assert ap.check_bounds("edit", "8", None, c, Decimal("2159.99")).refusal == "max_po"
    assert ap.within_max_po(Decimal("10.00"), Decimal("10.00"))
    assert not ap.within_max_po(Decimal("10.01"), Decimal("10.00"))


def po(offer: int, category: str, at: datetime, quantity: int, price: str, ship: str) -> m.DraftPO:
    return m.DraftPO(
        offer_id=oid(offer),
        po_id="DPO-" + oid(offer)[:12],
        buyer_id="b-anna",
        decision_action="approve",
        quantity=quantity,
        unit_price=Decimal(price),
        unit_shipping=Decimal(ship),
        po_value=ap.po_value(quantity, Decimal(price)),
        landed_cost=ap.landed_cost(quantity, Decimal(price), Decimal(ship)),
        category=category,  # type: ignore[arg-type]
        source="feed:demo-deals",
        url="https://deals.relay-fixtures.test/x",
        status="draft",
        created_at=at,
    )


def test_s04_ac37_committed_spend_from_draft_po() -> None:
    dec = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    jan = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    pos = [
        po(1, "laptops_computers", NOW, 12, "270.00", "3.75"),  # 3285.00
        po(2, "laptops_computers", dec, 2, "100.10", "1.00"),  # 202.20
        po(3, "laptops_computers", jan, 5, "10.00", "0.00"),  # another month
        po(4, "audio", NOW, 3, "190.00", "15.00"),  # another category
    ]
    got = ap.committed_spend_from(pos, "laptops_computers", "2026-12")
    assert (got.committed_landed_cost, got.draft_pos) == (Decimal("3487.20"), 2)
    assert ap.committed_spend_from(pos, "audio", "2026-12").committed_landed_cost == Decimal(
        "615.00"
    )
    jan_spend = ap.committed_spend_from(pos, "laptops_computers", "2027-01")
    assert (jan_spend.committed_landed_cost, jan_spend.draft_pos) == (Decimal("50.00"), 1)
    empty = ap.committed_spend_from(pos, "phones", "2026-12")
    assert (empty.committed_landed_cost, empty.draft_pos) == (Decimal("0.00"), 0)
    assert ap.committed_spend_from(pos, "audio", "2027-02").draft_pos == 0


def test_draft_po_quantity_and_texts() -> None:
    approve = m.Decision(
        offer_id=oid(1), buyer_id="b-anna", action="approve", decided_at=NOW, via="slack"
    )
    edit = approve.model_copy(update={"action": "edit", "quantity": 4})
    assert ap.draft_po_quantity(approve, 12) == 12 and ap.draft_po_quantity(edit, 12) == 4
    assert ap.console_message_ts(oid(1)) == ap.console_message_ts(oid(1))
    assert ap.console_message_ts(oid(1)) != ap.console_message_ts(oid(2))
    assert ap.expired_reason(NOW) == "effective expiry 2026-12-17T09:00:00Z passed"
    c = card()
    texts = {
        ("recorded", None): "Decision recorded: approve.",
        ("store_unavailable", None): "Could not record your decision; please try again.",
        ("recorded_resume_pending", None): "Decision recorded; processing will complete shortly.",
        ("refused", "unknown_buyer"): "You are not registered as a Relay buyer.",
        ("refused", "category"): "You are not authorised for category laptops_computers.",
        ("refused", "quantity"): "Enter a whole number from 1 to 12.",
        ("refused", "reason"): "Give a reason (up to 500 characters).",
        ("refused", "no_pending_card"): "This offer is not awaiting a decision.",
    }
    for (outcome, refusal), expected in texts.items():
        got = ap.outcome_message(outcome, refusal, approve, card=c)  # type: ignore[arg-type]
        assert got == expected
    limits = ap.Limits(po_value=Decimal("3240.00"), max_po=Decimal("2500.00"))
    assert (
        ap.outcome_message("refused", "max_po", None, card=c, limits=limits)
        == "PO value $3240.00 exceeds your limit of $2500.00."
    )
    assert ap.outcome_message("refused", "expired", None, card=c) == (
        "This offer expired at 2026-12-18T09:00:00Z."
    )
    assert ap.outcome_message("already_decided", None, approve, card=c) == (
        "Already decided: approve by b-anna at 2026-12-17T09:00:00Z."
    )
    assert "stopped by an operator" in ap.outcome_message(
        "recorded_run_stopped", None, approve, card=c
    )
    long = ap.outcome_message("refused", "reason", None, card=None)
    assert len(long) <= 300
