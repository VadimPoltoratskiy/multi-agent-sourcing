"""AC-7 (opportunity), S03-AC-18, 19, 20 and 23 (rank part) for the rank node."""

import typing
from decimal import Decimal

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.margin import compute_margin
from relay_sourcing.graph.deps import RankDeps
from relay_sourcing.graph.nodes.rank import make_rank
from relay_sourcing.graph.state import SourcingState, SourcingUpdate

from ._builders import (
    Item,
    make_ctx,
    make_item,
    make_state,
    make_verdict,
    passing_risk,
    policies,
)

POLICIES = policies()
ALL_FLAGS = list(typing.get_args(m.CriticFlag))


def ranked_state(
    items: list[Item], verdicts: dict[int, m.CriticVerdict] | None = None
) -> SourcingState:
    state = make_state(items)
    ids = [i.offer.offer_id for i in items]
    state["candidates"] = ids
    state["margins"] = {
        i.offer.offer_id: compute_margin(
            i.offer, i.normalised, i.valuation, POLICIES.margin_risk.fees
        )
        for i in items
    }
    state["risks"] = {oid_: passing_risk() for oid_ in ids}
    chosen = verdicts or {}
    state["verdicts"] = {
        i.offer.offer_id: chosen.get(n, make_verdict()) for n, i in enumerate(items)
    }
    return state


async def run_rank(
    backing: fakes.InMemoryBacking, state: SourcingState, policy: m.RankPolicy | None = None
) -> SourcingUpdate:
    body = make_rank(RankDeps(offers=fakes.InMemoryOfferStore(backing)), policy or POLICIES.rank)
    return await body(state, make_ctx("rank"))


async def test_ac07_opportunity_carries_breakdown(backing: fakes.InMemoryBacking) -> None:
    item = make_item(1)
    state = ranked_state([item], {0: make_verdict("bundle")})
    update = await run_rank(backing, state)
    (opportunity,) = update["opportunities"]
    assert opportunity.margin == state["margins"][item.offer.offer_id]
    assert opportunity.rank_score == Decimal("131.83")
    assert (opportunity.rank_position, opportunity.category) == (1, "audio")
    assert backing.opportunities[item.offer.offer_id][0] == opportunity


async def test_s03_ac18_flags_never_exclude(backing: fakes.InMemoryBacking) -> None:
    item = make_item(1, blended="900.00", price="100.00", quantity=5)
    verdict = make_verdict(*ALL_FLAGS)
    update = await run_rank(backing, ranked_state([item], {0: verdict}))
    (opportunity,) = update["opportunities"]
    assert [f.flag for f in opportunity.critic.flags] == ALL_FLAGS
    assert opportunity.critic == verdict
    assert update["dropped"] == []


async def test_s03_ac19_cap_and_shortlist_at_node_level(backing: fakes.InMemoryBacking) -> None:
    items = [make_item(n, category="audio", price=f"{100 + n}.00") for n in range(1, 5)]
    items += [make_item(n, category="phones", price=f"{100 + n}.00") for n in range(5, 8)]
    state = ranked_state(items)
    update = await run_rank(backing, state)
    opps = update["opportunities"]
    assert len(opps) == 4
    assert [o.rank_position for o in opps] == [1, 2, 3, 4]
    assert sorted(o.category for o in opps) == ["audio", "audio", "phones", "phones"]
    assert all(o.category == o.margin.category for o in opps)
    drops = update["dropped"]
    assert sorted((d.category, d.reason) for d in drops) == [
        ("audio", "category_cap"),
        ("audio", "category_cap"),
        ("phones", "category_cap"),
    ]
    assert all(d.stage == "rank" and d.rank_score is not None for d in drops)
    assert len(backing.drops) == 3 and len(backing.opportunities) == 4
    tight = m.RankPolicy(shortlist_n=3, category_cap=2, critic_flag_penalty=Decimal("0.8"))
    backing2 = fakes.InMemoryBacking()
    update = await run_rank(backing2, state, tight)
    assert len(update["opportunities"]) == 3 and len(update["dropped"]) == 4
    seen_reasons = {d.reason for d in update["dropped"]}
    assert seen_reasons <= {"category_cap", "below_shortlist"}


async def test_s03_ac20_rank_twice_is_identical(backing: fakes.InMemoryBacking) -> None:
    items = [make_item(n, price=f"{100 + n}.00") for n in range(1, 6)]
    state = ranked_state(items)
    first = await run_rank(backing, state)
    second = await run_rank(backing, state)
    assert first == second
    assert [o.offer.offer_id for o in first["opportunities"]] == [
        o.offer.offer_id for o in second["opportunities"]
    ]
    assert len(backing.opportunities) == len(first["opportunities"])
    assert len(backing.drops) == len(first["dropped"])


async def test_s03_ac23_rank_fails_closed_without_verdicts(
    backing: fakes.InMemoryBacking,
) -> None:
    items = [make_item(1), make_item(2)]
    state = ranked_state(items)
    del state["verdicts"][items[1].offer.offer_id]
    update = await run_rank(backing, state)
    assert update == {"opportunities": []}
    assert not backing.opportunities and not backing.drops
