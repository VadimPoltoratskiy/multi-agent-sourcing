"""Risk checks, risk-table loading and the critic's evidence rule (SPEC-03). Pure: no I/O.

Time arrives as an argument. Restricted terms are trusted config and may appear in reasons;
offer text never does (SEC-TRACE).
"""

import re
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from functools import lru_cache
from typing import Literal

from pydantic import JsonValue, ValidationError

from relay_sourcing.domain.models import (
    RISK_RULE_ORDER,
    CommittedSpend,
    CriticOutput,
    CriticVerdict,
    DecisionConfigError,
    FailedRule,
    FlagEvidence,
    MarginBreakdown,
    MarginRiskPolicy,
    ModelRole,
    NormalisedOffer,
    Offer,
    RiskCheck,
    RiskReport,
    RiskRule,
    RiskTable,
    Valuation,
)
from relay_sourcing.domain.text import sanitise

_FOUR = Decimal("0.0001")
_SOURCE_ID = re.compile(r"^(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}$")
MAX_TERM_LENGTH = 195  # "term:" + term must fit RiskCheck.observed (200)
EVIDENCE_CAP = 200
_REASON_CAP = 200


def _q4(value: Decimal) -> Decimal:
    return value.quantize(_FOUR, rounding=ROUND_HALF_EVEN)


# ---------------------------------------------------------------------------
# Risk table loader
# ---------------------------------------------------------------------------


def _fail(field: str, detail: str) -> DecisionConfigError:
    return DecisionConfigError("risk", field, detail)


def _mapping(path: str, value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _fail(path, "must be a mapping")
    return value


def _sequence(path: str, value: object) -> list[object]:
    if not isinstance(value, (list, tuple)):
        raise _fail(path, "must be a list")
    return list(value)


def _number(path: str, value: object, *, unit: bool) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str):
        raise _fail(path, "must be a quoted decimal string")
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        raise _fail(path, "must be a quoted decimal string") from None
    if not number.is_finite():
        raise _fail(path, "must be a quoted decimal string")
    if unit and not 0 <= number <= 1:
        raise _fail(path, "must be in [0, 1]")
    if not unit and number < 0:
        raise _fail(path, "must be >= 0")
    return number


def _only_keys(path: str, row: Mapping[str, object], allowed: tuple[str, ...]) -> None:
    for key in row:
        if key not in allowed:
            raise _fail(f"{path}.{key}" if path else str(key), "unknown field")


def load_risk_table(data: Mapping[str, object], categories: Collection[str]) -> RiskTable:
    _only_keys("", data, ("restricted", "seller_reputation", "category_budgets"))
    for section in ("restricted", "seller_reputation", "category_budgets"):
        if section not in data:
            raise _fail(section, "missing")

    restricted = _mapping("restricted", data["restricted"])
    _only_keys("restricted", restricted, ("categories", "terms"))
    restricted_categories: list[str] = []
    for i, value in enumerate(_sequence("restricted.categories", restricted.get("categories", []))):
        if not isinstance(value, str) or value not in categories:
            raise _fail(f"restricted.categories.{i}", "unknown category")
        restricted_categories.append(value)
    terms: list[str] = []
    for i, value in enumerate(_sequence("restricted.terms", restricted.get("terms", []))):
        path = f"restricted.terms.{i}"
        if not isinstance(value, str) or not value.strip():
            raise _fail(path, "must be a non-empty string")
        if len(value) > MAX_TERM_LENGTH:
            raise _fail(path, f"must be at most {MAX_TERM_LENGTH} characters")
        terms.append(value)

    reputation = _mapping("seller_reputation", data["seller_reputation"])
    _only_keys("seller_reputation", reputation, ("min_score", "sources"))
    if "min_score" not in reputation:
        raise _fail("seller_reputation.min_score", "missing")
    min_score = _number("seller_reputation.min_score", reputation["min_score"], unit=True)
    sources: dict[str, Decimal] = {}
    for key, value in _mapping("seller_reputation.sources", reputation.get("sources", {})).items():
        path = f"seller_reputation.sources.{key}"
        if not isinstance(key, str) or _SOURCE_ID.fullmatch(key) is None:
            raise _fail(path, "invalid source id")
        sources[key] = _number(path, value, unit=True)

    budgets = _mapping("category_budgets", data["category_budgets"])
    _only_keys("category_budgets", budgets, ("period", "default", "categories"))
    if budgets.get("period") != "calendar_month_utc":
        raise _fail("category_budgets.period", "must be calendar_month_utc")
    if "default" not in budgets:
        raise _fail("category_budgets.default", "missing")
    default = _number("category_budgets.default", budgets["default"], unit=False)
    per_category: dict[str, Decimal] = {}
    for key, value in _mapping(
        "category_budgets.categories", budgets.get("categories", {})
    ).items():
        path = f"category_budgets.categories.{key}"
        if key not in categories:
            raise _fail(path, "unknown category")
        per_category[key] = _number(path, value, unit=False)

    try:
        return RiskTable.model_validate(
            {
                "restricted": {"categories": restricted_categories, "terms": terms},
                "seller_reputation": {"min_score": min_score, "sources": sources},
                "category_budgets": {
                    "period": "calendar_month_utc",
                    "default": default,
                    "categories": per_category,
                },
            }
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise _fail(".".join(str(p) for p in first["loc"]), str(first["msg"])) from None


# ---------------------------------------------------------------------------
# Restricted-goods matcher (defence in depth over `sanitise`)
# ---------------------------------------------------------------------------


# Unicode Default_Ignorable_Code_Point ranges (invisible in rendering), beyond category Cf.
_IGNORABLE: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x061C, 0x061C),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)


