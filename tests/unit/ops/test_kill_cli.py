"""T7: `relay kill` (S05-AC-11)."""

import getpass
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState
from relay_sourcing.bootstrap import kill as kill_module
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m

from ._support import SOURCE, T0


class Opener:
    def __init__(self) -> None:
        self.backing = InMemoryBacking()
        self.ops = InMemoryOpsState(self.backing)

    def __call__(self, settings: WorkerSettings, policy: PolicySettings, clock: m.Clock) -> object:
        @asynccontextmanager
        async def opened() -> AsyncIterator[tuple[InMemoryOpsState, OpsAlerts]]:
            yield self.ops, OpsAlerts(self.ops, now=clock, poster=None, channel=None)

        return opened()


def test_s05_ac11_kill_cli_persists_and_alerts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    opener = Opener()
    assert kill_module.main(["on", "--reason", "x" * 250], opener=opener) == 0  # type: ignore[arg-type]
    switch = opener.backing.kill_switches["global"]
    assert (switch.engaged, switch.set_by, switch.set_at) == (True, "os:alice", T0)
    assert switch.reason == "x" * 200
    assert len(opener.backing.kill_history) == 1
    assert [a.kind for a in opener.backing.alerts.values()] == ["kill"]
    (key,) = opener.backing.alerts
    assert key == "kill:global:2026-12-17T09:00:00.000000Z"
    # A source switch, then release both: no alert for a release, no run is started.
    assert kill_module.main(["on", "--source", SOURCE, "--reason", "drill"], opener=opener) == 0  # type: ignore[arg-type]
    assert len(opener.backing.alerts) == 2
    assert kill_module.main(["off"], opener=opener) == 0  # type: ignore[arg-type]
    assert kill_module.main(["off", "--source", SOURCE], opener=opener) == 0  # type: ignore[arg-type]
    assert len(opener.backing.alerts) == 2 and opener.backing.runs == {}
    assert not opener.backing.kill_switches["global"].engaged
    assert len(opener.backing.kill_history) == 4
    capsys.readouterr()
    assert kill_module.main(["status"], opener=opener) == 0  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("global      off")
    assert f"breaker     {SOURCE}  closed  failures 0" in out


def test_kill_status_prints_engaged_switches_and_breakers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    opener = Opener()
    assert (
        kill_module.main(
            ["on", "--source", SOURCE, "--reason", "runaway spend drill"], opener=opener
        )
        == 0
    )  # type: ignore[arg-type]
    opener.backing.breakers[SOURCE] = m.BreakerState(
        source=SOURCE,
        state="open",
        consecutive_failures=3,
        opened_at=T0,
        cooldown_until=T0.replace(hour=10),
    )
    capsys.readouterr()
    kill_module.main(["status"], opener=opener)  # type: ignore[arg-type]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("global      off")
    assert lines[1] == (
        f"source      {SOURCE}  on   since 2026-12-17T09:00:00.000000Z  by os:alice  "
        f"reason {json.dumps('runaway spend drill')}"
    )
    assert f"breaker     {SOURCE}  open  failures 3  until 2026-12-17T10:00:00.000000Z" in lines


def test_kill_usage_errors_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    opener = Opener()
    assert kill_module.main(["on"], opener=opener) == 2  # type: ignore[arg-type]
    assert kill_module.main(["on", "--reason", "  "], opener=opener) == 2  # type: ignore[arg-type]
    assert kill_module.main(["on", "--source", "feed:nope", "--reason", "x"], opener=opener) == 2  # type: ignore[arg-type]
    assert kill_module.main(["off", "--source", "feed:nope"], opener=opener) == 2  # type: ignore[arg-type]
    assert kill_module.main(["bogus"], opener=opener) == 2  # type: ignore[arg-type]
    assert kill_module.main([]) == 2
    assert opener.backing.kill_switches == {} and "unknown source" in capsys.readouterr().err


def test_kill_without_database_url_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert kill_module.main(["status"]) == 1
    assert "RELAY_DATABASE_URL" in capsys.readouterr().err
