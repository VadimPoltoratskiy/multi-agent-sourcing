"""Fixtures for the decision tests; builders live in `_builders.py`."""

from collections.abc import Callable
from contextlib import AsyncExitStack
from datetime import datetime
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import common
from relay_sourcing.config import PolicySettings, WorkerSettings
from relay_sourcing.domain import models as m

from ._builders import REPO_ROOT


class SpyDecisions(fakes.InMemoryDecisionStore):
    """The decision-store fake plus a call log of `committed_spend` (a spy, not a new fake)."""

    def __init__(self, backing: fakes.InMemoryBacking) -> None:
        super().__init__(backing)
        self.committed_calls: list[tuple[str, str]] = []

    async def committed_spend(self, category: m.Category, period: str) -> m.CommittedSpend:
        self.committed_calls.append((category, period))
        return await super().committed_spend(category, period)


@pytest.fixture
def decisions(backing: fakes.InMemoryBacking) -> SpyDecisions:
    return SpyDecisions(backing)


@pytest.fixture
def decision_policy(settings_factory: Callable[..., Any]) -> PolicySettings:
    """PolicySettings pointing at the shipped files by absolute path."""
    result: PolicySettings = settings_factory(
        PolicySettings,
        fee_table_file=REPO_ROOT / "config" / "fees.yaml",
        risk_file=REPO_ROOT / "config" / "risk.yaml",
        sources_file=REPO_ROOT / "config" / "sources.yaml",
        categories_file=REPO_ROOT / "config" / "categories.yaml",
    )
    return result


@pytest.fixture
def wire_context(
    decision_policy: PolicySettings,
    settings_factory: Callable[..., Any],
    backing: fakes.InMemoryBacking,
    now: datetime,
) -> Callable[..., common.WireContext]:
    def build(
        policy: PolicySettings | None = None, settings: Any = None, mode: Any = "worker"
    ) -> common.WireContext:
        policy = policy or decision_policy
        sources, categories = common.load_registry(policy)

        async def spawn(kind: Any, extra: Any) -> Any:
            raise AssertionError("wire_decision never spawns")

        return common.WireContext(
            mode=mode,
            settings=settings or settings_factory(WorkerSettings),
            policy=policy,
            now=fakes.fixed_clock(now),
            seed=policy.seed,
            sources=sources,
            categories=categories,
            chat=fakes.FakeChat(),
            offers=fakes.InMemoryOfferStore(backing),
            backing=backing,
            stack=AsyncExitStack(),
            pools=None,
            spawn=spawn,
        )

    return build
