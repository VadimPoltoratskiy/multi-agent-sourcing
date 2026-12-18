"""T7: `relay run`, `run_source` bookkeeping and the breaker rules through real runs."""

import re
from datetime import timedelta
from typing import Any

import pytest
from langgraph.types import interrupt

from relay_sourcing.bootstrap import run as run_module
from relay_sourcing.bootstrap.run import count_breaker_outcome, run_source
from relay_sourcing.domain import models as m
from relay_sourcing.domain.breaker import BreakerPolicy
from relay_sourcing.domain.ids import parse_run_id

from ._support import (
    BREAKER,
    CHATTY,
    OTHER,
    SOURCE,
    T0,
    Harness,
    Script,
    build_harness,
    offer_hex,
    step_clock,
    usage,
)

SUMMARY = re.compile(
    r"^run=run:\S+ status=\w+ stop_reason=\S+ tokens=\d+/\d+ cost=\d+\.\d{4}/\d+\.\d{2} "
    r"steps=\d+/\d+$"
)


async def go(h: Harness, source: str = SOURCE, breaker: BreakerPolicy = BREAKER) -> Any:
    return await run_source(h.runtime(), source, breaker_policy=breaker, origin="test")


async def test_s05_ac1_run_cli_one_run_and_summary() -> None:
    h = build_harness()
    result = await go(h)
    assert SUMMARY.match(result.line), result.line
    assert result.status == "awaiting_approval" and result.exit_code == 0
    assert result.run_id is not None
    run = await h.ops.get_run(result.run_id)
    assert run is not None and run.status == "awaiting_approval" and run.totals.steps == 8
    assert [r.node for r in h.backing.node_executions].count("trigger") == 1  # one invocation
    assert " stop_reason=- " in result.line and "steps=8/40" in result.line


async def test_s05_ac1_run_id_format_and_parse() -> None:
    h = build_harness(clock=step_clock(1))
    result = await go(h)
    assert result.run_id is not None
    assert m.RunRecord.model_fields["run_id"].annotation is not None
    m.RunRecord(
        run_id=result.run_id, source=SOURCE, status="running", started_at=T0
    )  # the A4.1 RunId pattern validates it
    source, at = parse_run_id(result.run_id)
    assert source == SOURCE and at.year == 2026
    state = (await h.state(result.run_id)).values
    assert state["run_id"] == result.run_id  # run_id is the thread_id


@pytest.mark.parametrize("source", [CHATTY, "feed:no-such-source"])
async def test_s05_ac2_unknown_or_disabled_source_exit_2(source: str) -> None:
    h = build_harness()
    result = await go(h, source)
    assert result.exit_code == 2 and source in result.line
    assert h.backing.runs == {} and h.backing.node_executions == []
    assert run_module.main(["--source", source]) == 2
    assert run_module.main([]) == 2


def test_main_without_database_url_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_module.main(["--source", SOURCE]) == 1
    assert "RELAY_DATABASE_URL" in capsys.readouterr().err


async def test_s05_ac3_run_refused_when_breaker_open_or_killed() -> None:
    h = build_harness(clock=step_clock(1))
    until = T0 + timedelta(hours=1)
    h.backing.breakers[SOURCE] = m.BreakerState(
        source=SOURCE, state="open", consecutive_failures=3, opened_at=T0, cooldown_until=until
    )
    result = await go(h)
    assert result.exit_code == 3 and "until 2026-12-17T10:00:00.000000Z" in result.line
    assert result.run_id is not None
    row = await h.ops.get_run(result.run_id)
    assert row is not None and (row.status, row.skip_reason) == ("skipped", "breaker_open")
    h.backing.breakers.clear()
    await h.ops.set_kill("global", None, True, "os:t", "r", T0)
    result = await go(h)
    assert result.exit_code == 3 and "scope global" in result.line
    row = await h.ops.get_run(result.run_id or "")
    assert row is not None and row.skip_reason == "killed_global"
    await h.ops.set_kill("global", None, False, "os:t", None, T0)
    await h.ops.set_kill("source", SOURCE, True, "os:t", "r", T0)
    result = await go(h)
    row = await h.ops.get_run(result.run_id or "")
    assert result.exit_code == 3 and row is not None and row.skip_reason == "killed_source"
    assert (await go(h, OTHER)).exit_code == 0  # another source is unaffected
    assert h.backing.node_executions and all(r.source == OTHER for r in h.backing.node_executions)


