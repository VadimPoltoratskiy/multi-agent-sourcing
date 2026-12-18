"""T4: the trigger node (AC-1) and its SEC-Q2 isolation (S05-AC-10)."""

import dataclasses
import inspect
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.graph.deps import GuardDeps
from relay_sourcing.graph.nodes.trigger import make_trigger
from relay_sourcing.graph.state import NodeContext
from relay_sourcing.ports import OpsClient

from ._support import SOURCE, T0, build_harness

RUN = make_run_id(SOURCE, T0)


async def test_ac01_trigger_writes_source_and_budget_only() -> None:
    h = build_harness()
    trigger = make_trigger(h.policies.trigger)
    # The clock the context carries differs from the run id timestamp: the run id wins.
    ctx = NodeContext(RUN, SOURCE, "trigger", 1, _allowance(), datetime(2030, 1, 1, tzinfo=UTC))
    update = await trigger({"run_id": RUN, "source": SOURCE}, ctx)
    assert set(update) == {"budget"}
    budget = update["budget"]
    assert budget.started_at == T0
    assert budget.deadline_at == T0 + timedelta(seconds=h.policy.run_deadline_s)
    # A budget already in the state is never rewritten.
    assert await trigger({"run_id": RUN, "source": SOURCE, "budget": budget}, ctx) == {}


async def test_ac01_graph_trigger_state_has_source_and_budget() -> None:
    h = build_harness()
    run_id = await h.start()
    await h.invoke(run_id)
    values = (await h.state(run_id)).values
    assert values["source"] == SOURCE and values["budget"].started_at == T0
    assert h.recorder.counts["scout"] == 1


def test_s05_ac10_guard_and_trigger_have_no_ops_client() -> None:
    for field in dataclasses.fields(GuardDeps):
        assert OpsClient not in (field.type, getattr(field.type, "__origin__", None))
        assert "OpsClient" not in str(field.type)
    for name, field in m.TriggerPolicy.model_fields.items():
        assert "OpsClient" not in str(field.annotation), name
    assert list(inspect.signature(make_trigger).parameters) == ["policy"]


def _allowance() -> m.Allowance:
    return m.Allowance(
        run_id=RUN, node="trigger", remaining_tokens=0, remaining_cost_usd=Decimal(0)
    )
