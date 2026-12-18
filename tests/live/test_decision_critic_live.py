"""S03-AC-16 (live, user request only): the real frontier critic on the planted offers.

Run only on explicit request: `uv run pytest -q -m live tests/live/test_decision_critic_live.py`.
Not part of any phase gate. Cost is capped at 0.50 USD by the node allowance.
"""

import importlib.util
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.bootstrap.common import build_chat
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph.deps import CriticDeps
from relay_sourcing.graph.nodes.critic import make_critic
from relay_sourcing.graph.state import NodeContext

pytestmark = pytest.mark.live

DECISION_TESTS = Path(__file__).resolve().parents[1] / "unit" / "decision"


def _builders() -> Any:
    spec = importlib.util.spec_from_file_location(
        "decision_builders_live", DECISION_TESTS / "_builders.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_s03_ac16_live_planted_flags(
    live_worker_settings: WorkerSettings, live_policy: PolicySettings, record_property: Any
) -> None:
    builders = _builders()
    chat = build_chat(
        live_worker_settings, live_policy.model_copy(update={"model_provider": "litellm"})
    )
    policy = m.CriticPolicy(
        max_attempts=live_policy.critic_max_attempts, max_tokens=live_policy.critic_max_tokens
    )
    pairs = builders.planted_items()
    state = builders.make_state([item for _record, item in pairs])
    state["candidates"] = [item.offer.offer_id for _record, item in pairs]
    allowance = m.Allowance(
        run_id=builders.RUN,
        node="critic",
        remaining_tokens=200_000,
        remaining_cost_usd=Decimal("0.50"),
    )
    ctx = NodeContext(
        run_id=builders.RUN,
        source=builders.SOURCE,
        node="critic",
        attempt=1,
        allowance=allowance,
        now=datetime.now(UTC),
    )
    update = await make_critic(CriticDeps(chat=chat), policy)(state, ctx)
    # SPEC-03 S03-AC-16 (live): every planted offer carries its flag with verbatim evidence
    # (`build_critic_verdict` drops any flag whose quote is not verbatim) and the control
    # carries none. Extra flags on planted offers are reported, not gating.
    failures: list[str] = []
    for record, item in pairs:
        verdict = update["verdicts"][item.offer.offer_id]
        flags = {f.flag for f in verdict.flags}
        extra = sorted(flags - ({record["flag"]} if record["flag"] else set()))
        print(f"{record['id']}: status={verdict.status} flags={sorted(flags)} extra={extra}")
        record_property(f"critic_extra_{record['id']}", ",".join(extra))
        planted_ok = not flags if record["flag"] is None else record["flag"] in flags
        if verdict.status != "ok" or not planted_ok:
            failures.append(record["id"])
    assert not failures, f"planted flags not reproduced: {failures}"