async def test_s05_ac33_run_status_after_invocation() -> None:
    # END reached -> completed
    h = build_harness(script=Script(approvals=False), clock=step_clock(1))
    result = await go(h)
    assert result.status == "completed" and result.exit_code == 0
    # all branches at interrupts -> awaiting_approval
    h = build_harness(clock=step_clock(1))
    assert (await go(h)).status == "awaiting_approval"
    # one branch failed, siblings at interrupts -> the run stays running
    failing_offer = offer_hex(SOURCE, 0)

    async def approval(inp: Any, ctx: Any) -> Any:
        if inp["offer_id"] == failing_offer:
            raise RuntimeError("act failed")
        interrupt({"offer_id": inp["offer_id"]})
        return {}

    h = build_harness(bodies={"approval": approval}, clock=step_clock(1))
    result = await go(h)
    assert result.status == "running" and result.exit_code == 1
    row = await h.ops.get_run(result.run_id or "")
    assert row is not None and row.status == "running" and row.ended_at is None
    # a stop reason -> stopped
    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
        clock=step_clock(1),
    )
    result = await go(h)
    assert (result.status, result.exit_code) == ("stopped", 1)
    assert "stop_reason=budget_tokens" in result.line
    row = await h.ops.get_run(result.run_id or "")
    assert row is not None and row.status == "stopped" and row.ended_at is not None


async def test_s05_ac7_run_outcome_updates_breaker() -> None:
    holder: dict[str, Harness] = {}

    async def killing_scout(state: Any, ctx: Any) -> Any:
        await holder["h"].ops.set_kill("source", SOURCE, True, "os:t", "drill", T0)
        return {"offers": [], "usage": m.UsageTotals()}

    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
        clock=step_clock(1),
    )
    holder["h"] = h
    for expected in (1, 2):
        assert (await go(h)).status == "stopped"  # budget stops count as failures
        assert (await h.ops.get_breaker(SOURCE)).consecutive_failures == expected
    # A kill stop is neutral: the count does not move.
    h2 = build_harness(
        policy_values={"run_max_tokens": 100}, bodies={"scout": killing_scout}, clock=step_clock(1)
    )
    holder["h"] = h2
    assert (await go(h2)).status == "stopped"
    assert (await h2.ops.get_breaker(SOURCE)).consecutive_failures == 0
    # A run that reaches approval resets the failure count.
    h3 = build_harness(clock=step_clock(1))
    h3.backing.breakers[SOURCE] = m.BreakerState(
        source=SOURCE, state="closed", consecutive_failures=2
    )
    assert (await go(h3)).status == "awaiting_approval"
    assert (await h3.ops.get_breaker(SOURCE)).consecutive_failures == 0


async def test_s05_ac27_breaker_open_alert() -> None:
    h = build_harness(
        policy_values={"run_max_tokens": 100},
        script=Script(node_usage={"scout": usage(tokens=150)}),
        clock=step_clock(1),
    )
    results = [await go(h) for _ in range(3)]
    breaker = await h.ops.get_breaker(SOURCE)
    assert breaker.state == "open" and breaker.cooldown_until is not None
    breaker_alerts = [a for a in h.alerts.alerts if a[0] == "breaker"]
    assert len(breaker_alerts) == 1
    assert breaker_alerts[0][1].startswith(f"breaker:{SOURCE}:")
    assert breaker_alerts[0][4]["failures"] == 3
    # Re-applying the same run's outcome raises none and changes nothing.
    await count_breaker_outcome(
        h.runtime(),
        run_id=results[-1].run_id or "",
        source=SOURCE,
        outcome="failure",
        trial=False,
        breaker_policy=BREAKER,
    )
    assert len([a for a in h.alerts.alerts if a[0] == "breaker"]) == 1
    assert (await h.ops.get_breaker(SOURCE)).consecutive_failures == 3


class _NoCheckpointGraph:
    """Wraps the real graph; the invocation dies before any checkpoint is written."""

    def __init__(self, inner: Any, exc: Exception | None) -> None:
        self._inner, self._exc = inner, exc

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        if self._exc is not None:
            raise self._exc
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.mark.parametrize("exc", [RuntimeError("boom"), None])
async def test_s05_ac33_no_checkpoint_is_running_not_completed(exc: Exception | None) -> None:
    h = build_harness(clock=step_clock(1))
    rt = h.runtime()
    rt.graph = _NoCheckpointGraph(h.graph, exc)
    result = await run_source(rt, SOURCE, breaker_policy=BREAKER, origin="test")
    assert result.status == "running" and result.exit_code == 1
    row = await h.ops.get_run(result.run_id or "")
    assert row is not None and row.status == "running" and row.ended_at is None
    assert [r.run_id for r in await h.ops.list_resumable()] == [result.run_id]
