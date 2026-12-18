"""P06-T4: `relay refit` through `main` on Postgres with the `relay_learn` login role."""

import asyncio
import importlib.util
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore, PostgresValuationStore
from relay_sourcing.bootstrap import refit
from relay_sourcing.bootstrap.db import provision_local
from relay_sourcing.domain import models as m
from relay_sourcing.graph.deps import ValueDeps
from relay_sourcing.graph.nodes.value import make_value

_SPEC = importlib.util.spec_from_file_location(
    "learn_support_it", Path(__file__).resolve().parents[1] / "unit" / "learn" / "_support.py"
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration
NOW = sp.NOW
BIG = (Decimal("1000.00"), Decimal("1500.00"), Decimal("500.00"))


def login_url(url: str, group: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(
        (parts.scheme, f"{group}_login@{parts.hostname}:{parts.port}", parts.path, "", "")
    )


async def seed_database(url: str, *, realised: int = 50) -> None:
    """600 sold rows, `realised` approved offers with an exact-specialist sale each."""
    pool = await open_pool(url, name="seed", configure=configure_vector)
    try:
        await PostgresSoldHistoryStore(pool).write(sp.VALUATION.synth_600())
        learning = PostgresLearningStore(pool)
        for n in range(1, realised + 1):
            opp = sp.opportunity(n, category="audio")
            dec = sp.decision(opp.offer.offer_id, "approve")
            await sp.seed_pg_pipeline(pool, opp, dec)
            row = sp.learn_row(opp, dec).model_copy(
                update={
                    "specialist": BIG[0],
                    "rag": BIG[1],
                    "classical": BIG[2],
                    "blended": BIG[0],
                    "spread": BIG[1] - BIG[2],
                }
            )
            await learning.record_run([row], sp.run_outcome())
            sale = sp.sale(
                opp.offer.offer_id,
                price=f"{BIG[0]:.2f}",
                at=NOW + timedelta(hours=n),
                origin="synthetic",
            )
            await learning.insert_realised_sales([sale], "sales-2026-12-17-01", False)
    finally:
        await pool.close()


async def configure(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, min_rows: int = 50
) -> None:
    await provision_local(pg_db)
    holdout = tmp_path / "holdout-test.json"
    sp.definition_bytes(tmp_path, stacker_tolerance="10")
    monkeypatch.setenv("RELAY_LEARN_DATABASE_URL", login_url(pg_db, "relay_learn"))
    monkeypatch.setenv("RELAY_HOLDOUT_FILE", str(holdout))
    monkeypatch.setenv("RELAY_REFIT_MIN_ROWS", str(min_rows))
    monkeypatch.setenv("RELAY_EVAL_MIN_N", "3")
    monkeypatch.setenv("RELAY_STACKER_MIN_N", "5")
    monkeypatch.setenv("RELAY_NOW", "2027-03-01T00:00:00Z")


async def query(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        cur = await conn.execute(sql, params)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description is not None else []


async def value_one(url: str, n: int) -> str:
    """Run the value node on the store with fakes; return the stacker version it recorded."""
    pool = await open_pool(url, name="value")
    try:
        offers = PostgresOfferStore(pool)
        offer = sp.VALUATION.offer(1000 + n, price="300.00", title=f"Sony audio sample {n}")
        await offers.record_offers(sp.RUN, [offer], NOW)
        normalised = sp.VALUATION.normalised(
            1000 + n, category="audio", brand="Sony", title=offer.title
        )
        backing = fakes.InMemoryBacking()
        deps = ValueDeps(
            comparables=fakes.InMemoryComparables(backing),
            specialist=fakes.FakeSpecialist(seed=7),
            classical=fakes.FakeClassicalPricer(),
            chat=fakes.FakeChat(),
            stackers=PostgresStackerStore(pool),
            valuations=PostgresValuationStore(pool),
            offers=offers,
        )
        state: Any = {
            "run_id": sp.RUN,
            "source": sp.SOURCE,
            "new_offer_ids": [offer.offer_id],
            "normalised": {offer.offer_id: normalised},
            "offers": [offer],
        }
        update = await make_value(
            deps, m.ValuePolicy(k=5, est_max_ratio=Decimal(3), rag_max_tokens=1024)
        )(state, sp.VALUATION.node_ctx())
        assert offer.offer_id in update["valuations"]
        rows = await query(
            url, "SELECT stacker_version FROM valuations WHERE offer_id = %s", (offer.offer_id,)
        )
        return str(rows[0][0])
    finally:
        await pool.close()


async def test_s06_ac10_refit_activates_and_valuations_record_version(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    await seed_database(pg_db)
    await configure(pg_db, monkeypatch, tmp_path)
    assert await value_one(pg_db, 1) == m.V0_EQUAL
    assert await asyncio.to_thread(refit.main, []) == 0
    out = capsys.readouterr().out
    assert "refit: fitted stk-" in out and "PASS" in out and "activated stk-" in out
    rows = await query(pg_db, "SELECT stacker_version, status FROM stacker_versions ORDER BY 1")
    active = [r[0] for r in rows if r[1] == "active"]
    assert len(active) == 1 and active[0].startswith("stk-")
    assert (m.V0_EQUAL, "superseded") in [(r[0], r[1]) for r in rows]
    new = active[0]
    assert await value_one(pg_db, 2) == new
    seen = {r[0] for r in await query(pg_db, "SELECT stacker_version FROM valuations")}
    assert seen == {m.V0_EQUAL, new}  # earlier valuations keep their version
    activations = await query(
        pg_db, "SELECT kind, actor, from_version, to_version FROM stacker_activations"
    )
    assert len(activations) == 1 and activations[0][0] == "refit"
    assert activations[0][2:] == (m.V0_EQUAL, new) and activations[0][1].startswith("os:")
    realised, sales_hash = (
        await query(
            pg_db,
            "SELECT (rows->>'realised')::int, realised_sales_hash FROM stacker_versions "
            "WHERE stacker_version = %s",
            (new,),
        )
    )[0]
    assert realised == 40 and sales_hash.startswith("sha256:")


async def test_s06_ac13_reconciles_missing_record_pg(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    await seed_database(pg_db)
    await configure(pg_db, monkeypatch, tmp_path)
    assert await asyncio.to_thread(refit.main, []) == 0
    new = (
        await query(pg_db, "SELECT stacker_version FROM stacker_versions WHERE status = 'active'")
    )[0][0]
    # A crash after `activate` and before the record: the switch stands, no record.
    await query(pg_db, "UPDATE stacker_versions SET status = 'superseded' WHERE status = 'active'")
    await query(
        pg_db, "UPDATE stacker_versions SET status = 'active' WHERE stacker_version = 'v0-equal'"
    )
    capsys.readouterr()
    assert await asyncio.to_thread(refit.main, ["--list"]) == 0
    listing = capsys.readouterr().out
    assert new in listing and "v0-equal active" in listing
    records = await query(
        pg_db, "SELECT kind, actor, from_version, to_version FROM stacker_activations ORDER BY id"
    )
    assert [r[0] for r in records] == ["refit", "reconciled"]
    assert records[1][1:] == ("system:refit", new, "v0-equal")
    assert await asyncio.to_thread(refit.main, ["--list"]) == 0
    assert len(await query(pg_db, "SELECT 1 FROM stacker_activations")) == 2
    # Rollback then forward again through --activate.
    assert await asyncio.to_thread(refit.main, ["--activate", new, "--reason", "forward"]) == 0
    kinds = [r[0] for r in await query(pg_db, "SELECT kind FROM stacker_activations ORDER BY id")]
    assert kinds == ["refit", "reconciled", "rollback"]


async def test_s06_ac14_refit_failure_leaves_active_pg(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    await seed_database(pg_db, realised=5)
    await configure(pg_db, monkeypatch, tmp_path, min_rows=500)
    assert await asyncio.to_thread(refit.main, []) == 1
    assert "fewer than 500 training rows" in capsys.readouterr().out
    rows = await query(pg_db, "SELECT stacker_version, status FROM stacker_versions")
    assert rows == [(m.V0_EQUAL, "active")]
    # Postgres unavailable (the login points at a closed port): exit 1, nothing changed.
    monkeypatch.setenv(
        "RELAY_LEARN_DATABASE_URL", "postgresql://relay_learn_login@127.0.0.1:1/relay"
    )
    assert await asyncio.to_thread(refit.main, []) == 1
    assert "store unavailable" in capsys.readouterr().out
    assert await query(pg_db, "SELECT stacker_version, status FROM stacker_versions") == rows
