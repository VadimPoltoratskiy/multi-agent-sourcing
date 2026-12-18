"""The single decision path and the single resume path (BLUEPRINT 5.4, SPEC-04).

Every decision (Slack, `relay decide`, the expiry sweep, the demo auto-approval) goes through
`make_decision_path`; every resume (a recorded decision, a reconciled branch, an errored-branch
re-run) goes through the one `graph.ainvoke` call sites in this module, inside the per-thread
lock. Checks run in the spec's flowchart order and fail closed at the first failure; refusals
record nothing. Only the first decision per `offer_id` is kept (the store's primary key is the
guard); only its winner resumes the branch.
"""

import logging
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from langgraph.types import Command
from pydantic import ValidationError

from relay_sourcing.domain.approval import (
    BuyerRegistry,
    Limits,
    check_bounds,
    expired_reason,
    outcome_message,
    stamp,
)
from relay_sourcing.domain.models import (
    SYSTEM_DEMO,
    SYSTEM_EXPIRY,
    ApprovalCard,
    ApprovalLogEntry,
    Buyer,
    CardStatus,
    Clock,
    Decision,
    DecisionOutcome,
    DecisionOutcomeKind,
    DecisionRequest,
    RefusalCode,
    StoreUnavailable,
    Via,
)
from relay_sourcing.graph.build import pending_interrupts, run_graph
from relay_sourcing.ports import DecisionPath, DecisionStore, OpsState

if TYPE_CHECKING:
    from relay_sourcing.bootstrap.common import ApprovalWiring, Runtime

_log = logging.getLogger(__name__)
_OFFER_ID = re.compile(r"^[0-9a-f]{64}$")
_BUYER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_SLACK_ID = re.compile(r"^[A-Za-z0-9]{1,32}$")
_STOPPED = ("stopped", "failed")
_NON_PENDING: tuple[CardStatus, ...] = (
    "decided",
    "po_created",
    "confirmed",
    "po_refused",
    "rejected",
    "expired",
)
RESUME_ACTOR = "resume-path"

ThreadLock = Callable[[str], AbstractAsyncContextManager[None]]


@dataclass(frozen=True)
class ResumeRuntime:
    """Everything the decision and resume paths read; built per process from the `Runtime`."""

    graph: Any
    run_config: Callable[[str], dict[str, Any]]
    decisions: DecisionStore
    ops_state: OpsState
    buyers: BuyerRegistry
    thread_lock: ThreadLock
    now: Clock
    providers_are_fake: bool
    slack_mode: str
    resume_max_attempts: int

    @classmethod
    def from_runtime(
        cls, runtime: "Runtime", wiring: "ApprovalWiring", buyers: BuyerRegistry
    ) -> "ResumeRuntime":
        policy = runtime.policy
        return cls(
            graph=runtime.graph,
            run_config=runtime.run_config,
            decisions=wiring.decisions,
            ops_state=runtime.ops_state,
            buyers=buyers,
            thread_lock=wiring.thread_lock,
            now=runtime.now,
            providers_are_fake=policy.model_provider == "fake"
            and policy.specialist_provider == "fake",
            slack_mode=policy.slack_mode,
            resume_max_attempts=policy.resume_max_attempts,
        )


# ---------------------------------------------------------------------------
# Logging helpers (the approval log never holds a payload, only closed codes and ids)
# ---------------------------------------------------------------------------


async def _log_event(
    rt: ResumeRuntime,
    offer_id: str,
    event: Any,
    *,
    actor: str,
    via: Via | None = None,
    code: str | None = None,
    os_user: str | None = None,
) -> None:
    try:
        await rt.decisions.log_event(
            ApprovalLogEntry(
                at=rt.now(),
                offer_id=offer_id,
                event=event,
                actor=actor[:80],
                via=via,
                code=code,
                os_user=os_user[:64] if os_user else None,
            )
        )
    except StoreUnavailable:
        _log.warning("approval log write failed event=%s offer_id=%s", event, offer_id)


def _actor_label(request: DecisionRequest) -> str:
    if request.via == "slack":
        team = request.slack_team_id or ""
        user = request.slack_user_id or ""
        if _SLACK_ID.fullmatch(team) and _SLACK_ID.fullmatch(user):
            return f"slack:{team}:{user}"
        return "slack:unverified"
    if request.buyer_id is not None and _BUYER_ID.fullmatch(request.buyer_id):
        return request.buyer_id
    return f"{request.via}:invalid"


# ---------------------------------------------------------------------------
# The decision path
# ---------------------------------------------------------------------------


def _outcome(
    kind: DecisionOutcomeKind,
    *,
    refusal: RefusalCode | None = None,
    decision: Decision | None = None,
    card: ApprovalCard | None = None,
    limits: Limits | None = None,
) -> DecisionOutcome:
    return DecisionOutcome(
        outcome=kind,
        refusal=refusal,
        decision=decision,
        message=outcome_message(kind, refusal, decision, card=card, limits=limits),
    )


