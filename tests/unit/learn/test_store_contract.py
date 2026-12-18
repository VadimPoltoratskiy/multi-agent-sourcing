"""P06-T1: one LearningStore contract, run against the fake and (integration) Postgres."""

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.domain import models as m
from relay_sourcing.ports import LearningStore

from . import _support as sp

NOW = sp.NOW


@dataclass
class Backend:
    store: LearningStore
    pool: Any = None
    backing: fakes.InMemoryBacking | None = None

    async def seed(
        self, n: int, action: m.DecisionAction = "approve", *, with_decision: bool = True
    ) -> tuple[m.Opportunity, m.Decision | None]:
        opp = sp.opportunity(n)
        dec = sp.decision(opp.offer.offer_id, action, quantity=3) if with_decision else None
        if self.backing is not None:
            await sp.seed_fake_pipeline(self.backing, opp, dec)
            return opp, dec
        await sp.seed_pg_pipeline(self.pool, opp, dec)
        return opp, dec

    async def plant_orphans(self, n: int) -> None:
        """A draft PO (and a confirmation log row) with no approve/edit decision."""
        opp, _ = await self.seed(n, with_decision=False)
        offer_id = opp.offer.offer_id
        if self.backing is not None:
            self.backing.draft_pos[offer_id] = m.DraftPO(
                offer_id=offer_id,
                po_id="DPO-" + offer_id[:12],
                buyer_id="b-anna",
                decision_action="approve",
                quantity=1,
                unit_price=opp.offer.price,
                unit_shipping=Decimal(0),
                po_value=opp.offer.price,
                landed_cost=opp.offer.price,
                category=opp.category,
                source=sp.SOURCE,  # type: ignore[arg-type]
                url=opp.offer.url,
                status="draft",
                created_at=NOW,
            )
            return
        async with self.pool.connection() as conn:
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                "INSERT INTO draft_po (offer_id, po_id, buyer_id, decision_action, quantity, "
                "unit_price, unit_shipping, po_value, landed_cost, category, source, url, "
                "status, created_at) VALUES (%s, %s, 'b-anna', 'approve', 1, 1, 0, 1, 1, %s, "
                "%s, %s, 'draft', %s)",
                (offer_id, "DPO-" + offer_id[:12], opp.category, sp.SOURCE, opp.offer.url, NOW),
            )

    async def plant_confirmation(self, offer_id: str) -> None:
        if self.backing is not None:
            self.backing.approval_log.append(
                m.ApprovalLogEntry(
                    at=NOW, offer_id=offer_id, event="confirmation_posted", actor="graph:approval"
                )
            )
            return
        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO approval_log (at, offer_id, event, actor) "
                "VALUES (%s, %s, 'confirmation_posted', 'graph:approval')",
                (NOW, offer_id),
            )

    async def count(self, what: str) -> int:
        if self.backing is not None:
            return {
                "outcomes": len(self.backing.outcomes),
                "eval_runs": len(self.backing.eval_runs),
                "activations": len(self.backing.activations),
            }[what]
        table = {
            "outcomes": "run_outcomes",
            "eval_runs": "eval_runs",
            "activations": "stacker_activations",
        }[what]
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT count(*) FROM " + table)  # noqa: S608
            row = await cur.fetchone()
        return int(row[0])


@pytest.fixture(params=["fake", pytest.param("postgres", marks=pytest.mark.integration)])
async def backend(
    request: pytest.FixtureRequest, postgres_database: Callable[..., Any]
) -> AsyncIterator[Backend]:
    if request.param == "fake":
        backing = fakes.InMemoryBacking()
        yield Backend(fakes.InMemoryLearningStore(backing), backing=backing)
        return
    async with postgres_database() as url:
        pool = await open_pool(url, name="learn-contract")
        try:
            yield Backend(PostgresLearningStore(pool), pool=pool)
        finally:
            await pool.close()


async def test_s06_ac3_store_upsert_idempotent(backend: Backend) -> None:
    opp1, dec1 = await backend.seed(1, "approve")
    opp2, dec2 = await backend.seed(2, "reject")
    assert dec1 is not None and dec2 is not None
    rows = [sp.learn_row(opp1, dec1), sp.learn_row(opp2, dec2)]
    outcome = sp.run_outcome(surfaced=2)
    await backend.store.record_run(rows, outcome)
    await backend.store.record_run(rows, outcome)
    stored = await backend.store.decision_rows(sp.window())
    assert sorted(r.offer_id for r in stored) == sorted(r.offer_id for r in rows)
    assert await backend.count("outcomes") == 1
    first = next(r for r in stored if r.offer_id == opp1.offer.offer_id)
    assert first == rows[0]  # Decimals, timestamps and flags round-trip exactly


