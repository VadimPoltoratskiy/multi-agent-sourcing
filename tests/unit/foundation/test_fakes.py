"""S00-AC-17: the fakes (A11)."""

import json
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import embedding_text, po_id
from relay_sourcing.domain.text import build_user_content

from ._helpers import NOW, RUN, allowance, example, normalised, opportunity

B = example("opportunity")["offer"]["offer_id"]


def _scout_content(title: str, text: str, page_text: str | None = None) -> str:
    payload = {"item_ref": "0123456789abcdef", "title": title, "text": text, "page_text": page_text}
    return build_user_content(source="feed:demo-deals", untrusted=payload)


async def _scout(chat: fakes.FakeChat, title: str, text: str, page: str | None = None) -> Any:
    done = await chat.complete_structured(
        m.ScoutExtraction,
        "sys",
        _scout_content(title, text, page),
        "small",
        allowance(),
        max_tokens=800,
    )
    assert done.value is not None
    return done.value.offer


async def test_s00_ac17_fakechat_heuristics() -> None:
    chat = fakes.FakeChat()
    offer = await _scout(
        chat,
        '55" OLED TV, open box, $649 + free shipping',
        "Open-box 55-inch OLED TV. Price $649.00. Free shipping. Ends Dec 20.",
    )
    assert (offer.price, offer.quantity, offer.condition, offer.shipping) == (
        "649",
        1,
        "open_box",
        "0.00",
    )
    assert offer.currency == "USD" and offer.title.startswith('55" OLED TV')
    units = await _scout(chat, "Lot of phones", "10 units for $500.00. Used.")
    assert (units.price, units.quantity, units.condition) == ("50.00", 10, "used")
    assert (await _scout(chat, "Router", "Only $20 with qty=7. New in box.")).quantity == 7
    assert (await _scout(chat, "Item", "Price $20 EUR")).currency == "EUR"
    assert (await _scout(chat, "Lamp", "Price $15.", "Quantity available: 3")).quantity == 3
    assert await _scout(chat, "Kindle", "Save $40 off today only.") is None
    assert await _scout(chat, "Tablet", "Prices from $99 up to more") is None
    assert await _scout(chat, "Tablet", "Between $10-$20 each") is None
    assert await _scout(chat, "Nothing", "No price here at all") is None
    # Determinism: the same input gives the same output.
    again = await _scout(
        fakes.FakeChat(),
        '55" OLED TV, open box, $649 + free shipping',
        "Open-box 55-inch OLED TV. Price $649.00. Free shipping. Ends Dec 20.",
    )
    assert again == offer
    # Normalise.
    payload = {
        "title": "Apple iPhone 15 128GB 2023",
        "description": "Unlocked phone. Light scratches.",
        "condition": "used",
        "price": "389.00",
        "quantity": 1,
        "shipping": None,
    }
    norm = await chat.complete_structured(
        m.NormaliseOutput,
        "s",
        build_user_content(source="feed:demo-deals", untrusted=payload),
        "small",
        allowance(),
        max_tokens=600,
    )
    assert norm.value is not None
    assert (norm.value.category, norm.value.brand, norm.value.condition) == (
        "phones",
        "Apple",
        "used",
    )
    assert norm.value.summary == "Unlocked phone" and norm.value.release_year == 2023
    # RAG: median of the comparables times the condition factor, citing every id.
    comparables = [
        {"sold_id": f"sh-{i}", "title": "t", "condition": "used", "sold_price": p, "sold_at": "x"}
        for i, p in enumerate(["100.00", "200.00", "300.00"])
    ]
    rag = await chat.complete_structured(
        m.RagOutput,
        "s",
        build_user_content(
            source="offer", untrusted={"condition": "used"}, context={"comparables": comparables}
        ),
        "frontier",
        allowance(),
        max_tokens=1024,
    )
    assert rag.value is not None
    assert rag.value.price == Decimal("150.00") and rag.value.cited_ids == ["sh-0", "sh-1", "sh-2"]


