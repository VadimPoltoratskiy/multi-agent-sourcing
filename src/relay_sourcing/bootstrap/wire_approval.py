"""wire_approval (P00 stub; owner P04): spy ops client, in-memory decisions, minimal demo path."""

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryDecisionStore, SpyOpsClient
from relay_sourcing.bootstrap.common import (
    ApprovalWiring,
    Runtime,
    WireContext,
    new_thread_lock,
    stub_decision_path,
)
from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.ports import DecisionPath

P00_STUB = True


async def provide(ctx: WireContext) -> ApprovalWiring:
    backing = ctx.backing or InMemoryBacking()
    decisions = InMemoryDecisionStore(backing)
    ops = SpyOpsClient(backing, now=ctx.now, ttl_hours=ctx.policy.approval_ttl_h)
    lock = new_thread_lock()

    def decision_path(runtime: Runtime) -> DecisionPath:
        return stub_decision_path(runtime, decisions, lock)

    return ApprovalWiring(
        approval=ApprovalDeps(ops=ops, decisions=decisions),
        decisions=decisions,
        thread_lock=lock,
        decision_path=decision_path,
    )
