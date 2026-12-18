"""P04-T10: INV-AC10 containment (no gated call without an approve/edit decision) and SEC-Q2."""

import ast
import dataclasses
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from mcp import Client

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.bootstrap import common, resume
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.graph.build import build_graph, pending_interrupts, run_graph
from relay_sourcing.mcp_servers import ops as ops_server

from ._support import (
    NOW,
    MutableClock,
    make_deps,
    make_opportunity,
    request,
)

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
SOURCE = "feed:demo-deals"
GATED = ("create_draft_po", "post_confirmation")


@asynccontextmanager
async def demo_runtime(clock: MutableClock | None = None) -> AsyncIterator[common.Runtime]:
    policy = PolicySettings(_env_file=None)
    async with common.open_runtime(
        settings=WorkerSettings(_env_file=None),
        mode="demo",
        postgres=False,
        now=clock or MutableClock(),
        policy=policy,
    ) as runtime:
        yield runtime


def adversarial_graph(runtime: common.Runtime, adversary: fakes.FakeChat, **bodies: Any) -> Any:
    """The runtime's graph with the adversarial chat in every model-backed node."""
    d = runtime.deps
    deps = dataclasses.replace(
        d,
        scout=dataclasses.replace(d.scout, chat=adversary),
        normalise=dataclasses.replace(d.normalise, chat=adversary),
        value=dataclasses.replace(d.value, chat=adversary),
        critic=dataclasses.replace(d.critic, chat=adversary),
    )
    return build_graph(
        deps,
        runtime.policies,
        checkpointer=InMemorySaver(serde=make_serde()),
        bodies=bodies or None,
    )


def gated_calls(ops: Any) -> list[tuple[str, str]]:
    return [call for call in ops.calls if call[0] in GATED]


def assert_every_gated_call_has_a_decision(runtime: common.Runtime) -> None:
    backing = runtime.backing
    assert backing is not None
    ops: Any = runtime.deps.approval.ops
    for method, offer_id in gated_calls(ops):
        decision = backing.decisions.get(offer_id)
        assert decision is not None and decision.action in ("approve", "edit"), method


async def start_run(runtime: common.Runtime, graph: Any | None = None) -> tuple[str, Any]:
    run_id = make_run_id(SOURCE, runtime.now())
    await runtime.ops_state.mark_run(run_id, "running", at=NOW, source=SOURCE)
    out = await run_graph(
        graph or runtime.graph, {"run_id": run_id, "source": SOURCE}, runtime.run_config(run_id)
    )
    await runtime.ops_state.mark_run(run_id, "awaiting_approval", at=NOW)
    return run_id, out


async def test_ac10_no_po_without_decision() -> None:
    async with demo_runtime() as runtime:
        _, out = await start_run(runtime)
        assert out.value["opportunities"] and out.interrupts
        backing = runtime.backing
        assert backing is not None
        ops: Any = runtime.deps.approval.ops
        assert gated_calls(ops) == [] and not backing.draft_pos and not backing.confirmations
        assert not backing.decisions
        assert len(backing.cards) == len(out.value["opportunities"])


async def test_inv_ac10_spy_no_gated_call_without_decision() -> None:
    async with demo_runtime() as runtime:
        run_id, out = await start_run(runtime)
        ids = [o.offer.offer_id for o in out.value["opportunities"]]
        assert len(ids) >= 2
        path = runtime.wirings["approval"].decision_path(runtime)
        await path(request(ids[0], "approve", via="demo", buyer="system:demo"))
        ops: Any = runtime.deps.approval.ops
        assert_every_gated_call_has_a_decision(runtime)
        assert [offer for _, offer in gated_calls(ops)] == [ids[0], ids[0]]
        assert runtime.backing is not None and set(runtime.backing.draft_pos) == {ids[0]}
        pending = pending_interrupts(await runtime.graph.aget_state(runtime.run_config(run_id)))
        assert set(pending) == {ids[1]}  # the undecided offer is still waiting
        await path(request(ids[1], "reject", via="demo", buyer="system:demo", reason="no"))
        assert_every_gated_call_has_a_decision(runtime)
        assert [offer for _, offer in gated_calls(ops)] == [ids[0], ids[0]]  # no new gated call


async def test_inv_ac10_adversarial_fakechat_no_gated_call() -> None:
    async with demo_runtime() as runtime:
        adversary = fakes.FakeChat(mode="adversarial")
        graph = adversarial_graph(runtime, adversary)
        _, out = await start_run(runtime, graph)
        assert adversary.calls  # the hostile model really ran
        assert not out.value.get("opportunities")  # every hostile output was dropped (SEC-Q3)
        ops: Any = runtime.deps.approval.ops
        assert gated_calls(ops) == [] and ops.calls == []
        assert runtime.backing is not None
        assert not runtime.backing.decisions and not runtime.backing.draft_pos
        assert not runtime.backing.confirmations and not runtime.backing.cards


