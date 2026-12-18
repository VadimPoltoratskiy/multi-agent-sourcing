"""S02-AC-30 (concurrent activation), S02-AC-1/15/16 (Postgres specifics) on a database holding
only 001_core and 002_valuation (R5)."""

import asyncio
import importlib.util
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore, PostgresValuationStore
from relay_sourcing.domain import models as m

_SPEC = importlib.util.spec_from_file_location(
    "valuation_data",
    Path(__file__).resolve().parents[1] / "unit" / "valuation" / "valuation_data.py",
)
assert _SPEC is not None and _SPEC.loader is not None
vd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vd)

pytestmark = pytest.mark.integration
ONLY = ["001_core", "002_valuation"]


async def test_s02_ac30_pg_concurrent_activate(postgres_database: Callable[..., Any]) -> None:
    async with postgres_database(only=ONLY) as url:
        first = await open_pool(url, name="it-a")
        second = await open_pool(url, name="it-b")
        try:
            stores = [PostgresStackerStore(first), PostgresStackerStore(second)]
            one, two = vd.stacker_version(1), vd.stacker_version(2)
            await stores[0].save(one)
            await stores[0].save(two)
            targets = [one.stacker_version, two.stacker_version]
            await asyncio.gather(
                *(
                    stores[i % 2].activate(targets[i % 2], f"os:w{i}", "race", vd.NOW)
                    for i in range(10)
                )
            )
            async with first.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*) FILTER (WHERE status = 'active'), "
                    "count(*) FILTER (WHERE status = 'superseded') FROM stacker_versions"
                )
                row = await cur.fetchone()
            assert row is not None and row[0] == 1 and row[1] == 2
        finally:
            await first.close()
            await second.close()


async def test_s02_ac30_pg_unknown_version_changes_nothing(
    postgres_database: Callable[..., Any],
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="it-unknown")
        try:
            store = PostgresStackerStore(pool)
            with pytest.raises(m.UnknownStackerVersion):
                await store.activate("stk-0000000000aa", "os:x", "none", vd.NOW)
            versions = await store.list_versions()
            assert [(v.stacker_version, v.status) for v in versions] == [(m.V0_EQUAL, "active")]
            assert versions[0].activated_by is None
            with pytest.raises(ValueError, match="fitted or rejected"):
                await store.save(vd.stacker_version(3, status="active"))
        finally:
            await pool.close()


async def test_s02_ac15_pg_v0_equal_seed_and_valuation_check_constraints(
    postgres_database: Callable[..., Any],
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="it-v0")
        try:
            weights = await PostgresStackerStore(pool).current("phones")
            assert weights.stacker_version == m.V0_EQUAL and weights.used_global is True
            assert (weights.specialist, weights.rag, weights.classical) == (
                Decimal("0.333334"),
                Decimal("0.333333"),
                Decimal("0.333333"),
            )
            await PostgresOfferStore(pool).record_offers(vd.RUN, [vd.offer(1)], vd.NOW)
            bad = vd.valuation(1, m.V0_EQUAL).model_copy(update={"blended": 999})
            with pytest.raises(Exception, match=r"check constraint|violates"):
                await PostgresValuationStore(pool).record_valuation(bad, vd.RUN, vd.NOW)
        finally:
            await pool.close()


async def test_s02_ac1_pg_sold_history_vector_roundtrip_and_replace(
    postgres_database: Callable[..., Any],
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool = await open_pool(url, name="it-sold", configure=configure_vector)
        try:
            store = PostgresSoldHistoryStore(pool)
            rows = vd.synth_600()[:5]
            await store.write(rows)
            plain = await open_pool(url, name="it-sold-plain")  # no pgvector registration
            try:
                assert (await PostgresSoldHistoryStore(plain).meta()).dims == (1536,)
                assert len(await PostgresSoldHistoryStore(plain).read(None, None)) == 5
            finally:
                await plain.close()
            assert await store.replace(rows[:1]) == 1
            assert (await store.meta()).count == 1
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*) FROM pg_indexes WHERE tablename = 'sold_history' "
                    "AND indexdef LIKE '%hnsw%vector_cosine_ops%'"
                )
                row = await cur.fetchone()
            assert row is not None and row[0] == 1
        finally:
            await pool.close()


async def test_s02_ac20_pg_valuation_child_serves_over_stdio(
    postgres_database: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The real stdio child: start-up checks, pgvector search and the fake estimators."""
    from contextlib import AsyncExitStack

    from pydantic import SecretStr

    from relay_sourcing.adapters.mcp_valuation import McpValuation
    from relay_sourcing.bootstrap import common, synth, train
    from relay_sourcing.config import ChildSecrets, PolicySettings, WorkerSettings

    async with postgres_database(only=ONLY) as url:
        monkeypatch.setenv("RELAY_TRAIN_DATABASE_URL", url)
        monkeypatch.setenv("RELAY_HOLDOUT_FILE", str(vd.definition_600(tmp_path)))
        monkeypatch.setenv("RELAY_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
        assert await asyncio.to_thread(synth.main, []) == 0
        await asyncio.to_thread(train.main, [])  # exit 0 or 1: the artifact exists either way
        policy = PolicySettings(_env_file=None, artifacts_dir=tmp_path / "artifacts")
        env = common.child_env(
            "valuation",
            {},
            settings=WorkerSettings(_env_file=None),
            policy=policy,
            secrets=ChildSecrets(valuation_database_url=SecretStr(url)),
        )
        async with AsyncExitStack() as stack:
            client = await common.spawn_mcp("valuation", env, stack, run_root=tmp_path / "run")
            mcp = McpValuation(client)
            offer = vd.normalised(1, category="phones", brand="Apple")
            found = await mcp.search(offer, 5, vd.allowance(), sold_before=vd.NOW)
            assert found.comparables is not None and len(found.comparables) == 5
            specialist = await mcp.specialist.price(offer, vd.allowance())
            classical = await mcp.classical.price(offer, vd.allowance())
            assert specialist.price is not None and classical.price is not None
            assert classical.classical_model_version is not None
            tiny = await mcp.search(offer, 5, vd.allowance(tokens=1))
            assert tiny.comparables is None and tiny.usage.refused == "tokens"
