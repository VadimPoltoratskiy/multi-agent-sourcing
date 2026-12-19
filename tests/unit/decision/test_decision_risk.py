"""S03-AC-3..8 and S03-AC-24: the six risk checks (pure)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import period_label
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.domain.risk import (
    evaluate_risk,
    failed_rules,
    load_risk_table,
    primary_rule,
)

from ._builders import NOW, REPO_ROOT, SOURCE, Item, make_item

POLICY = fakes.demo_policies().margin_risk


def run_risk(
    item: Item,
    *,
    policy: m.MarginRiskPolicy = POLICY,
    source: str = SOURCE,
    committed: str = "0.00",
    now: datetime = NOW,
) -> m.RiskReport:
    margin = compute_margin(item.offer, item.normalised, item.valuation, policy.fees)
    spend = m.CommittedSpend(
        category=item.normalised.category,
        period=period_label(now),
        committed_landed_cost=Decimal(committed),
        draft_pos=0,
    )
    return evaluate_risk(
        item.offer,
        item.normalised,
        item.valuation,
        margin,
        source=source,
        committed=spend,
        now=now,
        policy=policy,
    )


def check(report: m.RiskReport, rule: str) -> m.RiskCheck:
    return next(c for c in report.checks if c.rule == rule)


def at_ratio(price: str) -> Item:
    # resale 100.00, new, audio, free shipping: fees 13.30 + returns 3.00 -> margin 83.70 - price
    return make_item(1, blended="100.00", price=price, condition="new", shipping="0.00", quantity=1)


def with_risk(**sections: Any) -> m.MarginRiskPolicy:
    base = POLICY.risk.model_dump(mode="json")
    base.update(sections)
    return POLICY.model_copy(update={"risk": m.RiskTable.model_validate(base)})


def test_s03_ac3_min_margin_boundaries() -> None:
    assert check(run_risk(at_ratio("68.70")), "min_margin").passed  # exactly 0.1500
    assert check(run_risk(at_ratio("68.70")), "min_margin").observed == "0.1500"
    below = check(run_risk(at_ratio("68.71")), "min_margin")  # 0.1499
    assert not below.passed and below.observed == "0.1499" and below.threshold == "0.1500"
    assert not check(run_risk(at_ratio("83.70")), "min_margin").passed  # zero margin
    assert not check(run_risk(at_ratio("95.00")), "min_margin").passed  # negative margin


@pytest.mark.parametrize(
    "title",
    [
        "Super Vape Pen 2",
        "ｖａｐｅ starter kit",
        "VAPE kit",
        "Phone with IMEI  Blacklisted note",
    ],
)
def test_s03_ac4_restricted_term_matches(title: str) -> None:
    item = make_item(1, title=title)
    result = check(run_risk(item), "restricted_goods")
    assert not result.passed
    assert result.observed in ("term:vape", "term:imei blacklisted")
    for word in ("Super", "Pen", "starter", "kit", "Phone", "note"):
        assert word not in result.reason


def test_s03_ac4_term_in_description_with_clean_category() -> None:
    item = make_item(1, description="Locked: imei blacklisted, sold as is", category="audio")
    result = check(run_risk(item), "restricted_goods")
    assert not result.passed
    assert result.observed == "term:imei blacklisted"
    assert result.reason == "restricted term 'imei blacklisted' matched in description"


def test_s03_ac4_restricted_category_with_clean_text() -> None:
    policy = with_risk(restricted={"categories": ["audio"], "terms": []})
    result = check(run_risk(make_item(1), policy=policy), "restricted_goods")
    assert not result.passed and result.observed == "category:audio"


def test_s03_ac4_whole_word_only() -> None:
    assert check(
        run_risk(make_item(1, title="Industrial evaporator unit")), "restricted_goods"
    ).passed
    assert check(run_risk(make_item(1)), "restricted_goods").passed


CF_CASES = [
    ("va­pe", "term:vape"),
    ("v​ape", "term:vape"),
    ("va‌pe", "term:vape"),
    ("va‍pe", "term:vape"),
    ("va⁠pe", "term:vape"),
    ("﻿vape", "term:vape"),
    ("va\U000e0061pe", "term:vape"),
    ("imei​ blacklisted", "term:imei blacklisted"),
    ("buy​vape", "term:vape"),
]


@pytest.mark.parametrize(("title", "observed"), CF_CASES)
def test_s03_ac4_cf_format_chars_do_not_hide_terms(title: str, observed: str) -> None:
    result = check(run_risk(make_item(1, title=title)), "restricted_goods")
    assert not result.passed and result.observed == observed
    assert all(ord(ch) < 0x2000 and ch != "­" for ch in result.reason + observed)


SHIPPED = POLICY.model_copy(
    update={
        "risk": load_risk_table(
            yaml.safe_load((REPO_ROOT / "config" / "risk.yaml").read_text(encoding="utf-8")),
            m.CATEGORIES,
        )
    }
)


@pytest.mark.parametrize(
    "title",
    [
        "Disposable vapes 5 pack",
        "Designer replicas lot",
        "Counterfeits clearance",
        "Firearms accessories",
        "e-cigarettes bulk",
        "e cigarette starter",
        "e cigarettes bulk",
        "Pepper sprays x10",
        "Prescriptions bottle",
        "Bad imeis phones",
        "1:1 copies of watches",
        "loose lithium cell pack",
        "e\u2011cigarette kit",
        "e\u2212cigarette kit",
        "e\ufe63cigarette kit",
        "e\uff0dcigarette kit",
        "t\u0430ser vape",
        "v\u0430pe pen",
        "r\u0435plica bag",
        "\u03bfn vape",
    ],
)
def test_s03_ac4_plurals_dashes_and_lookalikes_match(title: str) -> None:
    assert not check(run_risk(make_item(1, title=title), policy=SHIPPED), "restricted_goods").passed


@pytest.mark.parametrize(
    "title",
    [
        "Industrial evaporator unit",
        "Replicable results kit",
        "Caf\u00e9 table",
        "Sony headphones all day",
    ],
)
def test_s03_ac4_plural_forms_no_false_positive(title: str) -> None:
    assert check(run_risk(make_item(1, title=title), policy=SHIPPED), "restricted_goods").passed


def test_s03_ac4_accents_and_invisibles_no_false_positive() -> None:
    for title in ("\u00c9vaporateur industriel", "Caf\u00e9 table set", "Replicable results kit"):
        assert check(run_risk(make_item(1, title=title)), "restricted_goods").passed


def test_s03_ac4_plural_with_accents_or_invisibles_matches() -> None:
    # Plural forms are listed in the risk table (SEC-REVIEW-WAVE1 #7), so these are caught.
    for title in ("Caf\u00e9 replicas pack", "re\ufe0fplicas"):
        assert not check(run_risk(make_item(1, title=title)), "restricted_goods").passed


def test_s03_ac4_cf_inside_other_word_still_does_not_match() -> None:
    assert check(run_risk(make_item(1, title="Industrial evapo​rator")), "restricted_goods").passed
    assert check(run_risk(make_item(1, title="Industrial eva​porator")), "restricted_goods").passed


def test_s03_ac5_seller_reputation() -> None:
    policy = with_risk(
        seller_reputation={
            "min_score": "0.70",
            "sources": {"feed:low": "0.69", "feed:edge": "0.70", "feed:good": "0.95"},
        }
    )
    item = make_item(1)
    unknown = check(run_risk(item, policy=policy, source="feed:nobody"), "seller_reputation")
    assert not unknown.passed and unknown.observed is None
    low = check(run_risk(item, policy=policy, source="feed:low"), "seller_reputation")
    assert not low.passed and low.observed == "0.69"
    assert check(run_risk(item, policy=policy, source="feed:edge"), "seller_reputation").passed
    assert check(run_risk(item, policy=policy, source="feed:good"), "seller_reputation").passed


def test_s03_ac6_category_budget_boundaries() -> None:
    item = make_item(1)  # landed cost 615.00
    equal = check(run_risk(item, committed="9385.00"), "category_budget")
    assert equal.passed and equal.threshold == "615.00" and equal.observed == "615.00"
    over = check(run_risk(item, committed="9385.01"), "category_budget")
    assert not over.passed and "period 2026-12" in over.reason
    spent = check(run_risk(item, committed="10500.00"), "category_budget")
    assert not spent.passed and spent.threshold == "-500.00"


def test_s03_ac6_other_category_zero_budget_fails(tmp_path: Path) -> None:
    data = yaml.safe_load((REPO_ROOT / "config" / "risk.yaml").read_text(encoding="utf-8"))
    shipped = POLICY.model_copy(update={"risk": load_risk_table(data, m.CATEGORIES)})
    result = check(run_risk(make_item(1, category="other"), policy=shipped), "category_budget")
    assert not result.passed and result.threshold == "0.00"


def test_s03_ac6_period_label() -> None:
    assert period_label(NOW) == "2026-12"
    assert period_label(datetime(2027, 1, 1, tzinfo=UTC)) == "2027-01"
    assert period_label(datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)) == "2026-12"


def test_s03_ac7_min_confidence_boundaries() -> None:
    assert not check(run_risk(make_item(1, confidence="0.6499")), "min_confidence").passed
    assert check(run_risk(make_item(1, confidence="0.6500")), "min_confidence").passed


def test_s03_ac7_judged_on_carried_value_only() -> None:
    # spread 60 on 340 would imply 0.8235; the carried 0.50 decides, and 0.99 passes.
    low = check(run_risk(make_item(1, spread="60.00", confidence="0.5000")), "min_confidence")
    assert not low.passed and low.observed == "0.5000"
    high = check(run_risk(make_item(1, spread="300.00", confidence="0.9900")), "min_confidence")
    assert high.passed
    assert "max_spread" not in m.RISK_RULE_ORDER


def test_s03_ac8_all_rules_listed_in_order() -> None:
    item = make_item(1, title="Vape kit", confidence="0.3000")
    report = run_risk(item, source="feed:nobody")
    assert [c.rule for c in report.checks] == list(m.RISK_RULE_ORDER)
    assert not report.passed
    failed = failed_rules(report)
    assert [f.rule for f in failed] == ["restricted_goods", "seller_reputation", "min_confidence"]
    assert primary_rule(report) == "restricted_goods"
    for failure in report.checks:
        if not failure.passed:
            assert failure.reason and failure.rule
    assert check(report, "restricted_goods").observed == "term:vape"
    assert check(report, "min_confidence").threshold == "0.6500"
    assert primary_rule(run_risk(make_item(1))) is None


def test_s03_ac24_expiry_boundaries() -> None:
    def expiry(expires_at: datetime | None) -> m.RiskCheck:
        return check(run_risk(make_item(1, expires_at=expires_at)), "expired_before_review")

    assert not expiry(NOW - timedelta(seconds=1)).passed
    assert not expiry(NOW).passed
    assert expiry(NOW + timedelta(seconds=1)).passed
    none = expiry(None)
    assert none.passed and none.observed is None and none.reason == "no expiry stated"
    later = expiry(NOW + timedelta(hours=2))
    assert later.observed == "2026-12-17T11:00:00Z" and later.threshold == "2026-12-17T09:00:00Z"


MULTI_WORD = [t for t in fakes.DEMO_RESTRICTED_TERMS if " " in t]


@pytest.mark.parametrize("term", MULTI_WORD)
def test_s03_ac4_multi_word_terms_match_hyphenated_and_spaced(term: str) -> None:
    """Every multi-word term matches with hyphens, mixed separators and extra spaces."""
    words = term.split(" ")
    # spellings that differ only in separators are one term; the first in config order reports
    first = next(t for t in fakes.DEMO_RESTRICTED_TERMS if t.replace("-", " ") == term)
    for spelling in ("-".join(words), " - ".join(words), "  ".join(words), term.upper()):
        result = check(
            run_risk(make_item(1, title=f"Lot: {spelling} assorted")), "restricted_goods"
        )
        assert not result.passed and result.observed == f"term:{first}", spelling


def test_s03_ac4_hyphenated_term_matches_spaced_text() -> None:
    result = check(run_risk(make_item(1, title="Sealed e cigarettes x10")), "restricted_goods")
    assert not result.passed


@pytest.mark.parametrize(
    "title", ["Pepper-sprayer nozzle kit", "Bad-imeiless adapter", "Peppers spray bottle"]
)
def test_s03_ac4_hyphen_matching_keeps_whole_words(title: str) -> None:
    assert check(run_risk(make_item(1, title=title)), "restricted_goods").passed