async def test_s06_ac3_stored_outcomes_and_titles(backend: Backend) -> None:
    opp, dec = await backend.seed(1, "approve")
    other = sp.opportunity(2).offer.offer_id
    found = await backend.store.stored_outcomes([opp.offer.offer_id, other])
    assert found[opp.offer.offer_id].decision == dec
    assert found[opp.offer.offer_id].draft_po_quantity == (dec.quantity or opp.offer.quantity)  # type: ignore[union-attr]
    assert found[opp.offer.offer_id].first_seen_at == NOW
    assert found[other].decision is None and found[other].draft_po_quantity is None
    titles = await backend.store.offer_titles([opp.offer.offer_id, other])
    assert titles == {opp.offer.offer_id: opp.offer.title}


async def test_s06_ac5_realised_sales_join_by_offer_id(backend: Backend) -> None:
    opp, dec = await backend.seed(1, "approve")
    assert dec is not None
    await backend.store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
    candidates = await backend.store.sales_candidates()
    assert [c.offer_id for c in candidates] == [opp.offer.offer_id]
    assert candidates[0].quantity == (dec.quantity or opp.offer.quantity)
    assert candidates[0].category == opp.category and candidates[0].condition == "refurbished"
    sale = sp.sale(opp.offer.offer_id, price="205.10")
    result = await backend.store.insert_realised_sales([sale], "sales-2026-12-17-01", False)
    assert (result.accepted, result.conflicts, result.rejected) == (1, 0, ())
    joined = await backend.store.realised_joined(sp.window())
    assert len(joined) == 1
    assert joined[0].learn_row.offer_id == opp.offer.offer_id
    assert joined[0].realised.unit_sale_price == Decimal("205.10")
    assert joined[0].margin == opp.margin
    assert await backend.store.sales_candidates() == []  # sold offers are no longer candidates


async def test_s06_ac7_sales_reimport_conflict_and_replace(
    backend: Backend, caplog: pytest.LogCaptureFixture
) -> None:
    opp, dec = await backend.seed(1, "approve")
    assert dec is not None
    await backend.store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
    first = sp.sale(opp.offer.offer_id, price="200.00", batch="sales-2026-12-17-01")
    await backend.store.insert_realised_sales([first], "sales-2026-12-17-01", False)
    again = sp.sale(opp.offer.offer_id, price="999.00", batch="sales-2026-12-17-02")
    result = await backend.store.insert_realised_sales([again], "sales-2026-12-17-02", False)
    assert (result.accepted, result.conflicts) == (0, 1)
    joined = await backend.store.realised_joined(sp.window())
    assert joined[0].realised.unit_sale_price == Decimal("200.00")
    with caplog.at_level(logging.INFO):
        replaced = await backend.store.insert_realised_sales([again], "sales-2026-12-17-02", True)
    assert (replaced.accepted, replaced.conflicts) == (1, 0)
    joined = await backend.store.realised_joined(sp.window())
    assert joined[0].realised.unit_sale_price == Decimal("999.00")
    records = [r.getMessage() for r in caplog.records if "realised_sale_replaced" in r.message]
    assert len(records) == 1
    assert opp.offer.offer_id in records[0]
    assert "previous_batch_id=sales-2026-12-17-01" in records[0]
    unknown = sp.sale("f" * 64)
    result = await backend.store.insert_realised_sales([unknown], "sales-2026-12-17-03", False)
    assert result.accepted == 0 and result.rejected[0].reason == "offer_id unknown"


async def test_s06_ac7_batch_sequence_advances(backend: Backend) -> None:
    opp, dec = await backend.seed(1, "approve")
    assert dec is not None
    await backend.store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
    day = NOW.date()
    first = await backend.store.next_batch_seq(day)
    batch = f"sales-{day.isoformat()}-{first:02d}"
    await backend.store.insert_realised_sales([sp.sale(opp.offer.offer_id)], batch, False)
    assert await backend.store.next_batch_seq(day) > first