def make_decision_path(rt: ResumeRuntime) -> DecisionPath:
    async def path(request: DecisionRequest) -> DecisionOutcome:
        return await _decide(rt, request)

    return path


async def decide(rt: ResumeRuntime, request: DecisionRequest) -> DecisionOutcome:
    """The public name `bootstrap` callers use: the same function chain as the path."""
    return await make_decision_path(rt)(request)


async def _refuse(
    rt: ResumeRuntime,
    request: DecisionRequest,
    code: RefusalCode,
    card: ApprovalCard | None = None,
    limits: Limits | None = None,
) -> DecisionOutcome:
    if _OFFER_ID.fullmatch(request.offer_id):
        await _log_event(
            rt,
            request.offer_id,
            "decision_refused",
            actor=_actor_label(request),
            via=request.via,
            code=code,
            os_user=request.os_user,
        )
    return _outcome("refused", refusal=code, card=card, limits=limits)


def _resolve_actor(
    rt: ResumeRuntime, request: DecisionRequest
) -> tuple[Literal["ok"], Buyer | None, str] | tuple[Literal["refused"], RefusalCode]:
    """`("ok", buyer-or-None, buyer_id)` for a verified actor, else the refusal code."""
    via = request.via
    if via == "demo":
        if not rt.providers_are_fake or request.buyer_id != SYSTEM_DEMO:
            return ("refused", "demo_not_allowed")
        return ("ok", None, SYSTEM_DEMO)
    if via == "system":
        if request.buyer_id != SYSTEM_EXPIRY or request.action != "expired":
            return ("refused", "unknown_buyer")
        return ("ok", None, SYSTEM_EXPIRY)
    if request.action == "expired":
        return ("refused", "mode")  # only the expiry sweep records `expired`
    if via == "console":
        if rt.slack_mode != "console":
            return ("refused", "mode")
        buyer = rt.buyers.by_id(request.buyer_id) if request.buyer_id else None
    else:
        team, user = request.slack_team_id, request.slack_user_id
        buyer = rt.buyers.by_slack(team, user) if team and user else None
    if buyer is None:
        return ("refused", "unknown_buyer")
    return ("ok", buyer, buyer.buyer_id)


async def _decide(rt: ResumeRuntime, request: DecisionRequest) -> DecisionOutcome:
    if not _OFFER_ID.fullmatch(request.offer_id):
        return _outcome("refused", refusal="no_pending_card")
    resolved = _resolve_actor(rt, request)
    if resolved[0] == "refused":
        return await _refuse(rt, request, resolved[1])
    _, buyer, buyer_id = resolved
    try:
        card = await rt.decisions.card(request.offer_id)
        if card is None:
            return await _refuse(rt, request, "no_pending_card")
        if buyer is not None and card.category not in buyer.categories:
            return await _refuse(rt, request, "category", card)
        if card.status != "pending":
            stored = await rt.decisions.approval_for(request.offer_id)
            if stored is None:
                return await _refuse(rt, request, "no_pending_card", card)
            return await _duplicate(rt, request, stored, card)
        now = rt.now()
        if request.via == "system":
            if now < card.effective_expires_at:
                return await _refuse(rt, request, "no_pending_card", card)
        elif now >= card.effective_expires_at:
            return await _refuse(rt, request, "expired", card)
        max_po = buyer.max_po if buyer is not None else None
        bounds = check_bounds(request.action, request.quantity, request.reason, card, max_po)
        limits = Limits(po_value=bounds.value, max_po=max_po)
        if bounds.refusal is not None:
            return await _refuse(rt, request, bounds.refusal, card, limits)
        try:
            decision = Decision(
                offer_id=request.offer_id,
                buyer_id=buyer_id,
                action=request.action,
                quantity=bounds.quantity,
                reason=bounds.reason,
                decided_at=now,
                via=request.via,
            )
        except ValidationError:
            return await _refuse(rt, request, "reason", card, limits)
        recorded = await rt.decisions.record_decision(decision)
    except StoreUnavailable:
        return _outcome("store_unavailable")
    if not recorded.first:
        return await _duplicate(rt, request, recorded.stored, card)
    await _log_event(
        rt,
        decision.offer_id,
        "decision_recorded",
        actor=buyer_id,
        via=decision.via,
        os_user=request.os_user,
    )
    return await _after_record(rt, decision, card)


async def _duplicate(
    rt: ResumeRuntime, request: DecisionRequest, stored: Decision, card: ApprovalCard
) -> DecisionOutcome:
    await _log_event(
        rt,
        request.offer_id,
        "decision_duplicate",
        actor=_actor_label(request),
        via=request.via,
        os_user=request.os_user,
    )
    return _outcome("already_decided", decision=stored, card=card)


