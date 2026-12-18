"""Shared domain contracts (PLAN-00 Appendix A4-A6). Pure: stdlib and pydantic only."""

import math
import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import (
    Annotated,
    Any,
    Literal,
    TypeVar,
    get_args,
)

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    StringConstraints,
    ValidationError,
    WithJsonSchema,
    field_validator,
    model_validator,
)

# ---------------------------------------------------------------------------
# Conventions: money, ratios, UTC
# ---------------------------------------------------------------------------

Clock = Callable[[], datetime]

_TWO = Decimal("0.01")
_FOUR = Decimal("0.0001")
_SIX = Decimal("0.000001")


def to_decimal(value: object) -> Decimal:
    """Parse an int, float (through str), Decimal or str into a finite Decimal."""
    if isinstance(value, bool):
        raise ValueError("a boolean is not a number")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(str(value))
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError("not a decimal number") from None
    else:
        raise ValueError("not a decimal number")
    if not number.is_finite():
        raise ValueError("number must be finite")
    return number


def _quantiser(step: Decimal) -> Callable[[object], Decimal]:
    def quantise(value: object) -> Decimal:
        number = to_decimal(value)
        try:
            return number.quantize(step, rounding=ROUND_HALF_EVEN)
        except InvalidOperation:
            raise ValueError("number out of range") from None

    return quantise


def _dec_str(value: Decimal) -> str:
    return str(value)


def _positive(value: Decimal) -> Decimal:
    if value <= 0:
        raise ValueError("must be > 0")
    return value


def _non_negative(value: Decimal) -> Decimal:
    if value < 0:
        raise ValueError("must be >= 0")
    return value


def _unit_interval(value: Decimal) -> Decimal:
    if value < 0 or value > 1:
        raise ValueError("must be in [0, 1]")
    return value


_dec_serializer = PlainSerializer(_dec_str, return_type=str, when_used="json")

Dec = Annotated[Decimal, BeforeValidator(to_decimal), _dec_serializer]
Money = Annotated[Decimal, BeforeValidator(_quantiser(_TWO)), _dec_serializer]
PositiveMoney = Annotated[Money, AfterValidator(_positive)]
NonNegMoney = Annotated[Money, AfterValidator(_non_negative)]
Ratio4 = Annotated[Decimal, BeforeValidator(_quantiser(_FOUR)), _dec_serializer]
UnitRatio4 = Annotated[Ratio4, AfterValidator(_unit_interval)]
CostUSD = Annotated[
    Decimal, BeforeValidator(_quantiser(_SIX)), AfterValidator(_non_negative), _dec_serializer
]
UnitDec = Annotated[Dec, AfterValidator(_unit_interval)]
NonNegDec = Annotated[Dec, AfterValidator(_non_negative)]
PositiveDec = Annotated[Dec, AfterValidator(_positive)]


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UTC_DT = Annotated[AwareDatetime, AfterValidator(_to_utc)]

JsonScalar = str | int | float | bool | None


class DomainModel(BaseModel):
    """Base of every domain model: frozen, extra fields forbidden."""

    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------------------
# A4.1 Aliases, enums, constants
# ---------------------------------------------------------------------------

Category = Literal[
    "phones",
    "laptops_computers",
    "tablets_ereaders",
    "tv_video",
    "audio",
    "cameras",
    "gaming",
    "wearables",
    "computer_parts_accessories",
    "smart_home",
    "home_appliances",
    "kitchen",
    "home_furnishings",
    "tools_outdoor",
    "other",
]
CATEGORIES: tuple[str, ...] = get_args(Category)

Condition = Literal["new", "open_box", "refurbished", "used", "parts"]
ExtractedCondition = Literal["new", "open_box", "refurbished", "used", "parts", "unknown"]
CONDITIONS: tuple[str, ...] = get_args(Condition)

_SOURCE_PATTERN = r"(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}"
SourceId = Annotated[str, StringConstraints(pattern=rf"^{_SOURCE_PATTERN}$")]
RunId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^run:{_SOURCE_PATTERN}:\d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}:\d{{2}}:\d{{2}}\.\d{{6}}Z$"
    ),
]
OfferId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ItemRef = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]
PoId = Annotated[str, StringConstraints(pattern=r"^DPO-[0-9a-f]{12}$")]
StackerVersionId = Annotated[str, StringConstraints(pattern=r"^(stk-[0-9a-f]{12}|v0-equal)$")]
V0_EQUAL = "v0-equal"
BuyerId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")]
SYSTEM_PREFIX = "system:"
SYSTEM_EXPIRY = "system:expiry"
SYSTEM_DEMO = "system:demo"

ModelRole = Literal["small", "frontier"]
NodeName = Literal[
    "trigger",
    "scout",
    "dedup",
    "normalise",
    "value",
    "margin_risk",
    "critic",
    "rank",
    "approval",
    "learn",
]
NODE_NAMES: tuple[str, ...] = get_args(NodeName)
StopReason = Literal[
    "killed_global",
    "killed_source",
    "budget_tokens",
    "budget_cost",
    "budget_steps",
    "budget_deadline",
    "source_unavailable",
]
RefusedKind = Literal["tokens", "cost"]
DropStage = Literal["scout", "normalise", "value", "margin_risk", "rank"]

ScoutReason = Literal[
    "no_offer",
    "schema_invalid",
    "extra_offers",
    "model_error",
    "price_not_grounded",
    "price_unclear",
    "price_discount_only",
    "price_out_of_bounds",
    "quantity_out_of_bounds",
    "shipping_out_of_bounds",
    "currency_unsupported",
    "condition_unclear",
    "expired",
    "fetch_refused",
    "allowance_exhausted",
    "normalise_invalid",
]
ValueReason = Literal[
    "no_comparables",
    "rag_invalid",
    "rag_no_valid_citation",
    "estimate_out_of_bounds",
    "specialist_rejected",
]
RiskRule = Literal[
    "min_margin",
    "restricted_goods",
    "seller_reputation",
    "category_budget",
    "min_confidence",
    "expired_before_review",
]
RISK_RULE_ORDER: tuple[str, ...] = get_args(RiskRule)
MarginRiskReason = Literal[
    "missing_valuation",
    "min_margin",
    "restricted_goods",
    "seller_reputation",
    "category_budget",
    "min_confidence",
    "expired_before_review",
]
RankReason = Literal["category_cap", "below_shortlist"]
DropReason = str  # one of the sets above; checked against STAGE_REASONS

