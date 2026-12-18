"""S00-AC-19: checkpoint serde round trip through AsyncPostgresSaver, strict msgpack, no pickle."""

import json
from pathlib import Path
from typing import Annotated, Any, TypedDict

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from relay_sourcing.adapters.postgres.checkpointer import make_serde, open_checkpointer
from relay_sourcing.domain import models as m
from relay_sourcing.graph.state import SourcingState

pytestmark = pytest.mark.integration

EXAMPLES = Path(__file__).resolve().parents[1] / "unit" / "foundation" / "spec_examples"


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((EXAMPLES / f"{name}.json").read_text())["data"]
    return data


def _populated_state() -> dict[str, Any]:
    opportunity = m.Opportunity.model_validate(_load("opportunity"))
    offer_id = opportunity.offer.offer_id
    drop = m.DroppedOffer.model_validate(_load("dropped_offer_margin_risk"))
    return {
        "run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
        "source": "feed:demo-deals",
        "budget": m.Budget.model_validate(_load("budget")),
        "offers": [opportunity.offer],
        "new_offer_ids": [offer_id],
        "normalised": {offer_id: m.NormalisedOffer.model_validate(_load("normalised_offer"))},
        "valuations": {offer_id: opportunity.valuation},
        "margins": {offer_id: opportunity.margin},
        "risks": {offer_id: opportunity.risk},
        "candidates": [offer_id],
        "verdicts": {offer_id: opportunity.critic},
        "opportunities": [opportunity],
        "dropped": [drop],
        "decisions": {offer_id: m.Decision.model_validate(_load("decision_approve"))},
        "usage": m.UsageTotals(input_tokens=5, output_tokens=6, models={"fake/small": 2}),
        "steps": 3,
        "stop_reason": "budget_cost",
    }


def _state_type_instances() -> list[Any]:
    opportunity = m.Opportunity.model_validate(_load("opportunity"))
    drop = m.DroppedOffer.model_validate(_load("dropped_offer_margin_risk"))
    by_type: dict[type, Any] = {
        m.Budget: m.Budget.model_validate(_load("budget")),
        m.Usage: m.Usage.model_validate(_load("usage")),
        m.UsageTotals: m.UsageTotals(input_tokens=1, models={"a": 1}),
        m.Offer: opportunity.offer,
        m.NormalisedOffer: m.NormalisedOffer.model_validate(_load("normalised_offer")),
        m.Comparable: opportunity.valuation.comparables[0],
        m.Valuation: opportunity.valuation,
        m.MarginBreakdown: opportunity.margin,
        m.RiskCheck: opportunity.risk.checks[0],
        m.RiskReport: opportunity.risk,
        m.FlagEvidence: opportunity.critic.flags[0],
        m.CriticVerdict: opportunity.critic,
        m.Opportunity: opportunity,
        m.FailedRule: drop.failed[0],  # type: ignore[index]
        m.DroppedOffer: drop,
        m.Decision: m.Decision.model_validate(_load("decision_reject")),
    }
    assert set(by_type) == set(m.STATE_TYPES)  # every state type has an instance here
    return [by_type[t] for t in m.STATE_TYPES]


def _replace(_: list[Any], new: list[Any]) -> list[Any]:
    return new


class _Items(TypedDict, total=False):
    items: Annotated[list[Any], _replace]


async def test_s00_ac19_state_types_round_trip_postgres(pg_db: str) -> None:
    instances = _state_type_instances()
    full = _populated_state()

    async def put_items(state: _Items) -> _Items:
        return {"items": instances}

    async def put_state(state: SourcingState) -> dict[str, Any]:
        return {k: v for k, v in full.items() if k not in ("run_id", "source")}

    items_graph = StateGraph(_Items)
    items_graph.add_node("put", put_items)
    items_graph.add_edge(START, "put")
    items_graph.add_edge("put", END)
    state_graph = StateGraph(SourcingState)
    state_graph.add_node("put", put_state)
    state_graph.add_edge(START, "put")
    state_graph.add_edge("put", END)
    config_a = {"configurable": {"thread_id": "serde-items"}}
    config_b = {"configurable": {"thread_id": "serde-state"}}
    async with open_checkpointer(pg_db) as writer:
        await items_graph.compile(checkpointer=writer).ainvoke({}, config_a)  # type: ignore[arg-type]
        await state_graph.compile(checkpointer=writer).ainvoke(
            {"run_id": full["run_id"], "source": full["source"]},
            config_b,  # type: ignore[arg-type]
        )
    # A fresh saver instance (new pool) reads what the first one wrote.
    async with open_checkpointer(pg_db) as reader:
        items = await items_graph.compile(checkpointer=reader).aget_state(config_a)  # type: ignore[arg-type]
        state = await state_graph.compile(checkpointer=reader).aget_state(config_b)  # type: ignore[arg-type]
    assert items.values["items"] == instances
    assert [type(x) for x in items.values["items"]] == list(m.STATE_TYPES)
    for key, expected in full.items():
        assert state.values[key] == expected, key
    assert set(state.values) == set(full)


async def test_s00_ac19_no_pickle_fallback(pg_db: str) -> None:
    class Unregistered(BaseModel):
        x: int

    serde = make_serde()
    assert serde.pickle_fallback is False
    typed = serde.dumps_typed(Unregistered(x=1))
    revived = serde.loads_typed(typed)
    assert not isinstance(revived, Unregistered)  # blocked by the allowlist, never instantiated

    class Plain:
        pass

    with pytest.raises(TypeError, match="not msgpack serializable"):  # never pickled
        serde.dumps_typed(Plain())

    # Through the saver: a graph that puts an unregistered class in state cannot persist it.
    async def put(state: _Items) -> _Items:
        return {"items": [Plain()]}

    graph = StateGraph(_Items)
    graph.add_node("put", put)
    graph.add_edge(START, "put")
    graph.add_edge("put", END)
    async with open_checkpointer(pg_db) as saver:
        with pytest.raises(TypeError):
            await graph.compile(checkpointer=saver).ainvoke(
                {},
                {"configurable": {"thread_id": "no-pickle"}},  # type: ignore[arg-type]
            )
        assert (
            isinstance(saver.serde.pickle_fallback, bool) and saver.serde.pickle_fallback is False
        )