async def _after_record(
    rt: ResumeRuntime, decision: Decision, card: ApprovalCard
) -> DecisionOutcome:
    try:
        run = await rt.ops_state.get_run(card.run_id)
        if run is not None and run.status in _STOPPED:
            return _outcome("recorded_run_stopped", decision=decision, card=card)
        await resume_offer(card.offer_id, rt)
    except Exception as exc:
        _log.warning(
            "decision recorded, resume failed offer_id=%s error_type=%s",
            decision.offer_id,
            type(exc).__name__,
        )
        return _outcome("recorded_resume_pending", decision=decision, card=card)
    return _outcome("recorded", decision=decision, card=card)


# ---------------------------------------------------------------------------
# The resume path
# ---------------------------------------------------------------------------


def errored_tasks(snapshot: Any) -> list[Any]:
    """Tasks that failed and have not produced a result since (`error` set, `result` unset)."""
    return [t for t in snapshot.tasks if t.error is not None and t.result is None]


def task_offer_id(task: Any) -> str | None:
    for item in task.interrupts:
        value = item.value
        if isinstance(value, dict) and isinstance(value.get("offer_id"), str):
            return str(value["offer_id"])
    return None


async def _complete_if_done(rt: ResumeRuntime, run_id: str, config: dict[str, Any]) -> bool:
    """Mark the run `completed` when nothing is pending, nothing is next and nothing stopped it."""
    snapshot = await rt.graph.aget_state(config)
    if pending_interrupts(snapshot) or snapshot.next or errored_tasks(snapshot):
        return False
    if (snapshot.values or {}).get("stop_reason") is not None:
        return False
    return bool(await rt.ops_state.mark_run(run_id, "completed", at=rt.now()))


async def resume_offer(offer_id: str, rt: ResumeRuntime) -> Literal["resumed", "noop"]:
    """Resume the branch of `offer_id` by its interrupt id, under the thread lock (S04-AC-10)."""
    card = await rt.decisions.card(offer_id)
    if card is None:
        raise LookupError("no card for offer")
    config = rt.run_config(card.thread_id)  # the thread comes from the stored card only
    async with rt.thread_lock(card.thread_id):
        snapshot = await rt.graph.aget_state(config)
        interrupt_id = pending_interrupts(snapshot).get(offer_id)
        if interrupt_id is None:
            await _log_event(rt, offer_id, "resume_noop", actor=RESUME_ACTOR)
            return "noop"
        await run_graph(rt.graph, Command(resume={interrupt_id: offer_id}), config)
        await _log_event(rt, offer_id, "resumed", actor=RESUME_ACTOR)
        await _complete_if_done(rt, card.run_id, config)
    return "resumed"


# ---------------------------------------------------------------------------
# The sweep: expiry, reconciliation, errored-branch re-run (S04-AC-26/27/39, R2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Orphan:
    offer_id: str
    buyer_id: str
    action: str
    decided_at: datetime
    stop_reason: str | None
    reason: str

    def line(self) -> str:
        return (
            f"orphaned offer={self.offer_id[:12]} buyer={self.buyer_id} action={self.action} "
            f"decided_at={stamp(self.decided_at)} stop_reason={self.stop_reason or '-'} "
            f"reason={self.reason}"
        )


@dataclass
class SweepReport:
    expired: list[str] = field(default_factory=list)
    reconciled: list[str] = field(default_factory=list)
    reruns: list[tuple[str | None, str]] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    orphaned: list[Orphan] = field(default_factory=list)


SweepMode = Literal["run", "dry_run", "report"]


async def _is_run_stopped(rt: ResumeRuntime, run_id: str) -> tuple[bool, str | None]:
    run = await rt.ops_state.get_run(run_id)
    if run is not None and run.status in _STOPPED:
        return True, run.stop_reason
    return False, None


async def sweep(rt: ResumeRuntime, mode: SweepMode) -> SweepReport:
    report = SweepReport()
    path = make_decision_path(rt)
    now = rt.now()
    if mode != "report":
        await _expire_due(rt, path, mode, now, report)
        await _reconcile_decided(rt, mode, report)
        await _rerun_errored(rt, mode, report)
    await _collect_orphans(rt, mode, report)
    return report


async def _expire_due(
    rt: ResumeRuntime, path: DecisionPath, mode: SweepMode, now: datetime, report: SweepReport
) -> None:
    for card in await rt.decisions.pending():
        if now < card.effective_expires_at:
            continue
        if mode == "dry_run":
            report.expired.append(card.offer_id)
            continue
        outcome = await path(
            DecisionRequest(
                offer_id=card.offer_id,
                action="expired",
                via="system",
                buyer_id=SYSTEM_EXPIRY,
                reason=expired_reason(card.effective_expires_at),
            )
        )
        if outcome.outcome in ("recorded", "recorded_run_stopped", "recorded_resume_pending"):
            report.expired.append(card.offer_id)


