"""Slack test helpers: a recording web client, signed requests and the redacted fixtures."""

import hashlib
import hmac
import json
import time
import urllib.parse
from pathlib import Path
from typing import Any

from slack_sdk.web.async_client import AsyncWebClient

FIXTURES = Path(__file__).parent / "fixtures" / "slack"
SIGNING_SECRET = "test-signing-secret-0000"
BOT_TOKEN = "xoxb-planted-test-token-0000"


class FakeWebClient(AsyncWebClient):
    """Records every Slack call; never touches the network."""

    def __init__(self, order: list[str] | None = None) -> None:
        super().__init__(token=BOT_TOKEN, base_url="https://slack.com/api/")
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.order = order if order is not None else []
        self.fail_post: Exception | None = None

    def of(self, method: str) -> list[dict[str, Any]]:
        return [kwargs for name, kwargs in self.calls if name == method]

    async def _record(self, name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        self.order.append(name)
        self.calls.append((name, kwargs))
        return {"ok": True, "channel": "C0000APPR", "ts": "1766000001.000100"}

    async def chat_postMessage(self, **kwargs: Any) -> Any:  # type: ignore[override]
        if self.fail_post is not None:
            raise self.fail_post
        return await self._record("chat_postMessage", kwargs)

    async def chat_update(self, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._record("chat_update", kwargs)

    async def chat_postEphemeral(self, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._record("chat_postEphemeral", kwargs)

    async def views_open(self, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._record("views_open", kwargs)


def load_payload(name: str, offer_id: str) -> dict[str, Any]:
    text = (FIXTURES / name).read_text(encoding="utf-8").replace("__OFFER_ID__", offer_id)
    payload: dict[str, Any] = json.loads(text)
    return payload


def sign(body: bytes, *, age_s: int = 0, secret: str = SIGNING_SECRET) -> dict[str, str]:
    """Headers for `body`, signed with the wall clock minus `age_s` (Bolt reads the real clock)."""
    stamp = str(int(time.time()) - age_s)
    digest = hmac.new(secret.encode(), f"v0:{stamp}:{body.decode()}".encode(), hashlib.sha256)
    return {
        "content-type": "application/x-www-form-urlencoded",
        "x-slack-request-timestamp": stamp,
        "x-slack-signature": f"v0={digest.hexdigest()}",
    }


def encode(payload: dict[str, Any]) -> bytes:
    return urllib.parse.urlencode({"payload": json.dumps(payload)}).encode()
