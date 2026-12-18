"""Guard stub (P05 replaces the body). Wraps a node body into a LangGraph callable.

P00 behaviour: attempt 1, an allowance from the budget minus consumed usage, no retry, no
timeout. Any exception other than `GraphBubbleUp` leaves as `NodeAttemptsExhausted`.
"""

import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

from langgraph.errors import GraphBubbleUp

from relay_sourcing.domain.models import (
    Allowance,
    GuardPolicy,
    NodeAttemptsExhausted,
    NodeName,
    UsageTotals,
)
from relay_sourcing.graph.deps import GuardDeps
from relay_sourcing.graph.state import NodeContext, SourcingUpdate

P00_STUB = True

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _error_type(exc: BaseException) -> str:
    name = type(exc).__name__
    return name if _NAME.match(name) else "Exception"


def _allowance(node: NodeName, state: dict[str, Any]) -> Allowance:
    budget = state.get("budget")
    usage = state.get("usage") or UsageTotals()
    run_id = state["run_id"]
    if budget is None:
        return Allowance(
            run_id=run_id, node=node, remaining_tokens=0, remaining_cost_usd=Decimal(0)
        )
    used = usage.input_tokens + usage.output_tokens
    return Allowance(
        run_id=run_id,
        node=node,
        remaining_tokens=max(0, budget.max_tokens - used),
        remaining_cost_usd=max(Decimal(0), budget.max_cost_usd - usage.cost_usd),
    )


def wrap(
    node: NodeName,
    body: Callable[[Any, NodeContext], Awaitable[SourcingUpdate]],
    deps: GuardDeps,
    policy: GuardPolicy,
) -> Callable[[Any], Awaitable[SourcingUpdate]]:
    async def guarded(state: Any) -> SourcingUpdate:
        ctx = NodeContext(
            run_id=state["run_id"],
            source=state["source"],
            node=node,
            attempt=1,
            allowance=_allowance(node, state),
            now=deps.now(),
        )
        try:
            return await body(state, ctx)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            raise NodeAttemptsExhausted(node, _error_type(exc)) from exc

    guarded.__name__ = f"guarded_{node}"
    return guarded