STAGE_REASONS: dict[str, frozenset[str]] = {
    "scout": frozenset(get_args(ScoutReason)) - {"normalise_invalid"},
    "normalise": frozenset(
        {"schema_invalid", "model_error", "allowance_exhausted", "normalise_invalid"}
    ),
    "value": frozenset(get_args(ValueReason)),
    "margin_risk": frozenset(get_args(MarginRiskReason)),
    "rank": frozenset(get_args(RankReason)),
}

CriticFlag = Literal[
    "parts_only", "region_locked", "bundle", "model_mismatch", "refurb_grade_unclear"
]
DecisionAction = Literal["approve", "reject", "edit", "expired"]
Via = Literal["slack", "console", "system", "demo"]
RunStatus = Literal["running", "awaiting_approval", "completed", "stopped", "failed", "skipped"]
SkipReason = Literal["breaker_open", "killed_global", "killed_source", "overlap"]
FailureReason = Literal["resume_attempts_exhausted", "source_unknown"]
CardStatus = Literal[
    "pending", "decided", "po_created", "confirmed", "po_refused", "rejected", "expired"
]
ApprovalEvent = Literal[
    "card_posted",
    "card_reused",
    "card_updated",
    "decision_recorded",
    "decision_duplicate",
    "decision_refused",
    "resumed",
    "resume_noop",
    "resume_anomaly",
    "draft_po_created",
    "draft_po_refused",
    "confirmation_posted",
]
OpsErrorCode = Literal[
    "unknown_offer",
    "no_card",
    "not_approved",
    "quantity_exceeds_offer",
    "exceeds_max_po",
    "no_draft_po",
    "slack_unavailable",
    "store_unavailable",
    "invalid_argument",
]
FeedErrorCode = Literal[
    "unknown_source",
    "source_disabled",
    "url_not_listed",
    "url_refused",
    "robots_disallowed",
    "rate_limited",
    "fetch_failed",
    "too_large",
    "unsupported_content_type",
    "timeout",
    "parse_failed",
]
StackerStatus = Literal["fitted", "active", "rejected", "superseded"]
ActivationKind = Literal["refit", "rollback", "forced", "reconciled"]
AlertKind = Literal["budget", "breaker", "kill", "failure"]
AlertChannel = Literal["log", "table", "slack"]
LedgerOutcome = Literal["ok", "skipped_stop", "refused_budget", "timeout", "error"]
BreakerStateName = Literal["closed", "open", "half_open"]
BreakerOutcome = Literal["failure", "success", "neutral"]
RunRoute = Literal["approvals", "no_new_offers", "none_passed", "empty_shortlist"]
RefusalCode = Literal[
    "unknown_buyer",
    "category",
    "quantity",
    "reason",
    "max_po",
    "expired",
    "no_pending_card",
    "mode",
    "demo_not_allowed",
]
OfflineCommand = Literal["synth", "train", "eval", "refit"]
OFFLINE_COMMANDS: tuple[str, ...] = get_args(OfflineCommand)
DecisionOutcomeKind = Literal[
    "recorded",
    "already_decided",
    "refused",
    "recorded_run_stopped",
    "recorded_resume_pending",
    "store_unavailable",
]


# ---------------------------------------------------------------------------
# A4.2 Sources, budgets, usage
# ---------------------------------------------------------------------------


class SourceSchedule(DomainModel):
    every_s: int = Field(ge=60)


class SourceBudgetOverride(DomainModel):
    max_tokens: int | None = Field(default=None, gt=0)
    max_cost_usd: PositiveDec | None = None
    max_steps: int | None = Field(default=None, gt=0)
    deadline_s: int | None = Field(default=None, gt=0)


