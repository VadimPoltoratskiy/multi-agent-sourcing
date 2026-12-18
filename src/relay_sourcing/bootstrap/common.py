"""Composition root (A13): clock, logging, registry, `build_chat` seam, child processes with
explicit environments, metering, wiring contexts, `open_runtime` and the fake graph deps.

Only `bootstrap` instantiates settings and picks fake versus real adapters (ARCH-06).
"""

import asyncio
import dataclasses
import json
import logging
import os
import shutil
import sys
import tempfile
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, SecretStr, ValidationError

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.litellm_models import LiteLLMChatModel
from relay_sourcing.adapters.postgres.checkpointer import make_serde, open_checkpointer_pool
from relay_sourcing.adapters.postgres.offers import PostgresOfferStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.config import (
    CHILD_SECRET_FIELDS,
    ChildSecrets,
    PolicySettings,
    ProcessSettings,
    SlackSettings,
    WorkerSettings,
    load_categories,
    load_child_secrets,
    load_settings,
    load_sources,
    worker_bot_token,
)
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import canonical_json, parse_run_id
from relay_sourcing.domain.text import mask_secrets
from relay_sourcing.graph.build import (
    build_graph,
    default_recursion_limit,
    pending_interrupts,
    run_graph,
)
from relay_sourcing.graph.build import run_config as graph_run_config
from relay_sourcing.graph.deps import (
    ApprovalDeps,
    CriticDeps,
    DedupDeps,
    GraphDeps,
    GraphPolicies,
    GuardDeps,
    LearnDeps,
    MarginRiskDeps,
    NormaliseDeps,
    RankDeps,
    ScoutDeps,
    ValueDeps,
)
from relay_sourcing.ports import (
    Alerts,
    ChatModel,
    ClassicalPricer,
    Comparables,
    DecisionPath,
    DecisionStore,
    Embedder,
    OfferStore,
    OpsState,
    PriceSpecialist,
    SoldHistoryStore,
    Telemetry,
)

if TYPE_CHECKING:
    from mcp import Client as McpClient

McpKind = Literal["feeds", "valuation", "ops"]
ChildKind = Literal["feeds", "valuation", "ops", "expire"]
Mode = Literal["demo", "worker", "decider"]
Pools = Mapping[str, AsyncConnectionPool[AsyncConnection[Any]]]
TRACING_ENV = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_TRACING",
)
_TS = "%Y-%m-%dT%H:%M:%S.%fZ"
SYSTEM_DEMO = m.SYSTEM_DEMO


LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_local_database_url(url: str) -> bool:
    """True only when libpq would connect to a loopback host (SEC-SECRET, local-only paths).

    Decided from the parsed conninfo: `host` (and `hostaddr` when present) must be loopback,
    multi-host values are refused, and ambient `PGHOSTADDR` / `PGHOST` and libpq service entries
    can not redirect it.
    """
    from psycopg.conninfo import conninfo_to_dict

    try:
        parts = conninfo_to_dict(url)
    except Exception:
        return False
    if os.environ.get("PGHOSTADDR"):
        return False
    # A libpq service entry (URL `service=` or ambient PGSERVICE / PGSERVICEFILE) can fill
    # `hostaddr` and other options the URL leaves unset, so it is refused too.
    if parts.get("service") or os.environ.get("PGSERVICE") or os.environ.get("PGSERVICEFILE"):
        return False
    host = parts.get("host")
    if not host:
        return False
    hosts = [str(host)]
    if parts.get("hostaddr"):
        hosts.append(str(parts["hostaddr"]))
    return all("," not in h and h in LOCAL_HOSTS for h in hosts)


class SettingsRefused(Exception):
    """A setting the run needs is missing or unsafe; the message names the variable only."""


# ---------------------------------------------------------------------------
# Clock, logging, registry
# ---------------------------------------------------------------------------


