"""S00-AC-11 (pyproject, compose) and S00-AC-1 (stub modules): toolchain and package skeleton."""

import importlib
import inspect
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN_DIRECT = {"httpx", "langchain-mcp-adapters", "fastmcp", "alembic", "pandas"}
_PIN = re.compile(r"^([A-Za-z0-9_.-]+)(\[[A-Za-z0-9_,.-]+\])?==[0-9][A-Za-z0-9_.+!-]*$")


def _pyproject() -> dict[str, object]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _requirements() -> list[str]:
    data = _pyproject()
    project = data["project"]
    dev = data["dependency-groups"]["dev"]  # type: ignore[index]
    return list(project["dependencies"]) + list(dev)  # type: ignore[index]


def test_s00_ac11_pyproject_direct_deps() -> None:
    requirements = _requirements()
    assert requirements
    for requirement in requirements:
        assert _PIN.match(requirement), requirement
        name = _PIN.match(requirement).group(1).lower()  # type: ignore[union-attr]
        assert name not in FORBIDDEN_DIRECT
    names = {_PIN.match(r).group(1).lower() for r in requirements}  # type: ignore[union-attr]
    assert "httpx" not in names
    litellm = [r for r in requirements if r.lower().startswith("litellm")]
    assert litellm == ["litellm==1.114.0"]
    assert not any("[" in r for r in litellm)
    assert _pyproject()["project"]["requires-python"] == ">=3.13,<3.14"  # type: ignore[index]


_DIGEST_IMAGE = re.compile(r"^[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")


def test_s00_ac11_compose_image_pinned_by_digest() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        assert _DIGEST_IMAGE.match(service["image"]), name
    image = compose["services"]["postgres"]["image"]
    assert image.startswith("pgvector/pgvector:1.0.0-pg17@sha256:")
    assert "<digest>" not in image


STUB_MODULES = {
    "relay_sourcing.graph.guard": "wrap",
    "relay_sourcing.graph.nodes.trigger": "make_trigger",
    "relay_sourcing.graph.nodes.scout": "make_scout",
    "relay_sourcing.graph.nodes.dedup": "make_dedup",
    "relay_sourcing.graph.nodes.normalise": "make_normalise",
    "relay_sourcing.graph.nodes.value": "make_value",
    "relay_sourcing.graph.nodes.margin_risk": "make_margin_risk",
    "relay_sourcing.graph.nodes.critic": "make_critic",
    "relay_sourcing.graph.nodes.rank": "make_rank",
    "relay_sourcing.graph.nodes.approval": "make_approval",
    "relay_sourcing.graph.nodes.act": "act_on_decision",
    "relay_sourcing.graph.nodes.learn": "make_learn",
    "relay_sourcing.mcp_servers.feeds": "build_server",
    "relay_sourcing.mcp_servers.valuation": "build_server",
    "relay_sourcing.mcp_servers.ops": "build_server",
    "relay_sourcing.adapters.mcp_ops": "McpOpsClient",
    "relay_sourcing.bootstrap.wire_scout": "provide",
    "relay_sourcing.bootstrap.wire_valuation": "provide",
    "relay_sourcing.bootstrap.wire_decision": "provide",
    "relay_sourcing.bootstrap.wire_approval": "provide",
    "relay_sourcing.bootstrap.wire_ops": "provide",
    "relay_sourcing.bootstrap.wire_learn": "provide",
}
PARAMS = {
    "wrap": ["node", "body", "deps", "policy"],
    "make_trigger": ["policy"],
    "make_scout": ["deps", "policy"],
    "make_dedup": ["deps"],
    "make_normalise": ["deps", "policy"],
    "make_value": ["deps", "policy"],
    "make_margin_risk": ["deps", "policy"],
    "make_critic": ["deps", "policy"],
    "make_rank": ["deps", "policy"],
    "make_approval": ["deps"],
    "make_learn": ["deps"],
    "act_on_decision": ["deps", "decision", "opportunity", "now"],
    "build_server": ["deps"],
}


@pytest.mark.whole_tree
@pytest.mark.parametrize("module_name", sorted(STUB_MODULES))
def test_s00_ac1_stub_modules_exist(module_name: str) -> None:
    module = importlib.import_module(module_name)
    name = STUB_MODULES[module_name]
    assert hasattr(module, name)
    if name in PARAMS:
        assert list(inspect.signature(getattr(module, name)).parameters) == PARAMS[name]
    if module_name.startswith("relay_sourcing.mcp_servers") and getattr(module, "P00_STUB", False):
        assert module.main() == 4  # a stub exits 4 until its owner phase lands
    if module_name.startswith("relay_sourcing.bootstrap.wire_"):
        parameters = inspect.signature(module.provide).parameters
        assert next(iter(parameters)) == "ctx"
