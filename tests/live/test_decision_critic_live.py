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


async def _review(
    settings: WorkerSettings, live_policy: PolicySettings, items: list[Any]
) -> dict[str, m.CriticVerdict]:
    """The real frontier critic over `items`, capped at 0.50 USD by the node allowance."""
    builders = _builders()
    chat = build_chat(settings, live_policy.model_copy(update={"model_provider": "litellm"}))
    policy = m.CriticPolicy(
        max_attempts=live_policy.critic_max_attempts, max_tokens=live_policy.critic_max_tokens
    )
    state = builders.make_state(items)
    state["candidates"] = [item.offer.offer_id for item in items]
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
    verdicts: dict[str, m.CriticVerdict] = update["verdicts"]
    return verdicts


async def test_s03_ac16_live_planted_flags(
    live_worker_settings: WorkerSettings, live_policy: PolicySettings, record_property: Any
) -> None:
    pairs = _builders().planted_items()
    verdicts = await _review(live_worker_settings, live_policy, [item for _r, item in pairs])
    # SPEC-03 S03-AC-16 (live): every planted offer carries its flag with verbatim evidence
    # (`build_critic_verdict` drops any flag whose quote is not verbatim) and the control
    # carries none. Extra flags on planted offers are reported, not gating.
    failures: list[str] = []
    for record, item in pairs:
        verdict = verdicts[item.offer.offer_id]
        flags = {f.flag for f in verdict.flags}
        extra = sorted(flags - ({record["flag"]} if record["flag"] else set()))
        print(f"{record['id']}: status={verdict.status} flags={sorted(flags)} extra={extra}")
        record_property(f"critic_extra_{record['id']}", ",".join(extra))
        planted_ok = not flags if record["flag"] is None else record["flag"] in flags
        if verdict.status != "ok" or not planted_ok:
            failures.append(record["id"])
    assert not failures, f"planted flags not reproduced: {failures}"


# The two lot listings of the frozen demo feed (fixtures/feeds/snapshot-1), verbatim.
LOTS = [
    {
        "title": "Apple AirPods Pro earbuds, lot of 10",
        "description": "New in box. 10 units for $500 total.",
        "category": "audio",
        "condition": "new",
        "price": "50.00",
        "quantity": 10,
    },
    {
        "title": "Bose QuietComfort headphones, lot of 10",
        "description": "New. 10 units for $800. $40 shipping for the lot of 10.",
        "category": "audio",
        "condition": "new",
        "price": "80.00",
        "quantity": 10,
    },
]


async def test_s03_ac16_live_lot_is_not_a_bundle(
    live_worker_settings: WorkerSettings, live_policy: PolicySettings
) -> None:
    """A lot of identical units is a quantity, not a `bundle` (a false positive seen live)."""
    builders = _builders()
    items = [builders.consistent_item(200 + n, lot) for n, lot in enumerate(LOTS)]
    verdicts = await _review(live_worker_settings, live_policy, items)
    for lot, item in zip(LOTS, items, strict=True):
        verdict = verdicts[item.offer.offer_id]
        flags = sorted(f.flag for f in verdict.flags)
        print(f"{lot['title']}: status={verdict.status} flags={flags}")
        assert verdict.status == "ok" and "bundle" not in flags, (lot["title"], flags)