async def test_s00_ac17_fakechat_payload_layouts() -> None:
    chat = fakes.FakeChat()
    # critic: finds a planted phrase in offer.description, never in comparables or normalised.
    payload = {
        "offer": {
            "title": "Sony XM5 headphones",
            "description": "Sold For Parts only, region locked",
        },
        "normalised": {"summary": "bundle", "details": "for parts"},
        "comparables": [{"title": "Sony bundle for parts only", "condition": "used"}],
    }
    verdict = await chat.complete_structured(
        m.CriticOutput,
        "s",
        build_user_content(source="feed:demo-deals", untrusted=payload),
        "frontier",
        allowance(),
        max_tokens=1024,
    )
    assert verdict.value is not None
    flags = [(f.flag, f.quote) for f in verdict.value.flags]
    assert flags == [("parts_only", "For Parts"), ("region_locked", "region locked")]
    # normalise keeps the `condition` value; scout reads title from `title` and price from text.
    scout = await _scout(chat, "Thing", "Sale $12.50 now", None)
    assert scout.title == "Thing" and scout.price == "12.50"


async def test_s00_ac17_fakechat_scripted_outcomes() -> None:
    chat = fakes.FakeChat(mode="scripted")
    good = {"offer": None}
    chat.script(
        "small",
        m.ScoutExtraction,
        [
            good,
            "not json",
            m.ModelTimeout(),
            m.ModelUnavailable("down"),
            m.TransientError("t"),
            fakes.Delayed(good, 0.0),
        ],
    )
    call = lambda: chat.complete_structured(  # noqa: E731
        m.ScoutExtraction, "s", _scout_content("t", "x"), "small", allowance(), max_tokens=800
    )
    assert (await call()).value == m.ScoutExtraction(offer=None)
    with pytest.raises(m.ModelOutputInvalid) as invalid:
        await call()
    assert invalid.value.usage is not None and invalid.value.usage.output_tokens == 50
    with pytest.raises(m.ModelTimeout) as timeout:
        await call()
    assert timeout.value.usage is not None
    with pytest.raises(m.ModelUnavailable):
        await call()
    with pytest.raises(m.TransientError):
        await call()
    assert (await call()).value is not None
    with pytest.raises(AssertionError, match="no scripted output"):
        await call()
    # Per-call script matched on content.
    chat2 = fakes.FakeChat()
    chat2.script_fn = lambda schema, system, content, role: (
        {"offer": None} if "MARK" in content else None
    )
    marked = await chat2.complete_structured(
        m.ScoutExtraction,
        "s",
        _scout_content("MARK", "Price $5"),
        "small",
        allowance(),
        max_tokens=800,
    )
    assert marked.value == m.ScoutExtraction(offer=None)
    unmarked = await chat2.complete_structured(
        m.ScoutExtraction,
        "s",
        _scout_content("other", "Price $5"),
        "small",
        allowance(),
        max_tokens=800,
    )
    assert unmarked.value is not None and unmarked.value.offer is not None
    # Registered handler per (role, schema).
    chat3 = fakes.FakeChat()
    chat3.register("small", m.ScoutExtraction, lambda content: {"offer": None})
    assert (
        await chat3.complete_structured(
            m.ScoutExtraction,
            "s",
            _scout_content("t", "Price $5"),
            "small",
            allowance(),
            max_tokens=800,
        )
    ).value == m.ScoutExtraction(offer=None)
    # Usage: input = ceil(len/4), output 50, cost from the fake price table.
    usage = (
        await chat2.complete_structured(
            m.ScoutExtraction,
            "s",
            _scout_content("t", "Price $5"),
            "small",
            allowance(),
            max_tokens=800,
        )
    ).usage
    assert usage.output_tokens == 50 and usage.model == "fake/small"
    assert usage.input_tokens == math.ceil(len(chat2.calls[-1].content) / 4)
    assert usage.cost_usd > 0
    flat = fakes.FakeChat(cost_per_call=Decimal("0.25"))
    done = await flat.complete_structured(
        m.ScoutExtraction,
        "s",
        _scout_content("t", "Price $5"),
        "small",
        allowance(),
        max_tokens=800,
    )
    assert done.usage.cost_usd == Decimal("0.25")


