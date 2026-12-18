"""T3: the alerts adapter (S05-AC-26, S05-AC-27)."""

import ast
import logging
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import alerts as alerts_module
from relay_sourcing.adapters.alerts import AlertPoster, OpsAlerts, alert_text, clean_detail
from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState, fixed_clock

from ._support import SOURCE, T0

RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
DETAIL: dict[str, object] = {
    "stop_reason": "budget_cost",
    "node": "scout",
    "consumed": {"cost_usd": "1.00", "input_tokens": 190020},
    "limit": {"cost_usd": "1.00", "max_tokens": 200000},
    "blocked_offer_ids": [],
}


class Poster:
    def __init__(self, fail: bool = False) -> None:
        self.posts: list[tuple[str, str]] = []
        self.fail = fail

    async def post_text(self, channel: str, text: str) -> None:
        if self.fail:
            raise RuntimeError("slack down xoxb-secret-token")
        self.posts.append((channel, text))


def make(poster: Any = None, channel: str | None = "C-OPS") -> tuple[OpsAlerts, InMemoryBacking]:
    backing = InMemoryBacking()
    return (
        OpsAlerts(InMemoryOpsState(backing), now=fixed_clock(T0), poster=poster, channel=channel),
        backing,
    )


async def test_s05_ac27_one_alert_per_key_adapter(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    poster = Poster()
    alerts, backing = make(poster)
    key = f"budget:{RUN}"
    assert await alerts.alert("budget", key, RUN, SOURCE, DETAIL) is True
    assert await alerts.alert("budget", key, RUN, SOURCE, DETAIL) is False
    assert len(backing.alerts) == 1 and len(poster.posts) == 1
    assert sum(1 for r in caplog.records if r.getMessage().startswith("alert kind=")) == 1
    stored = backing.alerts[key]
    assert stored.delivered == ("log", "table", "slack") and stored.detail["node"] == "scout"


async def test_s05_ac27_slack_only_with_poster_and_channel() -> None:
    for poster, channel in ((None, "C-OPS"), (Poster(), None), (None, None)):
        alerts, backing = make(poster, channel)
        await alerts.alert("budget", f"budget:{RUN}", RUN, SOURCE, DETAIL)
        assert backing.alerts[f"budget:{RUN}"].delivered == ("log", "table")
        if poster is not None:
            assert poster.posts == []
    poster = Poster()
    alerts, backing = make(poster)
    tricky = {**DETAIL, "node": "scout"}
    await alerts.alert("budget", f"budget:{RUN}", RUN, "feed:demo-deals", tricky)
    ((channel, text),) = poster.posts
    assert channel == "C-OPS"
    assert text.startswith("[relay] budget stop: feed:demo-deals run run:feed:demo-deals:")
    assert "stop_reason=budget_cost consumed 1.00/1.00 USD at node scout" in text
    assert "<" not in text and ">" not in text


def test_alert_text_escapes_mrkdwn() -> None:
    text = alert_text("failure", RUN, SOURCE, {"failure_reason": "source_unknown"})
    assert text.endswith("failure_reason=source_unknown")
    assert alert_text("kill", None, None, {"scope": "global"}).startswith("[relay] kill:")
    assert "&lt;" in alerts_module.escape_mrkdwn("<x>")


async def test_s05_ac26_slack_failure_keeps_alert_recorded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    alerts, backing = make(Poster(fail=True))
    assert await alerts.alert("budget", f"budget:{RUN}", RUN, SOURCE, DETAIL) is True
    assert backing.alerts[f"budget:{RUN}"].delivered == ("log", "table")
    assert "RuntimeError" in caplog.text and "xoxb-secret-token" not in caplog.text


def test_detail_schema_drops_free_text() -> None:
    clean = clean_detail(
        {
            "stop_reason": "budget_cost",
            "node": "scout",
            "reason": "free text canary",
            "consumed": {"cost_usd": "1.00", "title": "canary"},
            "blocked_offer_ids": ["not-an-offer-id"],
            "set_by": "os:alice",
        }
    )
    assert clean == {"stop_reason": "budget_cost", "node": "scout", "set_by": "os:alice"}


def test_s05_ac27_alert_poster_protocol_local() -> None:
    poster: AlertPoster = Poster()
    assert hasattr(poster, "post_text")
    source = Path(alerts_module.__file__).read_text()
    tree = ast.parse(source)
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not any("slack_app" in name for name in imported)
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert "SlackPoster" not in names and "SlackPoster" not in source.replace("_SlackPoster", "")