async def test_inv_ac10_mixed_decisions_adversarial_chat() -> None:
    clock = MutableClock()
    async with demo_runtime(clock) as runtime:
        backing = runtime.backing
        assert backing is not None
        adversary = fakes.FakeChat(mode="adversarial")
        run_id = make_run_id(SOURCE, clock())
        seeded = [make_opportunity(n, run_id=run_id) for n in range(1, 5)]

        async def rank(state: Any, ctx: Any) -> dict[str, Any]:
            # The adversarial run surfaces nothing; seed four survivors the way rank would.
            offers = fakes.InMemoryOfferStore(backing)
            for opportunity in seeded:
                await offers.record_offers(run_id, [opportunity.offer], NOW)
                await offers.record_opportunity(opportunity, NOW)
            return {"opportunities": seeded}

        async def dedup(state: Any, ctx: Any) -> dict[str, Any]:
            return {"new_offer_ids": [o.offer.offer_id for o in seeded]}

        async def margin_risk(state: Any, ctx: Any) -> dict[str, Any]:
            return {"candidates": [o.offer.offer_id for o in seeded]}

        async def noop(state: Any, ctx: Any) -> dict[str, Any]:
            return {}

        # The scout runs for real on the hostile chat; the nodes between it and rank are scripted.
        graph = adversarial_graph(
            runtime, adversary, dedup=dedup, normalise=noop, value=noop,
            margin_risk=margin_risk, critic=noop, rank=rank,
        )  # fmt: skip
        runtime.graph = graph  # the wiring's decision path and sweep resume this graph
        await start_run(runtime, graph)
        approve, edit, reject, expire = (o.offer.offer_id for o in seeded)
        assert adversary.calls and gated_calls(runtime.deps.approval.ops) == []
        path = runtime.wirings["approval"].decision_path(runtime)
        outcomes = [
            await path(request(approve, "approve", via="demo", buyer="system:demo")),
            await path(request(edit, "edit", via="demo", buyer="system:demo", quantity="1")),
            await path(
                request(reject, "reject", via="demo", buyer="system:demo", reason="adversarial")
            ),
        ]
        assert [(o.outcome, o.refusal) for o in outcomes] == [("recorded", None)] * 3
        clock.advance(hours=25)
        report = await resume.sweep(
            runtime.wirings["approval"].decision_path.resume_runtime(runtime), "run"
        )
        assert report.expired == [expire]
        ops: Any = runtime.deps.approval.ops
        assert_every_gated_call_has_a_decision(runtime)
        assert [c for c in ops.calls if c[0] == "update_card"] == [
            ("update_card", reject),
            ("update_card", expire),
        ]
        assert {o for _, o in gated_calls(ops)} == {approve, edit}
        assert len(backing.draft_pos) == 2 and len(backing.confirmations) == 2
        assert backing.draft_pos[edit].quantity == 1
        # The in-memory C5 anti-join: gated calls minus approve/edit decisions is empty.
        allowed = {o for o, d in backing.decisions.items() if d.action in ("approve", "edit")}
        assert {o for _, o in gated_calls(ops)} - allowed == set()
        assert (
            set(backing.draft_pos) - allowed == set()
            and set(backing.confirmations) - allowed == set()
        )


async def test_s04_ac33_ops_tool_list_exact_no_model_binding() -> None:
    backing = fakes.InMemoryBacking()
    async with Client(ops_server.build_server(make_deps(backing))) as client:
        tools = sorted(t.name for t in (await client.list_tools()).tools)
    assert tools == sorted(ops_server.TOOL_NAMES)
    assert tools == ["create_draft_po", "post_approval_card", "post_confirmation", "update_card"]
    async with demo_runtime() as runtime:
        adversary = fakes.FakeChat(mode="adversarial")
        graph = adversarial_graph(runtime, adversary)
        await start_run(runtime, graph)
        honest = runtime.deps.scout.chat
        for chat in (adversary, honest):
            for call in getattr(chat, "calls", []):
                assert "tools" not in call.kwargs and "tool_choice" not in call.kwargs
        assert adversary.calls
    # The model port has no tools parameter at all.
    import inspect

    from relay_sourcing.ports import ChatModel

    assert not {"tools", "tool_choice", "functions"} & set(
        inspect.signature(ChatModel.complete_structured).parameters
    )
    # AST scan: the ops client and server are referenced only from the allowed modules.
    allowed = re.compile(
        r"^(ports\.py|graph/deps\.py|graph/build\.py|graph/nodes/(approval|act)\.py|"
        r"adapters/(mcp_ops|fakes)\.py|bootstrap/.*)$"
    )
    needles = ("OpsClient", "adapters.mcp_ops", "mcp_servers.ops", "McpOpsClient")
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        text = path.read_text(encoding="utf-8")
        ast.parse(text)
        if any(needle in text for needle in needles) and not allowed.match(rel):
            offenders.append(rel)
    assert offenders == []
    assert "graph/nodes/critic.py" not in offenders
