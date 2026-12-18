"""Budget rules (SPEC-05): limits, consumption, allowances and the guard's gate. Pure (ARCH-01).

Nothing here reads a clock or any store; `now` and every ledger value are passed in. Money is
`Decimal`. The guard (`graph/guard.py`) is the only caller of `allowance_for` and `gate`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from relay_sourcing.domain.models import (
    Allowance,
    Budget,
    BudgetLimits,
    GuardPolicy,
    KillState,
    NodeName,
    RefusedKind,
    RunId,
    RunStatus,
    RunTotals,
    SourceConfig,
    StopReason,
    UsageTotals,
)

RECURSION_HEADROOM = 20


class LooserOverrideError(Exception):
    """A per-source budget override is looser than the global limit (S05-AC-12)."""

    def __init__(self, field: str, source: str) -> None:
        self.field = field
        self.source = source
        super().__init__(f"looser override: {field} of {source}")


class UsageInvalid(Exception):
    """A reported usage is not a non-negative count and cost (never counted as negative spend)."""


@dataclass(frozen=True, slots=True)
class Consumed:
    tokens: int
    cost_usd: Decimal


def resolve_limits(global_limits: BudgetLimits, source: SourceConfig) -> BudgetLimits:
    """Apply a source's overrides; they may only tighten the global limits."""
    override = source.budget
    pairs: tuple[tuple[str, int | Decimal, int | Decimal | None], ...] = (
        ("max_tokens", global_limits.max_tokens, override.max_tokens),
        ("max_cost_usd", global_limits.max_cost_usd, override.max_cost_usd),
        ("max_steps", global_limits.max_steps, override.max_steps),
        ("deadline_s", global_limits.deadline_s, override.deadline_s),
        ("max_items_per_run", global_limits.max_items_per_run, source.max_items_per_run),
        ("max_fetches_per_run", global_limits.max_fetches_per_run, source.max_fetches_per_run),
    )
    resolved: dict[str, int | Decimal] = {}
    for name, global_value, local in pairs:
        if local is None:
            resolved[name] = global_value
        elif local > global_value:
            raise LooserOverrideError(name, source.id)
        else:
            resolved[name] = local
    return BudgetLimits.model_validate(resolved)


def make_budget(limits: BudgetLimits, started_at: datetime) -> Budget:
    return Budget(
        max_tokens=limits.max_tokens,
        max_cost_usd=limits.max_cost_usd,
        max_steps=limits.max_steps,
        started_at=started_at,
        deadline_at=started_at + timedelta(seconds=limits.deadline_s),
        max_items_per_run=limits.max_items_per_run,
        max_fetches_per_run=limits.max_fetches_per_run,
    )


def consumed(state_usage: UsageTotals, ledger: UsageTotals) -> Consumed:
    """Per-dimension maximum of the checkpointed usage and the usage ledger (S05-AC-32)."""
    return Consumed(
        tokens=max(
            state_usage.input_tokens + state_usage.output_tokens,
            ledger.input_tokens + ledger.output_tokens,
        ),
        cost_usd=max(state_usage.cost_usd, ledger.cost_usd),
    )


def run_totals(state_usage: UsageTotals, ledger: UsageTotals, steps: int) -> RunTotals:
    """`RunTotals` for the run row: per-field maximum of the state and the ledger."""
    return RunTotals(
        input_tokens=max(state_usage.input_tokens, ledger.input_tokens),
        output_tokens=max(state_usage.output_tokens, ledger.output_tokens),
        cost_usd=max(state_usage.cost_usd, ledger.cost_usd),
        steps=max(0, steps),
    )


def allowance_for(
    budget: Budget | None, spent: Consumed, run_id: RunId, node: NodeName
) -> Allowance:
    """Remaining tokens and cost, floored at 0. No budget (the trigger) gives a zero allowance."""
    if budget is None:
        return Allowance(
            run_id=run_id, node=node, remaining_tokens=0, remaining_cost_usd=Decimal(0)
        )
    return Allowance(
        run_id=run_id,
        node=node,
        remaining_tokens=max(0, budget.max_tokens - spent.tokens),
        remaining_cost_usd=max(Decimal(0), budget.max_cost_usd - spent.cost_usd),
    )


def gate(
    kill: KillState,
    budget: Budget | None,
    spent: Consumed,
    steps: int,
    now: datetime,
    node: NodeName,
    deadline_exempt: frozenset[NodeName],
) -> StopReason | None:
    """The guard's stop decision. Order: global kill, source kill, tokens, cost, steps, deadline."""
    if kill.global_on:
        return "killed_global"
    if kill.source_on:
        return "killed_source"
    if budget is None:
        return None
    if spent.tokens >= budget.max_tokens:
        return "budget_tokens"
    if spent.cost_usd >= budget.max_cost_usd:
        return "budget_cost"
    if node in deadline_exempt:
        return None
    if steps >= budget.max_steps:
        return "budget_steps"
    if now >= budget.deadline_at:
        return "budget_deadline"
    return None


def refusal_stop(refused: RefusedKind | None) -> StopReason | None:
    if refused == "tokens":
        return "budget_tokens"
    if refused == "cost":
        return "budget_cost"
    return None


def validate_usage(usage: UsageTotals) -> None:
    """Counts must be non-negative ints and the cost a non-negative `Decimal`."""
    for count in (usage.input_tokens, usage.output_tokens):
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise UsageInvalid("token counts must be non-negative integers")
    if (
        not isinstance(usage.cost_usd, Decimal)
        or not usage.cost_usd.is_finite()
        or usage.cost_usd < 0
    ):
        raise UsageInvalid("cost must be a non-negative decimal")


def classify_invocation(
    stop_reason: StopReason | None, reached_end: bool, all_pending_interrupted: bool
) -> RunStatus:
    """Run status after one invocation (S05-AC-33)."""
    if stop_reason is not None:
        return "stopped"
    if reached_end:
        return "completed"
    if all_pending_interrupted:
        return "awaiting_approval"
    return "running"


def backoff_delays(
    policy: GuardPolicy, jitter: Callable[[Decimal], Decimal] | None = None
) -> tuple[Decimal, ...]:
    """`node_max_attempts - 1` delays in seconds: initial, then times factor, capped at the max."""
    delays: list[Decimal] = []
    delay = policy.retry_initial_s
    for _ in range(max(0, policy.node_max_attempts - 1)):
        capped = min(delay, policy.retry_max_s)
        delays.append(jitter(capped) if jitter is not None else capped)
        delay = delay * policy.retry_factor
    return tuple(delays)


def recursion_limit_for(max_steps: int) -> int:
    """LangGraph's recursion limit: above the step budget, so `budget_steps` always fires first."""
    return max_steps + RECURSION_HEADROOM
