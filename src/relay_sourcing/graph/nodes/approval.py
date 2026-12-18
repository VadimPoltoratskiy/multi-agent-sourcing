"""approval node: one interrupt per opportunity (ADR-014, SPEC-04).

On every execution the branch restarts from its first line (also when a sibling resumes), so the
only work before `interrupt()` is the idempotent `post_approval_card`. The interrupt payload is
the `offer_id` and nothing else; the resume value is only checked against it. The action, quantity
and reason come from the stored decision (S04-AC-3), and routing reads the stored enum only.
"""

import logging

from langgraph.types import interrupt

from relay_sourcing.domain.models import (
    GUARD_RETRYABLE,
    ApprovalLogEntry,
    UsageTotals,
)
from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.graph.nodes.act import act_on_decision
from relay_sourcing.graph.state import ApprovalBody, ApprovalInput, NodeContext, SourcingUpdate

__all__ = ["ApprovalActFailed", "make_approval"]

_log = logging.getLogger(__name__)
ACTOR = "graph:approval"


class ApprovalActFailed(RuntimeError):
    """A retryable error raised after the interrupt was answered.

    It is deliberately not a `TransientError`, `TimeoutError`, `ConnectionError` or
    `ModelTimeout`, so no guard retry re-enters the body in the same task (a second `interrupt()`
    call would misbehave); the sweep re-run (`resume.sweep`) finishes the branch instead.
    """

    def __init__(self, code: str) -> None:
        self.code = code[:64]
        super().__init__(f"approval act failed: {self.code}")


def _code_of(exc: BaseException) -> str:
    reason = getattr(exc, "reason_code", None)
    return reason if isinstance(reason, str) and reason else type(exc).__name__


def make_approval(deps: ApprovalDeps) -> ApprovalBody:
    async def approval(inp: ApprovalInput, ctx: NodeContext) -> SourcingUpdate:
        offer_id = inp["offer_id"]
        opportunity = inp["opportunity"]
        await deps.ops.post_approval_card(opportunity)
        value = interrupt({"offer_id": offer_id})
        try:
            return await _after_resume(deps, inp, ctx, value)
        except GUARD_RETRYABLE as exc:
            raise ApprovalActFailed(_code_of(exc)) from exc

    return approval


async def _after_resume(
    deps: ApprovalDeps, inp: ApprovalInput, ctx: NodeContext, value: object
) -> SourcingUpdate:
    offer_id = inp["offer_id"]
    if value != offer_id:
        await _anomaly(deps, ctx, offer_id, "offer_mismatch")
        return {"usage": UsageTotals.of(())}
    decision = await deps.decisions.approval_for(offer_id)
    if decision is None:
        await _anomaly(deps, ctx, offer_id, "no_decision")
        return {"usage": UsageTotals.of(())}
    return await act_on_decision(deps, decision, inp["opportunity"], ctx.now)


async def _anomaly(deps: ApprovalDeps, ctx: NodeContext, offer_id: str, code: str) -> None:
    _log.warning("approval resume anomaly offer_id=%s code=%s", offer_id, code)
    await deps.decisions.log_event(
        ApprovalLogEntry(
            at=ctx.now, offer_id=offer_id, event="resume_anomaly", actor=ACTOR, code=code
        )
    )
