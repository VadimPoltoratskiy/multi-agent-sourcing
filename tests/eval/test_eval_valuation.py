"""S06-AC-21 over the full seeded sold history with the P00 fakes (marker `eval`, minutes).

The definition, the metric parameters and the tolerance are frozen (P8): a failing gate here is a
finding about the fake error profiles, never something to tune.
"""

import dataclasses
from contextlib import AsyncExitStack
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from relay_sourcing.bootstrap import eval as ev
from relay_sourcing.domain import models as m
from relay_sourcing.ml import eval_valuation as evv

from .conftest import ROOT, build_deps, sp


async def test_s06_ac21_valuation_full_holdout(tmp_path: Path) -> None:
    raw = (ROOT / "eval" / "valuation" / "holdout-v1.json").read_bytes()
    deps, backing = build_deps(tmp_path, raw)
    deps = dataclasses.replace(
        deps, values=dataclasses.replace(deps.values, max_cost_usd=Decimal("100.00"))
    )
    definition, definition_hash = evv.load_definition(raw, deps.categories)
    rows = ev.generated_history(definition)
    assert len(rows) == 20000
    async with AsyncExitStack() as stack:
        deps = dataclasses.replace(
            deps, ports=ev.pipeline_ports(deps.policy, deps.chat, definition, stack)
        )
        await ev.prepare_in_memory(deps, backing, rows)
        window = m.Window(start=sp.NOW - timedelta(days=30), end=sp.NOW)
        result = await ev.run_valuation_section(deps, window, ev.EvalBudget(Decimal("100.00")))
    assert result.holdout is not None and result.definition_hash == definition_hash
    active = result.active
    assert active is not None and active.stacker_version != m.V0_EQUAL
    assert len(result.holdout.categories) == 14 and result.holdout.overall.n > 1000
    for category in (*result.holdout.categories.values(), result.holdout.overall):
        assert set(category.models) == {"specialist", "rag", "classical", "stacker"}
    gate = result.holdout.overall.gate
    assert gate is not None and gate.passed and result.holdout.gate_passed
