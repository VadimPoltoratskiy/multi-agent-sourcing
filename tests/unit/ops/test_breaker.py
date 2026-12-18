"""T1: pure breaker rules (AC-2, S05-AC-7, S05-AC-8)."""

from datetime import UTC, datetime, timedelta

import pytest

from relay_sourcing.domain import models as m
from relay_sourcing.domain.breaker import (
    BreakerPolicy,
    apply_outcome,
    begin_trial,
    breaker_alert_key,
    classify_outcome,
    gate_fire,
)

NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
POLICY = BreakerPolicy(failures=3, cooldown_s=1800)
SRC = "feed:chatty-fixture"


def rid(tag: int) -> str:
    return f"run:{SRC}:2026-12-17T09:{tag:02d}:00.000000Z"


OFF = m.KillState(global_on=False, source_on=False)


def closed(**update: object) -> m.BreakerState:
    base = m.BreakerState(source=SRC, state="closed", consecutive_failures=0)
    return base.model_copy(update=update)


def test_ac02_breaker_opens_after_n_failures() -> None:
    state = closed()
    opened_flags = []
    for index in range(3):
        state, opened = apply_outcome(state, "failure", NOW, rid(index), False, POLICY)
        opened_flags.append(opened)
    assert opened_flags == [False, False, True]
    assert state.state == "open" and state.consecutive_failures == 3
    assert state.cooldown_until == NOW + timedelta(seconds=1800) and state.opened_at == NOW
    assert state.version == 3
    # A late failure while open counts but does not open it again.
    again, opened = apply_outcome(state, "failure", NOW, rid(30), False, POLICY)
    assert not opened and again.cooldown_until == state.cooldown_until
    # A success resets the count.
    reset, _ = apply_outcome(closed(consecutive_failures=2), "success", NOW, rid(31), False, POLICY)
    assert reset.state == "closed" and reset.consecutive_failures == 0


@pytest.mark.parametrize(
    ("status", "stop", "offers", "expected"),
    [
        ("completed", None, 3, "success"),
        ("awaiting_approval", None, 1, "success"),
        ("completed", None, 0, "neutral"),
        ("failed", None, 0, "failure"),
        ("stopped", "budget_tokens", 2, "failure"),
        ("stopped", "budget_cost", 0, "failure"),
        ("stopped", "budget_steps", 0, "failure"),
        ("stopped", "budget_deadline", 0, "failure"),
        ("stopped", "source_unavailable", 0, "failure"),
        ("stopped", "killed_global", 5, "neutral"),
        ("stopped", "killed_source", 5, "neutral"),
        ("skipped", None, 0, "neutral"),
    ],
)
def test_s05_ac7_failure_counting_rules(
    status: m.RunStatus, stop: m.StopReason | None, offers: int, expected: str
) -> None:
    assert classify_outcome(status, stop, offers) == expected


def test_s05_ac8_half_open_single_trial() -> None:
    opened, _ = apply_outcome(
        closed(consecutive_failures=2), "failure", NOW, rid(32), False, POLICY
    )
    until = opened.cooldown_until
    assert until is not None
    early = gate_fire(opened, OFF, until - timedelta(seconds=1))
    assert (early.action, early.reason, early.until) == ("skip", "breaker_open", until)
    trial = gate_fire(opened, OFF, until)
    assert trial.action == "trial"
    half = begin_trial(opened, until, POLICY)
    assert half.state == "half_open" and half.version == opened.version + 1
    assert gate_fire(half, OFF, until + timedelta(seconds=1)).action == "skip"
    closing, was_opened = apply_outcome(half, "success", until, rid(33), True, POLICY)
    assert closing.state == "closed" and closing.consecutive_failures == 0 and not was_opened
    reopened, was_opened = apply_outcome(half, "failure", until, rid(33), True, POLICY)
    assert was_opened and reopened.state == "open"
    assert reopened.cooldown_until == until + timedelta(seconds=1800)
    # A neutral trial leaves the breaker as it was.
    same, _ = apply_outcome(half, "neutral", until, rid(33), True, POLICY)
    assert same is half


def test_gate_fire_kill_first_and_closed_runs() -> None:
    assert gate_fire(closed(), OFF, NOW).action == "run"
    assert gate_fire(closed(), m.KillState(global_on=True, source_on=True), NOW).reason == (
        "killed_global"
    )
    assert gate_fire(closed(), m.KillState(global_on=False, source_on=True), NOW).reason == (
        "killed_source"
    )


def test_breaker_alert_key_format() -> None:
    assert breaker_alert_key(SRC, NOW) == f"breaker:{SRC}:2026-12-17T09:00:00.000000Z"
