"""Fixtures for the approval tests: the helpers themselves live in `_support.py`."""

import pytest

from relay_sourcing.adapters.fakes import InMemoryBacking

from ._support import RecordingPoster, make_deps


@pytest.fixture
def poster() -> RecordingPoster:
    return RecordingPoster()


@pytest.fixture
def ops_deps(backing: InMemoryBacking, poster: RecordingPoster):  # type: ignore[no-untyped-def]
    return make_deps(backing, poster=poster)
