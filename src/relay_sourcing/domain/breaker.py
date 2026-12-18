"""Per-source circuit breaker rules (SPEC-05, AC-2). Pure: `now` is always passed in (ARCH-01)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from relay_sourcing.domain.models import (
    BreakerOutcome,
    BreakerState,
    KillState,
    RunStatus,
    SkipReason,
    StopReason,
)

_STAMP = "%Y-%m-%dT%H:%M:%S.%fZ"
_BUDGET_STOPS: frozenset[str] = frozenset(
    {"budget_tokens", "budget_cost", "budget_steps", "budget_deadline", "source_unavailable"}
)


@dataclass(frozen=True, slots=True)
class BreakerPolicy:
    failures: int
    cooldown_s: int


@dataclass(frozen=True, slots=True)
class FireDecision:
    action: Literal["run", "trial", "skip"]
    reason: SkipReason | None = None
    until: datetime | None = None


def stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime(_STAMP)


def gate_fire(breaker: BreakerState, kill: KillState, now: datetime) -> FireDecision:
    """May this source fire now? Kill switches first, then the breaker."""
    if kill.global_on:
        return FireDecision("skip", "killed_global")
    if kill.source_on:
        return FireDecision("skip", "killed_source")
    if breaker.state == "closed":
        return FireDecision("run")
    until = breaker.cooldown_until
    if until is not None and now >= until:
        return FireDecision("trial")
    return FireDecision("skip", "breaker_open", until)


def begin_trial(breaker: BreakerState, now: datetime, policy: BreakerPolicy) -> BreakerState:
    """The half-open state a trial run takes (compare-and-set by the caller).

    The cool-down is renewed, so a trial that never reports an outcome is retried one cool-down
    later instead of blocking the source forever.
    """
    return breaker.model_copy(
        update={
            "state": "half_open",
            "cooldown_until": now + timedelta(seconds=policy.cooldown_s),
            "version": breaker.version + 1,
        }
    )


def classify_outcome(
    status: RunStatus, stop_reason: StopReason | None, offers_emitted: int
) -> BreakerOutcome:
    """How a run counts for its breaker (S05-AC-7)."""
    if status == "failed":
        return "failure"
    if status == "stopped":
        return "failure" if stop_reason in _BUDGET_STOPS else "neutral"
    if status in ("completed", "awaiting_approval"):
        return "success" if offers_emitted > 0 else "neutral"
    return "neutral"


def apply_outcome(
    breaker: BreakerState,
    outcome: BreakerOutcome,
    now: datetime,
    run_id: str,
    trial: bool,
    policy: BreakerPolicy,
) -> tuple[BreakerState, bool]:
    """The breaker after one counted run, and whether this outcome opened it."""
    if outcome == "neutral":
        return breaker, False
    version = breaker.version + 1
    if outcome == "success":
        return (
            BreakerState(
                source=breaker.source,
                state="closed",
                consecutive_failures=0,
                last_run_id=run_id,
                version=version,
            ),
            False,
        )
    failures = breaker.consecutive_failures + 1
    reopen = trial or breaker.state == "half_open"
    if reopen or (breaker.state == "closed" and failures >= policy.failures):
        return (
            BreakerState(
                source=breaker.source,
                state="open",
                consecutive_failures=failures,
                opened_at=now,
                cooldown_until=now + timedelta(seconds=policy.cooldown_s),
                last_run_id=run_id,
                version=version,
            ),
            True,
        )
    return (
        breaker.model_copy(
            update={"consecutive_failures": failures, "last_run_id": run_id, "version": version}
        ),
        False,
    )


def breaker_alert_key(source: str, opened_at: datetime) -> str:
    return f"breaker:{source}:{stamp(opened_at)}"
