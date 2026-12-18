"""Ports (A7): async Protocols over domain types only (ARCH-02)."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol, runtime_checkable

from relay_sourcing.domain.models import (
    ActivationRecord,
    AlertChannel,
    AlertKind,
    AlertRecord,
    Allowance,
    ApprovalCard,
    ApprovalLogEntry,
    BreakerOutcome,
    BreakerState,
    CardRef,
    CardStatus,
    CardUpdate,
    Category,
    ClassicalEstimate,
    CommittedSpend,
    ComparablesResult,
    Completion,
    Confirmation,
    Decision,
    DecisionOutcome,
    DecisionRequest,
    DraftPO,
    DroppedOffer,
    Embeddings,
    EvalRun,
    FailureReason,
    FeedError,
    FeedListing,
    FeedPage,
    InsertResult,
    JoinedRow,
    KillState,
    KillSwitch,
    LearnRow,
    LedgerOutcome,
    M,
    ModelRole,
    ModelUsageRow,
    NodeExecution,
    NormalisedOffer,
    Offer,
    Opportunity,
    OpsReportRows,
    RealisedSale,
    RecordResult,
    RunOutcome,
    RunRecord,
    RunStatus,
    RunTotals,
    RunUsage,
    SaleCandidate,
    SkipReason,
    SoldHistoryMeta,
    SoldHistoryRow,
    SpecialistEstimate,
    StackerVersion,
    StackerWeights,
    StopReason,
    StoredOutcome,
    UsageTotals,
    Valuation,
    Window,
)


@runtime_checkable
class ChatModel(Protocol):
    async def complete_structured(
        self,
        schema: type[M],
        system: str,
        content: str,
        model_role: ModelRole,
        allowance: Allowance,
        *,
        max_tokens: int,
    ) -> Completion[M]: ...


@runtime_checkable
class Embedder(Protocol):
    async def embed(self, texts: Sequence[str], allowance: Allowance) -> Embeddings: ...


@runtime_checkable
class PriceSpecialist(Protocol):
    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> SpecialistEstimate: ...


@runtime_checkable
class Comparables(Protocol):
    async def search(
        self,
        offer: NormalisedOffer,
        k: int,
        allowance: Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> ComparablesResult: ...


@runtime_checkable
class ClassicalPricer(Protocol):
    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> ClassicalEstimate: ...


@runtime_checkable
class StackerStore(Protocol):
    async def current(self, category: Category) -> StackerWeights: ...

    async def save(self, version: StackerVersion) -> bool: ...

    async def list_versions(self) -> list[StackerVersion]: ...

    async def activate(
        self, version: str, actor: str, reason: str, now: datetime
    ) -> StackerVersion: ...


@runtime_checkable
class SoldHistoryStore(Protocol):
    async def write(self, rows: Sequence[SoldHistoryRow]) -> int: ...

    async def replace(self, rows: Sequence[SoldHistoryRow]) -> int: ...

    async def read(
        self, sold_from: datetime | None, sold_before: datetime | None
    ) -> list[SoldHistoryRow]: ...

    async def meta(self) -> SoldHistoryMeta: ...


@runtime_checkable
class FeedsClient(Protocol):
    async def list_items(self, source: str) -> FeedListing | FeedError: ...

    async def fetch_page(self, source: str, url: str) -> FeedPage | FeedError: ...

    async def read_pricelist(self, source: str) -> FeedListing | FeedError: ...


@runtime_checkable
class OfferStore(Protocol):
    async def seen(self, offer_id: str) -> str | None: ...

    async def record_offers(self, run_id: str, offers: Sequence[Offer], at: datetime) -> None: ...

    async def record_opportunity(self, opportunity: Opportunity, at: datetime) -> None: ...

    async def record_dropped(self, drops: Sequence[DroppedOffer]) -> None: ...


@runtime_checkable
class ValuationStore(Protocol):
    async def record_valuation(
        self, valuation: Valuation, run_id: str, valued_at: datetime
    ) -> None: ...


@runtime_checkable
class DecisionStore(Protocol):
    async def record_decision(self, decision: Decision) -> RecordResult: ...

    async def approval_for(self, offer_id: str) -> Decision | None: ...

    async def card(self, offer_id: str) -> ApprovalCard | None: ...

    async def cards(self, statuses: Sequence[CardStatus]) -> list[ApprovalCard]: ...

    async def pending(self) -> list[ApprovalCard]: ...

    async def approved_without_po(self) -> list[Decision]: ...

    async def log_event(self, entry: ApprovalLogEntry) -> None: ...

    async def approval_log(self, offer_id: str | None = None) -> list[ApprovalLogEntry]: ...

    async def committed_spend(self, category: Category, period: str) -> CommittedSpend: ...


@runtime_checkable
class OpsClient(Protocol):
    async def post_approval_card(self, opportunity: Opportunity) -> CardRef: ...

    async def update_card(
        self,
        offer_id: str,
        status: Literal["rejected", "expired", "po_refused"],
        code: str | None = None,
    ) -> CardUpdate: ...

    async def create_draft_po(self, offer_id: str) -> DraftPO: ...

    async def post_confirmation(self, offer_id: str) -> Confirmation: ...


@runtime_checkable
class Alerts(Protocol):
    async def alert(
        self,
        kind: AlertKind,
        key: str,
        run_id: str | None,
        source: str | None,
        detail: Mapping[str, object],
    ) -> bool: ...


@runtime_checkable
class OpsState(Protocol):
    async def kill_state(self, source: str) -> KillState: ...

    async def set_kill(
        self,
        scope: Literal["global", "source"],
        source: str | None,
        engaged: bool,
        set_by: str,
        reason: str | None,
        at: datetime,
    ) -> KillSwitch: ...

    async def list_kill_switches(self) -> list[KillSwitch]: ...

    async def get_breaker(self, source: str) -> BreakerState: ...

    async def list_breakers(self) -> list[BreakerState]: ...

    async def cas_breaker(self, source: str, expected_version: int, new: BreakerState) -> bool: ...

    async def record_breaker_outcome(
        self, run_id: str, source: str, outcome: BreakerOutcome, at: datetime
    ) -> bool: ...

    async def mark_run(
        self,
        run_id: str,
        status: RunStatus,
        *,
        at: datetime,
        source: str | None = None,
        stop_reason: StopReason | None = None,
        skip_reason: SkipReason | None = None,
        failure_reason: FailureReason | None = None,
        trial: bool = False,
        totals: RunTotals | None = None,
    ) -> bool: ...

    async def get_run(self, run_id: str) -> RunRecord | None: ...

    async def list_resumable(self) -> list[RunRecord]: ...

    async def bump_resume_attempts(self, run_id: str) -> int: ...

    def source_lease(self, source: str) -> AbstractAsyncContextManager[bool]: ...

    def run_lease(self, run_id: str) -> AbstractAsyncContextManager[bool]: ...

    async def record_node_execution(self, row: NodeExecution) -> None: ...

    async def record_model_usage(self, row: ModelUsageRow) -> bool: ...

    async def usage_totals(self, run_id: str) -> UsageTotals: ...

    async def record_alert(self, rec: AlertRecord) -> bool: ...

    async def mark_alert_delivered(self, key: str, channel: AlertChannel) -> None: ...

    async def report_rows(self, since: datetime, until: datetime) -> OpsReportRows: ...

    async def run_usage(self, window: Window) -> list[RunUsage]: ...


@runtime_checkable
class LearningStore(Protocol):
    async def record_run(self, learn_rows: Sequence[LearnRow], run_outcome: RunOutcome) -> None: ...

    async def stored_outcomes(self, offer_ids: Sequence[str]) -> dict[str, StoredOutcome]: ...

    async def sales_candidates(self) -> list[SaleCandidate]: ...

    async def insert_realised_sales(
        self, rows: Sequence[RealisedSale], batch_id: str, replace: bool
    ) -> InsertResult: ...

    async def next_batch_seq(self, day: date) -> int: ...

    async def realised_joined(self, window: Window) -> list[JoinedRow]: ...

    async def decision_rows(self, window: Window) -> list[LearnRow]: ...

    async def dropped(self, window: Window) -> list[DroppedOffer]: ...

    async def unapproved_gated_actions(self) -> int: ...

    async def append_activation(self, record: ActivationRecord) -> None: ...

    async def latest_activation(self) -> ActivationRecord | None: ...

    async def append_eval_run(self, row: EvalRun) -> None: ...

    async def offer_titles(self, offer_ids: Sequence[str]) -> dict[str, str]: ...


class SpanHandle(Protocol):
    def set(self, key: str, value: str | int | bool | Decimal) -> None: ...

    def outcome(self, value: LedgerOutcome) -> None: ...

    def error(self, type_name: str, reason_code: str) -> None: ...


@runtime_checkable
class Telemetry(Protocol):
    def span(
        self, node: str, run_id: str, *, source: str, step: int, attempt: int
    ) -> AbstractContextManager[SpanHandle]: ...

    def record_content(self, prompt: str | None, response: str | None) -> None: ...


DecisionPath = Callable[[DecisionRequest], Awaitable[DecisionOutcome]]
