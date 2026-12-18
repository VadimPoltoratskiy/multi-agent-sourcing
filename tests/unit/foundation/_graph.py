"""Graph builders for the foundation tests (underscore module: not collected)."""

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.graph.build import build_graph, run_config, run_graph
from relay_sourcing.graph.deps import GraphDeps, GraphPolicies

SOURCE = "feed:demo-deals"


def make_graph(
    *,
    deps: GraphDeps | None = None,
    policies: GraphPolicies | None = None,
    bodies: Any = None,
    saver: Any = None,
    backing: fakes.InMemoryBacking | None = None,
) -> Any:
    policy = PolicySettings(_env_file=None)
    deps = deps or fake_graph_deps(backing=backing, policy=policy)
    policies = policies or fake_graph_policies(policy)
    return build_graph(
        deps, policies, checkpointer=saver or InMemorySaver(serde=make_serde()), bodies=bodies
    )


async def run(graph: Any, run_id: str, source: str = SOURCE) -> Any:
    return await run_graph(
        graph, {"run_id": run_id, "source": source}, run_config(run_id, recursion_limit=60)
    )
