"""Fixtures for the ops tests: the scripted-graph harness factory (PLAN-SPEC-05, wave 1)."""

from collections.abc import Callable
from typing import Any

import pytest

from ._support import Harness, build_harness


@pytest.fixture
def ops_graph() -> Callable[..., Harness]:
    """`ops_graph(script=..., guard=..., policy_values=..., clock=...)` -> `Harness`."""

    def make(**kwargs: Any) -> Harness:
        return build_harness(**kwargs)

    return make
