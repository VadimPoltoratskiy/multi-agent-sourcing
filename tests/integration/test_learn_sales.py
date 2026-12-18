"""P06-T3: `relay sales` through `main` on Postgres with the `relay_learn` login role."""

import asyncio
import importlib.util
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest

from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap import sales
from relay_sourcing.bootstrap.db import provision_local
from relay_sourcing.domain import models as m

_SPEC = importlib.util.spec_from_file_location(
    "learn_support_it", Path(__file__).resolve().parents[1] / "unit" / "learn" / "_support.py"
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration
HEADER = "offer_id,sold_at,units_sold,units_returned,unit_sale_price"


def login_url(url: str, group: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(
        (parts.scheme, f"{group}_login@{parts.hostname}:{parts.port}", parts.path, "", "")
    )


async def seed(url: str, count: int) -> list[m.Opportunity]:
    pool = await open_pool(url, name="seed")
    try:
        store = PostgresLearningStore(pool)
        opps = [sp.opportunity(n) for n in range(1, count + 1)]
        for opp in opps:
            dec = sp.decision(opp.offer.offer_id, "approve")
            await sp.seed_pg_pipeline(pool, opp, dec)
            await store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
        return opps
    finally:
        await pool.close()


async def joined(url: str) -> list[m.JoinedRow]:
    pool = await open_pool(url, name="check")
    try:
        return await PostgresLearningStore(pool).realised_joined(sp.window(2000))
    finally:
        await pool.close()


async def env_for(pg_db: str, monkeypatch: pytest.MonkeyPatch, now: str) -> str:
    await provision_local(pg_db)
    url = login_url(pg_db, "relay_learn")
    monkeypatch.setenv("RELAY_LEARN_DATABASE_URL", url)
    monkeypatch.setenv("RELAY_NOW", now)
    return url


async def test_s06_ac5_realised_sales_join_by_offer_id_pg(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    opps = await seed(pg_db, 2)
    await env_for(pg_db, monkeypatch, "2027-03-01T00:00:00Z")
    a, b = (o.offer.offer_id for o in opps)
    path = tmp_path / "sales.csv"
    path.write_text(f"{HEADER}\n{a},2026-12-30T00:00:00Z,10,2,205.00\n", encoding="utf-8")
    assert await asyncio.to_thread(sales.main, ["import", str(path)]) == 0
    assert "accepted=1 rejected=0 conflicts=0" in capsys.readouterr().out
    assert await asyncio.to_thread(sales.main, ["synth"]) == 0
    out = capsys.readouterr().out
    assert "generated=1 skipped_not_due=0 skipped_category=0 conflicts=0 seed=7" in out
    rows = {j.learn_row.offer_id: j for j in await joined(pg_db)}
    assert set(rows) == {a, b}
    assert rows[a].realised.origin == "import" and rows[b].realised.origin == "synthetic"
    assert rows[a].learn_row.draft_po and rows[b].learn_row.stacker_version == "stk-4be1c09a7d22"


async def test_s06_ac7_sales_reimport_conflict_pg(
    pg_db: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    (opp,) = await seed(pg_db, 1)
    await env_for(pg_db, monkeypatch, "2027-03-01T00:00:00Z")
    a = opp.offer.offer_id
    path = tmp_path / "sales.csv"
    path.write_text(f"{HEADER}\n{a},2026-12-30T00:00:00Z,10,2,205.00\n", encoding="utf-8")
    assert await asyncio.to_thread(sales.main, ["import", str(path)]) == 0
    capsys.readouterr()
    assert await asyncio.to_thread(sales.main, ["import", str(path)]) == 0
    assert "accepted=0 rejected=0 conflicts=1" in capsys.readouterr().out
    path.write_text(f"{HEADER}\n{a},2026-12-30T00:00:00Z,10,2,300.00\n", encoding="utf-8")
    with caplog.at_level(logging.INFO):
        assert await asyncio.to_thread(sales.main, ["import", str(path), "--replace"]) == 0
    assert "accepted=1 rejected=0 conflicts=0" in capsys.readouterr().out
    replaced = [r.getMessage() for r in caplog.records if "realised_sale_replaced" in r.message]
    assert len(replaced) == 1 and "previous_batch_id=sales-2027-03-01-01" in replaced[0]
    (row,) = await joined(pg_db)
    assert str(row.realised.unit_sale_price) == "300.00"


async def test_s06_ac14_sales_store_unavailable_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.delenv("RELAY_LEARN_DATABASE_URL", raising=False)
    assert await asyncio.to_thread(sales.main, ["synth"]) == 1
    assert "store unavailable" in capsys.readouterr().out
    assert await asyncio.to_thread(sales.main, ["bogus"]) == 2