class SourceConfig(DomainModel):
    id: SourceId
    kind: Literal["feed", "supplier", "auction"]
    transport: Literal["fixture", "https"]
    enabled: bool
    allowed_hosts: tuple[str, ...] = Field(min_length=1)
    currency: Literal["USD"]
    list_url: str | None = None
    pricelist_url: str | None = None
    fetch_pages: bool = False
    min_interval_s: NonNegDec
    default_condition: Condition | None = None
    terms_url: str | None = None
    terms_checked_on: date | None = None
    schedule: SourceSchedule
    budget: SourceBudgetOverride = SourceBudgetOverride()
    max_items_per_run: int | None = Field(default=None, ge=1)
    max_fetches_per_run: int | None = Field(default=None, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _defaults(cls, data: Any) -> Any:
        if isinstance(data, dict) and "min_interval_s" not in data:
            data = {**data, "min_interval_s": 2 if data.get("transport") == "https" else 0}
        if isinstance(data, dict) and "kind" not in data and isinstance(data.get("id"), str):
            data = {**data, "kind": data["id"].split(":", 1)[0]}
        return data

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts_lowercase(cls, hosts: tuple[str, ...]) -> tuple[str, ...]:
        for host in hosts:
            if host != host.lower() or not host:
                raise ValueError("allowed_hosts must be lowercase")
        return hosts

    @field_validator("list_url", "pricelist_url")
    @classmethod
    def _https_only(cls, url: str | None) -> str | None:
        if url is not None and not url.startswith("https://"):
            raise ValueError("url must be https")
        return url

    @model_validator(mode="after")
    def _check(self) -> "SourceConfig":
        if self.id.split(":", 1)[0] != self.kind:
            raise ValueError("kind must equal the id prefix")
        if self.kind == "feed" and self.list_url is None:
            raise ValueError("a feed source needs list_url")
        if self.kind == "supplier" and self.pricelist_url is None:
            raise ValueError("a supplier source needs pricelist_url")
        return self


class BudgetLimits(DomainModel):
    max_tokens: int = Field(gt=0)
    max_cost_usd: PositiveDec
    max_steps: int = Field(gt=0)
    deadline_s: int = Field(gt=0)
    max_items_per_run: int = Field(ge=1)
    max_fetches_per_run: int = Field(ge=0)


class Budget(DomainModel):
    max_tokens: int = Field(gt=0)
    max_cost_usd: PositiveDec
    max_steps: int = Field(gt=0)
    started_at: UTC_DT
    deadline_at: UTC_DT
    max_items_per_run: int = Field(ge=1)
    max_fetches_per_run: int = Field(ge=0)


class Usage(DomainModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: CostUSD
    model: str = Field(max_length=100)
    refused: RefusedKind | None = None

    @classmethod
    def zero(cls, model: str) -> "Usage":
        return cls(input_tokens=0, output_tokens=0, cost_usd=Decimal(0), model=model)

    @classmethod
    def refusal(cls, kind: RefusedKind, model: str) -> "Usage":
        return cls(input_tokens=0, output_tokens=0, cost_usd=Decimal(0), model=model, refused=kind)


class UsageTotals(DomainModel):
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: CostUSD = Decimal(0)
    refused: RefusedKind | None = None
    models: dict[str, int] = Field(default_factory=dict)

    @classmethod
    def of(cls, usages: Sequence[Usage]) -> "UsageTotals":
        models: dict[str, int] = {}
        refused: RefusedKind | None = None
        cost = Decimal(0)
        for usage in usages:
            cost += usage.cost_usd
            if usage.refused is None:
                models[usage.model] = models.get(usage.model, 0) + 1
            elif refused is None:
                refused = usage.refused
        return cls(
            input_tokens=sum(u.input_tokens for u in usages),
            output_tokens=sum(u.output_tokens for u in usages),
            cost_usd=cost,
            refused=refused,
            models=models,
        )

    def __add__(self, other: "UsageTotals") -> "UsageTotals":
        models = dict(self.models)
        for key, count in other.models.items():
            models[key] = models.get(key, 0) + count
        return UsageTotals(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cost_usd=self.cost_usd + other.cost_usd,
            refused=self.refused or other.refused,
            models=models,
        )


class ModelPrice(DomainModel):
    """USD per million tokens."""

    input_per_mtok: NonNegDec
    output_per_mtok: NonNegDec


class Allowance(DomainModel):
    run_id: RunId
    node: NodeName
    remaining_tokens: int = Field(ge=0)
    remaining_cost_usd: NonNegDec

    def after(self, usage: Usage) -> "Allowance":
        return Allowance(
            run_id=self.run_id,
            node=self.node,
            remaining_tokens=max(
                0, self.remaining_tokens - usage.input_tokens - usage.output_tokens
            ),
            remaining_cost_usd=max(Decimal(0), self.remaining_cost_usd - usage.cost_usd),
        )

    def permits(self, worst_tokens: int, worst_cost: Decimal) -> RefusedKind | None:
        if worst_tokens > self.remaining_tokens:
            return "tokens"
        if worst_cost > self.remaining_cost_usd:
            return "cost"
        return None


def offline_allowance(
    command: OfflineCommand, at: datetime, *, max_tokens: int, max_cost_usd: Decimal
) -> Allowance:
    """Allowance for offline commands (CROSS-PLAN P29); no ledger row ever carries this id."""
    from relay_sourcing.domain.ids import offline_run_id

    return Allowance(
        run_id=offline_run_id(command, at),
        node="value",
        remaining_tokens=max_tokens,
        remaining_cost_usd=max_cost_usd,
    )


T = TypeVar("T")


class Completion[T](DomainModel):
    value: T | None = None
    usage: Usage


class Window(DomainModel):
    start: UTC_DT
    end: UTC_DT

    @model_validator(mode="after")
    def _ordered(self) -> "Window":
        if not self.start < self.end:
            raise ValueError("start must be before end")
        return self


# ---------------------------------------------------------------------------
# A4.3 Feeds
# ---------------------------------------------------------------------------


class FeedItem(DomainModel):
    item_ref: ItemRef
    url: str = Field(max_length=2048)
    title: str = Field(max_length=8000)
    text: str = Field(max_length=8000)
    published_at: UTC_DT | None = None
    truncated: bool
    provenance: Literal["untrusted"]


class FeedListing(DomainModel):
    source: SourceId
    items: tuple[FeedItem, ...]
    omitted_items: int = Field(ge=0)


class FeedPage(DomainModel):
    source: SourceId
    url: str = Field(max_length=2048)
    final_url: str = Field(max_length=2048)
    content_type: str = Field(max_length=200)
    text: str = Field(max_length=8000)
    truncated: bool
    provenance: Literal["untrusted"]


class FeedError(DomainModel):
    error: FeedErrorCode
    retry_after_s: int | None = None


# ---------------------------------------------------------------------------
# A4.4 Offers
# ---------------------------------------------------------------------------


def _max_two_places(value: object) -> object:
    if isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool):
        number = to_decimal(value)
        exponent = number.normalize().as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("at most 2 decimal places")
    return value


class Offer(DomainModel):
    offer_id: OfferId
    source: SourceId
    url: str = Field(min_length=1, max_length=2048)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=2000)
    price: PositiveMoney
    quantity: int = Field(ge=1)
    condition: Condition
    shipping: NonNegMoney | None = None
    expires_at: UTC_DT | None = None

    @field_validator("price", "shipping", mode="before")
    @classmethod
    def _two_places(cls, value: object) -> object:
        return _max_two_places(value)

    @field_validator("url")
    @classmethod
    def _scheme(cls, url: str) -> str:
        if not (url.startswith("https://") or url.startswith("http://")):
            raise ValueError("url scheme must be http or https")
        return url


class NormalisedOffer(DomainModel):
    offer_id: OfferId
    title: str = Field(min_length=1, max_length=200)
    category: Category
    brand: str = Field(min_length=1, max_length=60)
    condition: Condition
    summary: str = Field(min_length=1, max_length=300)
    details: str = Field(max_length=1000)
    release_year: int | None = Field(default=None, ge=1990, le=2100)


FailedRuleName = Literal[
    "min_margin",
    "restricted_goods",
    "seller_reputation",
    "category_budget",
    "min_confidence",
    "expired_before_review",
    "missing_valuation",
    "category_cap",
    "below_shortlist",
]


class FailedRule(DomainModel):
    rule: FailedRuleName
    reason: str = Field(max_length=200)


