"""Node deps and policies (A8.6, CROSS-PLAN R1). Ports and domain only; a leaf module.

Nodes, guard, build, bootstrap and tests import these dataclasses from here, never from
`graph.build` (build imports every node: a node importing build would be a cycle).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from relay_sourcing.domain.models import (
    Clock,
    CriticPolicy,
    GuardPolicy,
    MarginRiskPolicy,
    NormalisePolicy,
    RankPolicy,
    ScoutPolicy,
    TriggerPolicy,
    ValuePolicy,
)
from relay_sourcing.ports import (
    Alerts,
    ChatModel,
    ClassicalPricer,
    Comparables,
    DecisionStore,
    FeedsClient,
    LearningStore,
    OfferStore,
    OpsClient,
    OpsState,
    PriceSpecialist,
    StackerStore,
    Telemetry,
    ValuationStore,
)


@dataclass(frozen=True, slots=True)
class ScoutDeps:
    feeds: FeedsClient
    chat: ChatModel


@dataclass(frozen=True, slots=True)
class DedupDeps:
    offers: OfferStore


@dataclass(frozen=True, slots=True)
class NormaliseDeps:
    chat: ChatModel
    offers: OfferStore


@dataclass(frozen=True, slots=True)
class ValueDeps:
    comparables: Comparables
    specialist: PriceSpecialist
    classical: ClassicalPricer
    chat: ChatModel
    stackers: StackerStore
    valuations: ValuationStore
    offers: OfferStore


@dataclass(frozen=True, slots=True)
class MarginRiskDeps:
    offers: OfferStore
    decisions: DecisionStore


@dataclass(frozen=True, slots=True)
class CriticDeps:
    chat: ChatModel


@dataclass(frozen=True, slots=True)
class RankDeps:
    offers: OfferStore


@dataclass(frozen=True, slots=True)
class ApprovalDeps:
    ops: OpsClient
    decisions: DecisionStore


@dataclass(frozen=True, slots=True)
class LearnDeps:
    learning: LearningStore


@dataclass(frozen=True, slots=True)
class GuardDeps:
    ops_state: OpsState
    alerts: Alerts
    telemetry: Telemetry
    decisions: DecisionStore
    now: Clock
    sleep: Callable[[float], Awaitable[None]]
    jitter: Callable[[float], float] | None


@dataclass(frozen=True, slots=True)
class GraphDeps:
    scout: ScoutDeps
    dedup: DedupDeps
    normalise: NormaliseDeps
    value: ValueDeps
    margin_risk: MarginRiskDeps
    critic: CriticDeps
    rank: RankDeps
    approval: ApprovalDeps
    learn: LearnDeps
    guard: GuardDeps


@dataclass(frozen=True, slots=True)
class GraphPolicies:
    trigger: TriggerPolicy
    scout: ScoutPolicy
    normalise: NormalisePolicy
    value: ValuePolicy
    margin_risk: MarginRiskPolicy
    critic: CriticPolicy
    rank: RankPolicy
    guard: GuardPolicy
