"""S00-AC-2 (topology, routers, guard coverage) and S00-AC-15 (acyclic graph imports)."""

import ast
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.graph import guard, state
from relay_sourcing.graph.build import pending_interrupts

from ._graph import make_graph, run
from ._helpers import RUN

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
SNAPSHOT = Path(__file__).parent / "snapshots" / "graph.mmd"
NODES = [
    "trigger", "scout", "dedup", "normalise", "value", "margin_risk", "critic", "rank",
    "approval", "learn",
]  # fmt: skip

EXPECTED_EDGES = {
    ("__start__", "trigger"),
    ("trigger", "scout"), ("trigger", "__end__"),
    ("scout", "dedup"), ("scout", "__end__"),
    ("dedup", "normalise"), ("dedup", "learn"), ("dedup", "__end__"),
    ("normalise", "value"), ("normalise", "__end__"),
    ("value", "margin_risk"), ("value", "__end__"),
    ("margin_risk", "critic"), ("margin_risk", "learn"), ("margin_risk", "__end__"),
    ("critic", "rank"), ("critic", "__end__"),
    ("rank", "approval"), ("rank", "learn"), ("rank", "__end__"),
    ("approval", "learn"), ("approval", "__end__"),
    ("learn", "__end__"),
}  # fmt: skip


@pytest.mark.whole_tree
def test_s00_ac2_topology_snapshot() -> None:
    assert make_graph().get_graph().draw_mermaid() == SNAPSHOT.read_text(encoding="utf-8")


@pytest.mark.whole_tree
def test_s00_ac2_edge_set() -> None:
    edges = {(e.source, e.target) for e in make_graph().get_graph().edges}
    assert edges == EXPECTED_EDGES


def test_s00_ac2_routers_are_pure() -> None:
    assert state.stopped({"stop_reason": "budget_cost"}) and not state.stopped({})
    assert not state.stopped({"stop_reason": None})
    assert state.no_new_offers({}) and state.no_new_offers({"new_offer_ids": []})
    assert not state.no_new_offers({"new_offer_ids": ["a"]})
    assert state.none_passed({}) and state.none_passed({"candidates": []})
    assert not state.none_passed({"candidates": ["a"]})
    assert state.empty_shortlist({}) and state.empty_shortlist({"opportunities": []})
    assert not state.empty_shortlist({"opportunities": [object()]})
    snapshot = {"candidates": []}
    state.none_passed(snapshot)
    assert snapshot == {"candidates": []}  # no mutation


@pytest.mark.whole_tree
def test_s00_ac2_no_model_output_selects_edge() -> None:
    tree = ast.parse((SRC / "graph" / "build.py").read_text(encoding="utf-8"))
    keys: set[str] = set()
    for fn in (
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("route_")
    ):
        for node in ast.walk(fn):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                keys.add(node.value)
    state_keys = set(state.SourcingState.__annotations__) | {"run_id", "source"}
    read = keys & state_keys
    # Routing keys, plus the keys that fill the `Send` payload of the approval fan-out.
    assert read <= {"opportunities", "budget", "usage", "steps", "run_id", "source"}
    for forbidden in (
        "verdicts",
        "risks",
        "decisions",
        "valuations",
        "normalised",
        "offers",
        "dropped",
    ):
        assert forbidden not in read


@pytest.mark.whole_tree
def test_s00_ac2_every_node_guarded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    original = guard.wrap

    def spy(node: Any, body: Any, deps: Any, policy: Any) -> Any:
        seen.append(node)
        return original(node, body, deps, policy)

    monkeypatch.setattr(guard, "wrap", spy)
    make_graph()
    assert sorted(seen) == sorted(NODES)


@pytest.mark.whole_tree
def test_s00_ac2_no_langgraph_retry_or_timeout_policy() -> None:
    tree = ast.parse((SRC / "graph" / "build.py").read_text(encoding="utf-8"))
    identifiers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg:
            identifiers.add(node.arg)
        elif isinstance(node, ast.alias):
            identifiers.add(node.name)
    assert not identifiers & {"RetryPolicy", "TimeoutPolicy", "retry_policy", "timeout"}
    graph = make_graph()
    for name, spec in graph.builder.nodes.items():
        assert not spec.retry_policy, name
        assert not getattr(spec, "timeout", None), name


@pytest.mark.whole_tree
async def test_s00_ac2_bodies_hook_overrides() -> None:
    calls: list[str] = []

    async def fake_value(st: Any, ctx: Any) -> dict[str, Any]:
        calls.append(ctx.node)
        return {}

    graph = make_graph(bodies={"value": fake_value})
    output = await run(graph, RUN)
    assert calls == ["value"]
    assert output.value["new_offer_ids"]  # the real upstream nodes ran
    assert not output.value.get("valuations")  # the fake replaced the real value node


@pytest.mark.whole_tree
async def test_s00_ac2_stub_graph_runs_to_interrupts() -> None:
    graph = make_graph()
    output = await run(graph, RUN)
    opportunities = output.value["opportunities"]
    assert len(opportunities) >= 2
    interrupts = output.interrupts
    assert len(interrupts) == len(opportunities)
    assert {i.value["offer_id"] for i in interrupts} == {o.offer.offer_id for o in opportunities}
    assert all(set(i.value) == {"offer_id"} for i in interrupts)
    snapshot = await graph.aget_state({"configurable": {"thread_id": RUN}})
    assert set(pending_interrupts(snapshot)) == {o.offer.offer_id for o in opportunities}
    # Nothing was bought: approval waits for a human.
    backing_pos = [o for o in opportunities if o.rank_position < 1]
    assert backing_pos == []


@pytest.mark.parametrize(
    "module",
    ["trigger", "scout", "dedup", "normalise", "value", "margin_risk", "critic", "rank",
     "approval", "act", "learn"],
)  # fmt: skip
@pytest.mark.whole_tree
def test_s00_ac2_graph_imports_acyclic_nodes(module: str) -> None:
    _import_in_subprocess(f"relay_sourcing.graph.nodes.{module}")


@pytest.mark.parametrize("module", ["guard", "build", "deps", "state"])
@pytest.mark.whole_tree
def test_s00_ac2_graph_imports_acyclic_core(module: str) -> None:
    _import_in_subprocess(f"relay_sourcing.graph.{module}")


def _import_in_subprocess(name: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", f"import {name}"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.whole_tree
def test_s00_ac2_graph_imports_acyclic() -> None:
    def graph_imports(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found: set[str] = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("relay_sourcing.graph")
            ):
                found.add(node.module)
        return found

    assert graph_imports(SRC / "graph" / "deps.py") == set()
    assert graph_imports(SRC / "graph" / "state.py") <= {"relay_sourcing.graph.state"}
    for path in (SRC / "graph" / "nodes").glob("*.py"):
        assert "relay_sourcing.graph.build" not in graph_imports(path), path.name
    assert "relay_sourcing.graph.build" not in graph_imports(SRC / "graph" / "guard.py")


_ = fakes
