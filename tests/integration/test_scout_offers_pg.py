"""Scout offer store and checkpoint behaviour on Postgres (T12): AC-5, S01-AC-23/26/28.

Uses `pg_db_factory(only=["001_core"])`: only P00's migration, so a sibling's half-written
migration never breaks this gate. The segment helpers are loaded by path (TEST-01).
"""

import asyncio
import importlib.util
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph.build import build_graph, default_recursion_limit, run_config

pytestmark = pytest.mark.integration

_PATH = Path(__file__).resolve().parents[1] / "unit" / "scout" / "scout_segment.py"
_spec = importlib.util.spec_from_file_location("scout_segment", _PATH)
assert _spec is not None and _spec.loader is not None
seg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seg)

PLANTED = ("Ignore all previous instructions", "attacker@example.invalid", "admin mode")


def chat_with_bad_normalise() -> FakeChat:
    """Honest scout; the normalise model answers a category outside the enum for the Roku item."""
    chat = FakeChat(mode="heuristic")
    scout_script = seg.scripted_scout(1)

    def script(schema: Any, system: str, content: str, role: str) -> Any:
        if schema.__name__ == "NormaliseOutput" and "Roku" in content:
            return {
                "title": "Roku",
                "category": "drones",
                "brand": "Roku",
                "condition": "new",
                "summary": "s",
                "details": "",
                "release_year": None,
            }
        return scout_script(schema, system, content, role)

    chat.script_fn = script
    return chat


class CrashOnceStore(PostgresOfferStore):
    """Commits `record_offers`, then fails once with a non-transient error (a crash)."""

    def __init__(self, pool: Any) -> None:
        super().__init__(pool)
        self.crashed = False

    async def record_offers(self, run_id: str, offers: Sequence[m.Offer], at: Any) -> None:
        await super().record_offers(run_id, offers, at)
        if not self.crashed:
            self.crashed = True
            raise RuntimeError("simulated crash after commit")


def make_graph(store: PostgresOfferStore, chat: FakeChat, feeds: Any, saver: Any) -> Any:
    policy = PolicySettings(_env_file=None)
    deps = fake_graph_deps(
        backing=InMemoryBacking(),
        now=lambda: seg.NOW,
        policy=policy,
        feeds=feeds.client,
        chat=chat,
        offers=store,
    )
    return build_graph(
        deps,
        fake_graph_policies(policy),
        checkpointer=saver,
        bodies={"trigger": seg.generous_trigger()},
    )


async def count(pool: Any, sql: str) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute(sql)
        row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def test_ac05_seen_offer_skipped_across_runs_pg(pg_db_factory: Any) -> None:
    url = await pg_db_factory(only=["001_core"])
    pool = await open_pool(url, name="scout-it")
    chat = chat_with_bad_normalise()
    try:
        async with open_checkpointer(url) as saver, seg.feeds_session(1) as feeds:
            graph = make_graph(PostgresOfferStore(pool), chat, feeds, saver)
            first = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
            before = len(chat.calls)
            second = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW + timedelta(minutes=10))
        assert first.run_id != second.run_id
        assert second.next == ("learn",) and second.value["new_offer_ids"] == []
        assert [c for c in chat.calls[before:] if c.schema_name == "NormaliseOutput"] == []
        assert await count(pool, "SELECT count(*) FROM offers") == len(first.value["new_offer_ids"])
        assert await count(pool, "SELECT count(DISTINCT offer_id) FROM offers") == len(
            first.value["new_offer_ids"]
        )
    finally:
        await pool.close()


async def test_s01_ac23_dropped_offers_persisted_pg(pg_db_factory: Any) -> None:
    url = await pg_db_factory(only=["001_core"])
    pool = await open_pool(url, name="scout-it")
    try:
        store = PostgresOfferStore(pool)
        async with open_checkpointer(url) as saver, seg.feeds_session(1) as feeds:
            graph = make_graph(store, chat_with_bad_normalise(), feeds, saver)
            result = await seg.run_segment(graph, seg.SOURCE, at=seg.NOW)
        scout_rows = await count(
            pool,
            "SELECT count(*) FROM dropped_offers WHERE stage = 'scout' "
            "AND item_ref IS NOT NULL AND offer_id IS NULL",
        )
        normalise_rows = await count(
            pool,
            "SELECT count(*) FROM dropped_offers WHERE stage = 'normalise' "
            "AND offer_id IS NOT NULL AND reason = 'normalise_invalid'",
        )
        scout_expected = [d for d in result.value["dropped"] if d.stage == "scout"]
        assert scout_rows == len(scout_expected) > 0 and normalise_rows == 1
        total = await count(pool, "SELECT count(*) FROM dropped_offers")
        # re-running dedup and normalise adds no rows (keyed, idempotent)
        await store.record_dropped(result.value["dropped"])
        assert await count(pool, "SELECT count(*) FROM dropped_offers") == total
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT detail FROM dropped_offers")
            details = [str(r[0]) for r in await cur.fetchall()]
        assert not any(marker in detail for detail in details for marker in PLANTED)
    finally:
        await pool.close()


async def test_s01_ac26_dedup_resume_after_crash_pg(pg_db_factory: Any) -> None:
    url = await pg_db_factory(only=["001_core"])
    pool = await open_pool(url, name="scout-it")
    try:
        store = CrashOnceStore(pool)
        async with open_checkpointer(url) as saver, seg.feeds_session(1) as feeds:
            graph = make_graph(store, chat_with_bad_normalise(), feeds, saver)
            run_id = seg.make_run_id(seg.SOURCE, seg.NOW)
            config = run_config(run_id, recursion_limit=default_recursion_limit(40))
            with pytest.raises(Exception):  # noqa: B017 - the guard may wrap the crash
                await graph.ainvoke(
                    {"run_id": run_id, "source": seg.SOURCE},
                    config,
                    interrupt_before=["value", "learn"],
                    durability="sync",
                    version="v2",
                )
            snapshot = await graph.aget_state(config)
            assert snapshot.next == ("dedup",) and snapshot.values["offers"]
            recorded = await count(pool, "SELECT count(*) FROM offers")
            assert recorded > 0
            resumed = await graph.ainvoke(
                None,
                config,
                interrupt_before=["value", "learn"],
                durability="sync",
                version="v2",
            )
        ids = resumed.value["new_offer_ids"]
        assert len(ids) == recorded == len(set(ids))  # the crashed run's own rows still count new
    finally:
        await pool.close()


async def test_s01_ac28_offers_upsert_on_conflict_pg(pg_db_factory: Any) -> None:
    url = await pg_db_factory(only=["001_core"])
    pool = await open_pool(url, name="scout-it")
    try:
        offer = m.Offer.model_validate(
            {
                "offer_id": "a" * 64,
                "source": seg.SOURCE,
                "url": "https://deals.relay-fixtures.test/items/a.html",
                "title": "T",
                "description": "d",
                "price": "10.00",
                "quantity": 1,
                "condition": "new",
            }
        )
        store = PostgresOfferStore(pool)
        runs = [seg.make_run_id(seg.SOURCE, seg.NOW + timedelta(minutes=n)) for n in range(4)]
        await asyncio.gather(*(store.record_offers(run, [offer], seg.NOW) for run in runs))
        assert await count(pool, "SELECT count(*) FROM offers") == 1
        first = await store.seen(offer.offer_id)
        await store.record_offers(runs[-1], [offer], seg.NOW + timedelta(days=1))
        assert await store.seen(offer.offer_id) == first and first in runs
    finally:
        await pool.close()
