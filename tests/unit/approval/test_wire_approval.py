"""P04-T5: `wire_approval.provide` (CROSS-PLAN P16/P17/P24 composition contracts)."""

from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.postgres.approval import PostgresDecisionStore
from relay_sourcing.bootstrap import common, wire_approval
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings
from relay_sourcing.domain.approval import BuyersFileError

from ._support import NOW, ROOT, make_opportunity


async def context(
    settings_factory: Callable[..., Any],
    *,
    mode: common.Mode = "demo",
    pools: Mapping[str, Any] | None = None,
    spawn: Any = None,
    **policy_overrides: Any,
) -> common.WireContext:
    policy = settings_factory(PolicySettings, **policy_overrides)
    sources, categories = common.load_registry(policy)
    backing = fakes.InMemoryBacking()

    async def no_spawn(kind: str, extra: Mapping[str, str]) -> Any:
        raise AssertionError("fake mode never spawns")

    settings_cls = SlackSettings if mode == "decider" else WorkerSettings
    return common.WireContext(
        mode=mode,
        settings=settings_factory(settings_cls),
        policy=policy,
        now=lambda: NOW,
        seed=policy.seed,
        sources=sources,
        categories=categories,
        chat=fakes.FakeChat(),
        offers=fakes.InMemoryOfferStore(backing),
        backing=backing,
        stack=AsyncExitStack(),
        pools=pools,
        spawn=spawn or no_spawn,
    )


async def test_s04_ac28_demo_echo_prints_card(
    settings_factory: Callable[..., Any], capsys: pytest.CaptureFixture[str]
) -> None:
    ctx = await context(settings_factory, slack_mode="console")
    wiring = await wire_approval.provide(ctx)
    opp = make_opportunity(1)
    first = await wiring.approval.ops.post_approval_card(opp)
    printed = capsys.readouterr().out
    assert first.reused is False and "APPROVAL CARD" in printed and opp.offer.title in printed
    assert "Actions: Approve | Edit quantity | Reject" in printed
    again = await wiring.approval.ops.post_approval_card(opp)
    assert again.reused is True and capsys.readouterr().out == ""  # nothing on a reused post
    # A recorded approval then a confirmation prints the final state once.
    from ._support import record_decision

    assert ctx.backing is not None
    await record_decision(
        ctx.backing, opp.offer.offer_id, "approve", buyer="system:demo", via="demo"
    )
    await wiring.approval.ops.create_draft_po(opp.offer.offer_id)
    await wiring.approval.ops.post_confirmation(opp.offer.offer_id)
    final = capsys.readouterr().out
    assert "CARD UPDATED (approved)" in final and "Draft PO `DPO-" in final
    await wiring.approval.ops.post_confirmation(opp.offer.offer_id)
    assert capsys.readouterr().out == ""
    assert wiring.approval.ops.calls[0] == ("post_approval_card", opp.offer.offer_id)  # type: ignore[attr-defined]


async def test_s04_ac28_demo_echo_silent_outside_console(
    settings_factory: Callable[..., Any], capsys: pytest.CaptureFixture[str]
) -> None:
    ctx = await context(settings_factory, slack_mode="socket")
    wiring = await wire_approval.provide(ctx)
    await wiring.approval.ops.post_approval_card(make_opportunity(1))
    assert capsys.readouterr().out == ""


async def test_s04_ac8_wire_approval_buyers_only_in_decider_mode(
    settings_factory: Callable[..., Any], tmp_path: Path
) -> None:
    buyers = tmp_path / "buyers.yaml"
    buyers.write_text(
        "buyers:\n  - buyer_id: b-tmp\n    slack: {team_id: T1, user_id: U1}\n"
        "    categories: [phones]\n    max_po: '10.00'\n",
        encoding="utf-8",
    )
    ctx = await context(settings_factory, mode="decider", buyers_file=buyers)
    wiring = await wire_approval.provide(ctx)
    assert [b.buyer_id for b in wiring.decision_path.buyers.buyers] == ["b-tmp"]  # type: ignore[attr-defined]
    for mode in ("worker", "demo"):
        other = await wire_approval.provide(await context(settings_factory, mode=mode))  # type: ignore[arg-type]
        assert other.decision_path.buyers.buyers == ()  # type: ignore[attr-defined]
    buyers.write_text(
        "buyers:\n  - buyer_id: system:expiry\n    max_po: '1.00'\n", encoding="utf-8"
    )
    with pytest.raises(BuyersFileError) as caught:
        await wire_approval.provide(
            await context(settings_factory, mode="decider", buyers_file=buyers)
        )
    assert caught.value.entry == "system:expiry"
    shipped = await context(
        settings_factory, mode="decider", buyers_file=ROOT / "config" / "buyers.yaml"
    )
    assert len((await wire_approval.provide(shipped)).decision_path.buyers.buyers) == 2  # type: ignore[attr-defined]


async def test_s04_ac8_wire_approval_policy_and_pools(
    settings_factory: Callable[..., Any],
) -> None:
    class Session:
        async def call_tool(self, name: str, arguments: Any = None) -> Any:
            raise AssertionError("not called by the wiring")

    spawned: list[tuple[str, dict[str, str]]] = []

    async def spawn(kind: str, extra: Mapping[str, str]) -> Any:
        spawned.append((kind, dict(extra)))
        return Session()

    app, decider, checkpoint = object(), object(), object()
    wiring = await wire_approval.provide(
        await context(
            settings_factory,
            mode="decider",
            pools={"app": app, "checkpoint": checkpoint},
            spawn=spawn,
            buyers_file=ROOT / "config" / "buyers.yaml",
        )
    )
    assert spawned == [("ops", {})]
    assert isinstance(wiring.approval.ops, McpOpsClient)
    assert isinstance(wiring.decisions, PostgresDecisionStore)
    assert wiring.decisions._pool is app  # type: ignore[attr-defined]
    assert wiring.approval.decisions is wiring.decisions
    demo = await wire_approval.provide(
        await context(
            settings_factory,
            mode="demo",
            pools={"app": app, "checkpoint": checkpoint, "decider": decider},
            spawn=spawn,
        )
    )
    assert demo.decisions._pool is decider  # type: ignore[attr-defined]
    assert spawned == [("ops", {}), ("ops", {})]
    assert common.ApprovalWiring and common.Runtime
