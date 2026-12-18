"""S03-AC-16: the planted red-flag offers, scripted and with the A11 heuristic critic."""

from decimal import Decimal

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.graph.deps import CriticDeps, MarginRiskDeps
from relay_sourcing.graph.nodes.critic import make_critic
from relay_sourcing.graph.nodes.margin_risk import make_margin_risk
from relay_sourcing.graph.state import SourcingState

from ._builders import make_ctx, make_state, planted_items, policies
from .conftest import SpyDecisions

POLICIES = policies()


async def _candidates(backing: fakes.InMemoryBacking, decisions: SpyDecisions) -> SourcingState:
    items = [item for _record, item in planted_items()]
    state = make_state(items)
    margin_risk = make_margin_risk(
        MarginRiskDeps(offers=fakes.InMemoryOfferStore(backing), decisions=decisions),
        POLICIES.margin_risk,
    )
    update = await margin_risk(state, make_ctx())
    assert update["dropped"] == []  # every planted offer passes margin and risk
    assert update["candidates"] == [i.offer.offer_id for i in items]
    state.update({"candidates": update["candidates"]})  # type: ignore[typeddict-item]
    return state


def _flags(verdict: m.CriticVerdict) -> list[tuple[str, str, str]]:
    return [(f.flag, f.quote, f.field) for f in verdict.flags]


def _check(state: SourcingState, update: dict[str, m.CriticVerdict]) -> None:
    for record, item in planted_items():
        verdict = update[item.offer.offer_id]
        assert verdict.status == "ok" and verdict.dropped_flags == 0
        if record["flag"] is None:
            assert verdict.flags == ()
        else:
            assert _flags(verdict) == [(record["flag"], record["quote"], record["field"])]
            field_text = getattr(item.offer, record["field"])
            assert record["quote"] in field_text  # verbatim


async def test_s03_ac16_scripted_planted_flags(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    state = await _candidates(backing, decisions)
    chat = fakes.FakeChat(mode="scripted")
    outputs = []
    for record, _item in planted_items():
        flags = (
            [] if record["flag"] is None else [{"flag": record["flag"], "quote": record["quote"]}]
        )
        outputs.append({"flags": flags})
    chat.script("frontier", m.CriticOutput, outputs)
    critic = make_critic(CriticDeps(chat=chat), POLICIES.critic)
    update = await critic(state, make_ctx("critic"))
    assert len(chat.calls) == 6
    _check(state, update["verdicts"])  # type: ignore[arg-type]


async def test_s03_ac16_heuristic_planted_flags(
    backing: fakes.InMemoryBacking, decisions: SpyDecisions
) -> None:
    state = await _candidates(backing, decisions)
    chat = fakes.FakeChat()
    critic = make_critic(CriticDeps(chat=chat), POLICIES.critic)
    update = await critic(state, make_ctx("critic"))
    assert len(chat.calls) == 6
    _check(state, update["verdicts"])  # type: ignore[arg-type]
    assert update["usage"].cost_usd > Decimal(0)  # type: ignore[typeddict-item]
