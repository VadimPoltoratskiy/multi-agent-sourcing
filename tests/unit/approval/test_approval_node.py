"""P04-T4: the approval node and the act helper over the real trigger, guard and router."""

from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m
from relay_sourcing.graph.nodes.approval import ApprovalActFailed

from ._support import (
    NOW,
    RUN,
    Harness,
    RecordingOpsClient,
    RecordingPoster,
    build_harness,
    make_deps,
    ops_session,
    record_decision,
)


def events(backing: fakes.InMemoryBacking, event: str) -> list[str]:
    return [e.offer_id for e in backing.approval_log if e.event == event]


async def started(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, ops: Any, **kwargs: Any
) -> tuple[Harness, Any]:
    harness = await build_harness(ops, backing, **kwargs)
    return harness, await harness.start()


async def test_ac09_one_card_per_opportunity_and_paused(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, output = await started(backing, poster, ops)
        ids = sorted(o.offer.offer_id for o in harness.opportunities)
        assert len(poster.posts) == 3 and len(backing.cards) == 3
        assert sorted(i.value["offer_id"] for i in output.interrupts) == ids
        assert all(set(i.value) == {"offer_id"} for i in output.interrupts)
        pending = await harness.pending()
        assert sorted(pending) == ids
        snapshot = await harness.graph.aget_state(harness.config())
        assert snapshot.next  # paused with a checkpoint, not finished
        assert not backing.draft_pos and not backing.confirmations
        assert {c.status for c in backing.cards.values()} == {"pending"}


async def test_s04_ac2_card_before_interrupt_payload_offer_id_only(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, output = await started(backing, poster, ops, count=1)
        offer_id = harness.opportunities[0].offer.offer_id
    assert ops.calls == [("post_approval_card", offer_id)]  # the only call before the interrupt
    assert len(poster.posts) == 1
    assert [set(i.value) for i in output.interrupts] == [{"offer_id"}]
    assert output.interrupts[0].value == {"offer_id": offer_id}


async def test_s04_ac1_sibling_resume_reuses_card(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops)
        first = harness.opportunities[0].offer.offer_id
        await record_decision(backing, first, "approve")
        await harness.resume(first)
        assert len(poster.posts) == 3  # siblings re-executed up to their interrupt: no new card
        assert len(events(backing, "card_reused")) >= 2
        assert len(events(backing, "card_posted")) == 3
        pending = await harness.pending()
        assert first not in pending and len(pending) == 2
    assert ops.of("create_draft_po") == [first]


async def test_s04_ac3_action_from_stored_decision(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "reject", reason="bad grade")
        # The resume value is the offer id for every action: it never carries the decision.
        await harness.resume(oid)
    assert ops.of("create_draft_po") == [] and ops.of("post_confirmation") == []
    assert ops.of("update_card") == [oid]
    assert backing.cards[oid].status == "rejected"
    assert backing.decisions[oid].reason == "bad grade"


async def test_s04_ac4_resume_without_stored_decision_no_action(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=2)
        a, b = (o.offer.offer_id for o in harness.opportunities)
        await harness.resume(a)  # no stored decision for a
        await record_decision(backing, b, "approve")
        await harness.resume(b, value="0" * 64)  # a mismatched offer id for b
    gated = {"create_draft_po", "post_confirmation", "update_card"}
    assert not [c for c in ops.calls if c[0] in gated]
    anomalies = [e for e in backing.approval_log if e.event == "resume_anomaly"]
    assert {(e.offer_id, e.code) for e in anomalies} == {
        (a, "no_decision"), (b, "offer_mismatch"),
    }  # fmt: skip
    assert not backing.draft_pos and backing.cards[b].status == "decided"


async def test_s04_ac23_approve_po_then_confirmation(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "approve")
        await harness.resume(oid)
    assert [c for c in ops.calls if c[0] != "post_approval_card"] == [
        ("create_draft_po", oid),
        ("post_confirmation", oid),
    ]
    assert backing.cards[oid].status == "confirmed" and len(backing.draft_pos) == 1


async def test_s04_ac23_po_refused_no_confirmation(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        # 12 x 900.00 = 10800.00 exceeds every buyer limit, but the demo decision skips the
        # decision path's check on purpose: the server must refuse it (defence in depth).
        harness, _ = await started(backing, poster, ops, count=1, price="900.00")
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "approve")
        await harness.resume(oid)
    assert ops.of("post_confirmation") == []
    assert ops.of("update_card") == [oid]
    assert backing.cards[oid].status == "po_refused" and not backing.draft_pos
    assert any(
        e.event == "card_updated" and e.code == "exceeds_max_po" for e in backing.approval_log
    )
    update = poster.updates[-1][2]
    assert update.status is not None and "draft PO refused: `exceeds_max_po`" in update.status


@pytest.mark.parametrize(("action", "status"), [("reject", "rejected"), ("expired", "expired")])
async def test_s04_ac24_reject_expired_update_card_no_po(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, action: Any, status: str
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        if action == "expired":
            await record_decision(backing, oid, "expired", buyer="system:expiry", via="system")
        else:
            await record_decision(backing, oid, "reject")
        await harness.resume(oid)
    assert ops.of("update_card") == [oid]
    assert ops.of("create_draft_po") == [] and ops.of("post_confirmation") == []
    assert backing.cards[oid].status == status
    final = poster.updates[-1][2]
    assert final.actions is False and final.state == status


async def test_s04_ac31_decision_in_state(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops)
        ids = [o.offer.offer_id for o in harness.opportunities]
        await record_decision(backing, ids[0], "approve")
        await record_decision(backing, ids[1], "edit", quantity=4)
        await record_decision(backing, ids[2], "reject", reason="no thanks")
        for oid in ids:
            result = await harness.resume(oid)
    state = result.value
    assert set(state["decisions"]) == set(ids)
    for oid in ids:
        assert state["decisions"][oid] == backing.decisions[oid]
    assert state["decisions"][ids[2]].reason == "no thanks"  # AC-14: the reason is in state
    assert not result.interrupts


async def test_ac10_no_po_without_decision(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops)
        for opportunity in harness.opportunities:
            await harness.resume(opportunity.offer.offer_id)
    assert ops.of("create_draft_po") == [] and ops.of("post_confirmation") == []
    assert not backing.draft_pos and not backing.confirmations and not poster.updates


async def test_ac11_transient_after_resume_not_retried_in_process(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "approve")
        original = m.TransientError("slack_unavailable")
        ops.raise_once("post_confirmation", oid, original)
        pending = await harness.pending()
        with pytest.raises(m.NodeAttemptsExhausted) as caught:
            await harness.resume(oid)
        exc = caught.value
        assert (exc.node, exc.error_type) == ("approval", "ApprovalActFailed")
        assert isinstance(exc.__cause__, ApprovalActFailed)
        assert exc.__cause__.__cause__ is original and exc.__cause__.code == "slack_unavailable"
        assert ops.of("create_draft_po") == [oid] and ops.of("post_confirmation") == [oid]
        snapshot = await harness.graph.aget_state(harness.config())
        errored = [t for t in snapshot.tasks if t.error and t.result is None]
        assert len(errored) == 1  # the errored approval task is kept in the checkpoint
        after = await harness.pending()
        assert after == pending  # the same interrupt id: no new interrupt was raised
        run = await harness.ops_state.get_run(RUN)
        assert run is not None and run.status == "awaiting_approval"
        assert len(backing.draft_pos) == 1 and backing.cards[oid].status != "confirmed"


@pytest.mark.parametrize(
    "error",
    [m.TransientError("x"), TimeoutError(), ConnectionError(), m.ModelTimeout()],
    ids=["transient", "timeout", "connection", "model_timeout"],
)
async def test_ac11_approval_act_failed_contract(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, error: Exception
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "approve")
        ops.raise_once("create_draft_po", oid, error)
        with pytest.raises(m.NodeAttemptsExhausted) as caught:
            await harness.resume(oid)
        assert caught.value.error_type == "ApprovalActFailed"
        cause = caught.value.__cause__
        assert isinstance(cause, ApprovalActFailed) and cause.__cause__ is error
        assert not isinstance(cause, m.GUARD_RETRYABLE)
        assert ops.of("create_draft_po") == [oid]  # exactly one attempt: no in-process retry
        assert ops.of("post_confirmation") == []


async def test_ac11_ops_refused_is_not_converted(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        ops = RecordingOpsClient(client)
        harness, _ = await started(backing, poster, ops, count=1)
        oid = harness.opportunities[0].offer.offer_id
        await record_decision(backing, oid, "approve")
        ops.raise_once("create_draft_po", oid, m.OpsRefused("exceeds_max_po"))
        await harness.resume(oid)  # becomes update_card(po_refused), no exception
    assert ops.of("update_card") == [oid] and backing.cards[oid].status == "po_refused"
    assert NOW  # clock constant used by the harness
