"""T9: `relay ops-report` (S05-AC-29)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest

from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState
from relay_sourcing.bootstrap import ops_report
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m

from ._support import SOURCE, T0, usage_row


def test_s05_ac29_since_parse_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert ops_report.parse_since("7d") == timedelta(days=7)
    assert ops_report.parse_since("36h") == timedelta(hours=36)
    assert ops_report.parse_since("15m") == timedelta(minutes=15)
    for bad in ("", "7", "d", "0d", "-1d", "7w", "1.5d", "7 d"):
        assert ops_report.parse_since(bad) is None, bad
    assert ops_report.main(["--since", "soon"]) == 2
    assert ops_report.main(["--since"]) == 2
    assert "invalid --since" in capsys.readouterr().err


def make_opener(backing: InMemoryBacking):  # type: ignore[no-untyped-def]
    def opener(settings: WorkerSettings, policy: PolicySettings, clock: m.Clock):  # type: ignore[no-untyped-def]
        @asynccontextmanager
        async def opened() -> AsyncIterator[InMemoryOpsState]:
            yield InMemoryOpsState(backing)

        return opened()

    return opener


async def seeded() -> InMemoryBacking:
    backing = InMemoryBacking()
    ops = InMemoryOpsState(backing)
    started = T0 - timedelta(days=1)
    run_id = f"run:{SOURCE}:{started.strftime('%Y-%m-%dT%H:%M:%S.%fZ')}"
    await ops.mark_run(run_id, "running", at=started, source=SOURCE)
    await ops.mark_run(
        run_id, "completed", at=started, totals=m.RunTotals(input_tokens=10, steps=3)
    )
    await ops.record_model_usage(usage_row(run_id, "0.40"))
    return backing


def test_report_prints_figures_ids_counts_and_money_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    backing = asyncio.run(seeded())
    assert ops_report.main(["--since", "7d"], opener=make_opener(backing)) == 0  # type: ignore[arg-type]
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "ops report 2026-12-10T09:00Z .. 2026-12-17T09:00Z"
    assert any(line.startswith("surfaced per run") and "n=1" in line for line in out)
    assert any(line.startswith("approval rate") and line.endswith("no data") for line in out)
    assert any(line.startswith("cost per approved opp") and "no data" in line for line in out)
    assert any("feed:demo-deals" in line and "runs n=1" in line for line in out)
    assert len(out) == 10 and "budget stops             none (runs n=1)" in out


def test_report_over_empty_window_prints_no_data(capsys: pytest.CaptureFixture[str]) -> None:
    assert ops_report.main(["--since", "1h"], opener=make_opener(InMemoryBacking())) == 0  # type: ignore[arg-type]
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("ops report ") and all(
        line.endswith("no data") for line in out[1:] if not line.startswith("breakers")
    )


def test_report_without_database_url_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert ops_report.main([]) == 1
    assert "RELAY_DATABASE_URL" in capsys.readouterr().err