def make_clock(policy: PolicySettings) -> m.Clock:
    if policy.now is not None:
        return fakes.fixed_clock(policy.now)
    return lambda: datetime.now(UTC)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    """JSON lines on stderr; ids, counts and codes only (never secrets or page bodies)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_relay", False):
            root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_JsonFormatter())
    handler._relay = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level.upper())


def load_registry(
    policy: PolicySettings,
) -> tuple[dict[m.SourceId, m.SourceConfig], tuple[m.Category, ...]]:
    return load_sources(policy.sources_file), load_categories(policy.categories_file)


# ---------------------------------------------------------------------------
# build_chat seam
# ---------------------------------------------------------------------------


class ClosedChat:
    """Decider processes never call a model: every call raises `ModelUnavailable`."""

    async def complete_structured[T: BaseModel](
        self,
        schema: type[T],
        system: str,
        content: str,
        model_role: m.ModelRole,
        allowance: m.Allowance,
        *,
        max_tokens: int,
    ) -> m.Completion[T]:
        raise m.ModelUnavailable("decider_no_models")


def build_chat(settings: ProcessSettings, policy: PolicySettings | None = None) -> ChatModel:
    """Module-level seam (CROSS-PLAN P26): tests and live checks patch it. Returns the raw port."""
    policy = policy or load_settings(PolicySettings)
    if policy.model_provider == "fake":
        return fakes.FakeChat(mode="heuristic", seed=policy.seed, prices=policy.model_prices)
    if isinstance(settings, SlackSettings):
        return ClosedChat()
    keys = {}
    for provider in ("anthropic", "openai"):
        secret = getattr(settings, f"{provider}_api_key", None)
        if secret is not None:
            keys[provider] = secret
    return LiteLLMChatModel(
        models={"small": policy.small_model, "frontier": policy.frontier_model},
        api_keys=keys,
        prices=policy.model_prices,
        timeout_s=policy.model_timeout_s,
        max_attempts=policy.model_max_attempts,
        seed=policy.seed,
    )


# ---------------------------------------------------------------------------
# Child processes (ADR-010, SEC-SECRET): explicit allow-listed environments
# ---------------------------------------------------------------------------

_BASE_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "TZ", "PYTHONPATH")
_BASELINE_RELAY = ("RELAY_NOW", "RELAY_SEED", "RELAY_LOG_LEVEL")
_FEEDS_POLICY = (
    "sources_file",
    "categories_file",
    "fixtures_dir",
    "fixture_snapshot",
    "fetch_max_bytes",
    "fetch_timeout_s",
    "page_char_cap",
    "max_items_per_run",
    "max_fetches_per_run",
)
_VALUATION_POLICY = (
    "model_provider",
    "embed_model",
    "embed_dims",
    "specialist_provider",
    "factory_gateway_url",
    "factory_timeout_s",
    "factory_max_attempts",
    "comparables_k_max",
    "est_max_ratio",
    "artifacts_dir",
    "categories_file",
    "model_prices",
    "model_timeout_s",
    "model_max_attempts",
)
_OPS_POLICY = (
    "slack_mode",
    "model_provider",
    "specialist_provider",
    "slack_channel",
    "buyers_file",
    "categories_file",
    "approval_ttl_h",
)
_POLICY_FIELDS = tuple(PolicySettings.model_fields)


def _relay(name: str) -> str:
    return f"RELAY_{name.upper()}"


CHILD_ENV_KEYS: Mapping[ChildKind, frozenset[str]] = {
    "feeds": frozenset(_relay(f) for f in _FEEDS_POLICY) | frozenset(_BASELINE_RELAY),
    "valuation": frozenset(
        {
            "RELAY_DATABASE_URL",
            "RELAY_OPENAI_API_KEY",
            "RELAY_FACTORY_PROXY_KEY",
            "RELAY_FACTORY_PROXY_SECRET",
        }
        | {_relay(f) for f in _VALUATION_POLICY}
    )
    | frozenset(_BASELINE_RELAY),
    "ops": frozenset(
        {"RELAY_DATABASE_URL", "RELAY_SLACK_BOT_TOKEN"} | {_relay(f) for f in _OPS_POLICY}
    )
    | frozenset(_BASELINE_RELAY),
    "expire": frozenset(
        {
            "RELAY_DECIDER_DATABASE_URL",
            "RELAY_OPS_DATABASE_URL",
            "RELAY_SLACK_BOT_TOKEN",
            "RELAY_LANGSMITH_API_KEY",
        }
        | {_relay(f) for f in _POLICY_FIELDS}
    )
    | frozenset(_BASELINE_RELAY),
}


def _serialise(name: str, value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Path):
        return os.path.abspath(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime(_TS)
    if isinstance(value, dict):
        return canonical_json({k: _plain(v) for k, v in value.items()})
    text = str(value)
    if name.endswith(("_FILE", "_DIR")) and text:
        return os.path.abspath(text)
    return text


def _plain(value: object) -> object:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


def child_env(
    kind: ChildKind,
    extra: Mapping[str, str] | None = None,
    *,
    settings: ProcessSettings,
    policy: PolicySettings,
    secrets: ChildSecrets | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The only environment a child process receives (A13.3). Never log the result."""
    extra = extra or {}
    secret_kind = kind
    if secrets is None:
        secrets = load_child_secrets(secret_kind)
    allowed_fields = CHILD_SECRET_FIELDS[secret_kind]
    for name in ChildSecrets.model_fields:
        if getattr(secrets, name) is not None and name not in allowed_fields:
            raise ValueError(f"secret field {name} is not allowed for child kind {kind}")
    source_env = os.environ if base_env is None else base_env
    values: dict[str, object] = {}
    for key in _BASE_ENV_KEYS:
        if key in source_env:
            values[key] = source_env[key]
    values["RELAY_NOW"] = policy.now
    values["RELAY_SEED"] = policy.seed
    values["RELAY_LOG_LEVEL"] = policy.log_level
    bot_token = None
    if isinstance(settings, WorkerSettings):
        bot_token = worker_bot_token(settings, policy)
    elif isinstance(settings, SlackSettings) and policy.slack_mode in ("socket", "http"):
        bot_token = settings.slack_bot_token
    if kind == "feeds":
        for name in _FEEDS_POLICY:
            values[_relay(name)] = getattr(policy, name)
    elif kind == "valuation":
        values["RELAY_DATABASE_URL"] = secrets.valuation_database_url
        values["RELAY_OPENAI_API_KEY"] = getattr(settings, "openai_api_key", None)
        values["RELAY_FACTORY_PROXY_KEY"] = secrets.factory_proxy_key
        values["RELAY_FACTORY_PROXY_SECRET"] = secrets.factory_proxy_secret
        for name in _VALUATION_POLICY:
            values[_relay(name)] = getattr(policy, name)
    elif kind == "ops":
        values["RELAY_DATABASE_URL"] = secrets.ops_database_url
        values["RELAY_SLACK_BOT_TOKEN"] = bot_token
        for name in _OPS_POLICY:
            values[_relay(name)] = getattr(policy, name)
    else:
        values["RELAY_DECIDER_DATABASE_URL"] = secrets.decider_database_url
        values["RELAY_OPS_DATABASE_URL"] = secrets.ops_database_url
        values["RELAY_SLACK_BOT_TOKEN"] = bot_token
        if policy.tracing == "langsmith":
            values["RELAY_LANGSMITH_API_KEY"] = getattr(settings, "langsmith_api_key", None)
        for name in _POLICY_FIELDS:
            values[_relay(name)] = getattr(policy, name)
    allowed_keys = CHILD_ENV_KEYS[kind]
    for extra_key, extra_value in extra.items():
        if extra_key not in allowed_keys:
            raise ValueError(f"extra key {extra_key} is not in the allow-list of child kind {kind}")
        values[extra_key] = extra_value
    env: dict[str, str] = {}
    for env_key, env_value in values.items():
        text = _serialise(env_key, env_value)
        if text is not None:
            env[env_key] = text
    return env


