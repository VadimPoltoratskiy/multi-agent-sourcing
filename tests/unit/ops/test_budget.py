"""T1: pure budget rules (S05-AC-9, 12..17, 32, 33; AC-13 arithmetic)."""

import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from relay_sourcing.domain import models as m
from relay_sourcing.domain.budget import (
    Consumed,
    LooserOverrideError,
    UsageInvalid,
    allowance_for,
    backoff_delays,
    classify_invocation,
    consumed,
    gate,
    make_budget,
    recursion_limit_for,
    refusal_stop,
    resolve_limits,
    validate_usage,
)
from relay_sourcing.graph.build import default_recursion_limit

RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
LIMITS = m.BudgetLimits(
    max_tokens=1000,
    max_cost_usd=Decimal("1.00"),
    max_steps=10,
    deadline_s=900,
    max_items_per_run=50,
    max_fetches_per_run=20,
)
EXEMPT: frozenset[m.NodeName] = frozenset({"approval", "learn"})
OFF = m.KillState(global_on=False, source_on=False)


def source(**fields: object) -> m.SourceConfig:
    budget = {k: fields.pop(k) for k in list(fields) if k in m.SourceBudgetOverride.model_fields}
    return m.SourceConfig(
        id="feed:demo-deals",
        kind="feed",
        transport="fixture",
        enabled=True,
        allowed_hosts=("deals.relay-fixtures.test",),
        currency="USD",
        list_url="https://deals.relay-fixtures.test/feed.xml",
        schedule=m.SourceSchedule(every_s=300),
        budget=m.SourceBudgetOverride(**budget),  # type: ignore[arg-type]
        **fields,  # type: ignore[arg-type]
    )


def test_s05_ac12_looser_override_refused() -> None:
    cases: dict[str, object] = {
        "max_tokens": 1001,
        "max_cost_usd": Decimal("1.01"),
        "max_steps": 11,
        "deadline_s": 901,
        "max_items_per_run": 51,
        "max_fetches_per_run": 21,
    }
    for name, value in cases.items():
        with pytest.raises(LooserOverrideError) as caught:
            resolve_limits(LIMITS, source(**{name: value}))
        assert caught.value.field == name and caught.value.source == "feed:demo-deals"
    tight = resolve_limits(
        LIMITS,
        source(max_tokens=500, max_cost_usd=Decimal("0.5"), max_items_per_run=5, deadline_s=60),
    )
    assert (tight.max_tokens, tight.max_cost_usd, tight.max_items_per_run) == (
        500,
        Decimal("0.50"),
        5,
    )
    assert (tight.deadline_s, tight.max_steps, tight.max_fetches_per_run) == (60, 10, 20)
    assert resolve_limits(LIMITS, source()) == LIMITS


def test_make_budget_deadline_is_start_plus_limit() -> None:
    budget = make_budget(LIMITS, NOW)
    assert budget.started_at == NOW and budget.deadline_at == NOW + timedelta(seconds=900)


def test_s05_ac9_gate_order_global_source_budget() -> None:
    budget = make_budget(LIMITS, NOW)
    over = Consumed(tokens=1000, cost_usd=Decimal("1.00"))
    late = NOW + timedelta(seconds=901)
    both = m.KillState(global_on=True, source_on=True)
    assert gate(both, budget, over, 10, late, "scout", EXEMPT) == "killed_global"
    source_only = m.KillState(global_on=False, source_on=True)
    assert gate(source_only, budget, over, 10, late, "scout", EXEMPT) == "killed_source"
    assert gate(OFF, budget, over, 10, late, "scout", EXEMPT) == "budget_tokens"
    cost_only = Consumed(tokens=10, cost_usd=Decimal("1.00"))
    assert gate(OFF, budget, cost_only, 10, late, "scout", EXEMPT) == "budget_cost"
    low = Consumed(tokens=10, cost_usd=Decimal("0.1"))
    assert gate(OFF, budget, low, 10, late, "scout", EXEMPT) == "budget_steps"
    assert gate(OFF, budget, low, 9, late, "scout", EXEMPT) == "budget_deadline"
    assert gate(OFF, budget, low, 9, NOW, "scout", EXEMPT) is None
    # No budget (the trigger): only kill checks apply.
    assert gate(OFF, None, over, 99, late, "trigger", EXEMPT) is None
    assert gate(source_only, None, over, 99, late, "trigger", EXEMPT) == "killed_source"


def test_s05_ac15_exempt_nodes_skip_deadline_and_steps() -> None:
    budget = make_budget(LIMITS, NOW)
    late = NOW + timedelta(days=1)
    low = Consumed(tokens=10, cost_usd=Decimal("0.1"))
    for node in ("approval", "learn"):
        assert gate(OFF, budget, low, 99, late, node, EXEMPT) is None  # type: ignore[arg-type]
        assert (
            gate(m.KillState(global_on=True, source_on=False), budget, low, 99, late, node, EXEMPT)
            == "killed_global"
        )  # type: ignore[arg-type]
        spent = Consumed(tokens=10, cost_usd=Decimal("1.00"))
        assert gate(OFF, budget, spent, 99, late, node, EXEMPT) == "budget_cost"  # type: ignore[arg-type]