async def _reconcile_decided(rt: ResumeRuntime, mode: SweepMode, report: SweepReport) -> None:
    for card in await rt.decisions.cards(["decided"]):
        stopped, _ = await _is_run_stopped(rt, card.run_id)
        if stopped:
            continue
        snapshot = await rt.graph.aget_state(rt.run_config(card.thread_id))
        if card.offer_id not in pending_interrupts(snapshot):
            continue
        if card.offer_id in {task_offer_id(t) for t in errored_tasks(snapshot)}:
            continue  # an errored branch is finished by the bounded re-run below
        if mode == "dry_run":
            report.reconciled.append(card.offer_id)
            continue
        try:
            result = await resume_offer(card.offer_id, rt)
        except Exception as exc:
            _log.warning(
                "reconcile failed offer_id=%s error_type=%s", card.offer_id, type(exc).__name__
            )
            continue
        if result == "resumed":
            report.reconciled.append(card.offer_id)


async def _rerun_errored(rt: ResumeRuntime, mode: SweepMode, report: SweepReport) -> None:
    run_ids = sorted({c.run_id for c in await rt.decisions.cards(list(_NON_PENDING))})
    for run_id in run_ids:
        run = await rt.ops_state.get_run(run_id)
        if run is None or run.status != "awaiting_approval":
            continue
        config = rt.run_config(run_id)
        async with rt.thread_lock(run_id):
            snapshot = await rt.graph.aget_state(config)
            errored = errored_tasks(snapshot)
            if not errored:
                continue
            offer_id = next((o for o in map(task_offer_id, errored) if o), None)
            if mode == "dry_run":
                report.reruns.append((offer_id, run_id))
                continue
            kill = await rt.ops_state.kill_state(run.source)
            if kill.global_on or kill.source_on:
                report.blocked.append(run_id)
                continue
            attempts = await rt.ops_state.bump_resume_attempts(run_id)
            if attempts > rt.resume_max_attempts:
                if offer_id is not None and attempts == rt.resume_max_attempts + 1:
                    await _log_event(rt, offer_id, "resume_anomaly", actor=RESUME_ACTOR,
                                     code="resume_exhausted")  # fmt: skip
                _log.warning("resume attempts exhausted run_id=%s", run_id)
                continue
            report.reruns.append((offer_id, run_id))
            try:
                await run_graph(rt.graph, None, config)
            except Exception as exc:
                _log.warning("re-run failed run_id=%s error_type=%s", run_id, type(exc).__name__)
            if offer_id is not None:
                await _log_event(rt, offer_id, "resumed", actor=RESUME_ACTOR, code="rerun")
            await _complete_if_done(rt, run_id, config)
            after = await rt.graph.aget_state(config)
            if not errored_tasks(after):
                report.reconciled.append(offer_id or run_id)


async def _collect_orphans(rt: ResumeRuntime, mode: SweepMode, report: SweepReport) -> None:
    """Approve/edit decisions that will not produce a PO or confirmation without an operator."""
    found: dict[str, Orphan] = {}

    def add(decision: Decision, stop_reason: str | None, reason: str) -> None:
        found[decision.offer_id] = Orphan(
            offer_id=decision.offer_id,
            buyer_id=decision.buyer_id,
            action=decision.action,
            decided_at=decision.decided_at,
            stop_reason=stop_reason,
            reason=reason,
        )

    for decision in await rt.decisions.approved_without_po():
        card = await rt.decisions.card(decision.offer_id)
        if card is None:
            continue
        stopped, stop_reason = await _is_run_stopped(rt, card.run_id)
        snapshot = await rt.graph.aget_state(rt.run_config(card.thread_id))
        if stopped:
            add(decision, stop_reason, "run_stopped")
        elif decision.offer_id not in pending_interrupts(snapshot):
            add(decision, None, "no_interrupt")
    # Errored branches whose re-run budget is spent (the PO may exist; the branch cannot finish).
    for run_id in sorted({c.run_id for c in await rt.decisions.cards(list(_NON_PENDING))}):
        run = await rt.ops_state.get_run(run_id)
        if run is None or run.status != "awaiting_approval":
            continue
        if run.resume_attempts < rt.resume_max_attempts:
            continue
        snapshot = await rt.graph.aget_state(rt.run_config(run_id))
        for task in errored_tasks(snapshot):
            offer_id = task_offer_id(task)
            stored = await rt.decisions.approval_for(offer_id) if offer_id else None
            if stored is not None and stored.action in ("approve", "edit"):
                add(stored, run.stop_reason, "rerun_exhausted")
    report.orphaned.extend(found.values())
    _ = mode
