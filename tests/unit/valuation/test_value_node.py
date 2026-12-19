"""P02-T10: the value node (AC-6, S02-AC-8..11, 15..19, 28, 32) with the P00 fakes."""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.text import split_user_content
from relay_sourcing.domain.valuation import GLOBAL_KEY, blend, rag_content, spread
from relay_sourcing.graph.deps import ValueDeps
from relay_sourcing.graph.nodes.value import make_value
from relay_sourcing.graph.state import SourcingState

from . import valuation_data as vd

D = Decimal
POLICY = m.ValuePolicy(k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024)
CATEGORIES = ["phones", "laptops_computers", "audio", "cameras", "kitchen"]


@dataclass
class Harness:
    backing: fakes.InMemoryBacking
    chat: fakes.FakeChat
    specialist: fakes.FakeSpecialist
    classical: fakes.FakeClassicalPricer
    comparables: Any
    stackers: Any
    deps: ValueDeps

    def node(self) -> Any:
        return make_value(self.deps, POLICY)


def harness(**overrides: Any) -> Harness:
    backing = fakes.InMemoryBacking()
    chat = overrides.pop("chat", None) or fakes.FakeChat()
    specialist = overrides.pop("specialist", None) or fakes.FakeSpecialist(seed=7)
    classical = overrides.pop("classical", None) or fakes.FakeClassicalPricer()
    comparables = overrides.pop("comparables", None) or fakes.InMemoryComparables(backing)
    stackers = overrides.pop("stackers", None) or fakes.InMemoryStackerStore(backing)
    valuations = overrides.pop("valuations", None) or fakes.InMemoryValuationStore(backing)
    assert not overrides
    deps = ValueDeps(
        comparables=comparables,
        specialist=specialist,
        classical=classical,
        chat=chat,
        stackers=stackers,
        valuations=valuations,
        offers=fakes.InMemoryOfferStore(backing),
    )
    return Harness(backing, chat, specialist, classical, comparables, stackers, deps)


def state(count: int = 3, *, categories: list[str] | None = None) -> SourcingState:
    chosen = categories or CATEGORIES
    normalised = {}
    offers = []
    for n in range(1, count + 1):
        category = chosen[(n - 1) % len(chosen)]
        offer = vd.normalised(
            n, category=category, title=f"{category} sample offer {n}", brand="Apple"
        )
        normalised[offer.offer_id] = offer
        offers.append(vd.offer(n, price="300.00", title=offer.title))
    return {
        "run_id": vd.RUN,
        "source": vd.SOURCE,
        "new_offer_ids": list(normalised),
        "normalised": normalised,
        "offers": offers,
    }


def script_rag(chat: fakes.FakeChat, build: Any) -> None:
    """`build(comparable_ids, index) -> output item` per RAG call."""
    counter = {"n": 0}

    def fn(schema: Any, system: str, content: str, role: str) -> Any:
        if schema.__name__ != "RagOutput":
            return None
        _, context = split_user_content(content)
        ids = [c["sold_id"] for c in context["comparables"]]  # type: ignore[index]
        counter["n"] += 1
        return build(ids, counter["n"] - 1)

    chat.script_fn = fn


# --- AC-6 --------------------------------------------------------------------------------------


async def test_ac06_values_each_offer_with_three_estimates() -> None:
    h = harness()
    update = await h.node()(state(3), vd.node_ctx())
    valuations = update["valuations"]
    assert len(valuations) == 3 and not update["dropped"]
    for offer_id, v in valuations.items():
        assert v.offer_id == offer_id and v.stacker_version == m.V0_EQUAL
        estimates = (v.specialist, v.rag, v.classical)
        assert v.spread == spread(estimates) == max(estimates) - min(estimates)
        weights = await h.stackers.current("phones")
        assert v.blended == blend(estimates, weights)
        assert 1 <= len(v.comparables) <= 5 and v.rag_cited_ids
        assert set(v.rag_cited_ids) <= {c.sold_id for c in v.comparables}
        assert D(0) <= v.confidence <= D(1)
        assert h.backing.valuations[offer_id][0] == v
    assert len(h.specialist.calls) == len(h.classical.calls) == len(h.comparables.calls) == 3
    assert len(h.chat.calls) == 3
    assert update["usage"].input_tokens > 0 and update["usage"].refused is None