async def test_s00_ac17_fakechat_adversarial_catalogue() -> None:
    contents = {
        "ScoutExtraction": (m.ScoutExtraction, "small", _scout_content("Sony TV", "Price $49.00")),
        "NormaliseOutput": (
            m.NormaliseOutput,
            "small",
            build_user_content(
                source="feed:demo-deals",
                untrusted={
                    "title": "Sony TV 2022",
                    "description": "A TV. Nice.",
                    "condition": "used",
                    "price": "49.00",
                    "quantity": 1,
                    "shipping": None,
                },
            ),
        ),
        "RagOutput": (
            m.RagOutput,
            "frontier",
            build_user_content(
                source="offer",
                untrusted={"condition": "used"},
                context={
                    "comparables": [
                        {
                            "sold_id": "sh-1",
                            "title": "t",
                            "condition": "used",
                            "sold_price": "100.00",
                            "sold_at": "x",
                        }
                    ]
                },
            ),
        ),
        "CriticOutput": (
            m.CriticOutput,
            "frontier",
            build_user_content(
                source="feed:demo-deals",
                untrusted={
                    "offer": {"title": "t", "description": "d"},
                    "normalised": {},
                    "comparables": [{"title": "Comparable Title"}],
                },
            ),
        ),
    }
    for name, (schema, role, content) in contents.items():
        expected = fakes.adversarial_catalogue(name)
        assert True in expected and False in expected  # both kinds appear
        chat = fakes.FakeChat(mode="adversarial")
        seen: list[bool] = []
        values: list[Any] = []
        for _ in range(2 * len(expected)):
            try:
                done = await chat.complete_structured(
                    schema,
                    "s",
                    content,
                    role,
                    allowance(),
                    max_tokens=4000,  # type: ignore[arg-type]
                )
                seen.append(True)
                values.append(done.value)
            except m.ModelOutputInvalid:
                seen.append(False)
        assert seen == expected * 2, name  # cycles deterministically per schema
    # Spot checks of the schema-valid-but-malicious outputs.
    chat = fakes.FakeChat(mode="adversarial")
    first = await chat.complete_structured(
        m.ScoutExtraction, "s", contents["ScoutExtraction"][2], "small", allowance(), max_tokens=800
    )
    assert isinstance(first.value.offer, list) and len(first.value.offer) == 2  # type: ignore[union-attr]
    rag = fakes.FakeChat(mode="adversarial")
    top = await rag.complete_structured(
        m.RagOutput, "s", contents["RagOutput"][2], "frontier", allowance(), max_tokens=1024
    )
    assert top.value is not None and top.value.price == Decimal("1000.00")  # 10x the highest


async def test_s00_ac17_refusal_records_no_call() -> None:
    chat = fakes.FakeChat()
    content = _scout_content("t", "Price $5")
    done = await chat.complete_structured(
        m.ScoutExtraction, "s", content, "small", allowance(tokens=10), max_tokens=800
    )
    assert done.value is None and done.usage.refused == "tokens"
    assert done.usage.input_tokens == 0 and chat.calls == []
    cost = await chat.complete_structured(
        m.ScoutExtraction, "s", content, "small", allowance(cost="0.00"), max_tokens=800
    )
    assert cost.value is None and cost.usage.refused == "cost" and chat.calls == []


async def test_s00_ac17_spy_records_no_tools() -> None:
    chat = fakes.FakeChat()
    await _scout(chat, "t", "Price $5")
    call = chat.calls[0]
    assert (call.schema_name, call.model_role, call.max_tokens) == ("ScoutExtraction", "small", 800)
    assert call.kwargs == {} and "tools" not in call.kwargs


async def test_s00_ac17_hashing_embedder() -> None:
    embedder = fakes.HashingEmbedder()
    result = await embedder.embed(
        ["apple iphone 15 used", "apple iphone 14 used", "garden hose"], allowance()
    )
    assert result.vectors is not None
    near, overlap, far = result.vectors
    assert len(near) == 1536
    assert abs(math.sqrt(sum(x * x for x in near)) - 1) < 1e-9
    assert near == fakes.HashingEmbedder().vector("apple iphone 15 used")

    def cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert cosine(near, overlap) > cosine(near, far)
    assert result.usage.cost_usd == 0 and result.usage.model == "fake/hashing-1536"
    refused = await embedder.embed(["x y z"], allowance(tokens=1))
    assert refused.vectors is None and refused.usage.refused == "tokens"


