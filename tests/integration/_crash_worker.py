"""Crash worker for S00-AC-4: runs the stub graph on Postgres and dies inside `value`.

Usage: python _crash_worker.py <database-url> <run-id> <counter-file>

The fake `PriceSpecialist` calls `os._exit(137)` on its first call, so the process disappears
mid-graph exactly like a killed worker. Each guarded node execution appends its name to the
counter file before the body runs (the same wrapper the parent test installs).
"""

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.postgres.checkpointer import open_checkpointer_pool
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain import models as m
from relay_sourcing.graph import guard
from relay_sourcing.graph.build import build_graph, run_config, run_graph


class CrashingSpecialist(fakes.FakeSpecialist):
    async def price(self, offer: m.NormalisedOffer, allowance: m.Allowance) -> m.SpecialistEstimate:
        os._exit(137)


def install_counter(path: Path) -> None:
    original = guard.wrap

    def counting(node: Any, body: Any, deps: Any, policy: Any) -> Any:
        wrapped = original(node, body, deps, policy)

        async def run(state: Any) -> Any:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{node}\n")
                handle.flush()
                os.fsync(handle.fileno())
            return await wrapped(state)

        return run

    guard.wrap = counting  # type: ignore[assignment]


async def main(url: str, run_id: str, counter: Path) -> None:
    install_counter(counter)
    policy = PolicySettings(_env_file=None)
    async with open_checkpointer_pool(url) as (saver, _pool):
        app_pool = await open_pool(url, name="crash-worker")
        try:
            deps = fake_graph_deps(
                policy=policy, offers=PostgresOfferStore(app_pool), specialist=CrashingSpecialist()
            )
            graph = build_graph(deps, fake_graph_policies(policy), checkpointer=saver)
            await run_graph(
                graph,
                {"run_id": run_id, "source": "feed:demo-deals"},
                run_config(run_id, recursion_limit=60),
            )
        finally:
            await app_pool.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], Path(sys.argv[3])))