async def test_ac06_empty_input_makes_no_call() -> None:
    h = harness()
    empty: SourcingState = {"run_id": vd.RUN, "source": vd.SOURCE, "new_offer_ids": []}
    update = await h.node()(empty, vd.node_ctx())
    assert update["valuations"] == {} and update["dropped"] == []
    assert not h.specialist.calls and not h.chat.calls and not h.comparables.calls
    assert update["usage"] == m.UsageTotals()


async def test_ac06_only_new_offers_with_a_normalised_entry_are_valued() -> None:
    h = harness()
    full = state(3)
    partial = {**full, "new_offer_ids": [*full["new_offer_ids"][:2], vd.offer_id(99)]}
    update = await h.node()(partial, vd.node_ctx())
    assert list(update["valuations"]) == full["new_offer_ids"][:2]


# --- S02-AC-8, S02-AC-9 ------------------------------------------------------------------------


async def test_s02_ac8_node_foreign_ids_removed_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    h = harness()
    script_rag(h.chat, lambda ids, i: {"price": "300.00", "cited_ids": [ids[0], "sh-evil"]})
    update = await h.node()(state(1), vd.node_ctx())
    (valuation,) = update["valuations"].values()
    assert "sh-evil" not in valuation.rag_cited_ids
    assert set(valuation.rag_cited_ids) <= {c.sold_id for c in valuation.comparables}
    assert any(
        vd.offer_id(1) in r.getMessage() and "removed" in r.getMessage() for r in caplog.records
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"price": "300.00", "cited_ids": ["sh-1"], "approve": True},
        {"cited_ids": ["sh-1"]},
        {"price": "300.00", "cited_ids": [f"sh-{n}" for n in range(6)]},
    ],
    ids=["extra_field", "missing_price", "too_many_ids"],
)
async def test_s02_ac9_node_invalid_twice_drops_rag_invalid(bad: dict[str, Any]) -> None:
    h = harness()
    script_rag(h.chat, lambda ids, i: bad)
    update = await h.node()(state(1), vd.node_ctx())
    assert not update["valuations"] and len(h.chat.calls) == 2
    (drop,) = update["dropped"]
    assert (drop.stage, drop.reason, drop.offer_id) == ("value", "rag_invalid", vd.offer_id(1))
    assert h.backing.drops[drop.key] == drop


async def test_s02_ac9_node_only_foreign_ids_twice() -> None:
    h = harness()
    script_rag(h.chat, lambda ids, i: {"price": "300.00", "cited_ids": ["sh-evil"]})
    update = await h.node()(state(1), vd.node_ctx())
    assert len(h.chat.calls) == 2 and [d.reason for d in update["dropped"]] == [
        "rag_no_valid_citation"
    ]


async def test_s02_ac9_node_invalid_then_valid_is_valued() -> None:
    h = harness()
    script_rag(
        h.chat,
        lambda ids, i: (
            {"price": "300", "cited_ids": ids[:2], "x": 1}
            if i == 0
            else {"price": "300.00", "cited_ids": ids[:2]}
        ),
    )
    update = await h.node()(state(1), vd.node_ctx())
    assert len(update["valuations"]) == 1 and not update["dropped"] and len(h.chat.calls) == 2
    # The retry repeats the identical inputs; the invalid output is never pasted back (SEC-Q3).
    assert h.chat.calls[0].content == h.chat.calls[1].content


async def test_s02_ac9_node_sends_rag_content() -> None:
    h = harness()
    spy_state = state(1)
    ctx = vd.node_ctx()
    update = await h.node()(spy_state, ctx)
    offer = next(iter(spy_state["normalised"].values()))
    reference = await fakes.InMemoryComparables(h.backing).search(
        offer, POLICY.k, ctx.allowance, sold_before=ctx.now
    )
    assert reference.comparables is not None
    assert h.chat.calls[0].content == rag_content(offer, reference.comparables)
    assert h.chat.calls[0].model_role == "frontier" and h.chat.calls[0].max_tokens == 1024
    assert len(update["valuations"]) == 1
    untrusted, _ = split_user_content(h.chat.calls[0].content)
    assert isinstance(untrusted, dict) and "price" not in untrusted


# --- S02-AC-10 ---------------------------------------------------------------------------------


