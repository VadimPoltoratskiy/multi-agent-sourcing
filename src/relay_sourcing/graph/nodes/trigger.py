"""trigger node (P00 stub body; owner P05): budget from the global limits and source overrides."""

from datetime import timedelta

from relay_sourcing.domain.models import Budget, TriggerPolicy
from relay_sourcing.graph.state import NodeBody, NodeContext, SourcingState, SourcingUpdate

P00_STUB = True


def make_trigger(policy: TriggerPolicy) -> NodeBody:
    async def trigger(state: SourcingState, ctx: NodeContext) -> SourcingUpdate:
        if state.get("budget") is not None:
            return {}
        limits = policy.global_limits
        config = policy.sources[state["source"]]
        override = config.budget

        def tighter(global_value: int, local: int | None) -> int:
            return min(global_value, local) if local is not None else global_value

        max_cost = limits.max_cost_usd
        if override.max_cost_usd is not None:
            max_cost = min(max_cost, override.max_cost_usd)
        deadline_s = tighter(limits.deadline_s, override.deadline_s)
        budget = Budget(
            max_tokens=tighter(limits.max_tokens, override.max_tokens),
            max_cost_usd=max_cost,
            max_steps=tighter(limits.max_steps, override.max_steps),
            started_at=ctx.now,
            deadline_at=ctx.now + timedelta(seconds=deadline_s),
            max_items_per_run=tighter(limits.max_items_per_run, config.max_items_per_run),
            max_fetches_per_run=tighter(limits.max_fetches_per_run, config.max_fetches_per_run),
        )
        return {"budget": budget}

    return trigger
