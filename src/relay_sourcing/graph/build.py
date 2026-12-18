"""Fixed graph builder (A8.5, A8.6). ARCH-08: routing is deterministic; no model picks an edge.

No LangGraph RetryPolicy or TimeoutPolicy: the guard owns retries and timeouts (CROSS-PLAN P7).
"""

from collections.abc import Callable, Mapping
from typing import Any, cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from relay_sourcing.domain.models import NodeName, UsageTotals
from relay_sourcing.graph import guard
from relay_sourcing.graph.deps import GraphDeps, GraphPolicies
from relay_sourcing.graph.nodes.approval import make_approval
from relay_sourcing.graph.nodes.critic import make_critic
from relay_sourcing.graph.nodes.dedup import make_dedup
from relay_sourcing.graph.nodes.learn import make_learn
from relay_sourcing.graph.nodes.margin_risk import make_margin_risk
from relay_sourcing.graph.nodes.normalise import make_normalise
from relay_sourcing.graph.nodes.rank import make_rank
from relay_sourcing.graph.nodes.scout import make_scout
from relay_sourcing.graph.nodes.trigger import make_trigger
from relay_sourcing.graph.nodes.value import make_value
from relay_sourcing.graph.state import (
    ApprovalInput,
    NodeBody,
    SourcingState,
    empty_shortlist,
    no_new_offers,
    none_passed,
    stopped,
)

AnyBody = Callable[..., Any]


def route_trigger(state: SourcingState) -> str:
    return END if stopped(state) else "scout"


def route_scout(state: SourcingState) -> str:
    return END if stopped(state) else "dedup"


def route_dedup(state: SourcingState) -> str:
    if stopped(state):
        return END
    return "learn" if no_new_offers(state) else "normalise"


def route_normalise(state: SourcingState) -> str:
    return END if stopped(state) else "value"


def route_value(state: SourcingState) -> str:
    return END if stopped(state) else "margin_risk"


def route_margin_risk(state: SourcingState) -> str:
    if stopped(state):
        return END
    return "learn" if none_passed(state) else "critic"


def route_critic(state: SourcingState) -> str:
    return END if stopped(state) else "rank"


def route_rank(state: SourcingState) -> str | list[Send]:
    if stopped(state):
        return END
    if empty_shortlist(state):
        return "learn"
    budget = state.get("budget")
    assert budget is not None  # noqa: S101 - the trigger always writes the budget
    usage = state.get("usage") or UsageTotals()
    steps = state.get("steps", 0)
    return [
        Send(
            "approval",
            ApprovalInput(
                run_id=state["run_id"],
                source=state["source"],
                offer_id=opportunity.offer.offer_id,
                opportunity=opportunity,
                budget=budget,
                usage=usage,
                steps=steps,
            ),
        )
        for opportunity in state.get("opportunities", [])
    ]


def route_approval(state: SourcingState) -> str:
    return END if stopped(state) else "learn"


def build_graph(
    deps: GraphDeps,
    policies: GraphPolicies,
    *,
    checkpointer: BaseCheckpointSaver[Any],
    bodies: Mapping[NodeName, AnyBody] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    overrides: Mapping[NodeName, AnyBody] = bodies or {}
    defaults: dict[NodeName, AnyBody] = {
        "trigger": make_trigger(policies.trigger),
        "scout": make_scout(deps.scout, policies.scout),
        "dedup": make_dedup(deps.dedup),
        "normalise": make_normalise(deps.normalise, policies.normalise),
        "value": make_value(deps.value, policies.value),
        "margin_risk": make_margin_risk(deps.margin_risk, policies.margin_risk),
        "critic": make_critic(deps.critic, policies.critic),
        "rank": make_rank(deps.rank, policies.rank),
        "approval": make_approval(deps.approval),
        "learn": make_learn(deps.learn),
    }
    builder: StateGraph[Any, Any, Any, Any] = StateGraph(SourcingState)
    for name, default in defaults.items():
        body: NodeBody = overrides.get(name) or default
        builder.add_node(name, cast(Any, guard.wrap(name, body, deps.guard, policies.guard)))
    builder.add_edge(START, "trigger")
    builder.add_conditional_edges("trigger", route_trigger, ["scout", END])
    builder.add_conditional_edges("scout", route_scout, ["dedup", END])
    builder.add_conditional_edges("dedup", route_dedup, ["normalise", "learn", END])
    builder.add_conditional_edges("normalise", route_normalise, ["value", END])
    builder.add_conditional_edges("value", route_value, ["margin_risk", END])
    builder.add_conditional_edges("margin_risk", route_margin_risk, ["critic", "learn", END])
    builder.add_conditional_edges("critic", route_critic, ["rank", END])
    builder.add_conditional_edges("rank", route_rank, ["approval", "learn", END])
    builder.add_conditional_edges("approval", route_approval, ["learn", END])
    builder.add_edge("learn", END)
    return builder.compile(checkpointer=checkpointer)


def run_config(run_id: str, *, recursion_limit: int) -> dict[str, Any]:
    return {"configurable": {"thread_id": run_id}, "recursion_limit": recursion_limit}


def default_recursion_limit(max_steps: int) -> int:
    return max_steps + 20


def pending_interrupts(snapshot: Any) -> dict[str, str]:
    """`offer_id -> interrupt id` for every pending interrupt of a state snapshot."""
    pending: dict[str, str] = {}
    for item in snapshot.interrupts:
        value = item.value
        if isinstance(value, dict) and isinstance(value.get("offer_id"), str):
            pending[value["offer_id"]] = item.id
    return pending


async def run_graph(
    graph: CompiledStateGraph[Any, Any, Any, Any], input_: Any, config: Mapping[str, Any]
) -> Any:
    """The one invocation helper: durable sync checkpoints and the v2 output shape."""
    return await graph.ainvoke(input_, cast(Any, dict(config)), durability="sync", version="v2")
