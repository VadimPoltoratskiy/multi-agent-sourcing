"""P02-T2: one contract per valuation-side store port, run against the P00 fake and (integration)
the Postgres adapter on a database holding only 001_core and 002_valuation (CROSS-PLAN R5)."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore, PostgresValuationStore
from relay_sourcing.domain import models as m
from relay_sourcing.ports import SoldHistoryStore, StackerStore, ValuationStore

from . import valuation_data as vd

ONLY = ["001_core", "002_valuation"]
STAMP = datetime(2026, 12, 17, 9, 30, tzinfo=UTC)


@dataclass
class Backend:
    stackers: StackerStore
    valuations: ValuationStore
    sold: SoldHistoryStore
    pool: Any = None
    backing: fakes.InMemoryBacking | None = None

    async def seed_offer(self, n: int) -> m.Offer:
        offer = vd.offer(n)
        if self.pool is not None:
            await PostgresOfferStore(self.pool).record_offers(vd.RUN, [offer], vd.NOW)
        return offer

    async def stored_valuation(self, offer_id: str) -> tuple[Decimal, str, str]:
        """(blended, stacker_version, run_id) of the one stored row."""
        if self.backing is not None:
            valuation, run_id, _ = self.backing.valuations[offer_id]
            return valuation.blended, valuation.stacker_version, run_id
        async with self.pool.connection() as conn:
            cur = await conn.execute(
                "SELECT blended, stacker_version, run_id FROM valuations WHERE offer_id = %s",
                (offer_id,),
            )
            rows = await cur.fetchall()
        assert len(rows) == 1
        return rows[0][0], rows[0][1], rows[0][2]

    async def valuation_count(self) -> int:
        if self.backing is not None:
            return len(self.backing.valuations)
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT count(*) FROM valuations")
            row = await cur.fetchone()
        assert row is not None
        return int(row[0])


@pytest.fixture(params=["fake", pytest.param("postgres", marks=pytest.mark.integration)])
async def backend(
    request: pytest.FixtureRequest, postgres_database: Callable[..., Any]
) -> AsyncIterator[Backend]:
    if request.param == "fake":
        backing = fakes.InMemoryBacking()
        yield Backend(
            fakes.InMemoryStackerStore(backing),
            fakes.InMemoryValuationStore(backing),
            fakes.InMemorySoldHistoryStore(backing),
            backing=backing,
        )
        return
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="contract", configure=configure_vector)
        try:
            yield Backend(
                PostgresStackerStore(pool),
                PostgresValuationStore(pool),
                PostgresSoldHistoryStore(pool),
                pool=pool,
            )
        finally:
            await pool.close()


# --- S02-AC-14 --------------------------------------------------------------------------------


async def test_s02_ac14_stacker_store_contract(backend: Backend) -> None:
    first, second = vd.stacker_version(1), vd.stacker_version(2)
    assert await backend.stackers.save(first) is True
    assert await backend.stackers.save(first) is False
    ids = [v.stacker_version for v in await backend.stackers.list_versions()]
    assert ids.count(first.stacker_version) == 1 and m.V0_EQUAL in ids
    assert await backend.stackers.save(second) is True
    ids = [v.stacker_version for v in await backend.stackers.list_versions()]
    assert {first.stacker_version, second.stacker_version, m.V0_EQUAL} == set(ids)
    stored = {v.stacker_version: v for v in await backend.stackers.list_versions()}
    assert stored[first.stacker_version].status == "fitted"
    assert stored[first.stacker_version].weights["phones"] == first.weights["phones"]
    assert stored[first.stacker_version].gate == first.gate
    assert stored[m.V0_EQUAL].status == "active"


# --- S02-AC-15, S02-AC-16 ---------------------------------------------------------------------


async def test_s02_ac15_valuation_store_contract(backend: Backend) -> None:
    await backend.seed_offer(1)
    await backend.valuations.record_valuation(vd.valuation(1, m.V0_EQUAL), vd.RUN, vd.NOW)
    blended, version, run_id = await backend.stored_valuation(vd.offer_id(1))
    assert (blended, version, run_id) == (Decimal("300.00"), m.V0_EQUAL, vd.RUN)
    fitted = vd.stacker_version(3)
    await backend.stackers.save(fitted)
    await backend.seed_offer(2)
    await backend.valuations.record_valuation(
        vd.valuation(2, fitted.stacker_version), vd.RUN, vd.NOW
    )
    assert (await backend.stored_valuation(vd.offer_id(2)))[1] == fitted.stacker_version


@pytest.mark.integration
async def test_s02_ac15_pg_fk_version(postgres_database: Callable[..., Any]) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="fk")
        try:
            await PostgresOfferStore(pool).record_offers(vd.RUN, [vd.offer(1)], vd.NOW)
            with pytest.raises(Exception, match=r"foreign key|violates"):
                await PostgresValuationStore(pool).record_valuation(
                    vd.valuation(1, "stk-0000000000ff"), vd.RUN, vd.NOW
                )
        finally:
            await pool.close()


async def test_s02_ac16_upsert_replaces(backend: Backend) -> None:
    await backend.seed_offer(1)
    await backend.valuations.record_valuation(vd.valuation(1, m.V0_EQUAL, "300.00"), vd.RUN, vd.NOW)
    later = "run:feed:demo-deals:2026-12-17T10:00:00.000000Z"
    await backend.valuations.record_valuation(vd.valuation(1, m.V0_EQUAL, "301.00"), later, vd.NOW)
    assert await backend.valuation_count() == 1
    blended, _, run_id = await backend.stored_valuation(vd.offer_id(1))
    assert (blended, run_id) == (Decimal("301.00"), later)


# --- S02-AC-11, S02-AC-30 ---------------------------------------------------------------------


async def test_s02_ac11_current_weights(backend: Backend) -> None:
    initial = await backend.stackers.current("phones")
    assert (initial.stacker_version, initial.used_global) == (m.V0_EQUAL, True)
    version = vd.stacker_version(4)
    await backend.stackers.save(version)
    await backend.stackers.activate(version.stacker_version, "os:test", "test", STAMP)
    own = await backend.stackers.current("phones")
    assert own.used_global is False and own.stacker_version == version.stacker_version
    assert (own.specialist, own.rag, own.classical) == (
        Decimal("0.5"),
        Decimal("0.25"),
        Decimal("0.25"),
    )
    fallback = await backend.stackers.current("audio")
    assert fallback.used_global is True and fallback.stacker_version == version.stacker_version
    assert fallback.classical == Decimal("0.4")
    other = await backend.stackers.current("other")
    assert other.used_global is True


async def test_s02_ac30_stacker_activate_contract(backend: Backend) -> None:
    one, two = vd.stacker_version(5), vd.stacker_version(6)
    await backend.stackers.save(one)
    await backend.stackers.save(two)
    activated = await backend.stackers.activate(one.stacker_version, "os:alice", "first", STAMP)
    assert activated.status == "active" and activated.activated_by == "os:alice"
    assert activated.activated_at == STAMP and activated.activation_reason == "first"
    statuses = {v.stacker_version: v.status for v in await backend.stackers.list_versions()}
    assert statuses[one.stacker_version] == "active"
    assert statuses[m.V0_EQUAL] == "superseded" and statuses[two.stacker_version] == "fitted"
    again = await backend.stackers.activate(one.stacker_version, "os:bob", "restamp", STAMP)
    assert again.activated_by == "os:bob"
    await backend.stackers.activate(two.stacker_version, "os:alice", "second", STAMP)
    statuses = {v.stacker_version: v.status for v in await backend.stackers.list_versions()}
    assert list(statuses.values()).count("active") == 1
    assert (
        statuses[one.stacker_version] == "superseded" and statuses[two.stacker_version] == "active"
    )
    before = await backend.stackers.list_versions()
    with pytest.raises(m.UnknownStackerVersion):
        await backend.stackers.activate("stk-0000000000aa", "os:alice", "nope", STAMP)
    assert await backend.stackers.list_versions() == before
    assert m.V0_EQUAL in {v.stacker_version for v in before}


# --- S02-AC-1 (store part) --------------------------------------------------------------------


async def test_s02_ac1_sold_history_contract(backend: Backend) -> None:
    rows = vd.synth_600()[:6]
    assert await backend.sold.write(rows) == 6
    assert await backend.sold.write(rows) == 0
    meta = await backend.sold.meta()
    assert meta.count == 6 and meta.seeds == (7,)
    assert meta.embed_models == ("fake/hashing-1536",) and meta.dims == (1536,)
    read = await backend.sold.read(None, None)
    assert {r.sold_id for r in read} == {r.sold_id for r in rows}
    cutoff = sorted(r.sold_at for r in rows)[3]
    earlier = await backend.sold.read(None, cutoff)
    assert all(r.sold_at < cutoff for r in earlier) and 0 < len(earlier) < 6
    later = await backend.sold.read(cutoff, None)
    assert all(r.sold_at >= cutoff for r in later) and len(earlier) + len(later) == 6
    assert await backend.sold.replace(rows[:2]) == 2
    assert (await backend.sold.meta()).count == 2
    sample = next(r for r in await backend.sold.read(None, None) if r.sold_id == rows[0].sold_id)
    assert sample.sold_price == rows[0].sold_price and sample.title == rows[0].title
    assert len(sample.embedding) == 1536
    assert max(abs(a - b) for a, b in zip(sample.embedding, rows[0].embedding, strict=True)) < 1e-6