def child_params(kind: McpKind, env: Mapping[str, str], run_root: Path | None = None) -> Any:
    """`StdioServerParameters` for a child: this interpreter, `-m` the server module, fresh cwd."""
    from mcp.client.stdio import StdioServerParameters

    if run_root is not None:
        run_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=f"relay-{kind}-", dir=run_root))
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", f"relay_sourcing.mcp_servers.{kind}"],
        env=dict(env),
        cwd=run_dir,
    )


def merged_child_env(env: Mapping[str, str]) -> dict[str, str]:
    """The environment an MCP stdio child actually receives: the SDK defaults plus `env`."""
    from mcp.client.stdio import get_default_environment

    return {**get_default_environment(), **env}


async def spawn_mcp(
    kind: McpKind, env: Mapping[str, str], stack: AsyncExitStack, *, run_root: Path | None = None
) -> "McpClient":
    """Start an MCP stdio child with exactly `env`; closed (and its cwd removed) by `stack`."""
    from mcp import Client

    params = child_params(kind, env, run_root)
    stack.callback(shutil.rmtree, str(params.cwd), ignore_errors=True)
    return await stack.enter_async_context(Client(params))


async def spawn_cli_child(
    argv: Sequence[str], env: Mapping[str, str], cwd: Path
) -> asyncio.subprocess.Process:
    """Start a CLI child (for example `relay expire`) with exactly `env`."""
    return await asyncio.create_subprocess_exec(*argv, env=dict(env), cwd=cwd)


# ---------------------------------------------------------------------------
# Metering (A13.4): every model-backed call writes one usage-ledger row
# ---------------------------------------------------------------------------


def _new_call_id() -> str:
    return uuid.uuid4().hex