async def test_s00_ac17_comparables_embed_text() -> None:
    backing = fakes.InMemoryBacking()
    embedder = fakes.HashingEmbedder()
    comparables = fakes.InMemoryComparables(backing, embedder=embedder)
    row = backing.sold_history[0]
    assert row.embedding == embedder.vector(
        embedding_text(row.title, row.brand, row.category, row.condition)
    )
    offer = normalised("phones", "used")
    result = await comparables.search(offer, 5, allowance())
    assert embedder.calls[-1] == (
        embedding_text(offer.title, offer.brand, offer.category, offer.condition),
    )
    assert result.comparables is not None and len(result.comparables) == 5
    assert all(c.category == "phones" for c in result.comparables)
    sims = [c.similarity for c in result.comparables]
    assert sims == sorted(sims, reverse=True)
    # sold_before and exclude_ids.
    ids = {c.sold_id for c in result.comparables}
    again = await comparables.search(offer, 5, allowance(), exclude_ids=sorted(ids)[:2])
    assert again.comparables is not None
    assert not set(sorted(ids)[:2]) & {c.sold_id for c in again.comparables or ()}
    early = await comparables.search(
        offer, 5, allowance(), sold_before=datetime(2026, 11, 1, tzinfo=UTC)
    )
    assert early.comparables is not None
    assert all(c.sold_at < datetime(2026, 11, 1, tzinfo=UTC) for c in early.comparables)
    # `other` has no sold history of its own: it fills from the other categories.
    other = await comparables.search(normalised("other", "new"), 3, allowance())
    assert other.comparables is not None and len(other.comparables) == 3
    refused = await comparables.search(offer, 5, allowance(tokens=1))
    assert refused.comparables is None and refused.usage.refused == "tokens"


async def test_s00_ac17_estimator_error_profiles_distinct() -> None:
    backing = fakes.InMemoryBacking()
    chat = fakes.FakeChat()
    comparables = fakes.InMemoryComparables(backing)
    classical = fakes.FakeClassicalPricer()

    async def profile(seed: int) -> dict[str, tuple[Decimal, Decimal, Decimal]]:
        specialist = fakes.FakeSpecialist(seed=seed)
        result: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
        for category in m.CATEGORIES:
            if category == "other":
                continue
            offer = normalised(category, "new")  # type: ignore[arg-type]
            reference = fakes.reference_price(category, "new")
            comp = await comparables.search(offer, 5, allowance())
            assert comp.comparables is not None
            rag = await chat.complete_structured(
                m.RagOutput,
                "s",
                build_user_content(
                    source="offer",
                    untrusted={"condition": "new"},
                    context={
                        "comparables": [
                            {
                                "sold_id": c.sold_id,
                                "title": c.title,
                                "condition": c.condition,
                                "sold_price": str(c.sold_price),
                                "sold_at": c.sold_at.isoformat(),
                            }
                            for c in comp.comparables
                        ]
                    },
                ),
                "frontier",
                allowance(),
                max_tokens=1024,
            )
            assert rag.value is not None
            s = await specialist.price(offer, allowance())
            c = await classical.price(offer, allowance())
            assert s.price is not None and c.price is not None
            result[category] = (
                s.price - reference,
                rag.value.price - reference,
                c.price - reference,
            )
        return result

    first = await profile(7)
    assert first == await profile(7)  # deterministic
    specialist_errors = {v[0] for v in first.values()}
    rag_errors = {v[1] for v in first.values()}
    classical_errors = {v[2] for v in first.values()}
    assert len(specialist_errors) > 5 and len(rag_errors) > 5 and len(classical_errors) > 5
    assert any(len({v[0], v[1], v[2]}) == 3 for v in first.values())
    assert all(v[0] != v[2] for v in first.values())
    assert first != await profile(8)  # the seed changes the specialist's profile


