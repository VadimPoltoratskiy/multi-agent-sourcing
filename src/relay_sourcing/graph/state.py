"""Graph state, reducers, node context and router predicates (A8.1-A8.4). Leaf module."""

import operator
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, TypedDict

from relay_sourcing.domain.models import (
    Allowance,
    Budget,
    CriticVerdict,
    Decision,
    DroppedOffer,
    MarginBreakdown,
    NodeName,
    NormalisedOffer,
    Offer,
    Opportunity,
    RiskReport,
    StopReason,
    UsageTotals,
    Valuation,
)


def merge_by_key[V](left: dict[str, V] | None, right: dict[str, V] | None) -> dict[str, V]:
    """Right wins; used by every dict-valued key written from parallel branches."""
    return {**(left or {}), **(right or {})}


def add_dropped(
    left: list[DroppedOffer] | None, right: list[DroppedOffer] | None
) -> list[DroppedOffer]:
    """Append, de-duplicating by `DroppedOffer.key` and keeping the first (idempotent re-runs)."""
    merged: dict[tuple[str, str, str], DroppedOffer] = {}
    for drop in [*(left or []), *(right or [])]:
        merged.setdefault(drop.key, drop)
    return list(merged.values())


def add_usage(left: UsageTotals | None, right: UsageTotals | None) -> UsageTotals:
    return (left or UsageTotals()) + (right or UsageTotals())


def first_non_null[V](left: V | None, right: V | None) -> V | None:
    return left if left is not None else right


class _RequiredState(TypedDict):
    run_id: str
    source: str


class SourcingState(_RequiredState, total=False):
    budget: Budget | None
    offers: list[Offer]
    new_offer_ids: list[str]
    normalised: Annotated[dict[str, NormalisedOffer], merge_by_key]
    valuations: Annotated[dict[str, Valuation], merge_by_key]
    margins: Annotated[dict[str, MarginBreakdown], merge_by_key]
    risks: Annotated[dict[str, RiskReport], merge_by_key]
    candidates: list[str]
    verdicts: Annotated[dict[str, CriticVerdict], merge_by_key]
    opportunities: list[Opportunity]
    dropped: Annotated[list[DroppedOffer], add_dropped]
    decisions: Annotated[dict[str, Decision], merge_by_key]
    usage: Annotated[UsageTotals, add_usage]
    steps: Annotated[int, operator.add]
    stop_reason: Annotated[StopReason | None, first_non_null]


class SourcingUpdate(TypedDict, total=False):
    budget: Budget | None
    offers: list[Offer]
    new_offer_ids: list[str]
    normalised: dict[str, NormalisedOffer]
    valuations: dict[str, Valuation]
    margins: dict[str, MarginBreakdown]
    risks: dict[str, RiskReport]
    candidates: list[str]
    verdicts: dict[str, CriticVerdict]
    opportunities: list[Opportunity]
    dropped: list[DroppedOffer]
    decisions: dict[str, Decision]
    usage: UsageTotals
    steps: int
    stop_reason: StopReason | None


class ApprovalInput(TypedDict):
    """The `Send` payload of an approval branch (A8.3)."""

    run_id: str
    source: str
    offer_id: str
    opportunity: Opportunity
    budget: Budget
    usage: UsageTotals
    steps: int


@dataclass(frozen=True, slots=True)
class NodeContext:
    run_id: str
    source: str
    node: NodeName
    attempt: int
    allowance: Allowance
    now: datetime


NodeBody = Callable[[SourcingState, NodeContext], Awaitable[SourcingUpdate]]
ApprovalBody = Callable[[ApprovalInput, NodeContext], Awaitable[SourcingUpdate]]


def stopped(state: Mapping[str, Any]) -> bool:
    return state.get("stop_reason") is not None


def no_new_offers(state: Mapping[str, Any]) -> bool:
    return not state.get("new_offer_ids")


def none_passed(state: Mapping[str, Any]) -> bool:
    return not state.get("candidates")


def empty_shortlist(state: Mapping[str, Any]) -> bool:
    return not state.get("opportunities")