def test_s05_ac15_guard_policy_default_exempt_set() -> None:
    policy = m.GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3)
    assert policy.deadline_exempt == frozenset({"approval", "learn"})
    budget = make_budget(LIMITS, NOW)
    low = Consumed(tokens=0, cost_usd=Decimal(0))
    late = NOW + timedelta(days=1)
    for node in (
        "trigger",
        "scout",
        "dedup",
        "normalise",
        "value",
        "margin_risk",
        "critic",
        "rank",
    ):
        assert gate(OFF, budget, low, 0, late, node, policy.deadline_exempt) == "budget_deadline"  # type: ignore[arg-type]


def test_s05_ac16_recursion_limit_exceeds_step_budget() -> None:
    for steps in (1, 3, 40):
        assert recursion_limit_for(steps) == default_recursion_limit(steps)
        assert recursion_limit_for(steps) >= steps + 10  # the fixed graph has at most 10 supersteps


def test_s05_ac13_refusal_maps_to_budget_reason() -> None:
    assert refusal_stop("tokens") == "budget_tokens"
    assert refusal_stop("cost") == "budget_cost"
    assert refusal_stop(None) is None


def test_s05_ac14_allowance_arithmetic_never_negative() -> None:
    rng = random.Random(7)
    budget = make_budget(LIMITS, NOW)
    tokens, cost = 0, Decimal(0)
    for _ in range(200):
        tokens += rng.randint(0, 400)
        cost += Decimal(rng.randint(0, 40)) / Decimal(100)
        allowance = allowance_for(budget, Consumed(tokens, cost), RUN, "value")
        assert allowance.remaining_tokens >= 0 and allowance.remaining_cost_usd >= 0
        if tokens < budget.max_tokens:
            assert tokens + allowance.remaining_tokens == budget.max_tokens
        if cost < budget.max_cost_usd:
            assert cost + allowance.remaining_cost_usd == budget.max_cost_usd
    zero = allowance_for(None, Consumed(0, Decimal(0)), RUN, "trigger")
    assert (zero.remaining_tokens, zero.remaining_cost_usd) == (0, Decimal(0))


def test_s05_ac32_consumed_is_max_of_state_and_ledger() -> None:
    state = m.UsageTotals(input_tokens=100, output_tokens=50, cost_usd=Decimal("0.30"))
    ledger = m.UsageTotals(input_tokens=90, output_tokens=40, cost_usd=Decimal("0.50"))
    assert consumed(state, ledger) == Consumed(tokens=150, cost_usd=Decimal("0.50"))
    assert consumed(ledger, state) == Consumed(tokens=150, cost_usd=Decimal("0.50"))


def test_s05_ac33_classify_invocation_table() -> None:
    table: list[tuple[m.StopReason | None, bool, bool, str]] = [
        (None, True, False, "completed"),
        (None, False, True, "awaiting_approval"),
        (None, False, False, "running"),
        ("budget_cost", False, False, "stopped"),
        ("killed_global", True, True, "stopped"),
    ]
    for stop, ended, interrupted, expected in table:
        assert classify_invocation(stop, ended, interrupted) == expected


def test_s05_ac17_backoff_delays() -> None:
    three = m.GuardPolicy(node_timeout_s=Decimal(1), node_max_attempts=3)
    assert backoff_delays(three, None) == (0.5, 1.0)
    capped = m.GuardPolicy(node_timeout_s=Decimal(1), node_max_attempts=8)
    assert backoff_delays(capped, None) == (0.5, 1.0, 2.0, 4.0, 8.0, 8.0, 8.0)
    one = m.GuardPolicy(node_timeout_s=Decimal(1), node_max_attempts=1)
    assert backoff_delays(one, None) == ()
    assert backoff_delays(three, lambda d: d / 2) == (Decimal("0.25"), Decimal("0.5"))


def test_validate_usage_rejects_negative_or_non_decimal() -> None:
    validate_usage(m.UsageTotals(input_tokens=1, output_tokens=2, cost_usd=Decimal("0.01")))
    bad = m.UsageTotals.model_construct(
        input_tokens=-1, output_tokens=0, cost_usd=Decimal(0), refused=None, models={}
    )
    with pytest.raises(UsageInvalid):
        validate_usage(bad)
    worse = m.UsageTotals.model_construct(
        input_tokens=1, output_tokens=0, cost_usd=Decimal(-1), refused=None, models={}
    )
    with pytest.raises(UsageInvalid):
        validate_usage(worse)
    nan = m.UsageTotals.model_construct(
        input_tokens=1, output_tokens=0, cost_usd=1.5, refused=None, models={}
    )
    with pytest.raises(UsageInvalid):
        validate_usage(nan)