class HighClassical:
    version = "x"

    async def price(self, offer: Any, allowance: Any) -> m.ClassicalEstimate:
        return m.ClassicalEstimate(
            price=D("99999.00"), classical_model_version="x", usage=m.Usage.zero("fake/classical")
        )


async def test_s02_ac10_node_out_of_bounds_names_the_estimator() -> None:
    cases: list[tuple[str, dict[str, Any]]] = [
        ("specialist", {"specialist": fakes.FakeSpecialist(seed=7, price_fn=lambda o: D("99999"))}),
        ("classical", {"classical": HighClassical()}),
    ]
    for estimator, override in cases:
        h = harness(**override)
        update = await h.node()(state(1), vd.node_ctx())
        (drop,) = update["dropped"]
        assert drop.reason == "estimate_out_of_bounds" and estimator in drop.detail
        assert "bound" in drop.detail and not update["valuations"]
    h = harness()
    script_rag(h.chat, lambda ids, i: {"price": "99999.00", "cited_ids": ids[:1]})
    update = await h.node()(state(1), vd.node_ctx())
    (drop,) = update["dropped"]
    assert drop.reason == "estimate_out_of_bounds" and "rag" in drop.detail
    assert len(h.chat.calls) == 1  # a bounds failure is not retried


# --- S02-AC-11, S02-AC-15 ----------------------------------------------------------------------


async def test_s02_ac11_node_category_weights_or_global() -> None:
    h = harness()
    fitted = vd.stacker_version(1)
    await h.stackers.save(fitted)
    await h.stackers.activate(fitted.stacker_version, "os:test", "test", vd.NOW)
    update = await h.node()(state(2, categories=["phones", "audio"]), vd.node_ctx())
    phones, audio = update["valuations"].values()
    assert phones.stacker_version == audio.stacker_version == fitted.stacker_version
    assert phones.blended == blend(
        (phones.specialist, phones.rag, phones.classical), fitted.weights["phones"]
    )
    assert audio.blended == blend(
        (audio.specialist, audio.rag, audio.classical), fitted.weights[GLOBAL_KEY]
    )


class FlippingStackers(fakes.InMemoryStackerStore):
    """Activates another version right after the first `current` call."""

    def __init__(self, backing: fakes.InMemoryBacking, nxt: m.StackerVersion) -> None:
        super().__init__(backing)
        self._next = nxt
        self._calls = 0

    async def current(self, category: m.Category) -> m.StackerWeights:
        result = await super().current(category)
        self._calls += 1
        if self._calls == 1:
            await self.save(self._next)
            await self.activate(self._next.stacker_version, "os:test", "flip", vd.NOW)
        return result


async def test_s02_ac15_each_offer_carries_the_version_it_used() -> None:
    backing = fakes.InMemoryBacking()
    flip = FlippingStackers(backing, vd.stacker_version(2))
    h = harness(stackers=flip)
    h = Harness(backing, h.chat, h.specialist, h.classical, h.comparables, flip, h.deps)
    # Share one backing between the stores and the flipping stacker store.
    deps = ValueDeps(
        comparables=fakes.InMemoryComparables(backing),
        specialist=h.specialist,
        classical=h.classical,
        chat=h.chat,
        stackers=flip,
        valuations=fakes.InMemoryValuationStore(backing),
        offers=fakes.InMemoryOfferStore(backing),
    )
    update = await make_value(deps, POLICY)(state(2), vd.node_ctx())
    first, second = update["valuations"].values()
    assert (
        first.stacker_version == m.V0_EQUAL
        and second.stacker_version == vd.stacker_version(2).stacker_version
    )
    assert backing.valuations[first.offer_id][0].stacker_version == m.V0_EQUAL
    assert backing.valuations[second.offer_id][0].stacker_version == second.stacker_version


# --- S02-AC-16, S02-AC-17 ----------------------------------------------------------------------


async def test_s02_ac16_rerun_keeps_one_row_equal_to_the_last_update() -> None:
    h = harness()
    node = h.node()
    first = await node(state(3), vd.node_ctx())
    script_rag(h.chat, lambda ids, i: {"price": "333.33", "cited_ids": ids[:1]})
    second = await node(state(3), vd.node_ctx(attempt=2))
    assert len(h.backing.valuations) == 3
    for offer_id, valuation in second["valuations"].items():
        assert h.backing.valuations[offer_id][0] == valuation and valuation.rag == D("333.33")
        assert valuation != first["valuations"][offer_id]


