"""wire_ops (SPEC-05): ops state, alerts, telemetry, guard deps and the trigger/guard policies.

Every non-secret value comes from `ctx.policy` (identical in worker, decider and demo mode);
only the Slack bot token and the LangSmith key come from `ctx.settings`, as `SecretStr`.
"""

import asyncio
import logging
import os
from collections.abc import Callable
from contextlib import AsyncExitStack
from typing import Any

from relay_sourcing.adapters.alerts import AlertPoster, OpsAlerts, slack_poster
from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryOpsState
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.tracing import build_telemetry
from relay_sourcing.bootstrap.common import (
    OpsWiring,
    SettingsRefused,
    WireContext,
    guard_policy,
    trigger_policy,
)
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings, worker_bot_token
from relay_sourcing.domain import models as m
from relay_sourcing.domain.budget import LooserOverrideError, resolve_limits
from relay_sourcing.domain.text import mask_secrets
from relay_sourcing.graph.deps import GuardDeps
from relay_sourcing.ports import Alerts, DecisionStore, OpsState

_log = logging.getLogger(__name__)

TRACING_ENV_NAMES = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_TRACING",
)
_STRING_CAP = 4000
_OTEL_LOGGERS = (
    "opentelemetry.sdk.trace.export",
    "opentelemetry.exporter.otlp.proto.http.trace_exporter",
    "opentelemetry.exporter.otlp.proto.common",
)


def _mask_tree(value: Any) -> Any:
    """Mask secrets and cap every string leaf (the LangSmith `hide_*` hook, S05-AC-23)."""
    if isinstance(value, str):
        return mask_secrets(value)[:_STRING_CAP]
    if isinstance(value, dict):
        return {key: _mask_tree(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_tree(item) for item in value]
    return value


def _clear_langsmith_env_cache() -> None:
    from langsmith import utils

    clear = getattr(utils.get_env_var, "cache_clear", None)
    if callable(clear):
        clear()


def configure_tracing(
    policy: PolicySettings,
    settings: WorkerSettings | SlackSettings,
    *,
    auto_batch_tracing: bool = True,
) -> Any:
    """Set LangGraph's automatic LangSmith tracing (SEC-TRACE); returns the client if one is made.

    Only `langsmith` mode with `TRACE_CONTENT` turns it on, and then only with a masking client.
    In every other case all four tracing names are an explicit `false` (overriding ambient values).
    """
    on = policy.tracing == "langsmith" and policy.trace_content
    key = settings.langsmith_api_key
    if on and key is None:
        _log.warning("langsmith tracing needs RELAY_LANGSMITH_API_KEY: auto-tracing stays off")
        on = False
    for name in TRACING_ENV_NAMES:
        os.environ[name] = "true" if on else "false"
    _clear_langsmith_env_cache()
    for name in _OTEL_LOGGERS:
        logging.getLogger(name).setLevel(logging.ERROR)
    if not on or key is None:
        return None
    import langsmith

    client = langsmith.Client(
        api_key=key.get_secret_value(),
        hide_inputs=_mask_tree,
        hide_outputs=_mask_tree,
        hide_metadata=True,
        auto_batch_tracing=auto_batch_tracing,
    )
    langsmith.configure(client=client)
    return client


def _bot_token(ctx: WireContext) -> str | None:
    """The Slack bot token, read only when `SLACK_MODE` is socket or http."""
    if ctx.policy.slack_mode not in ("socket", "http"):
        return None
    settings = ctx.settings
    secret = (
        worker_bot_token(settings, ctx.policy)
        if isinstance(settings, WorkerSettings)
        else settings.slack_bot_token
    )
    return None if secret is None else secret.get_secret_value()


def _poster(
    policy: PolicySettings, token_of: Callable[[], str | None]
) -> tuple[AlertPoster | None, str | None]:
    channel = policy.ops_alert_channel
    if policy.slack_mode not in ("socket", "http") or not channel:
        return None, None
    token = token_of()
    if token is None:
        return None, None
    return slack_poster(token), channel


def _usable_sources(
    ctx: WireContext,
) -> tuple[m.TriggerPolicy, dict[m.SourceId, m.SourceConfig]]:
    base = trigger_policy(ctx.policy, ctx.sources)
    usable: dict[m.SourceId, m.SourceConfig] = {}
    for source_id, config in ctx.sources.items():
        try:
            resolve_limits(base.global_limits, config)
        except LooserOverrideError as exc:
            _log.warning(
                "source removed: looser budget override source=%s field=%s", source_id, exc.field
            )
            continue
        usable[source_id] = config
    return m.TriggerPolicy(sources=usable, global_limits=base.global_limits), usable


async def provide(ctx: WireContext, *, decisions: DecisionStore) -> OpsWiring:
    policy = ctx.policy
    ops_state: OpsState
    if ctx.pools is not None:
        ops_state = PostgresOpsState(ctx.pools["app"])
    else:
        ops_state = InMemoryOpsState(ctx.backing or InMemoryBacking())
    poster, channel = _poster(policy, lambda: _bot_token(ctx))
    alerts = OpsAlerts(ops_state, now=ctx.now, poster=poster, channel=channel)
    configure_tracing(policy, ctx.settings)
    key = ctx.settings.langsmith_api_key
    telemetry = build_telemetry(
        policy.tracing,
        policy.trace_content,
        langsmith_api_key=None if key is None else key.get_secret_value(),
    )
    ctx.stack.callback(telemetry.shutdown)
    trigger, _ = _usable_sources(ctx)
    return OpsWiring(
        guard=GuardDeps(
            ops_state=ops_state,
            alerts=alerts,
            telemetry=telemetry,
            decisions=decisions,
            now=ctx.now,
            sleep=asyncio.sleep,
            jitter=None,
        ),
        guard_policy=guard_policy(policy),
        trigger_policy=trigger,
        ops_state=ops_state,
        alerts=alerts,
        telemetry=telemetry,
    )


async def open_ops_only(
    settings: WorkerSettings,
    *,
    stack: AsyncExitStack,
    now: m.Clock,
    policy: PolicySettings | None = None,
) -> tuple[OpsState, Alerts]:
    """Ops state and alerts for `relay kill` and `relay ops-report`: one pool, no graph."""
    if settings.database_url is None:
        raise SettingsRefused("RELAY_DATABASE_URL")
    pool = await open_pool(settings.database_url, name="ops")
    stack.push_async_callback(pool.close)
    ops_state = PostgresOpsState(pool)
    poster: AlertPoster | None = None
    channel: str | None = None
    if policy is not None:
        poster, channel = _poster(
            policy,
            lambda: (
                None
                if (secret := worker_bot_token(settings, policy)) is None
                else secret.get_secret_value()
            ),
        )
    return ops_state, OpsAlerts(ops_state, now=now, poster=poster, channel=channel)
