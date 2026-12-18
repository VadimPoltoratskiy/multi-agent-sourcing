"""trigger node (SPEC-05): the run's budget from the global limits and the source's overrides.

It needs no store, no ops client, no feeds client and no model (SEC-Q1, SEC-Q2). `started_at` is
the timestamp of the run id, so the budget is fixed at trigger time and byte-identical after a
resume (S05-AC-12).
"""

from relay_sourcing.domain.budget import make_budget, resolve_limits
from relay_sourcing.domain.ids import parse_run_id
from relay_sourcing.domain.models import TriggerPolicy
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate


def make_trigger(policy: TriggerPolicy) -> NodeBody:
    async def trigger(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        if state.get("budget") is not None:
            return {}
        _, started_at = parse_run_id(ctx.run_id)
        limits = resolve_limits(policy.global_limits, policy.sources[ctx.source])
        return {"budget": make_budget(limits, started_at)}

    return trigger