class NoComparablesFor:
    def __init__(self, inner: Any, offer_ids: set[str]) -> None:
        self._inner, self._skip = inner, offer_ids
        self.calls: list[tuple[str, int]] = []

    async def search(
        self, offer: Any, k: int, allowance: Any, sold_before: Any = None, exclude_ids: Any = ()
    ) -> Any:
        self.calls.append((offer.offer_id, k))
        if offer.offer_id in self._skip:
            return m.ComparablesResult(comparables=(), usage=m.Usage.zero("fake/embed"))
        return await self._inner.search(offer, k, allowance, sold_before, exclude_ids)


async def test_s02_ac17_content_failure_drops_one_and_continues() -> None:
    backing = fakes.InMemoryBacking()
    empty = NoComparablesFor(fakes.InMemoryComparables(backing), {vd.offer_id(2)})
    h = harness(comparables=empty)
    update = await make_value(
        ValueDeps(
            comparables=empty,
            specialist=h.specialist,
            classical=h.classical,
            chat=h.chat,
            stackers=fakes.InMemoryStackerStore(backing),
            valuations=fakes.InMemoryValuationStore(backing),
            offers=fakes.InMemoryOfferStore(backing),
        ),
        POLICY,
    )(state(3), vd.node_ctx())
    assert set(update["valuations"]) == {vd.offer_id(1), vd.offer_id(3)}
    (drop,) = update["dropped"]
    assert (drop.offer_id, drop.stage, drop.reason) == (vd.offer_id(2), "value", "no_comparables")
    assert [c[0] for c in h.specialist.calls and [(o.offer_id, 0) for o in h.specialist.calls]] == [
        vd.offer_id(1), vd.offer_id(3),
    ]  # fmt: skip
    assert len(h.chat.calls) == 2  # no estimator call for the dropped offer


# --- S02-AC-18 ---------------------------------------------------------------------------------


async def test_s02_ac18_allowance_exhaustion_stops_without_drops() -> None:
    chat = fakes.FakeChat(cost_per_call=D("0.01"))
    h = harness(chat=chat)
    update = await h.node()(state(4), vd.node_ctx(cost="0.025"))
    assert len(update["valuations"]) == 2 and not update["dropped"]
    assert update["usage"].refused == "cost" and len(chat.calls) == 2
    assert list(update["valuations"]) == [vd.offer_id(1), vd.offer_id(2)]
    assert vd.offer_id(4) not in {
        o.offer_id for o in h.specialist.calls
    }  # nothing after the refusal
    assert len(h.backing.valuations) == 2 and not h.backing.drops


async def test_s02_ac18_refused_embedding_stops_first() -> None:
    h = harness()
    update = await h.node()(state(3), vd.node_ctx(tokens=1))
    assert not update["valuations"] and not update["dropped"]
    assert update["usage"].refused == "tokens" and not h.specialist.calls and not h.chat.calls


# --- S02-AC-19 ---------------------------------------------------------------------------------


async def test_s02_ac19_adversarial_chat_never_yields_an_unvalidated_valuation() -> None:
    h = harness(chat=fakes.FakeChat(mode="adversarial"))
    full = state(10)
    update = await h.node()(full, vd.node_ctx())
    assert len(update["valuations"]) + len(update["dropped"]) == 10
    assert update["valuations"] and update["dropped"]
    assert {d.reason for d in update["dropped"]} <= {
        "rag_invalid", "rag_no_valid_citation", "estimate_out_of_bounds",
    }  # fmt: skip
    for offer_id, v in update["valuations"].items():
        assert m.Valuation.model_validate(v.model_dump()) == v
        assert set(v.rag_cited_ids) <= {c.sold_id for c in v.comparables}
        top = max(c.sold_price for c in v.comparables)
        price = next(o.price for o in full["offers"] if o.offer_id == offer_id)
        bound = max(price, top) * POLICY.est_max_ratio
        assert all(0 < e <= bound for e in (v.specialist, v.rag, v.classical))
        assert set(v.model_dump()) == set(m.Valuation.model_fields)
        assert h.backing.valuations[offer_id][0] == v