def _is_format_char(ch: str) -> bool:
    code = ord(ch)
    return unicodedata.category(ch) == "Cf" or any(lo <= code <= hi for lo, hi in _IGNORABLE)


def _dashes(text: str) -> str:
    return "".join("-" if unicodedata.category(ch) == "Pd" or ch == "\u2212" else ch for ch in text)


def _fold(text: str) -> str:
    folded = unicodedata.normalize("NFKC", _dashes(text)).casefold()
    return re.sub(r"\s+", " ", _dashes(folded)).strip()


# Common Cyrillic/Greek look-alikes of Latin letters; applied in one matching view only.
_CONFUSABLES = str.maketrans(
    {
        "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
        "\u0443": "y", "\u0445": "x", "\u0456": "i", "\u0455": "s", "\u03bf": "o",
        "\u03b1": "a", "\u03b9": "i", "\u03bd": "v", "\u0458": "j", "\u04bb": "h",
    }
)  # fmt: skip


def _strip_marks(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _views(text: str) -> tuple[str, str, str, str]:
    """Invisible characters removed, replaced by a space, and removed with combining marks
    stripped (NFKD); each NFKC + casefold + whitespace-collapsed."""
    removed = "".join("" if _is_format_char(ch) else ch for ch in text)
    spaced = "".join(" " if _is_format_char(ch) else ch for ch in text)
    return (
        _fold(removed),
        _fold(spaced),
        _fold(_strip_marks(removed)),
        _fold(removed).translate(_CONFUSABLES),
    )


# Inside a phrase, any run of spaces and hyphens matches any other: "pepper spray" also catches
# "pepper-spray" and "pepper - spray", and "e-cigarette" also catches "e cigarette". Joined forms
# ("ecigarette") stay explicit terms.
_SEPARATORS = re.compile(r"[\s-]+")


class RestrictedMatcher:
    """Whole-word or whole-phrase match of the configured terms, in config order."""

    def __init__(self, terms: tuple[str, ...]) -> None:
        self._patterns: list[tuple[str, re.Pattern[str]]] = []
        for term in terms:
            words = [w for w in _SEPARATORS.split(_views(term)[0]) if w]
            if words:
                phrase = r"[\s-]+".join(re.escape(w) for w in words)
                self._patterns.append((term, re.compile(rf"(?<!\w){phrase}(?!\w)")))

    def first_match(self, text: str) -> str | None:
        views = _views(text)
        for term, pattern in self._patterns:
            if any(pattern.search(view) for view in views):
                return term
        return None

    def match(
        self, title: str, description: str
    ) -> tuple[str, Literal["title", "description"]] | None:
        for field, text in (("title", title), ("description", description)):
            term = self.first_match(text)
            if term is not None:
                return term, field  # type: ignore[return-value]
        return None


@lru_cache(maxsize=32)
def _matcher_for(terms: tuple[str, ...]) -> RestrictedMatcher:
    return RestrictedMatcher(terms)


# ---------------------------------------------------------------------------
# evaluate_risk
# ---------------------------------------------------------------------------


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cap(text: str) -> str:
    return text[:_REASON_CAP]


def _cmp(ok: bool, left: str, right: str) -> str:
    return f"{left} {'>=' if ok else '<'} {right}"


def evaluate_risk(
    offer: Offer,
    normalised: NormalisedOffer,
    valuation: Valuation,
    margin: MarginBreakdown,
    *,
    source: str,
    committed: CommittedSpend,
    now: datetime,
    policy: MarginRiskPolicy,
) -> RiskReport:
    """All six rules in `RISK_RULE_ORDER`, never short-circuited."""
    if committed.category != normalised.category:
        raise ValueError("committed spend belongs to another category")
    checks: dict[RiskRule, RiskCheck] = {}

    # min_margin: the quantized ratio shown in the breakdown is the one compared.
    threshold = _q4(policy.min_margin)
    if margin.expected_margin <= 0:
        checks["min_margin"] = RiskCheck(
            rule="min_margin",
            passed=False,
            observed=str(margin.margin_ratio),
            threshold=str(threshold),
            reason=_cap(f"expected margin {margin.expected_margin} is not positive"),
        )
    else:
        ok = margin.margin_ratio >= threshold
        checks["min_margin"] = RiskCheck(
            rule="min_margin",
            passed=ok,
            observed=str(margin.margin_ratio),
            threshold=str(threshold),
            reason=_cap(f"margin ratio {_cmp(ok, str(margin.margin_ratio), str(threshold))}"),
        )

    # restricted_goods: terms in title or description, then restricted categories.
    hit = _matcher_for(tuple(policy.risk.restricted.terms)).match(offer.title, offer.description)
    if hit is not None:
        term, field = hit
        checks["restricted_goods"] = RiskCheck(
            rule="restricted_goods",
            passed=False,
            observed=f"term:{term}",
            reason=_cap(f"restricted term '{term}' matched in {field}"),
        )
    elif normalised.category in policy.risk.restricted.categories:
        checks["restricted_goods"] = RiskCheck(
            rule="restricted_goods",
            passed=False,
            observed=f"category:{normalised.category}",
            reason=_cap(f"restricted category '{normalised.category}'"),
        )
    else:
        checks["restricted_goods"] = RiskCheck(
            rule="restricted_goods", passed=True, reason="no restricted term matched"
        )

    # seller_reputation: no entry fails closed.
    reputation = policy.risk.seller_reputation
    score = reputation.sources.get(source)
    if score is None:
        checks["seller_reputation"] = RiskCheck(
            rule="seller_reputation",
            passed=False,
            observed=None,
            threshold=str(reputation.min_score),
            reason="no reputation entry for the source",
        )
    else:
        ok = score >= reputation.min_score
        checks["seller_reputation"] = RiskCheck(
            rule="seller_reputation",
            passed=ok,
            observed=str(score),
            threshold=str(reputation.min_score),
            reason=_cap(f"source reputation {_cmp(ok, str(score), str(reputation.min_score))}"),
        )

    # category_budget: landed cost against what remains of the calendar month.
    budgets = policy.risk.category_budgets
    budget = budgets.categories.get(normalised.category, budgets.default)
    remaining = budget - committed.committed_landed_cost
    ok = margin.landed_cost_total <= remaining
    sign = "<=" if ok else ">"
    checks["category_budget"] = RiskCheck(
        rule="category_budget",
        passed=ok,
        observed=str(margin.landed_cost_total),
        threshold=str(remaining),
        reason=_cap(
            f"landed cost {margin.landed_cost_total} {sign} remaining {remaining} "
            f"(period {committed.period})"
        ),
    )

    # min_confidence: the carried value only.
    min_conf = _q4(policy.min_confidence)
    ok = valuation.confidence >= min_conf
    checks["min_confidence"] = RiskCheck(
        rule="min_confidence",
        passed=ok,
        observed=str(valuation.confidence),
        threshold=str(min_conf),
        reason=_cap(f"confidence {_cmp(ok, str(valuation.confidence), str(min_conf))}"),
    )

    # expired_before_review
    if offer.expires_at is None:
        checks["expired_before_review"] = RiskCheck(
            rule="expired_before_review", passed=True, reason="no expiry stated"
        )
    else:
        ok = offer.expires_at > now
        checks["expired_before_review"] = RiskCheck(
            rule="expired_before_review",
            passed=ok,
            observed=_iso(offer.expires_at),
            threshold=_iso(now),
            reason="expires after now" if ok else "expired at or before now",
        )

    ordered = tuple(checks[rule] for rule in RISK_RULE_ORDER)  # type: ignore[index]
    return RiskReport(passed=all(c.passed for c in ordered), checks=ordered)


def failed_rules(report: RiskReport) -> tuple[FailedRule, ...]:
    return tuple(FailedRule(rule=c.rule, reason=c.reason) for c in report.checks if not c.passed)


def primary_rule(report: RiskReport) -> RiskRule | None:
    for check in report.checks:
        if not check.passed:
            return check.rule
    return None


# ---------------------------------------------------------------------------
# Critic payload and verdict assembly
# ---------------------------------------------------------------------------


def critic_payload(
    offer: Offer, normalised: NormalisedOffer, valuation: Valuation
) -> tuple[dict[str, JsonValue], str, str]:
    """The Contracts critic input plus the sanitised title and description sent to the model.

    Never price, estimates, spread, confidence, margin, `sold_id` or `similarity`.
    """
    title, _ = sanitise(offer.title, 200)
    description, _ = sanitise(offer.description, 2000)
    comparables: list[JsonValue] = [
        {
            "title": sanitise(c.title, 200)[0],
            "condition": c.condition,
            "sold_price": str(c.sold_price),
            "sold_at": _iso(c.sold_at),
        }
        for c in valuation.comparables
    ]
    payload: dict[str, JsonValue] = {
        "offer": {"title": title, "description": description},
        "normalised": {
            "category": normalised.category,
            "brand": sanitise(normalised.brand, 60)[0],
            "condition": normalised.condition,
            "summary": sanitise(normalised.summary, 300)[0],
            "details": sanitise(normalised.details, 1000)[0],
            "release_year": normalised.release_year,
        },
        "comparables": comparables,
    }
    return payload, title, description


@dataclass(frozen=True, slots=True)
class EvidenceDrop:
    """A flag removed by the evidence rule; carries no quote text."""

    flag: str
    reason: str
    rule: str = "critic_evidence_invalid"


def build_critic_verdict(
    output: CriticOutput | None,
    *,
    title: str,
    description: str,
    attempts: int,
    status: Literal["ok", "unavailable"],
    model_role: ModelRole,
) -> tuple[CriticVerdict, list[EvidenceDrop]]:
    drops: list[EvidenceDrop] = []
    flags: list[FlagEvidence] = []
    if status == "ok":
        if output is None:
            raise ValueError("an ok verdict needs the critic output")
        seen: set[tuple[str, str]] = set()
        for entry in output.flags:
            quote = entry.quote.strip()
            reason: str | None = None
            field: Literal["title", "description"] = "title"
            if not quote:
                reason = "empty quote"
            elif len(quote) > EVIDENCE_CAP:
                reason = "quote too long"
            elif "://" in quote or "www." in quote:
                reason = "quote contains a link"
            elif quote in title:
                field = "title"
            elif quote in description:
                field = "description"
            else:
                reason = "quote not verbatim in the offer text"
            if reason is not None:
                drops.append(EvidenceDrop(flag=entry.flag, reason=reason))
                continue
            if (entry.flag, quote) in seen:
                continue
            seen.add((entry.flag, quote))
            flags.append(FlagEvidence(flag=entry.flag, quote=quote, field=field))
    verdict = CriticVerdict(
        status=status,
        flags=tuple(flags),
        dropped_flags=len(drops),
        model=model_role,
        attempts=attempts,
    )
    return verdict, drops
