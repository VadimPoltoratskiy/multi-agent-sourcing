"""S02-AC-1 (Postgres): `relay synth` twice prints the same hash and stores each row once."""

import asyncio
import importlib.util
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap import synth

_SPEC = importlib.util.spec_from_file_location(
    "valuation_data",
    Path(__file__).resolve().parents[1] / "unit" / "valuation" / "valuation_data.py",
)
assert _SPEC is not None and _SPEC.loader is not None
vd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vd)

pytestmark = pytest.mark.integration
ONLY = ["001_core", "002_valuation"]


async def test_s02_ac1_pg_synth_twice_same_hash(
    postgres_database: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    async with postgres_database(only=ONLY) as url:
        monkeypatch.setenv("RELAY_TRAIN_DATABASE_URL", url)
        monkeypatch.setenv("RELAY_HOLDOUT_FILE", str(vd.definition_600(tmp_path)))
        outputs = []
        for _ in range(2):
            assert await asyncio.to_thread(synth.main, ["--replace"]) == 0
            outputs.append(capsys.readouterr().out)
        digests = [re.search(r"sha256 ([0-9a-f]{64})", out) for out in outputs]
        assert all(digests) and digests[0].group(1) == digests[1].group(1)  # type: ignore[union-attr]
        for out in outputs:
            assert len([ln for ln in out.splitlines() if ln.startswith("  ")]) == 14
            assert out.startswith("synth: 600 rows, 14 categories")
        pool = await open_pool(url, name="synth-check")
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT count(*), count(DISTINCT sold_id) FROM sold_history"
                )
                row = await cur.fetchone()
        finally:
            await pool.close()
        assert row is not None and tuple(row) == (600, 600)
        # Another seed without --replace is refused and leaves the table alone.
        data = vd.FROZEN.read_text().replace('"seed": 7,\n    "size"', '"seed": 9,\n    "size"')
        other = tmp_path / "other.json"
        other.write_text(data)
        monkeypatch.setenv("RELAY_HOLDOUT_FILE", str(other))
        assert await asyncio.to_thread(synth.main, []) == 1


async def test_s02_ac14_pg_synth_then_train_stores_one_version(
    postgres_database: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    from relay_sourcing.bootstrap import train

    async with postgres_database(only=ONLY) as url:
        monkeypatch.setenv("RELAY_TRAIN_DATABASE_URL", url)
        monkeypatch.setenv("RELAY_HOLDOUT_FILE", str(vd.definition_600(tmp_path)))
        monkeypatch.setenv("RELAY_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
        assert await asyncio.to_thread(synth.main, []) == 0
        capsys.readouterr()
        first = await asyncio.to_thread(train.main, [])
        out = capsys.readouterr().out
        second = await asyncio.to_thread(train.main, [])
        capsys.readouterr()
        assert first == second and first in (0, 1)
        pool = await open_pool(url, name="train-check")
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT stacker_version, status, holdout_definition_hash, "
                    "metrics -> 'row_counts' ->> 'train' FROM stacker_versions "
                    "WHERE stacker_version <> 'v0-equal'"
                )
                rows = await cur.fetchall()
                active = await (
                    await conn.execute(
                        "SELECT stacker_version FROM stacker_versions WHERE status = 'active'"
                    )
                ).fetchall()
        finally:
            await pool.close()
        assert len(rows) == 1 and rows[0][2].startswith("sha256:") and int(rows[0][3]) > 0
        assert len(active) == 1
        if first == 0:
            assert rows[0][1] == "active" and active[0][0] == rows[0][0]
            assert f"stacker_version {rows[0][0]} active" in out
        else:
            assert rows[0][1] == "rejected" and active[0][0] == "v0-equal"
            assert "gate failed" in out
        assert list((tmp_path / "artifacts" / "classical").glob("xgb-*.ubj"))
