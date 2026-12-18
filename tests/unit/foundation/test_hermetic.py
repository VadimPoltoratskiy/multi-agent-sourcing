"""S00-AC-8: the hermetic conftest (TEST-01)."""

import asyncio
import fnmatch
import os
import socket

import pytest
from pytest_socket import SocketBlockedError


def test_s00_ac8_tcp_connect_raises() -> None:
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("127.0.0.1", 9))


async def test_s00_ac8_unix_socketpair_allowed() -> None:
    await asyncio.sleep(0)
    left, right = socket.socketpair()
    left.close()
    right.close()


def test_s00_ac8_keys_absent() -> None:
    patterns = (
        "OPENAI_*",
        "ANTHROPIC_*",
        "SLACK_*",
        "LANGSMITH_*",
        "LANGCHAIN_*",
        "OTEL_*",
        "RELAY_*_API_KEY",
        "RELAY_*_TOKEN",
        "RELAY_*_SECRET",
        "RELAY_*DATABASE_URL",
        "RELAY_FACTORY_*",
    )
    leaked = [n for n in os.environ if any(fnmatch.fnmatchcase(n, p) for p in patterns)]
    assert leaked == []
    assert os.environ["RELAY_MODEL_PROVIDER"] == "fake"
    assert os.environ["RELAY_SPECIALIST_PROVIDER"] == "fake"
    assert os.environ["RELAY_SLACK_MODE"] == "console"
    assert os.environ["RELAY_TRACING"] == "off"
    assert os.environ["RELAY_NOW"] == "2026-12-17T09:00:00.000000Z"
    assert "SLACK_API_URL" not in os.environ