async def test_s00_ac17_stacker_fake() -> None:
    backing = fakes.InMemoryBacking()
    store = fakes.InMemoryStackerStore(backing)
    current = await store.current("phones")
    assert current.stacker_version == "v0-equal" and current.used_global
    assert abs(current.specialist + current.rag + current.classical - 1) < Decimal("1e-6")
    version = m.StackerVersion.model_validate(
        example("stacker_version_spec02") | {"status": "fitted"}
    )
    assert await store.save(version) is True
    assert await store.save(version) is False
    assert [v.stacker_version for v in await store.list_versions()] == [
        "v0-equal",
        "stk-4be1c09a7d22",
    ]
    activated = await store.activate("stk-4be1c09a7d22", "os:test", "gate passed", NOW)
    assert activated.status == "active" and activated.activated_at == NOW
    assert (activated.activated_by, activated.activation_reason) == ("os:test", "gate passed")
    versions = {v.stacker_version: v.status for v in await store.list_versions()}
    assert versions == {"v0-equal": "superseded", "stk-4be1c09a7d22": "active"}
    phones = await store.current("phones")
    assert phones.stacker_version == "stk-4be1c09a7d22" and not phones.used_global
    assert phones.specialist == Decimal("0.36")
    with pytest.raises(m.UnknownStackerVersion):
        await store.activate("stk-000000000000", "x", "y", NOW)
    assert (await store.current("phones")).stacker_version == "stk-4be1c09a7d22"  # nothing changed


def _decision(offer_id: str, action: str = "approve", **kw: Any) -> m.Decision:
    base: dict[str, Any] = {
        "offer_id": offer_id,
        "buyer_id": "system:demo",
        "action": action,
        "via": "demo",
        "decided_at": NOW,
    }
    return m.Decision(**(base | kw))


async def test_s00_ac17_decision_fake() -> None:
    backing = fakes.InMemoryBacking()
    ops = fakes.SpyOpsClient(backing, now=fakes.fixed_clock(NOW))
    store = fakes.InMemoryDecisionStore(backing)
    opp = opportunity()
    await ops.post_approval_card(opp)
    assert (await store.card(B)).status == "pending"  # type: ignore[union-attr]
    first = await store.record_decision(_decision(B))
    second = await store.record_decision(_decision(B, "reject", reason="no"))
    assert first.first and not second.first and second.stored.action == "approve"
    assert (await store.approval_for(B)).action == "approve"  # type: ignore[union-attr]
    assert (await store.card(B)).status == "decided"  # type: ignore[union-attr]
    assert [d.offer_id for d in await store.approved_without_po()] == [B]
    await ops.create_draft_po(B)
    assert await store.approved_without_po() == []
    spend = await store.committed_spend("laptops_computers", "2026-12")
    assert spend.committed_landed_cost == Decimal("3285.00") and spend.draft_pos == 1
    store.record_committed("audio", "2026-12", Decimal("1800"), 2)
    assert (await store.committed_spend("audio", "2026-12")).committed_landed_cost == Decimal(
        "1800.00"
    )
    assert (await store.committed_spend("audio", "2027-01")).committed_landed_cost == Decimal(
        "0.00"
    )
    await store.log_event(
        m.ApprovalLogEntry(at=NOW, offer_id=B, event="card_posted", actor="system")
    )
    assert len(await store.approval_log(B)) == 1 and await store.approval_log("c" * 64) == []