async def _record(
    ops_state: OpsState,
    now: m.Clock,
    new_call_id: Callable[[], str],
    allowance: m.Allowance,
    usage: m.Usage,
) -> None:
    await ops_state.record_model_usage(
        m.ModelUsageRow(
            call_id=new_call_id(),
            run_id=allowance.run_id,
            source=parse_run_id(allowance.run_id)[0],
            node=allowance.node,
            attempt=1,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=usage.cost_usd,
            refused=usage.refused,
            at=now(),
        )
    )


class _MeteredChat:
    def __init__(
        self,
        inner: ChatModel,
        ops_state: OpsState,
        telemetry: Telemetry,
        now: m.Clock,
        trace_content: bool,
        new_call_id: Callable[[], str],
    ) -> None:
        self._inner = inner
        self._ops = ops_state
        self._telemetry = telemetry
        self._now = now
        self._trace = trace_content
        self._new_id = new_call_id

    async def complete_structured[T: BaseModel](
        self,
        schema: type[T],
        system: str,
        content: str,
        model_role: m.ModelRole,
        allowance: m.Allowance,
        *,
        max_tokens: int,
    ) -> m.Completion[T]:
        try:
            completion = await self._inner.complete_structured(
                schema, system, content, model_role, allowance, max_tokens=max_tokens
            )
        except (m.ModelOutputInvalid, m.ModelTimeout) as exc:
            if exc.usage is not None:
                await _record(self._ops, self._now, self._new_id, allowance, exc.usage)
            raise
        await _record(self._ops, self._now, self._new_id, allowance, completion.usage)
        if self._trace:
            response = None if completion.value is None else completion.value.model_dump_json()
            self._telemetry.record_content(
                mask_secrets(content), None if response is None else mask_secrets(response)
            )
        return completion


def metered_chat(
    inner: ChatModel,
    *,
    ops_state: OpsState,
    telemetry: Telemetry,
    now: m.Clock,
    trace_content: bool,
    new_call_id: Callable[[], str] = _new_call_id,
) -> ChatModel:
    return _MeteredChat(inner, ops_state, telemetry, now, trace_content, new_call_id)


class _MeteredEmbedder:
    def __init__(
        self, inner: Embedder, ops_state: OpsState, now: m.Clock, new_id: Callable[[], str]
    ) -> None:
        self._inner, self._ops, self._now, self._new_id = inner, ops_state, now, new_id

    async def embed(self, texts: Sequence[str], allowance: m.Allowance) -> m.Embeddings:
        result = await self._inner.embed(texts, allowance)
        await _record(self._ops, self._now, self._new_id, allowance, result.usage)
        return result


def metered_embedder(
    inner: Embedder,
    *,
    ops_state: OpsState,
    now: m.Clock,
    new_call_id: Callable[[], str] = _new_call_id,
) -> Embedder:
    return _MeteredEmbedder(inner, ops_state, now, new_call_id)


class _MeteredSpecialist:
    def __init__(
        self, inner: PriceSpecialist, ops_state: OpsState, now: m.Clock, new_id: Callable[[], str]
    ) -> None:
        self._inner, self._ops, self._now, self._new_id = inner, ops_state, now, new_id

    async def price(self, offer: m.NormalisedOffer, allowance: m.Allowance) -> m.SpecialistEstimate:
        result = await self._inner.price(offer, allowance)
        await _record(self._ops, self._now, self._new_id, allowance, result.usage)
        return result


def metered_specialist(
    inner: PriceSpecialist,
    *,
    ops_state: OpsState,
    now: m.Clock,
    new_call_id: Callable[[], str] = _new_call_id,
) -> PriceSpecialist:
    return _MeteredSpecialist(inner, ops_state, now, new_call_id)


class _MeteredClassical:
    def __init__(
        self, inner: ClassicalPricer, ops_state: OpsState, now: m.Clock, new_id: Callable[[], str]
    ) -> None:
        self._inner, self._ops, self._now, self._new_id = inner, ops_state, now, new_id

    async def price(self, offer: m.NormalisedOffer, allowance: m.Allowance) -> m.ClassicalEstimate:
        result = await self._inner.price(offer, allowance)
        await _record(self._ops, self._now, self._new_id, allowance, result.usage)
        return result


def metered_classical(
    inner: ClassicalPricer,
    *,
    ops_state: OpsState,
    now: m.Clock,
    new_call_id: Callable[[], str] = _new_call_id,
) -> ClassicalPricer:
    return _MeteredClassical(inner, ops_state, now, new_call_id)


