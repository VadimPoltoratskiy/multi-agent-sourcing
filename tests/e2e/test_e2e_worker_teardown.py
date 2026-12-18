"""Regression: the worker runtime closes its feeds-mcp child in the task that opened it.

`relay schedule --once` runs each due source in `ensure_future`; before the feeds child was
spawned in `provide()`, teardown failed with "cancel scope in a different task" (exit 1).
"""

import pytest

from relay_sourcing.adapters.fakes import FakeChat

from .conftest import E2E, seg

pytestmark = pytest.mark.integration


def test_schedule_once_and_run_exit_zero_with_a_real_feeds_child(e2e: E2E) -> None:
    e2e.write_registry(["feed:demo-deals"])
    chat = e2e.use_chat(FakeChat())
    chat.script_fn = seg.scripted_scout(1, compromised=True)
    assert e2e.schedule_once() == 0  # sources fire in separate tasks, teardown in the main one
    assert e2e.sql("SELECT count(*) FROM runs WHERE source = 'feed:demo-deals'")[0][0] >= 1
    e2e.set_now("2026-12-17T10:00:00.000000Z")
    assert e2e.run_source("feed:demo-deals") == 0