class DroppedOffer(DomainModel):
    run_id: RunId
    source: SourceId
    stage: DropStage
    offer_id: OfferId | None = None
    item_ref: ItemRef | None = None
    reason: str
    detail: str = Field(max_length=200)
    dropped_at: UTC_DT
    failed: tuple[FailedRule, ...] | None = None
    category: Category | None = None
    blended: Money | None = None
    expected_margin: Money | None = None
    expected_margin_total: Money | None = None
    confidence: UnitRatio4 | None = None
    rank_score: Money | None = None

    @model_validator(mode="after")
    def _check(self) -> "DroppedOffer":
        if self.offer_id is None and self.item_ref is None:
            raise ValueError("offer_id or item_ref is required")
        if self.reason not in STAGE_REASONS[self.stage]:
            raise ValueError(f"reason not valid for stage {self.stage}")
        return self

    @property
    def key(self) -> tuple[str, str, str]:
        ident = self.offer_id or self.item_ref
        assert ident is not None  # noqa: S101 - guaranteed by the validator
        return (self.run_id, self.stage, ident)


# ---------------------------------------------------------------------------
# A4.5 Valuation
# ---------------------------------------------------------------------------


class Comparable(DomainModel):
    sold_id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=200)
    category: Category
    condition: Condition
    sold_price: PositiveMoney
    sold_at: UTC_DT
    similarity: Annotated[
        Decimal,
        BeforeValidator(_quantiser(_FOUR)),
        AfterValidator(lambda d: d if -1 <= d <= 1 else _raise("similarity must be in [-1, 1]")),
        PlainSerializer(lambda d: float(d), return_type=float, when_used="json"),
    ]


def _raise(message: str) -> Decimal:
    raise ValueError(message)


class Valuation(DomainModel):
    offer_id: OfferId
    specialist: PositiveMoney
    rag: PositiveMoney
    classical: PositiveMoney
    blended: PositiveMoney
    spread: NonNegMoney
    confidence: UnitRatio4
    comparables: tuple[Comparable, ...] = Field(min_length=1, max_length=10)
    rag_cited_ids: tuple[str, ...] = Field(min_length=1, max_length=10)
    stacker_version: StackerVersionId

    @model_validator(mode="after")
    def _check(self) -> "Valuation":
        estimates = (self.specialist, self.rag, self.classical)
        low, high = min(estimates), max(estimates)
        if not low <= self.blended <= high:
            raise ValueError("blended must lie within the estimates")
        if self.spread != high - low:
            raise ValueError("spread must equal max - min of the estimates")
        if len(set(self.rag_cited_ids)) != len(self.rag_cited_ids):
            raise ValueError("rag_cited_ids must be unique")
        ids = {c.sold_id for c in self.comparables}
        if not set(self.rag_cited_ids) <= ids:
            raise ValueError("rag_cited_ids must be a subset of the comparables")
        return self


def _weights_sum_one(weights: tuple[Decimal, Decimal, Decimal]) -> None:
    if abs(weights[0] + weights[1] + weights[2] - 1) > Decimal("0.000001"):
        raise ValueError("weights must sum to 1")


class StackerWeights(DomainModel):
    stacker_version: StackerVersionId
    specialist: NonNegDec
    rag: NonNegDec
    classical: NonNegDec
    used_global: bool

    @model_validator(mode="after")
    def _sum(self) -> "StackerWeights":
        _weights_sum_one((self.specialist, self.rag, self.classical))
        return self


class CategoryWeights(DomainModel):
    specialist: NonNegDec
    rag: NonNegDec
    classical: NonNegDec

    @model_validator(mode="after")
    def _sum(self) -> "CategoryWeights":
        _weights_sum_one((self.specialist, self.rag, self.classical))
        return self


class StackerGate(DomainModel):
    metric: str = Field(max_length=64)
    ci95: tuple[Dec, Dec]
    tolerance_ratio: Dec
    passed: bool