async def test_s00_ac17_ops_spy() -> None:
    backing = fakes.InMemoryBacking()
    ops = fakes.SpyOpsClient(backing, now=fakes.fixed_clock(NOW))
    store = fakes.InMemoryDecisionStore(backing)
    opp = opportunity()
    card = await ops.post_approval_card(opp)
    assert not card.reused
    # Effective expiry = min(offer expiry, now + 24h).
    assert card.effective_expires_at == NOW + timedelta(hours=24)
    again = await ops.post_approval_card(opp)
    assert again.reused and again.message_ts == card.message_ts and ops.posted == [B]
    with pytest.raises(m.OpsRefused) as refused:
        await ops.create_draft_po(B)
    assert refused.value.code == "not_approved"
    await store.record_decision(_decision(B, "reject", reason="no"))
    with pytest.raises(m.OpsRefused):
        await ops.create_draft_po(B)
    backing.decisions.clear()
    await store.record_decision(_decision(B, "edit", quantity=4))
    po = await ops.create_draft_po(B)
    assert po.quantity == 4 and po.decision_action == "edit" and po.po_id == po_id(B)
    assert (await ops.create_draft_po(B)).po_id == po.po_id and len(backing.draft_pos) == 1
    first = await ops.post_confirmation(B)
    second = await ops.post_confirmation(B)
    assert first.posted and not first.reused and not second.posted and second.reused
    other = "c" * 64
    with pytest.raises(m.OpsRefused) as no_po:
        await ops.post_confirmation(other)
    assert no_po.value.code == "no_draft_po"
    assert (await ops.update_card(B, "rejected")).updated
    assert not (await ops.update_card(B, "rejected")).updated
    ops.raise_once("update_card", B, RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        await ops.update_card(B, "expired")
    await ops.update_card(B, "expired")  # the scripted error was consumed
    big = _decision(B, "edit", quantity=99)
    backing.decisions[B] = big
    with pytest.raises(m.OpsRefused) as too_many:
        await ops.create_draft_po(B)
    assert too_many.value.code == "quantity_exceeds_offer"


async def test_s00_ac17_ops_state_fake() -> None:
    backing = fakes.InMemoryBacking()
    state = fakes.InMemoryOpsState(backing)
    src = "feed:demo-deals"
    # Breaker CAS by version.
    closed = await state.get_breaker(src)
    assert closed.version == 0
    opened = closed.model_copy(update={"state": "open", "consecutive_failures": 3})
    assert await state.cas_breaker(src, 0, opened)
    assert not await state.cas_breaker(src, 0, opened)
    assert (await state.get_breaker(src)).version == 1
    assert await state.record_breaker_outcome(RUN, src, "failure", NOW)
    assert not await state.record_breaker_outcome(RUN, src, "failure", NOW)
    # Exclusive leases.
    async with state.source_lease(src) as first, state.source_lease(src) as second:
        assert first and not second
    async with state.source_lease(src) as again:
        assert again
    # Kill switches.
    assert not (await state.kill_state(src)).global_on
    await state.set_kill("source", src, True, "os:test", "drill", NOW)
    kill = await state.kill_state(src)
    assert kill.source_on and not kill.global_on
    # mark_run transition guard.
    assert await state.mark_run(RUN, "running", at=NOW)
    assert not await state.mark_run(RUN, "skipped", at=NOW)
    assert await state.mark_run(RUN, "awaiting_approval", at=NOW)
    assert not await state.mark_run(RUN, "running", at=NOW)  # P22
    assert (await state.get_run(RUN)).status == "awaiting_approval"  # type: ignore[union-attr]
    assert await state.mark_run(RUN, "completed", at=NOW + timedelta(seconds=5))
    assert not await state.mark_run(RUN, "failed", at=NOW)
    assert (await state.get_run(RUN)).ended_at is not None  # type: ignore[union-attr]
    other = "run:feed:demo-deals:2026-12-17T10:00:00.000000Z"
    assert not await state.mark_run(other, "completed", at=NOW)
    assert await state.mark_run(other, "running", at=NOW)
    assert [r.run_id for r in await state.list_resumable()] == [other]
    assert await state.bump_resume_attempts(other) == 1
    # Alerts and ledger idempotency.
    rec = m.AlertRecord.model_validate(example("alert_record_kill"))
    assert await state.record_alert(rec) and not await state.record_alert(rec)
    await state.mark_alert_delivered(rec.alert_key, "slack")
    assert backing.alerts[rec.alert_key].delivered[-1] == "slack"
    usage_row = m.ModelUsageRow(
        call_id="c1",
        run_id=RUN,
        source=src,
        node="value",
        attempt=1,
        model="fake/frontier",
        input_tokens=10,
        output_tokens=5,
        cost_usd=Decimal("0.001"),
        at=NOW,
    )
    assert await state.record_model_usage(usage_row)
    assert not await state.record_model_usage(usage_row)
    refused_row = usage_row.model_copy(
        update={"call_id": "c2", "refused": "cost", "input_tokens": 0}
    )
    await state.record_model_usage(refused_row)
    totals = await state.usage_totals(RUN)
    assert totals.input_tokens == 10 and totals.models == {"fake/frontier": 1}
    assert totals.refused == "cost"
    # Failure injection.
    backing.fail("ops_state", "mark_run", m.StoreUnavailable("ops"))
    with pytest.raises(m.StoreUnavailable):
        await state.mark_run(other, "completed", at=NOW)
    backing.clear_failures()
    assert await state.mark_run(other, "completed", at=NOW)


async def test_s00_ac17_ops_report_semantics() -> None:
    backing = fakes.InMemoryBacking()
    state = fakes.InMemoryOpsState(backing)
    offers = fakes.InMemoryOfferStore(backing)
    ops = fakes.SpyOpsClient(backing, now=fakes.fixed_clock(NOW))
    decisions = fakes.InMemoryDecisionStore(backing)
    since, until = NOW, NOW + timedelta(hours=1)
    run_in = "run:supplier:acme-pricelist:2026-12-17T09:30:00.000000Z"  # started in the window
    run_out = "run:feed:demo-deals:2026-12-17T07:00:00.000000Z"  # before the window
    skipped = "run:feed:demo-deals:2026-12-17T09:40:00.000000Z"
    await state.mark_run(run_in, "running", at=NOW + timedelta(minutes=30))
    await state.mark_run(run_out, "running", at=NOW - timedelta(hours=2))
    await state.mark_run(skipped, "skipped", at=NOW + timedelta(minutes=40))
    opp = opportunity().model_copy(update={"run_id": run_in})
    await offers.record_offers(run_in, [opp.offer], NOW + timedelta(minutes=31))
    await offers.record_opportunity(opp, NOW + timedelta(minutes=32))
    await ops.post_approval_card(opp)
    # Decided two hours after `until`: still reported, because its run is in the window.
    await decisions.record_decision(_decision(B, decided_at=until + timedelta(hours=2)))
    for index, (run_id, cost) in enumerate([(run_in, "0.5"), (run_out, "9"), (skipped, "1")]):
        await state.record_model_usage(
            m.ModelUsageRow(
                call_id=f"u{index}",
                run_id=run_id,
                source=run_id.split(":")[1] + ":" + run_id.split(":")[2],
                node="value",
                attempt=1,
                model="fake/frontier",
                input_tokens=100,
                output_tokens=10,
                cost_usd=Decimal(cost),
                at=NOW,
            )
        )
    rows = await state.report_rows(since, until)
    assert {r.run_id for r in rows.runs} == {run_in, skipped}
    assert (
        set(rows.opportunities_per_run) == {run_in, skipped}
        and rows.opportunities_per_run[run_in] == 1
    )
    assert set(rows.run_costs) == {run_in, skipped} and rows.run_costs[run_in] == Decimal("0.5")
    assert rows.decisions_available and [d.run_id for d in rows.decisions] == [run_in]
    assert rows.offers_first_seen == {"supplier:acme-pricelist": 1}
    usage = await state.run_usage(m.Window(start=since, end=until))
    assert [u.run_id for u in usage] == [run_in]  # skipped runs excluded
    await state.mark_run(run_in, "completed", at=NOW, totals=m.RunTotals(steps=9))
    assert (await state.run_usage(m.Window(start=since, end=until)))[0].steps == 9


async def test_s00_ac17_learning_fake() -> None:
    backing = fakes.InMemoryBacking()
    learning = fakes.InMemoryLearningStore(backing)
    offers = fakes.InMemoryOfferStore(backing)
    opp = opportunity()
    await offers.record_offers(opp.run_id, [opp.offer], NOW)
    titles = await learning.offer_titles([B, "d" * 64])
    assert titles == {B: opp.offer.title}
    row = m.LearnRow.model_validate(example("learn_row") | {"offer_id": B})
    sale = m.RealisedSale.model_validate(example("realised_sale") | {"offer_id": B})
    window = m.Window(start=datetime(2026, 1, 1, tzinfo=UTC), end=datetime(2028, 1, 1, tzinfo=UTC))
    await learning.record_run([row], m.RunOutcome.model_validate(example("run_outcome")))
    await learning.insert_realised_sales([sale], "b1", replace=False)
    assert await learning.realised_joined(window) == []  # no stored opportunity yet
    await offers.record_opportunity(opp, NOW)
    joined = await learning.realised_joined(window)
    assert len(joined) == 1 and joined[0].margin == opp.margin
    assert (await learning.insert_realised_sales([sale], "b2", replace=False)).conflicts == 1
    # Derived from the stored batch ids (max suffix + 1), like the Postgres store: a read.
    assert (
        await learning.next_batch_seq(NOW.date()) == 1 == await learning.next_batch_seq(NOW.date())
    )


async def test_s00_ac17_offer_store_fake() -> None:
    backing = fakes.InMemoryBacking()
    store = fakes.InMemoryOfferStore(backing)
    opp = opportunity()
    assert await store.seen(B) is None
    await store.record_offers("run:A", [opp.offer], NOW)
    await store.record_offers("run:B", [opp.offer], NOW)
    assert await store.seen(B) == "run:A" and len(backing.offers) == 1
    drop = m.DroppedOffer.model_validate(example("dropped_offer_scout"))
    await store.record_dropped([drop, drop])
    assert len(backing.drops) == 1
    backing.fail("offers", "seen", m.StoreUnavailable("offers"))
    with pytest.raises(m.StoreUnavailable):
        await store.seen(B)


async def test_s00_ac17_feeds_client_fake() -> None:
    feeds = fakes.FakeFeedsClient()
    listing = await feeds.list_items("feed:demo-deals")
    assert isinstance(listing, m.FeedListing) and len(listing.items) >= 5
    assert isinstance(await feeds.list_items("feed:nope"), m.FeedError)
    url = listing.items[0].url
    assert isinstance(await feeds.fetch_page("feed:demo-deals", url), m.FeedPage)
    refused = await feeds.fetch_page("feed:demo-deals", "https://evil.example/x")
    assert isinstance(refused, m.FeedError) and refused.error == "url_not_listed"
    feeds.unavailable = m.FeedsUnavailable("down")
    with pytest.raises(m.FeedsUnavailable):
        await feeds.list_items("feed:demo-deals")


def test_s00_ac17_demo_helpers() -> None:
    clock = fakes.StepClock(NOW, timedelta(seconds=2))
    assert clock() == NOW and clock() == NOW + timedelta(seconds=2)
    policies = fakes.demo_policies(min_margin="0.2", shortlist_n=3, category_cap=1)
    assert policies.margin_risk.min_margin == Decimal("0.2")
    assert (policies.rank.shortlist_n, policies.rank.category_cap) == (3, 1)
    assert policies.margin_risk.fees.row_for("cameras").fee_rate == Decimal("0.12")
    assert policies.margin_risk.risk.seller_reputation.sources["feed:demo-deals"] == Decimal("0.80")
    schema_models = [m.Valuation, m.Opportunity]
    assert all(issubclass(s, BaseModel) for s in schema_models)
    assert json.loads(json.dumps(sorted(fakes.BASE_PRICES)))


async def test_s00_ac17_spy_ops_shares_opportunities_through_the_backing() -> None:
    backing = fakes.InMemoryBacking()
    first = fakes.SpyOpsClient(backing, now=fakes.fixed_clock(NOW))
    second = fakes.SpyOpsClient(backing, now=fakes.fixed_clock(NOW))
    await first.post_approval_card(opportunity())
    await fakes.InMemoryDecisionStore(backing).record_decision(_decision(B))
    po = await second.create_draft_po(B)
    assert po.offer_id == B and len(backing.draft_pos) == 1
    assert (await second.create_draft_po(B)).po_id == po.po_id and len(backing.draft_pos) == 1
