"""P04-T1: the Slack app manifest (S04-AC-35)."""

from pathlib import Path
from typing import Any

import yaml

from relay_sourcing.domain.text import SECRET_PATTERNS

MANIFEST = Path(__file__).resolve().parents[3] / "config" / "slack-manifest.yaml"


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (*_strings(k), *_strings(v))]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def test_s04_ac35_manifest_scopes_and_features() -> None:
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["display_information"]["name"] == "Relay"
    assert manifest["features"]["bot_user"]["display_name"] == "Relay"
    scopes = manifest["oauth_config"]["scopes"]
    assert scopes["bot"] == ["chat:write"] and "user" not in scopes
    settings = manifest["settings"]
    assert settings["interactivity"]["is_enabled"] is True
    assert settings["socket_mode_enabled"] is True
    assert "event_subscriptions" not in settings and "event_subscriptions" not in manifest
    assert "slash_commands" not in manifest["features"] and "slash_commands" not in manifest
    for text in _strings(manifest):
        for pattern in SECRET_PATTERNS:
            assert pattern.search(text) is None
