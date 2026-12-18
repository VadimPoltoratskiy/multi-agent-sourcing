"""S00-AC-15: node deps (SEC-Q1, SEC-Q2). Imports `graph.deps` only, never a node module."""

import ast
import dataclasses
import sys
import typing
from pathlib import Path

from relay_sourcing import ports
from relay_sourcing.graph import deps

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
NODE_DEPS = [
    deps.ScoutDeps, deps.DedupDeps, deps.NormaliseDeps, deps.ValueDeps, deps.MarginRiskDeps,
    deps.CriticDeps, deps.RankDeps, deps.ApprovalDeps, deps.LearnDeps,
]  # fmt: skip
PORT_PROTOCOLS = {
    obj for name, obj in vars(ports).items() if isinstance(obj, type) and typing.is_protocol(obj)
}


def _fields(cls: type) -> dict[str, object]:
    return {f.name: f.type for f in dataclasses.fields(cls)}


def test_s00_ac15_scout_deps_exactly_feeds_and_chat() -> None:
    assert _fields(deps.ScoutDeps) == {"feeds": ports.FeedsClient, "chat": ports.ChatModel}


def test_s00_ac15_only_approval_deps_has_ops_client() -> None:
    holders = [cls.__name__ for cls in NODE_DEPS if ports.OpsClient in _fields(cls).values()]
    assert holders == ["ApprovalDeps"]
    assert _fields(deps.ApprovalDeps) == {"ops": ports.OpsClient, "decisions": ports.DecisionStore}
    assert ports.OpsClient not in _fields(deps.GuardDeps).values()


def test_s00_ac15_node_deps_hold_ports_only() -> None:
    for cls in NODE_DEPS:
        for name, annotation in _fields(cls).items():
            assert annotation in PORT_PROTOCOLS, f"{cls.__name__}.{name}"
        assert cls.__dataclass_params__.frozen  # type: ignore[attr-defined]
        assert hasattr(cls, "__slots__")


def test_s00_ac15_learn_deps_fields() -> None:
    assert _fields(deps.LearnDeps) == {"learning": ports.LearningStore}


def test_s00_ac15_graph_deps_and_policies_fields() -> None:
    assert list(_fields(deps.GraphDeps)) == [
        "scout", "dedup", "normalise", "value", "margin_risk", "critic", "rank", "approval",
        "learn", "guard",
    ]  # fmt: skip
    assert list(_fields(deps.GraphPolicies)) == [
        "trigger", "scout", "normalise", "value", "margin_risk", "critic", "rank", "guard",
    ]  # fmt: skip
    assert list(_fields(deps.GuardDeps)) == [
        "ops_state", "alerts", "telemetry", "decisions", "now", "sleep", "jitter",
    ]  # fmt: skip


def test_s00_ac15_deps_module_imports_ports_domain_only() -> None:
    tree = ast.parse((SRC / "graph" / "deps.py").read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in stdlib
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert (
                top in stdlib
                or node.module in ("relay_sourcing.ports",)
                or node.module.startswith("relay_sourcing.domain")
            ), node.module
