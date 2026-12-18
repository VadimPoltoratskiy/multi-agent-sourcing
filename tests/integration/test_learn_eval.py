"""P06-T7: `relay eval` through `main` on Postgres with the `relay_learn` login role."""

import asyncio
import importlib.util
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.bootstrap import eval as ev
from relay_sourcing.bootstrap.db import provision_local

_SPEC = importlib.util.spec_from_file_location(
    "learn_support_it", Path(__file__).resolve().parents[1] / "unit" / "learn" / "_support.py"
)
assert _SPEC is not None and _SPEC.loader is not None
sp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sp)

pytestmark = pytest.mark.integration
ROOT = sp.ROOT


def login_url(url: str, group: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(
        (parts.scheme, f"{group}_login@{parts.hostname}:{parts.port}", parts.path, "", "")
    )


async def query(url: str, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        cur = await conn.execute(sql, params)  # type: ignore[arg-type]
        return await cur.fetchall() if cur.description is not None else []


async def prepare(pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    await provision_local(pg_db)
    pool = await open_pool(pg_db, name="seed", configure=configure_vector)
    try:
        await PostgresSoldHistoryStore(pool).write(sp.VALUATION.synth_600())
    finally:
        await pool.close()
    sp.definition_bytes(tmp_path)
    shutil.copytree(ROOT / "eval", tmp_path / "eval")
    monkeypatch.chdir(tmp_path)
    env = {
        "RELAY_LEARN_DATABASE_URL": login_url(pg_db, "relay_learn"),
        "RELAY_HOLDOUT_FILE": str(tmp_path / "holdout-test.json"),
        "RELAY_EVAL_DIR": str(tmp_path / "eval"),
        "RELAY_SOURCES_FILE": str(ROOT / "config" / "sources.yaml"),
        "RELAY_CATEGORIES_FILE": str(ROOT / "config" / "categories.yaml"),
        "RELAY_FEE_TABLE_FILE": str(ROOT / "config" / "fees.yaml"),
        "RELAY_RISK_FILE": str(ROOT / "config" / "risk.yaml"),
        "RELAY_BUYERS_FILE": str(ROOT / "config" / "buyers.yaml"),
        "RELAY_FIXTURES_DIR": str(ROOT / "fixtures" / "feeds"),
        "RELAY_NOW": "2027-01-16T09:00:00Z",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)


async def test_s06_ac24_store_anti_join_pg_with_planted_orphan(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    await prepare(pg_db, monkeypatch, tmp_path)
    opp = sp.opportunity(1)
    pool = await open_pool(pg_db, name="plant")
    try:
        await sp.seed_pg_pipeline(pool, opp, None)
        async with pool.connection() as conn:
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                "INSERT INTO draft_po (offer_id, po_id, buyer_id, decision_action, quantity, "
                "unit_price, unit_shipping, po_value, landed_cost, category, source, url, "
                "status, created_at) VALUES (%s, %s, 'b-anna', 'approve', 1, 1, 0, 1, 1, "
                "'audio', %s, 'https://x.test/1', 'draft', now())",
                (opp.offer.offer_id, "DPO-" + opp.offer.offer_id[:12], sp.SOURCE),
            )
    finally:
        await pool.close()
    assert await asyncio.to_thread(ev.main, ["--sections", "safety"]) == 1
    text = (tmp_path / ev.REPORT_PATH).read_text(encoding="utf-8")
    assert "INV-AC10 anti-join): 1" in text
    rows = await query(pg_db, "SELECT exit_code, complete, gates FROM eval_runs")
    assert len(rows) == 1 and rows[0][0] == 1
    assert rows[0][2]["Gated actions without approval"] == "FAIL"


async def test_s06_ac31_eval_exit_codes_and_eval_runs_row_pg(
    pg_db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    await prepare(pg_db, monkeypatch, tmp_path)
    code = await asyncio.to_thread(ev.main, ["--sections", "scout,decision,audit,cost,kpis"])
    assert code == 0, capsys.readouterr().out
    assert await asyncio.to_thread(ev.main, ["--sections", "scout"]) == 0
    rows = await query(pg_db, "SELECT eval_id, provider, exit_code, complete FROM eval_runs")
    assert len(rows) == 2 and rows[0][0] == rows[1][0] == "eval-2027-01-16T09:00:00Z"
    assert {r[1:] for r in rows} == {("fake", 0, True)}
    # A tampered scout set: exit 1, no new row.
    page = tmp_path / "eval" / "scout" / "snapshot-1" / "items" / "scout-025.html"
    page.write_bytes(page.read_bytes() + b" ")
    assert await asyncio.to_thread(ev.main, []) == 1
    assert len(await query(pg_db, "SELECT 1 FROM eval_runs")) == 2