class DataWindow(DomainModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    from_: date = Field(alias="from")
    to: date


class StackerRows(DomainModel):
    validation_slice: int = Field(ge=0)
    realised: int = Field(ge=0)
    per_category: dict[str, int]


class StackerVersion(DomainModel):
    stacker_version: StackerVersionId
    status: StackerStatus
    fitted_at: UTC_DT | None = None
    data_window: DataWindow | None = None
    rows: StackerRows | None = None
    min_n: int | None = None
    fallback_categories: tuple[Category, ...] = ()
    weights: dict[str, CategoryWeights]
    weights_hash: str
    holdout_definition_hash: str
    sold_history_hash: str
    realised_sales_hash: str | None = None
    classical_model_version: str | None = None
    gate: StackerGate | None = None
    metrics: dict[str, JsonValue] | None = None
    activated_at: UTC_DT | None = None
    activated_by: str | None = Field(default=None, max_length=64)
    activation_reason: str | None = Field(default=None, max_length=200)

    @field_validator("weights_hash", "holdout_definition_hash", "sold_history_hash")
    @classmethod
    def _hash_format(cls, value: str) -> str:
        if not value.startswith("sha256:"):
            raise ValueError("hash must start with sha256:")
        return value

    @model_validator(mode="after")
    def _global_present(self) -> "StackerVersion":
        if "__global__" not in self.weights:
            raise ValueError("weights must include __global__")
        return self


class SoldHistoryRow(DomainModel):
    sold_id: str = Field(min_length=1, max_length=64)
    category: Category
    brand: str = Field(max_length=60)
    model: str = Field(max_length=120)
    title: str = Field(max_length=200)
    condition: Condition
    release_year: int | None = None
    sold_price: PositiveMoney
    sold_at: UTC_DT
    embedding: tuple[float, ...]
    embed_model: str
    synth_seed: int | None = None

    @field_validator("category")
    @classmethod
    def _not_other(cls, value: str) -> str:
        if value == "other":
            raise ValueError("sold history never uses category other")
        return value

    @field_validator("embedding")
    @classmethod
    def _finite(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if not all(math.isfinite(x) for x in value):
            raise ValueError("embedding must be finite")
        return value


class SoldHistoryMeta(DomainModel):
    count: int
    seeds: tuple[int, ...]
    embed_models: tuple[str, ...]
    dims: tuple[int, ...]


class Embeddings(DomainModel):
    vectors: tuple[tuple[float, ...], ...] | None = None
    model: str
    usage: Usage


class SpecialistEstimate(DomainModel):
    price: PositiveMoney | None = None
    usage: Usage


class ClassicalEstimate(DomainModel):
    price: PositiveMoney | None = None
    classical_model_version: str | None = None
    usage: Usage


class ComparablesResult(DomainModel):
    comparables: tuple[Comparable, ...] | None = None
    usage: Usage


# ---------------------------------------------------------------------------
# A4.6 Decision and node policies
# ---------------------------------------------------------------------------

ShippingSource = Literal["offer", "category_default"]


class MarginBreakdown(DomainModel):
    resale: Money
    price: Money
    shipping: Money
    fees: Money
    refurbishment: Money
    returns_reserve: Money
    expected_margin: Money
    shipping_source: ShippingSource
    fee_rate: Ratio4
    fixed_fee: Money
    condition: Condition
    category: Category
    margin_ratio: Ratio4
    quantity: int = Field(ge=1)
    expected_margin_total: Money
    landed_cost_total: Money

    @model_validator(mode="after")
    def _identity(self) -> "MarginBreakdown":
        expected = (
            self.resale
            - self.price
            - self.shipping
            - self.fees
            - self.refurbishment
            - self.returns_reserve
        )
        if expected != self.expected_margin:
            raise ValueError("margin identity violated")
        if self.expected_margin * self.quantity != self.expected_margin_total:
            raise ValueError("expected_margin_total must equal per unit x quantity")
        if (self.price + self.shipping) * self.quantity != self.landed_cost_total:
            raise ValueError("landed_cost_total must equal per unit x quantity")
        return self


class RiskCheck(DomainModel):
    rule: RiskRule
    passed: bool
    observed: str | None = Field(default=None, max_length=200)
    threshold: str | None = Field(default=None, max_length=64)
    reason: str = Field(max_length=200)


class RiskReport(DomainModel):
    passed: bool
    checks: tuple[RiskCheck, ...]

    @model_validator(mode="after")
    def _check(self) -> "RiskReport":
        if tuple(c.rule for c in self.checks) != RISK_RULE_ORDER:
            raise ValueError("checks must be the six rules in the fixed order")
        if self.passed != all(c.passed for c in self.checks):
            raise ValueError("passed must equal all checks passed")
        return self


class FlagEvidence(DomainModel):
    flag: CriticFlag
    quote: str = Field(min_length=1, max_length=200)
    field: Literal["title", "description"]


class CriticVerdict(DomainModel):
    status: Literal["ok", "unavailable"]
    flags: tuple[FlagEvidence, ...] = Field(default=(), max_length=10)
    dropped_flags: int = Field(default=0, ge=0)
    model: ModelRole
    attempts: int = Field(ge=1, le=3)

    @model_validator(mode="after")
    def _check(self) -> "CriticVerdict":
        if self.status == "unavailable" and self.flags:
            raise ValueError("flags must be empty when unavailable")
        pairs = [(f.flag, f.quote) for f in self.flags]
        if len(set(pairs)) != len(pairs):
            raise ValueError("flags must be unique by (flag, quote)")
        return self


class Opportunity(DomainModel):
    offer: Offer
    category: Category
    valuation: Valuation
    margin: MarginBreakdown
    risk: RiskReport
    critic: CriticVerdict
    rank_score: NonNegMoney
    rank_position: int = Field(ge=1)
    run_id: RunId

    @model_validator(mode="after")
    def _check(self) -> "Opportunity":
        if self.offer.offer_id != self.valuation.offer_id:
            raise ValueError("offer and valuation must share the offer_id")
        if self.margin.category != self.category:
            raise ValueError("margin.category must equal category")
        if not self.risk.passed:
            raise ValueError("an opportunity must have passed risk")
        return self


class CommittedSpend(DomainModel):
    category: Category
    period: str = Field(pattern=r"^\d{4}-\d{2}$")
    committed_landed_cost: NonNegMoney
    draft_pos: int = Field(ge=0)


class FeeRow(DomainModel):
    fee_rate: Annotated[Dec, AfterValidator(lambda d: d if 0 <= d < 1 else _raise_dec("[0, 1)"))]
    fixed_fee: NonNegMoney
    default_shipping: NonNegMoney


def _raise_dec(interval: str) -> Decimal:
    raise ValueError(f"must be in {interval}")


class FeeRowOverride(DomainModel):
    fee_rate: (
        Annotated[Dec, AfterValidator(lambda d: d if 0 <= d < 1 else _raise_dec("[0, 1)"))] | None
    ) = None
    fixed_fee: NonNegMoney | None = None
    default_shipping: NonNegMoney | None = None


_Rate = Annotated[Dec, AfterValidator(lambda d: d if 0 <= d < 1 else _raise_dec("[0, 1)"))]


class ConditionRates(DomainModel):
    refurbishment_rate: _Rate
    returns_rate: _Rate


class FeeTable(DomainModel):
    default: FeeRow
    categories: dict[Category, FeeRowOverride] = Field(default_factory=dict)
    conditions: dict[Condition, ConditionRates]

    @model_validator(mode="after")
    def _all_conditions(self) -> "FeeTable":
        if set(self.conditions) != set(CONDITIONS):
            raise ValueError("conditions must cover all five conditions")
        return self

    def row_for(self, category: Category) -> FeeRow:
        override = self.categories.get(category)
        if override is None:
            return self.default
        return FeeRow(
            fee_rate=override.fee_rate if override.fee_rate is not None else self.default.fee_rate,
            fixed_fee=(
                override.fixed_fee if override.fixed_fee is not None else self.default.fixed_fee
            ),
            default_shipping=(
                override.default_shipping
                if override.default_shipping is not None
                else self.default.default_shipping
            ),
        )


class RestrictedRules(DomainModel):
    categories: tuple[Category, ...] = ()
    terms: tuple[str, ...] = ()


class SellerReputation(DomainModel):
    min_score: UnitDec
    sources: dict[SourceId, UnitDec] = Field(default_factory=dict)


class CategoryBudgets(DomainModel):
    period: Literal["calendar_month_utc"]
    default: NonNegMoney
    categories: dict[Category, NonNegMoney] = Field(default_factory=dict)


class RiskTable(DomainModel):
    restricted: RestrictedRules
    seller_reputation: SellerReputation
    category_budgets: CategoryBudgets


class TriggerPolicy(DomainModel):
    sources: dict[SourceId, SourceConfig]
    global_limits: BudgetLimits


class ScoutPolicy(DomainModel):
    sources: dict[SourceId, SourceConfig]
    min_price: Money
    max_unit_price: Money
    max_quantity: int
    max_items: int
    max_fetches: int
    max_tokens: int


class NormalisePolicy(DomainModel):
    categories: tuple[Category, ...]
    max_tokens: int


class ValuePolicy(DomainModel):
    k: int
    est_max_ratio: Dec
    rag_max_tokens: int


class MarginRiskPolicy(DomainModel):
    fees: FeeTable
    risk: RiskTable
    min_margin: Dec
    min_confidence: Dec


class CriticPolicy(DomainModel):
    max_attempts: int = Field(ge=1, le=3)
    max_tokens: int
    model_role: ModelRole = "frontier"


class RankPolicy(DomainModel):
    shortlist_n: int = Field(ge=1, le=50)
    category_cap: int = Field(ge=1)
    critic_flag_penalty: Annotated[
        Dec, AfterValidator(lambda d: d if 0 < d <= 1 else _raise_dec("(0, 1]"))
    ]

    @model_validator(mode="after")
    def _cap(self) -> "RankPolicy":
        if self.category_cap > self.shortlist_n:
            raise ValueError("category_cap must be <= shortlist_n")
        return self


class GuardPolicy(DomainModel):
    node_timeout_s: Dec
    node_max_attempts: int
    retry_initial_s: Dec = Decimal("0.5")
    retry_factor: Dec = Decimal(2)
    retry_max_s: Dec = Decimal(8)
    deadline_exempt: frozenset[NodeName] = frozenset({"approval", "learn"})
    retry_exempt: frozenset[NodeName] = frozenset({"approval"})


class DecisionPolicies(DomainModel):
    margin_risk: MarginRiskPolicy
    critic: CriticPolicy
    rank: RankPolicy


# ---------------------------------------------------------------------------
# A4.7 Approval
# ---------------------------------------------------------------------------


class Decision(DomainModel):
    offer_id: OfferId
    buyer_id: BuyerId
    action: DecisionAction
    quantity: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=500)
    decided_at: UTC_DT
    via: Via

    @model_validator(mode="after")
    def _check(self) -> "Decision":
        reserved = self.buyer_id.startswith(SYSTEM_PREFIX)
        if self.via == "system":
            if self.buyer_id != SYSTEM_EXPIRY or self.action != "expired":
                raise ValueError("via=system requires buyer system:expiry and action expired")
        elif self.via == "demo":
            if self.buyer_id != SYSTEM_DEMO:
                raise ValueError("via=demo requires buyer system:demo")
        elif reserved:
            raise ValueError("buyer ids starting with system: are reserved")
        if self.buyer_id == SYSTEM_EXPIRY and self.via != "system":
            raise ValueError("system:expiry requires via=system")
        if self.buyer_id == SYSTEM_DEMO and self.via != "demo":
            raise ValueError("system:demo requires via=demo")
        if reserved and self.buyer_id not in (SYSTEM_EXPIRY, SYSTEM_DEMO):
            raise ValueError("unknown reserved buyer")
        if self.action == "edit":
            if self.quantity is None:
                raise ValueError("edit requires a quantity")
        elif self.quantity is not None:
            raise ValueError("quantity is only allowed for edit")
        if self.action in ("reject", "expired"):
            if not self.reason:
                raise ValueError(f"{self.action} requires a reason")
        elif self.action == "approve" and self.reason is not None:
            raise ValueError("approve carries no reason")
        return self


class SlackIdentity(DomainModel):
    team_id: str
    user_id: str


class Buyer(DomainModel):
    buyer_id: BuyerId
    slack: SlackIdentity
    categories: tuple[Category, ...] = Field(min_length=1)
    max_po: PositiveMoney

    @field_validator("buyer_id")
    @classmethod
    def _not_system(cls, value: str) -> str:
        if value.startswith(SYSTEM_PREFIX):
            raise ValueError("buyer ids must not start with system:")
        return value

    @field_validator("categories")
    @classmethod
    def _not_other(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if "other" in value:
            raise ValueError("buyers never hold category other")
        return value


class ApprovalCard(DomainModel):
    offer_id: OfferId
    run_id: RunId
    thread_id: str
    category: Category
    channel: str
    message_ts: str
    posted_at: UTC_DT
    effective_expires_at: UTC_DT
    status: CardStatus
    offer_quantity: int = Field(ge=1)
    unit_price: PositiveMoney
    unit_shipping: NonNegMoney


class CardRef(DomainModel):
    offer_id: OfferId
    channel: str
    message_ts: str
    effective_expires_at: UTC_DT
    reused: bool


class CardUpdate(DomainModel):
    offer_id: OfferId
    status: Literal["rejected", "expired", "po_refused"]
    updated: bool


class DraftPO(DomainModel):
    offer_id: OfferId
    po_id: PoId
    buyer_id: BuyerId
    decision_action: Literal["approve", "edit"]
    quantity: int = Field(ge=1)
    unit_price: PositiveMoney
    unit_shipping: NonNegMoney
    po_value: NonNegMoney
    landed_cost: NonNegMoney
    category: Category
    source: SourceId
    url: str
    status: Literal["draft"]
    created_at: UTC_DT


class Confirmation(DomainModel):
    offer_id: OfferId
    posted: bool
    reused: bool


class ApprovalLogEntry(DomainModel):
    at: UTC_DT
    offer_id: OfferId
    event: ApprovalEvent
    actor: str = Field(max_length=80)
    via: Via | None = None
    code: str | None = Field(default=None, max_length=64)
    os_user: str | None = Field(default=None, max_length=64)


class RecordResult(DomainModel):
    first: bool
    stored: Decision


class DecisionRequest(DomainModel):
    offer_id: str
    action: DecisionAction
    via: Via
    buyer_id: str | None = None
    slack_team_id: str | None = None
    slack_user_id: str | None = None
    quantity: str | None = None
    reason: str | None = None
    os_user: str | None = None


class DecisionOutcome(DomainModel):
    outcome: DecisionOutcomeKind
    refusal: RefusalCode | None = None
    decision: Decision | None = None
    message: str = Field(max_length=300)


# ---------------------------------------------------------------------------
# A4.8 Ops
# ---------------------------------------------------------------------------


class RunTotals(DomainModel):
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: CostUSD = Decimal(0)
    steps: int = Field(default=0, ge=0)


class RunRecord(DomainModel):
    run_id: RunId
    source: SourceId
    status: RunStatus
    stop_reason: StopReason | None = None
    skip_reason: SkipReason | None = None
    failure_reason: FailureReason | None = None
    trial: bool = False
    resume_attempts: int = Field(default=0, ge=0)
    started_at: UTC_DT
    ended_at: UTC_DT | None = None
    totals: RunTotals = RunTotals()


class BreakerState(DomainModel):
    source: SourceId
    state: BreakerStateName
    consecutive_failures: int = Field(ge=0)
    opened_at: UTC_DT | None = None
    cooldown_until: UTC_DT | None = None
    last_run_id: RunId | None = None
    version: int = Field(default=0, ge=0)


class KillSwitch(DomainModel):
    scope: Literal["global", "source"]
    source: SourceId | None = None
    engaged: bool
    reason: str | None = Field(default=None, max_length=200)
    set_by: str = Field(max_length=64)
    set_at: UTC_DT

    @model_validator(mode="after")
    def _scope(self) -> "KillSwitch":
        if (self.scope == "source") != (self.source is not None):
            raise ValueError("source is set if and only if scope is source")
        return self


class KillState(DomainModel):
    global_on: bool
    source_on: bool
    global_switch: KillSwitch | None = None
    source_switch: KillSwitch | None = None


class ModelUsageRow(DomainModel):
    call_id: str = Field(max_length=64)
    run_id: RunId
    source: SourceId
    node: NodeName
    attempt: int = Field(ge=1)
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: CostUSD
    refused: RefusedKind | None = None
    at: UTC_DT


class NodeExecution(DomainModel):
    run_id: RunId
    source: SourceId
    node: NodeName
    step: int
    attempt: int
    started_at: UTC_DT
    latency_ms: int
    input_tokens: int
    output_tokens: int
    cost_usd: CostUSD
    model: str
    outcome: LedgerOutcome


class AlertRecord(DomainModel):
    alert_key: str = Field(max_length=200)
    kind: AlertKind
    run_id: RunId | None = None
    source: SourceId | None = None
    detail: dict[str, JsonScalar | list[str] | dict[str, JsonScalar]]
    raised_at: UTC_DT
    delivered: tuple[AlertChannel, ...] = ()


class DecisionFact(DomainModel):
    offer_id: OfferId
    run_id: RunId
    action: DecisionAction
    via: Via
    decided_at: UTC_DT


class OpsReportRows(DomainModel):
    since: UTC_DT
    until: UTC_DT
    runs: tuple[RunRecord, ...]
    offers_first_seen: dict[SourceId, int]
    opportunities_per_run: dict[RunId, int]
    decisions_available: bool
    decisions: tuple[DecisionFact, ...]
    run_costs: dict[RunId, CostUSD]
    node_rows: tuple[NodeExecution, ...]
    breaker_alerts: tuple[AlertRecord, ...]
    breakers: tuple[BreakerState, ...]


class RunUsage(DomainModel):
    run_id: RunId
    source: SourceId
    input_tokens: int
    output_tokens: int
    cost_usd: CostUSD
    steps: int


# ---------------------------------------------------------------------------
# A4.9 Learning
# ---------------------------------------------------------------------------


class LearnRow(DomainModel):
    offer_id: OfferId
    run_id: RunId
    source: SourceId
    category: Category
    rank: int
    offer_price: Money
    offer_quantity: int
    first_seen_at: UTC_DT
    card_posted_at: UTC_DT | None = None
    action: DecisionAction
    via: Via
    reason: str | None = Field(default=None, max_length=500)
    decided_at: UTC_DT
    decided_quantity: int | None = None
    draft_po: bool
    blended: Money
    specialist: Money
    rag: Money
    classical: Money
    spread: Money
    stacker_version: StackerVersionId
    expected_margin_per_unit: Money
    critic_status: Literal["ok", "unavailable"]
    critic_flags: tuple[CriticFlag, ...] = ()
    recorded_at: UTC_DT


class RunOutcome(DomainModel):
    run_id: RunId
    source: SourceId
    route: RunRoute
    offers_seen: int
    new_offers: int
    dropped_by_rule: dict[str, int]
    surfaced: int
    approved: int
    edited: int
    rejected: int
    expired: int
    draft_pos: int
    tokens: int
    cost_usd: CostUSD
    steps: int
    completed_at: UTC_DT


class StoredOutcome(DomainModel):
    offer_id: OfferId
    decision: Decision | None = None
    draft_po_quantity: int | None = None
    card_posted_at: UTC_DT | None = None
    first_seen_at: UTC_DT | None = None


class SaleCandidate(DomainModel):
    offer_id: OfferId
    source: SourceId
    category: Category
    brand: str
    condition: Condition
    quantity: int
    decided_at: UTC_DT


class RealisedSale(DomainModel):
    offer_id: OfferId
    sold_at: UTC_DT
    units_sold: int = Field(ge=0)
    units_returned: int = Field(ge=0)
    unit_sale_price: PositiveMoney
    origin: Literal["synthetic", "import"]
    imported_at: UTC_DT
    batch_id: str = Field(max_length=64)


class RowRejection(DomainModel):
    row: int
    offer_id: str | None = None
    reason: str = Field(max_length=200)


class InsertResult(DomainModel):
    accepted: int
    rejected: tuple[RowRejection, ...] = ()
    conflicts: int = 0


class JoinedRow(DomainModel):
    learn_row: LearnRow
    realised: RealisedSale
    margin: MarginBreakdown


class ActivationRecord(DomainModel):
    activated_at: UTC_DT
    from_version: StackerVersionId | None = None
    to_version: StackerVersionId
    kind: ActivationKind
    actor: str = Field(max_length=64)
    reason: str = Field(max_length=200)


class EvalRun(DomainModel):
    eval_id: str
    started_at: UTC_DT
    provider: str
    models: dict[str, str]
    specialist_provider: str
    stacker_version: str
    set_hashes: dict[str, str]
    window: Window
    metrics: dict[str, str]
    gates: dict[str, str]
    exit_code: int
    cost_usd: CostUSD
    complete: bool


# ---------------------------------------------------------------------------
# A5 LLM output schemas
# ---------------------------------------------------------------------------

_SIGNED_AMOUNT = r"^-?\d{1,9}(\.\d{1,4})?$"


class _LlmModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExtractedOffer(_LlmModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=2000)
    price: str = Field(pattern=_SIGNED_AMOUNT)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    quantity: int = Field(ge=-(10**9), le=10**9)
    condition: ExtractedCondition
    shipping: str | None = Field(default=None, pattern=_SIGNED_AMOUNT)
    expires_at: str | None = Field(default=None, max_length=40)


class ScoutExtraction(_LlmModel):
    offer: ExtractedOffer | Annotated[list[ExtractedOffer], Field(max_length=5)] | None = None


class NormaliseOutput(_LlmModel):
    title: str = Field(min_length=1, max_length=200)
    category: Category
    brand: str = Field(min_length=1, max_length=60)
    condition: Condition
    summary: str = Field(min_length=1, max_length=300)
    details: str = Field(max_length=1000)
    release_year: int | None = None


_RAG_PRICE_RE = re.compile(_SIGNED_AMOUNT)


def _rag_price(value: object) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("price must not be a boolean")
    if isinstance(value, str):
        if not _RAG_PRICE_RE.match(value):
            raise ValueError("price must be a decimal string")
        return Decimal(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("price must be finite")
        if abs(value) >= 10**9:
            raise ValueError("price out of range")
        return Decimal(str(value))
    raise ValueError("price must be a decimal string or a number")


_RagPrice = Annotated[
    Decimal,
    BeforeValidator(_rag_price),
    PlainSerializer(_dec_str, return_type=str, when_used="json"),
    WithJsonSchema({"anyOf": [{"type": "string", "pattern": _SIGNED_AMOUNT}, {"type": "number"}]}),
]


class RagOutput(_LlmModel):
    price: _RagPrice
    cited_ids: list[Annotated[str, StringConstraints(min_length=1, max_length=64)]] = Field(
        max_length=10
    )

    @field_validator("cited_ids")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("cited_ids must be unique")
        return value


class CriticOutputEntry(_LlmModel):
    flag: CriticFlag
    quote: str = Field(max_length=2000)


class CriticOutput(_LlmModel):
    flags: list[CriticOutputEntry] = Field(max_length=10)


M = TypeVar("M", bound=BaseModel)


# ---------------------------------------------------------------------------
# A6 Exceptions
# ---------------------------------------------------------------------------


class TransientError(Exception):
    """Retryable outage (guard retry scope)."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code[:64]
        super().__init__(self.reason_code)


class ModelOutputInvalid(Exception):
    def __init__(self, schema_name: str, error_count: int, usage: Usage | None = None) -> None:
        self.schema_name = schema_name
        self.error_count = error_count
        self.usage = usage
        super().__init__(f"model output invalid for {schema_name}: {error_count} error(s)")


class ModelTimeout(Exception):
    def __init__(self, usage: Usage | None = None) -> None:
        self.usage = usage
        super().__init__("model timeout")


class ModelUnavailable(TransientError):
    pass


class EstimatorUnavailable(TransientError):
    def __init__(
        self,
        component: Literal["specialist", "comparables", "classical", "embedder"],
        reason_code: str,
    ) -> None:
        self.component = component
        super().__init__(reason_code)


class EmbeddingMismatch(EstimatorUnavailable):
    def __init__(self, detail: str, component: Literal["comparables", "embedder"] = "embedder"):
        self.detail = detail[:200]
        super().__init__(component, "embedding_mismatch")


class SpecialistRejected(Exception):
    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code[:64]
        super().__init__(self.reason_code)


class FeedsUnavailable(TransientError):
    pass


class OpsRefused(Exception):
    def __init__(self, code: OpsErrorCode) -> None:
        self.code = code
        super().__init__(f"ops refused: {code}")


class UnknownStackerVersion(Exception):
    def __init__(self, version: str) -> None:
        self.version = version
        super().__init__(f"unknown stacker version {version}")


class StoreUnavailable(TransientError):
    def __init__(self, store: str) -> None:
        self.store = store[:32]
        super().__init__(f"store_unavailable:{self.store}")


class DecisionConfigError(Exception):
    def __init__(self, file: str, field: str, detail: str) -> None:
        if file not in ("fees", "risk"):
            raise ValueError("file must be fees or risk")
        self.file = file
        self.field = field[:200]
        self.detail = detail[:200]
        super().__init__(f"decision config invalid: {file}.{self.field}")

    def to_dict(self) -> dict[str, str]:
        return {
            "error": "decision_config_invalid",
            "file": self.file,
            "field": self.field,
            "detail": self.detail,
        }


class ChecksumMismatch(Exception):
    def __init__(self, version: str) -> None:
        self.version = version
        super().__init__(f"checksum mismatch for migration {version}")


_ERROR_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class NodeAttemptsExhausted(Exception):
    """The guard's only failure surface (CROSS-PLAN R3)."""

    def __init__(self, node: str, error_type: str) -> None:
        if node not in NODE_NAMES:
            raise ValueError("unknown node name")
        if not _ERROR_TYPE_RE.match(error_type):
            raise ValueError("invalid error_type")
        self.node = node
        self.error_type = error_type
        super().__init__(f"node {node} failed: {error_type}")


GUARD_RETRYABLE: tuple[type[BaseException], ...] = (
    TransientError,
    TimeoutError,
    ConnectionError,
    ModelTimeout,
)


def parse_model_output[M: BaseModel](schema: type[M], raw: str) -> M:
    """Validate raw model text; never echo it (SEC-Q3, SEC-TRACE)."""
    try:
        return schema.model_validate_json(raw)
    except ValidationError as exc:
        raise ModelOutputInvalid(schema.__name__, exc.error_count()) from None


# ---------------------------------------------------------------------------
# Checkpoint allowlist
# ---------------------------------------------------------------------------

STATE_TYPES: tuple[type[BaseModel], ...] = (
    Budget,
    Usage,
    UsageTotals,
    Offer,
    NormalisedOffer,
    Comparable,
    Valuation,
    MarginBreakdown,
    RiskCheck,
    RiskReport,
    FlagEvidence,
    CriticVerdict,
    Opportunity,
    FailedRule,
    DroppedOffer,
    Decision,
)
