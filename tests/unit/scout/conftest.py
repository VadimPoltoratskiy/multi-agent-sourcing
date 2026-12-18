"""Fixtures for the scout tests (helpers live in `_scripted` and `scout_segment`)."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SEGMENT = Path(__file__).resolve().parent / "scout_segment.py"


@pytest.fixture(scope="session")
def scout_segment() -> ModuleType:
    """`scout_segment.py` loaded by path (the same way the integration test loads it)."""
    spec = importlib.util.spec_from_file_location("scout_segment", _SEGMENT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("scout_segment", module)
    spec.loader.exec_module(module)
    return module
