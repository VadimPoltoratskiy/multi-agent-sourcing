"""`relay serve-slack`: the interaction listener (Socket Mode or signed HTTP), SPEC-04 C9/C10.

It refuses to start (exit 2, naming the setting and never a value) in console mode, without the
tokens its mode needs, or with `SLACK_API_URL` set (Bolt reads it for the API base URL; the client
is built with an explicit base URL instead). Everything it does with a click goes through the one
decision path of `bootstrap/resume.py`.
"""

import asyncio
import os
import sys
from collections.abc import Mapping, Sequence

from aiohttp import web
from slack_bolt.adapter.socket_mode.aiohttp import AsyncSocketModeHandler
from slack_sdk.web.async_client import AsyncWebClient

from relay_sourcing.adapters.slack_app import SLACK_API, build_app
from relay_sourcing.bootstrap.common import (
    SettingsRefused,
    configure_logging,
    make_clock,
    open_runtime,
)
from relay_sourcing.bootstrap.wire_approval import DecisionPathFactory
from relay_sourcing.config import PolicySettings, SlackSettings, load_settings
from relay_sourcing.domain.approval import BuyersFileError
from relay_sourcing.domain.models import StoreUnavailable
from relay_sourcing.domain.text import mask_secrets

EVENTS_PATH = "/slack/events"


def check_config(
    policy: PolicySettings, settings: SlackSettings, environ: Mapping[str, str]
) -> str | None:
    """The first problem with the configuration, as a message naming the setting (no values)."""
    if "SLACK_API_URL" in environ:
        return "setting SLACK_API_URL must not be set"
    if policy.slack_mode == "console":
        return "setting RELAY_SLACK_MODE must be socket or http"
    if settings.slack_bot_token is None:
        return "setting RELAY_SLACK_BOT_TOKEN is required"
    if policy.slack_mode == "socket" and settings.slack_app_token is None:
        return "setting RELAY_SLACK_APP_TOKEN is required"
    if policy.slack_mode == "http" and settings.slack_signing_secret is None:
        return "setting RELAY_SLACK_SIGNING_SECRET is required"
    return None


async def _serve(policy: PolicySettings, settings: SlackSettings) -> int:
    assert settings.slack_bot_token is not None  # noqa: S101 - check_config guarantees it
    async with open_runtime(
        settings=settings,
        mode="decider",
        postgres=True,
        now=make_clock(policy),
        policy=policy,
    ) as runtime:
        wiring = runtime.wirings["approval"]
        factory = wiring.decision_path
        assert isinstance(factory, DecisionPathFactory)  # noqa: S101 - set by wire_approval
        client = AsyncWebClient(
            token=settings.slack_bot_token.get_secret_value(), base_url=SLACK_API
        )
        http = policy.slack_mode == "http"
        app = build_app(
            decision_path=factory(runtime),
            decisions=wiring.decisions,
            buyers=factory.buyers,
            client=client,
            signing_secret=(
                settings.slack_signing_secret.get_secret_value()
                if http and settings.slack_signing_secret is not None
                else None
            ),
            process_before_response=http,
            now=runtime.now,
        )
        if not http:
            assert settings.slack_app_token is not None  # noqa: S101 - check_config
            handler = AsyncSocketModeHandler(app, settings.slack_app_token.get_secret_value())
            await handler.start_async()  # type: ignore[no-untyped-call]  # slack_bolt is untyped here
            return 0
        server = app.server(
            port=settings.slack_http_port, path=EVENTS_PATH, host=settings.slack_http_host
        )
        runner = web.AppRunner(server.web_app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, settings.slack_http_host, settings.slack_http_port)
            await site.start()
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()
    return 0


def _first_leaf(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return exc


def _report(exc: BaseException) -> int:
    if isinstance(exc, BuyersFileError):
        print(f"relay serve-slack: {mask_secrets(str(exc))}", file=sys.stderr)
    elif isinstance(exc, SettingsRefused):
        print(f"relay serve-slack: setting {exc} is required", file=sys.stderr)
    else:
        print("relay serve-slack: the store is unavailable", file=sys.stderr)
    return 1


def main(argv: Sequence[str]) -> int:
    if argv:
        print("relay serve-slack: takes no arguments", file=sys.stderr)
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(SlackSettings)
    configure_logging(policy.log_level)
    problem = check_config(policy, settings, os.environ)
    if problem is not None:
        print(f"relay serve-slack: {problem}", file=sys.stderr)
        return 2
    handled = (BuyersFileError, SettingsRefused, StoreUnavailable)
    try:
        return asyncio.run(_serve(policy, settings))
    except BaseExceptionGroup as group:
        leaf = _first_leaf(group)
        if isinstance(leaf, handled):
            return _report(leaf)
        raise
    except handled as exc:
        return _report(exc)
    except KeyboardInterrupt:
        return 0