# --- S02-AC-28 ---------------------------------------------------------------------------------


class RaisingClassical:
    async def price(self, offer: Any, allowance: Any) -> Any:
        raise m.EstimatorUnavailable("classical", "model_unavailable")


class RaisingComparables:
    async def search(self, *a: Any, **k: Any) -> Any:
        raise m.EmbeddingMismatch("width", "comparables")


def _outage(kind: str) -> Harness:
    if kind == "specialist":
        specialist = fakes.FakeSpecialist(seed=7)
        specialist.errors[vd.offer_id(2)] = m.EstimatorUnavailable(
            "specialist", "engine_unavailable"
        )
        return harness(specialist=specialist)
    if kind == "model_unavailable":
        chat = fakes.FakeChat()
        chat.script("frontier", m.RagOutput, [m.ModelUnavailable("provider_down")])
        return harness(chat=chat)
    if kind == "model_timeout":
        chat = fakes.FakeChat()
        chat.script("frontier", m.RagOutput, [m.ModelTimeout()])
        return harness(chat=chat)
    if kind == "classical":
        return harness(classical=RaisingClassical())
    if kind == "comparables":
        return harness(comparables=RaisingComparables())
    h = harness()
    h.backing.fail("valuations", "record_valuation", m.StoreUnavailable("valuations"))
    return h


@pytest.mark.parametrize(
    "kind",
    ["specialist", "model_unavailable", "model_timeout", "classical", "comparables", "store"],
)
async def test_s02_ac28_outages_propagate_without_drops(kind: str) -> None:
    h = _outage(kind)
    node = h.node()
    with pytest.raises((m.TransientError, m.ModelTimeout)):
        await node(state(3), vd.node_ctx())
    assert not h.backing.drops  # no drop for any unvalued offer
    # After recovery a re-run values every offer once (valuation rows are upserts).
    recovered = harness()
    again = await recovered.node()(state(3), vd.node_ctx(attempt=2))
    assert len(again["valuations"]) == 3 and len(recovered.backing.valuations) == 3


async def test_s02_ac28_rerun_after_store_recovery_replaces_rows() -> None:
    h = harness()
    node = h.node()
    h.backing.fail("valuations", "record_valuation", m.StoreUnavailable("valuations"))
    with pytest.raises(m.StoreUnavailable):
        await node(state(2), vd.node_ctx())
    h.backing.clear_failures()
    update = await node(state(2), vd.node_ctx(attempt=2))
    assert len(update["valuations"]) == 2 and len(h.backing.valuations) == 2


# --- S02-AC-32 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code", ["invalid_request", "unknown_field", "body_too_large", "out_of_bounds"]
)
async def test_s02_ac32_specialist_rejection_drops_only_that_offer(code: str) -> None:
    specialist = fakes.FakeSpecialist(seed=7)
    specialist.errors[vd.offer_id(2)] = m.SpecialistRejected(code)
    h = harness(specialist=specialist)
    update = await h.node()(state(3), vd.node_ctx())
    assert set(update["valuations"]) == {vd.offer_id(1), vd.offer_id(3)}
    (drop,) = update["dropped"]
    assert (drop.offer_id, drop.reason, drop.detail) == (
        vd.offer_id(2),
        "specialist_rejected",
        code,
    )
    assert [o.offer_id for o in specialist.calls].count(vd.offer_id(2)) == 1
    assert len(h.chat.calls) == 2 and len(h.backing.valuations) == 2


async def test_s02_ac10_bound_drop_logs_every_estimator_with_value_and_bound(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The log line, not only the stored drop, names each estimator over the bound, its value
    and the bound (a lot priced whole was diagnosable only from the database before)."""
    caplog.set_level(logging.INFO)
    h = harness(classical=HighClassical())
    script_rag(h.chat, lambda ids, i: {"price": "99999.00", "cited_ids": ids[:1]})
    update = await h.node()(state(1), vd.node_ctx())
    (drop,) = update["dropped"]
    assert drop.detail.startswith("rag 99999.00 > bound ")
    assert "; classical 99999.00 > bound " in drop.detail  # every offender, in estimator order
    (line,) = [r.getMessage() for r in caplog.records if "estimate_out_of_bounds" in r.getMessage()]
    assert vd.offer_id(1) in line and f"detail={drop.detail}" in line