class _MeteredComparables:
    def __init__(
        self, inner: Comparables, ops_state: OpsState, now: m.Clock, new_id: Callable[[], str]
    ) -> None:
        self._inner, self._ops, self._now, self._new_id = inner, ops_state, now, new_id

    async def search(
        self,
        offer: m.NormalisedOffer,
        k: int,
        allowance: m.Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> m.ComparablesResult:
        result = await self._inner.search(offer, k, allowance, sold_before, exclude_ids)
        await _record(self._ops, self._now, self._new_id, allowance, result.usage)
        return result


def metered_comparables(
    inner: Comparables,
    *,
    ops_state: OpsState,
    now: m.Clock,
    new_call_id: Callable[[], str] = _new_call_id,
) -> Comparables:
    return _MeteredComparables(inner, ops_state, now, new_call_id)


# ---------------------------------------------------------------------------
# Wiring contexts and results (A13.2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WireContext:
    mode: Mode
    settings: WorkerSettings | SlackSettings
    policy: PolicySettings
    now: m.Clock
    seed: int
    sources: dict[m.SourceId, m.SourceConfig]
    categories: tuple[m.Category, ...]
    chat: ChatModel
    offers: OfferStore
    backing: fakes.InMemoryBacking | None
    stack: AsyncExitStack
    pools: Pools | None
    spawn: Callable[[McpKind, Mapping[str, str]], Awaitable["McpClient"]]


@dataclass(frozen=True)
class ScoutWiring:
    scout: ScoutDeps
    dedup: DedupDeps
    normalise: NormaliseDeps
    scout_policy: m.ScoutPolicy
    normalise_policy: m.NormalisePolicy


@dataclass(frozen=True)
class ValuationWiring:
    value: ValueDeps
    value_policy: m.ValuePolicy
    sold_history: SoldHistoryStore


@dataclass(frozen=True)
class ApprovalWiring:
    approval: ApprovalDeps
    decisions: DecisionStore
    thread_lock: Callable[[str], AbstractAsyncContextManager[None]]
    decision_path: Callable[["Runtime"], DecisionPath]


@dataclass(frozen=True)
class OpsWiring:
    guard: GuardDeps
    guard_policy: m.GuardPolicy
    trigger_policy: m.TriggerPolicy
    ops_state: OpsState
    alerts: Alerts
    telemetry: Telemetry


@dataclass(frozen=True)
class LearnWiring:
    learn: LearnDeps


@dataclass
class Runtime:
    settings: WorkerSettings | SlackSettings
    policy: PolicySettings
    now: m.Clock
    graph: CompiledStateGraph[Any, Any, Any, Any]
    checkpointer: BaseCheckpointSaver[Any]
    deps: GraphDeps
    policies: GraphPolicies
    sources: dict[m.SourceId, m.SourceConfig]
    ops_state: OpsState
    alerts: Alerts
    telemetry: Telemetry
    wirings: dict[str, Any]
    backing: fakes.InMemoryBacking | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    def run_config(self, run_id: str) -> dict[str, Any]:
        return graph_run_config(
            run_id, recursion_limit=default_recursion_limit(self.policy.run_max_steps)
        )


# ---------------------------------------------------------------------------
# Policy builders shared by the wire stubs (each reads `ctx.policy` only, P16)
# ---------------------------------------------------------------------------


def trigger_policy(
    policy: PolicySettings, sources: dict[m.SourceId, m.SourceConfig]
) -> m.TriggerPolicy:
    return m.TriggerPolicy(
        sources=sources,
        global_limits=m.BudgetLimits(
            max_tokens=policy.run_max_tokens,
            max_cost_usd=policy.run_max_cost_usd,
            max_steps=policy.run_max_steps,
            deadline_s=policy.run_deadline_s,
            max_items_per_run=policy.max_items_per_run,
            max_fetches_per_run=policy.max_fetches_per_run,
        ),
    )


def scout_policy(
    policy: PolicySettings, sources: dict[m.SourceId, m.SourceConfig]
) -> m.ScoutPolicy:
    return m.ScoutPolicy(
        sources=sources,
        min_price=policy.min_price,
        max_unit_price=policy.max_unit_price,
        max_quantity=policy.max_quantity,
        max_items=policy.max_items_per_run,
        max_fetches=policy.max_fetches_per_run,
        max_tokens=policy.scout_max_tokens,
    )


def normalise_policy(
    policy: PolicySettings, categories: tuple[m.Category, ...]
) -> m.NormalisePolicy:
    return m.NormalisePolicy(categories=categories, max_tokens=policy.normalise_max_tokens)


def value_policy(policy: PolicySettings) -> m.ValuePolicy:
    return m.ValuePolicy(
        k=policy.comparables_k,
        est_max_ratio=policy.est_max_ratio,
        rag_max_tokens=policy.rag_max_tokens,
    )


def decision_policies(policy: PolicySettings) -> m.DecisionPolicies:
    return fakes.demo_policies(
        min_margin=policy.min_margin,
        min_confidence=policy.min_confidence,
        shortlist_n=policy.shortlist_n,
        category_cap=policy.category_cap,
        critic_flag_penalty=policy.critic_flag_penalty,
        critic_max_attempts=policy.critic_max_attempts,
        critic_max_tokens=policy.critic_max_tokens,
    )


def guard_policy(policy: PolicySettings) -> m.GuardPolicy:
    return m.GuardPolicy(
        node_timeout_s=Decimal(policy.node_timeout_s), node_max_attempts=policy.node_max_attempts
    )


# ---------------------------------------------------------------------------
# Fake graph deps and policies (Q15: here, not in adapters)
# ---------------------------------------------------------------------------


def fake_graph_deps(
    *,
    backing: fakes.InMemoryBacking | None = None,
    now: m.Clock | None = None,
    policy: PolicySettings | None = None,
    **overrides: Any,
) -> GraphDeps:
    """`GraphDeps` over the in-memory fakes of one backing; no metering. `overrides` replace
    fakes by name: chat, feeds, offers, comparables, specialist, classical, stackers, valuations,
    decisions, ops, learning, ops_state, alerts, telemetry."""
    policy = policy or PolicySettings(_env_file=None)
    backing = backing or fakes.InMemoryBacking()
    clock = now or make_clock(policy)
    chat = overrides.pop("chat", None) or fakes.FakeChat(
        mode="heuristic", seed=policy.seed, prices=policy.model_prices
    )
    offers = overrides.pop("offers", None) or fakes.InMemoryOfferStore(backing)
    decisions = overrides.pop("decisions", None) or fakes.InMemoryDecisionStore(backing)
    ops_state = overrides.pop("ops_state", None) or fakes.InMemoryOpsState(backing)
    parts: dict[str, Any] = {
        "feeds": fakes.FakeFeedsClient(),
        "comparables": fakes.InMemoryComparables(backing, seed=policy.seed),
        "specialist": fakes.FakeSpecialist(seed=policy.seed),
        "classical": fakes.FakeClassicalPricer(),
        "stackers": fakes.InMemoryStackerStore(backing),
        "valuations": fakes.InMemoryValuationStore(backing),
        "ops": fakes.SpyOpsClient(backing, now=clock, ttl_hours=policy.approval_ttl_h),
        "learning": fakes.InMemoryLearningStore(backing),
        "alerts": fakes.RecordingAlerts(),
        "telemetry": fakes.RecordingTelemetry(),
    }
    for key in list(parts):
        if key in overrides:
            parts[key] = overrides.pop(key)
    if overrides:
        raise TypeError(f"unknown fake_graph_deps overrides: {sorted(overrides)}")
    return GraphDeps(
        scout=ScoutDeps(feeds=parts["feeds"], chat=chat),
        dedup=DedupDeps(offers=offers),
        normalise=NormaliseDeps(chat=chat, offers=offers),
        value=ValueDeps(
            comparables=parts["comparables"],
            specialist=parts["specialist"],
            classical=parts["classical"],
            chat=chat,
            stackers=parts["stackers"],
            valuations=parts["valuations"],
            offers=offers,
        ),
        margin_risk=MarginRiskDeps(offers=offers, decisions=decisions),
        critic=CriticDeps(chat=chat),
        rank=RankDeps(offers=offers),
        approval=ApprovalDeps(ops=parts["ops"], decisions=decisions),
        learn=LearnDeps(learning=parts["learning"]),
        guard=GuardDeps(
            ops_state=ops_state,
            alerts=parts["alerts"],
            telemetry=parts["telemetry"],
            decisions=decisions,
            now=clock,
            sleep=asyncio.sleep,
            jitter=None,
        ),
    )


def fake_graph_policies(policy: PolicySettings | None = None, **overrides: Any) -> GraphPolicies:
    """`GraphPolicies` from a `PolicySettings(_env_file=None)`; `overrides` replace whole policies
    by field name (trigger, scout, normalise, value, margin_risk, critic, rank, guard)."""
    policy = policy or PolicySettings(_env_file=None)
    sources, categories = load_registry(policy)
    decision = decision_policies(policy)
    built: dict[str, Any] = {
        "trigger": trigger_policy(policy, sources),
        "scout": scout_policy(policy, sources),
        "normalise": normalise_policy(policy, categories),
        "value": value_policy(policy),
        "margin_risk": decision.margin_risk,
        "critic": decision.critic,
        "rank": decision.rank,
        "guard": guard_policy(policy),
    }
    for key in list(built):
        if key in overrides:
            built[key] = overrides.pop(key)
    if overrides:
        raise TypeError(f"unknown fake_graph_policies overrides: {sorted(overrides)}")
    return GraphPolicies(**built)


# ---------------------------------------------------------------------------
# The stub decision path (P04 replaces it): `via=demo` decisions with fake providers only
# ---------------------------------------------------------------------------


def stub_decision_path(
    runtime: "Runtime",
    decisions: DecisionStore,
    thread_lock: Callable[[str], AbstractAsyncContextManager[None]],
) -> DecisionPath:
    async def path(request: m.DecisionRequest) -> m.DecisionOutcome:
        policy = runtime.policy
        fake_only = policy.model_provider == "fake" and policy.specialist_provider == "fake"
        if request.via != "demo":
            return m.DecisionOutcome(
                outcome="refused", refusal="mode", message="only via=demo in the P00 stub"
            )
        if not fake_only or request.buyer_id != SYSTEM_DEMO:
            return m.DecisionOutcome(
                outcome="refused", refusal="demo_not_allowed", message="demo decisions refused"
            )
        try:
            decision = m.Decision(
                offer_id=request.offer_id,
                buyer_id=SYSTEM_DEMO,
                action=request.action,
                quantity=int(request.quantity) if request.quantity else None,
                reason=request.reason,
                decided_at=runtime.now(),
                via="demo",
            )
        except (ValidationError, ValueError):
            return m.DecisionOutcome(
                outcome="refused", refusal="reason", message="invalid decision request"
            )
        card = await decisions.card(decision.offer_id)
        if card is None:
            return m.DecisionOutcome(
                outcome="refused", refusal="no_pending_card", message="no pending card"
            )
        recorded = await decisions.record_decision(decision)
        if not recorded.first:
            return m.DecisionOutcome(
                outcome="already_decided", decision=recorded.stored, message="already decided"
            )
        config = runtime.run_config(card.thread_id)
        async with thread_lock(card.thread_id):
            snapshot = await runtime.graph.aget_state(cast(Any, config))
            interrupt_id = pending_interrupts(snapshot).get(decision.offer_id)
            if interrupt_id is None:
                return m.DecisionOutcome(
                    outcome="recorded_resume_pending",
                    decision=decision,
                    message="no pending branch",
                )
            await run_graph(
                runtime.graph, Command(resume={interrupt_id: decision.offer_id}), config
            )
        return m.DecisionOutcome(outcome="recorded", decision=decision, message="recorded")

    return path


def new_thread_lock() -> Callable[[str], AbstractAsyncContextManager[None]]:
    locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def lock(thread_id: str) -> AbstractAsyncContextManager[None]:
        return locks[thread_id]

    return lock


# ---------------------------------------------------------------------------
# open_runtime
# ---------------------------------------------------------------------------


def _check_settings(
    settings: WorkerSettings | SlackSettings, policy: PolicySettings, mode: Mode
) -> None:
    """A13.5: refuse a run that needs a missing provider setting (decider mode never refuses)."""
    if mode == "decider":
        return
    if policy.model_provider == "litellm":
        for model_id in (policy.small_model, policy.frontier_model):
            prefix = model_id.split("/", 1)[0]
            if (
                prefix in ("anthropic", "openai")
                and getattr(settings, f"{prefix}_api_key", None) is None
            ):
                raise SettingsRefused(f"RELAY_{prefix.upper()}_API_KEY")
    if policy.specialist_provider == "factory" and not policy.factory_gateway_url:
        raise SettingsRefused("RELAY_FACTORY_GATEWAY_URL")


def _clear_tracing_env() -> None:
    for name in TRACING_ENV:
        os.environ.pop(name, None)


@asynccontextmanager
async def open_runtime(
    *,
    settings: WorkerSettings | SlackSettings,
    mode: Mode,
    postgres: bool,
    now: m.Clock | None = None,
    policy: PolicySettings | None = None,
) -> AsyncIterator[Runtime]:
    from relay_sourcing.bootstrap import (
        wire_approval,
        wire_decision,
        wire_learn,
        wire_ops,
        wire_scout,
        wire_valuation,
    )

    policy = policy or load_settings(PolicySettings)
    _clear_tracing_env()
    clock = now or make_clock(policy)
    sources, categories = load_registry(policy)
    _check_settings(settings, policy, mode)
    async with AsyncExitStack() as stack:
        backing = fakes.InMemoryBacking()
        pools: dict[str, AsyncConnectionPool[AsyncConnection[Any]]] | None = None
        saver: BaseCheckpointSaver[Any]
        if postgres:
            url = (
                settings.decider_database_url
                if isinstance(settings, SlackSettings)
                else settings.database_url
            )
            if url is None:
                raise SettingsRefused(
                    "RELAY_DECIDER_DATABASE_URL"
                    if isinstance(settings, SlackSettings)
                    else "RELAY_DATABASE_URL"
                )
            app_pool = await open_pool(url, name="app")
            stack.push_async_callback(app_pool.close)
            checkpointer, ckpt_pool = await stack.enter_async_context(open_checkpointer_pool(url))
            saver = checkpointer
            pools = {"app": app_pool, "checkpoint": ckpt_pool}
            if mode == "demo":
                decider_url = load_child_secrets("demo_decider").decider_database_url
                if decider_url is not None:
                    decider_pool = await open_pool(decider_url, name="decider")
                    stack.push_async_callback(decider_pool.close)
                    pools["decider"] = decider_pool
            offers: OfferStore = PostgresOfferStore(app_pool)
        else:
            saver = InMemorySaver(serde=make_serde())
            offers = fakes.InMemoryOfferStore(backing)
        raw_chat = build_chat(settings, policy)

        async def spawn(kind: McpKind, extra: Mapping[str, str]) -> "McpClient":
            secrets = load_child_secrets(kind)
            env = child_env(kind, extra, settings=settings, policy=policy, secrets=secrets)
            return await spawn_mcp(kind, env, stack, run_root=policy.data_dir / "run")

        ctx = WireContext(
            mode=mode,
            settings=settings,
            policy=policy,
            now=clock,
            seed=policy.seed,
            sources=sources,
            categories=categories,
            chat=raw_chat,
            offers=offers,
            backing=backing,
            stack=stack,
            pools=pools,
            spawn=spawn,
        )
        scout_w = await wire_scout.provide(ctx)
        valuation_w = await wire_valuation.provide(ctx)
        decision_w = await wire_decision.provide(ctx)
        approval_w = await wire_approval.provide(ctx)
        ops_w = await wire_ops.provide(ctx, decisions=approval_w.decisions)
        learn_w = await wire_learn.provide(ctx)

        chat = metered_chat(
            raw_chat,
            ops_state=ops_w.ops_state,
            telemetry=ops_w.telemetry,
            now=clock,
            trace_content=policy.trace_content,
        )
        value = dataclasses.replace(
            valuation_w.value,
            chat=chat,
            comparables=metered_comparables(
                valuation_w.value.comparables, ops_state=ops_w.ops_state, now=clock
            ),
            specialist=metered_specialist(
                valuation_w.value.specialist, ops_state=ops_w.ops_state, now=clock
            ),
            classical=metered_classical(
                valuation_w.value.classical, ops_state=ops_w.ops_state, now=clock
            ),
        )
        deps = GraphDeps(
            scout=dataclasses.replace(scout_w.scout, chat=chat),
            dedup=scout_w.dedup,
            normalise=dataclasses.replace(scout_w.normalise, chat=chat),
            value=value,
            margin_risk=MarginRiskDeps(offers=offers, decisions=approval_w.decisions),
            critic=CriticDeps(chat=chat),
            rank=RankDeps(offers=offers),
            approval=approval_w.approval,
            learn=learn_w.learn,
            guard=ops_w.guard,
        )
        policies = GraphPolicies(
            trigger=ops_w.trigger_policy,
            scout=scout_w.scout_policy,
            normalise=scout_w.normalise_policy,
            value=valuation_w.value_policy,
            margin_risk=decision_w.margin_risk,
            critic=decision_w.critic,
            rank=decision_w.rank,
            guard=ops_w.guard_policy,
        )
        graph = build_graph(deps, policies, checkpointer=saver)
        yield Runtime(
            settings=settings,
            policy=policy,
            now=clock,
            graph=graph,
            checkpointer=saver,
            deps=deps,
            policies=policies,
            sources=sources,
            ops_state=ops_w.ops_state,
            alerts=ops_w.alerts,
            telemetry=ops_w.telemetry,
            wirings={
                "scout": scout_w,
                "valuation": valuation_w,
                "decision": decision_w,
                "approval": approval_w,
                "ops": ops_w,
                "learn": learn_w,
            },
            backing=backing,
        )


def worker_runtime(
    settings: WorkerSettings,
    *,
    now: m.Clock | None = None,
    policy: PolicySettings | None = None,
) -> AbstractAsyncContextManager[Runtime]:
    return open_runtime(settings=settings, mode="worker", postgres=True, now=now, policy=policy)
