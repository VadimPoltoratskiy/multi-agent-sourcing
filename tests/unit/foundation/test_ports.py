"""S00-AC-15 (ports) and S00-AC-17 (fakes satisfy ports)."""

import ast
import inspect
import sys
import typing
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from relay_sourcing import ports
from relay_sourcing.adapters import fakes
from relay_sourcing.domain.models import DecisionOutcome, DecisionRequest

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"


def test_s00_ac15_chat_port_has_no_tools_parameter() -> None:
    parameters = inspect.signature(ports.ChatModel.complete_structured).parameters
    assert list(parameters) == [
        "self",
        "schema",
        "system",
        "content",
        "model_role",
        "allowance",
        "max_tokens",
    ]
    for forbidden in ("tools", "tool_choice", "functions"):
        assert forbidden not in parameters


def test_s00_ac15_ports_import_domain_only() -> None:
    tree = ast.parse((SRC / "ports.py").read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops = {a.name.split(".")[0] for a in node.names}
            assert tops <= stdlib
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert top in stdlib or node.module.startswith("relay_sourcing.domain"), node.module


@pytest.mark.whole_tree
def test_s00_ac15_decision_path_is_ports_alias() -> None:
    assert ports.DecisionPath == Callable[[DecisionRequest], Awaitable[DecisionOutcome]]
    defining = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                targets = [node.target.id]
            elif isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.TypeAlias)):
                name = node.name.id if isinstance(node, ast.TypeAlias) else node.name  # type: ignore[union-attr]
                targets = [name]  # type: ignore[list-item]
            if "DecisionPath" in targets:
                defining.append(path.name)
    assert defining == ["ports.py"]


FAKE_FOR_PORT = [
    (fakes.FakeChat(), ports.ChatModel),
    (fakes.HashingEmbedder(), ports.Embedder),
    (fakes.FakeSpecialist(), ports.PriceSpecialist),
    (fakes.FakeClassicalPricer(), ports.ClassicalPricer),
    (fakes.FakeFeedsClient(), ports.FeedsClient),
    (fakes.RecordingAlerts(), ports.Alerts),
    (fakes.RecordingTelemetry(), ports.Telemetry),
]


def _backed_fakes() -> list[tuple[object, type]]:
    backing = fakes.InMemoryBacking()
    now = fakes.fixed_clock(
        __import__("datetime").datetime(2026, 12, 17, tzinfo=__import__("datetime").UTC)
    )
    return [
        (fakes.InMemoryComparables(backing), ports.Comparables),
        (fakes.InMemoryStackerStore(backing), ports.StackerStore),
        (fakes.InMemorySoldHistoryStore(backing), ports.SoldHistoryStore),
        (fakes.InMemoryOfferStore(backing), ports.OfferStore),
        (fakes.InMemoryValuationStore(backing), ports.ValuationStore),
        (fakes.InMemoryDecisionStore(backing), ports.DecisionStore),
        (fakes.InMemoryLearningStore(backing), ports.LearningStore),
        (fakes.InMemoryOpsState(backing), ports.OpsState),
        (fakes.SpyOpsClient(backing, now=now), ports.OpsClient),
    ]


@pytest.mark.parametrize(
    ("fake", "port"),
    FAKE_FOR_PORT + _backed_fakes(),
    ids=lambda v: type(v).__name__ if not isinstance(v, type) else v.__name__,
)
def test_s00_ac17_fakes_satisfy_ports(fake: object, port: type) -> None:
    assert isinstance(fake, port)
    for name in typing.get_protocol_members(port):
        expected = list(inspect.signature(getattr(port, name)).parameters)
        actual = list(inspect.signature(getattr(fake, name)).parameters)
        # Bound methods drop `self`; protocol members taken from the class keep it.
        assert actual == [p for p in expected if p != "self"], f"{type(fake).__name__}.{name}"
