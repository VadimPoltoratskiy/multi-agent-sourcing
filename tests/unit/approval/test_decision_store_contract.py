"""P04-T8: one `DecisionStore` contract over the in-memory fake and the Postgres adapter.

`[fake]` runs everywhere; `[postgres]` carries the `integration` marker (docker compose).
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.approval import PostgresDecisionStore, PostgresOpsStore
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain import models as m
from relay_sourcing.domain.approval import committed_spend_from, landed_cost, po_value
from relay_sourcing.domain.ids import po_id
from relay_sourcing.mcp_servers.ops import OpsStore

from ._support import NOW, InMemoryOpsStore, make_opportunity

KINDS = [
    "fake",
    pytest.param("postgres", marks=pytest.mark.integration),
]
PostgresFactory = Callable[..., AbstractAsyncContextManager[str]]


@dataclass
class StoreEnv:
    decisions: Any
    ops: Any
    seed: Callable[[m.Opportunity], Any]

    async def card(
        self, n: int, *, status: m.CardStatus = "pending", **kwargs: Any
    ) -> m.Opportunity:
        """Seed offer, opportunity and a card; return the opportunity."""
        opp = make_opportunity(n, **kwargs)
        await self.seed(opp)
        card = m.ApprovalCard(
            offer_id=opp.offer.offer_id, run_id=opp.run_id, thread_id=opp.run_id,
            category=opp.category, channel="C1", message_ts=f"{1766000000 + n}.000100",
            posted_at=NOW, effective_expires_at=NOW + timedelta(hours=24), status=status,
            offer_quantity=opp.offer.quantity, unit_price=opp.offer.price,
            unit_shipping=opp.margin.shipping,
        )  # fmt: skip
        await self.ops.insert_card(card)
        return opp

    async def decide(
        self, opp: m.Opportunity, action: m.DecisionAction = "approve", **kwargs: Any
    ) -> m.RecordResult:
        reason = kwargs.pop("reason", {"reject": "no", "expired": "expired"}.get(action))
        quantity = kwargs.pop("quantity", 4 if action == "edit" else None)
        buyer = kwargs.pop("buyer", "system:expiry" if action == "expired" else "b-anna")
        via = kwargs.pop("via", "system" if action == "expired" else "slack")
        decision = m.Decision(
            offer_id=opp.offer.offer_id, buyer_id=buyer, action=action, quantity=quantity,
            reason=reason, decided_at=kwargs.pop("at", NOW), via=via,
        )  # fmt: skip
        return await self.decisions.record_decision(decision)

    async def po(self, opp: m.Opportunity, created_at: datetime = NOW) -> m.DraftPO:
        def plan(decision: m.Decision, stored: m.Opportunity) -> m.DraftPO:
            quantity = decision.quantity or stored.offer.quantity
            shipping = stored.margin.shipping
            return m.DraftPO(
                offer_id=stored.offer.offer_id, po_id=po_id(stored.offer.offer_id),
                buyer_id=decision.buyer_id,
                decision_action="edit" if decision.action == "edit" else "approve",
                quantity=quantity, unit_price=stored.offer.price, unit_shipping=shipping,
                po_value=po_value(quantity, stored.offer.price),
                landed_cost=landed_cost(quantity, stored.offer.price, shipping),
                category=stored.category, source=stored.offer.source, url=stored.offer.url,
                status="draft", created_at=created_at,
            )  # fmt: skip

        result = await self.ops.create_draft_po(opp.offer.offer_id, plan)
        assert not isinstance(result, str)
        return result[0]


@asynccontextmanager
async def store_env(kind: str, postgres_database: PostgresFactory) -> AsyncIterator[StoreEnv]:
    if kind == "fake":
        backing = fakes.InMemoryBacking()
        offers = fakes.InMemoryOfferStore(backing)

        async def seed_fake(opp: m.Opportunity) -> None:
            await offers.record_offers(opp.run_id, [opp.offer], NOW)
            await offers.record_opportunity(opp, NOW)

        yield StoreEnv(fakes.InMemoryDecisionStore(backing), InMemoryOpsStore(backing), seed_fake)
        return
    async with postgres_database() as url:
        pool = await open_pool(url, name="contract")
        try:
            pg_offers = PostgresOfferStore(pool)

            async def seed_pg(opp: m.Opportunity) -> None:
                await pg_offers.record_offers(opp.run_id, [opp.offer], NOW)
                await pg_offers.record_opportunity(opp, NOW)

            yield StoreEnv(PostgresDecisionStore(pool), PostgresOpsStore(pool), seed_pg)
        finally:
            await pool.close()


@pytest.mark.parametrize("kind", KINDS)
async def test_s04_ac37_committed_spend_contract(
    kind: str, postgres_database: PostgresFactory
) -> None:
    dec = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    jan = datetime(2027, 1, 1, 0, 0, 1, tzinfo=UTC)
    async with store_env(kind, postgres_database) as env:
        a = await env.card(1)  # laptops, 12 x (270.00 + 3.75) = 3285.00, December
        b = await env.card(2, price="100.10", quantity=2, shipping="1.00")  # 202.20, Dec 31
        c = await env.card(3)  # laptops again, January
        d = await env.card(4, category="audio", price="190.00", quantity=3, shipping="15.00")
        r = await env.card(5)  # rejected: commits nothing
        x = await env.card(6)  # expired: commits nothing
        blocked = await env.card(7)  # approved but never turned into a PO
        for opp in (a, b, c, d):
            await env.decide(opp, "approve")
        await env.decide(r, "reject")
        await env.decide(x, "expired")
        await env.decide(blocked, "approve")
        pos = [
            await env.po(a, NOW),
            await env.po(b, dec),
            await env.po(c, jan),
            await env.po(d, NOW),
        ]
        spend = await env.decisions.committed_spend("laptops_computers", "2026-12")
        assert (spend.committed_landed_cost, spend.draft_pos) == (Decimal("3487.20"), 2)
        for category, period in (
            ("laptops_computers", "2026-12"),
            ("laptops_computers", "2027-01"),
            ("audio", "2026-12"),
            ("audio", "2027-01"),
            ("phones", "2026-12"),
        ):
            got = await env.decisions.committed_spend(category, period)  # type: ignore[arg-type]
            assert got == committed_spend_from(pos, category, period)  # type: ignore[arg-type]
        empty = await env.decisions.committed_spend("phones", "2026-12")
        assert (empty.committed_landed_cost, empty.draft_pos) == (Decimal("0.00"), 0)
        assert [d.offer_id for d in await env.decisions.approved_without_po()] == [
            blocked.offer.offer_id
        ]


@pytest.mark.parametrize("kind", KINDS)
async def test_s04_ac8_first_decision_wins(kind: str, postgres_database: PostgresFactory) -> None:
    async with store_env(kind, postgres_database) as env:
        opp = await env.card(1)
        oid = opp.offer.offer_id
        assert (await env.decisions.card(oid)) is not None
        assert [c.offer_id for c in await env.decisions.pending()] == [oid]
        results = await asyncio.gather(
            env.decide(opp, "approve"),
            env.decide(opp, "reject", reason="late"),
            env.decide(opp, "edit"),
        )
        assert sorted(r.first for r in results) == [False, False, True]
        winner = next(r.stored for r in results if r.first)
        assert all(r.stored == winner for r in results)  # the stored row never changes
        assert await env.decisions.approval_for(oid) == winner
        card = await env.decisions.card(oid)
        assert card is not None and card.status == "decided"
        assert card.offer_quantity == 12 and card.unit_price == Decimal("270.00")
        assert card.unit_shipping == Decimal("3.75") and card.category == "laptops_computers"
        assert await env.decisions.pending() == []
        assert [c.offer_id for c in await env.decisions.cards(["decided"])] == [oid]
        assert await env.decisions.card("f" * 64) is None
        assert await env.decisions.approval_for("f" * 64) is None


@pytest.mark.parametrize("kind", KINDS)
async def test_s04_ac32_log_roundtrip(kind: str, postgres_database: PostgresFactory) -> None:
    async with store_env(kind, postgres_database) as env:
        opp = await env.card(1)
        other = await env.card(2)
        entries = [
            m.ApprovalLogEntry(at=NOW, offer_id=opp.offer.offer_id, event="decision_recorded",
                               actor="b-anna", via="console", os_user="alice"),
            m.ApprovalLogEntry(at=NOW, offer_id=opp.offer.offer_id, event="decision_refused",
                               actor="slack:T1:U1", via="slack", code="category"),
            m.ApprovalLogEntry(at=NOW, offer_id=other.offer.offer_id, event="resume_noop",
                               actor="resume-path"),
        ]  # fmt: skip
        for entry in entries:
            await env.decisions.log_event(entry)
        assert await env.decisions.approval_log(opp.offer.offer_id) == entries[:2]
        assert await env.decisions.approval_log() == entries
        assert await env.decisions.approval_log("e" * 64) == []


@pytest.mark.parametrize("kind", KINDS)
async def test_ac14_reason_stored_verbatim(kind: str, postgres_database: PostgresFactory) -> None:
    async with store_env(kind, postgres_database) as env:
        opp = await env.card(1)
        reason = "Battery health <b>not stated</b>;\nlast lot had 30% returns"
        await env.decide(opp, "reject", reason=reason)
        stored = await env.decisions.approval_for(opp.offer.offer_id)
        assert stored is not None and stored.reason == reason and stored.action == "reject"


@pytest.mark.parametrize("kind", KINDS)
async def test_s04_ac20_ops_store_flow(kind: str, postgres_database: PostgresFactory) -> None:
    async with store_env(kind, postgres_database) as env:
        opp = await env.card(1)
        oid = opp.offer.offer_id
        assert await env.ops.get_draft_po(oid) is None
        refused = await env.ops.create_draft_po(oid, lambda d, o: "not_approved")
        assert refused == "not_approved"  # no decision yet
        await env.decide(opp, "edit")
        assert (
            await env.ops.create_draft_po("f" * 64, lambda d, o: "not_approved") == "not_approved"
        )
        planned_refusal = await env.ops.create_draft_po(oid, lambda d, o: "exceeds_max_po")
        assert planned_refusal == "exceeds_max_po" and await env.ops.get_draft_po(oid) is None
        first = await env.po(opp)
        assert first.quantity == 4 and first.decision_action == "edit"
        again = await env.ops.create_draft_po(oid, lambda d, o: "exceeds_max_po")
        assert not isinstance(again, str) and again == (first, False)
        card = await env.ops.get_card(oid)
        assert card is not None and card.status == "po_created"
        assert await env.ops.claim_confirmation(oid, NOW) is True
        assert await env.ops.claim_confirmation(oid, NOW) is False
        await env.ops.release_confirmation(oid)
        assert await env.ops.claim_confirmation(oid, NOW) is True
        assert await env.ops.set_card_status(oid, "confirmed") is True
        assert await env.ops.set_card_status(oid, "confirmed") is False
        stored = await env.ops.load_opportunity(oid)
        assert stored is not None and stored.offer.offer_id == oid
        assert await env.ops.load_opportunity("f" * 64) is None


def test_s04_ac20_ops_store_structural() -> None:
    import ast
    from pathlib import Path

    class Unopened:
        """A pool stub: `PostgresOpsStore` only keeps it."""

    assert isinstance(PostgresOpsStore(Unopened()), OpsStore)  # type: ignore[arg-type]
    assert isinstance(InMemoryOpsStore(fakes.InMemoryBacking()), OpsStore)
    path = Path(__file__).resolve().parents[3] / "src/relay_sourcing/adapters/postgres/approval.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert "mcp_servers" not in (node.module or "")
        if isinstance(node, ast.Name):
            assert node.id != "OpsStore"
        if isinstance(node, ast.alias):
            assert node.name != "OpsStore"