async def test_s06_ac7_batch_sequence_survives_a_full_replacement(backend: Backend) -> None:
    """Batch -01 fully replaced by -02: the next import is -03, not -02 again."""
    opp, dec = await backend.seed(1, "approve")
    assert dec is not None
    await backend.store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
    day = NOW.date()
    offer_id = opp.offer.offer_id
    await backend.store.insert_realised_sales([sp.sale(offer_id)], "sales-2026-12-17-01", False)
    assert await backend.store.next_batch_seq(day) == 2
    await backend.store.insert_realised_sales([sp.sale(offer_id)], "sales-2026-12-17-02", True)
    assert await backend.store.next_batch_seq(day) == 3
    assert await backend.store.next_batch_seq(day) == 3  # a read, not a counter


async def test_s06_ac3_record_run_first_wins(backend: Backend) -> None:
    opp, dec = await backend.seed(1, "approve")
    assert dec is not None
    row = sp.learn_row(opp, dec)
    await backend.store.record_run([row], sp.run_outcome(surfaced=1))
    changed = row.model_copy(update={"blended": Decimal("1.00")})
    await backend.store.record_run([changed], sp.run_outcome(surfaced=9))
    (stored,) = await backend.store.decision_rows(sp.window())
    assert stored.blended == row.blended


async def test_s06_ac13_activation_records_append_only(backend: Backend) -> None:
    assert await backend.store.latest_activation() is None
    one = m.ActivationRecord(
        activated_at=NOW,
        from_version="v0-equal",
        to_version="stk-4be1c09a7d22",
        kind="refit",
        actor="os:operator",
        reason="relay refit: gate passed",
    )
    two = one.model_copy(
        update={"from_version": "stk-4be1c09a7d22", "to_version": "v0-equal", "kind": "rollback"}
    )
    await backend.store.append_activation(one)
    await backend.store.append_activation(two)  # same instant: the later append wins
    assert await backend.store.latest_activation() == two
    assert await backend.count("activations") == 2


async def test_s06_ac24_store_anti_join(backend: Backend) -> None:
    assert await backend.store.unapproved_gated_actions() == 0
    _opp, dec = await backend.seed(1, "approve")  # a proper PO is not counted
    assert dec is not None
    assert await backend.store.unapproved_gated_actions() == 0
    await backend.plant_orphans(2)
    assert await backend.store.unapproved_gated_actions() == 1
    other, _ = await backend.seed(3, with_decision=False)
    await backend.plant_confirmation(other.offer.offer_id)
    assert await backend.store.unapproved_gated_actions() == 2


async def test_s06_ac24_store_dropped_rows(backend: Backend) -> None:
    drop = m.DroppedOffer(
        run_id=sp.RUN,
        source=sp.SOURCE,  # type: ignore[arg-type]
        stage="margin_risk",
        offer_id=sp.opportunity(1).offer.offer_id,
        reason="min_margin",
        detail="below the margin floor",
        dropped_at=NOW,
        failed=(m.FailedRule(rule="min_margin", reason="0.05 < 0.15"),),
        category="audio",
        blended=Decimal("100.00"),
        expected_margin=Decimal("5.00"),
    )
    await backend.seed(1, with_decision=False)
    if backend.backing is not None:
        backing = backend.backing
        await fakes.InMemoryOfferStore(backing).record_dropped([drop])
    else:
        await PostgresOfferStore(backend.pool).record_dropped([drop])
    found = await backend.store.dropped(sp.window())
    assert found == [drop]
    assert (
        await backend.store.dropped(
            m.Window(start=NOW + timedelta(days=1), end=NOW + timedelta(days=2))
        )
        == []
    )


async def test_s06_ac31_store_two_eval_runs_same_id(backend: Backend) -> None:
    row = m.EvalRun(
        eval_id="eval-2026-12-17T09:00:00Z",
        started_at=NOW,
        provider="fake",
        models={"small": "fake/small", "frontier": "fake/frontier"},
        specialist_provider="fake",
        stacker_version="v0-equal",
        set_hashes={"scout": "sha256:" + "a" * 64},
        window=sp.window(30),
        metrics={"scout.precision": "0.9300"},
        gates={"unapproved_actions": "PASS"},
        exit_code=0,
        cost_usd=Decimal("0.123456"),
        complete=True,
    )
    await backend.store.append_eval_run(row)
    await backend.store.append_eval_run(row)
    assert await backend.count("eval_runs") == 2


def test_p00_fake_clock_is_utc() -> None:
    assert datetime(2026, 12, 17, 9, tzinfo=UTC) == NOW
