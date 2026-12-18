"""T6: ops wiring, tracing modes, the LangSmith masking hook, policy-driven values."""

import ast
import logging
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import langsmith
import pytest
from langchain_core.tracers.langchain import LangChainTracer
from pydantic import SecretStr

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.postgres.ops_state import PostgresOpsState
from relay_sourcing.adapters.tracing import NoopTelemetry, OtelTelemetry
from relay_sourcing.bootstrap import common, wire_ops
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings
from relay_sourcing.domain import models as m

ROOT = Path(__file__).resolve().parents[3]
NAMES = wire_ops.TRACING_ENV_NAMES


@pytest.fixture(autouse=True)
def _tracing_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in NAMES:
        monkeypatch.setenv(name, "ambient")  # restored on teardown
    yield
    langsmith.utils.get_env_var.cache_clear()  # type: ignore[attr-defined]
    langsmith.configure(client=None)


def make_ctx(
    settings: WorkerSettings | SlackSettings,
    policy: PolicySettings,
    stack: AsyncExitStack,
    **overrides: Any,
) -> common.WireContext:
    sources, categories = common.load_registry(policy)
    backing = fakes.InMemoryBacking()
    fields: dict[str, Any] = {
        "mode": "worker",
        "settings": settings,
        "policy": policy,
        "now": fakes.fixed_clock(datetime(2026, 12, 17, 9, tzinfo=UTC)),
        "seed": policy.seed,
        "sources": sources,
        "categories": categories,
        "chat": fakes.FakeChat(),
        "offers": fakes.InMemoryOfferStore(backing),
        "backing": backing,
        "stack": stack,
        "pools": None,
        "spawn": None,
    }
    fields.update(overrides)
    return common.WireContext(**fields)


def worker(**values: Any) -> WorkerSettings:
    return WorkerSettings(_env_file=None, **values)


def env_values() -> list[str | None]:
    import os

    return [os.environ.get(name) for name in NAMES]


@pytest.mark.parametrize("content", [False, True])
@pytest.mark.parametrize("mode", ["off", "console", "otlp", "langsmith"])
async def test_s05_ac25_tracing_modes_and_no_litellm_callbacks(
    mode: str,
    content: bool,
    settings_factory: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = settings_factory(PolicySettings, tracing=mode, trace_content=content)
    settings = worker(langsmith_api_key=SecretStr("lsv2_pt_testkey"))
    original = wire_ops.configure_tracing
    monkeypatch.setattr(
        wire_ops, "configure_tracing", lambda p, s: original(p, s, auto_batch_tracing=False)
    )
    async with AsyncExitStack() as stack:
        wiring = await wire_ops.provide(
            make_ctx(settings, policy, stack),
            decisions=fakes.InMemoryDecisionStore(fakes.InMemoryBacking()),
        )
        telemetry = wiring.telemetry
        if mode == "off":
            assert isinstance(telemetry, NoopTelemetry)
        else:
            assert isinstance(telemetry, OtelTelemetry)
        if mode == "langsmith":
            exporter: Any = telemetry.exporter  # type: ignore[attr-defined]
            assert exporter._endpoint == "https://api.smith.langchain.com/otel/v1/traces"
            assert exporter._client._headers["x-api-key"] == "lsv2_pt_testkey"
        expected = "true" if (mode == "langsmith" and content) else "false"
        assert env_values() == [expected] * 4
    # Closing the stack shut the telemetry down cleanly.


def test_s05_ac25_no_litellm_callbacks_in_source() -> None:
    forbidden = {"callbacks", "success_callback", "failure_callback", "_async_success_callback"}
    for directory in ("bootstrap", "adapters"):
        for path in (ROOT / "src" / "relay_sourcing" / directory).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in forbidden:
                    base = ast.unparse(node.value)
                    assert "litellm" not in base, f"{path.name}: {ast.unparse(node)}"
                if isinstance(node, ast.Name) and node.id in forbidden - {"callbacks"}:
                    pytest.fail(f"{path.name}: {node.id}")


def test_s05_ac25_litellm_not_imported_by_provide() -> None:
    script = (
        "import asyncio, sys\n"
        "from contextlib import AsyncExitStack\n"
        "from datetime import UTC, datetime\n"
        "from relay_sourcing.adapters import fakes\n"
        "from relay_sourcing.bootstrap import common, wire_ops\n"
        "from relay_sourcing.config import PolicySettings, WorkerSettings\n"
        "async def go():\n"
        "    policy = PolicySettings(_env_file=None); settings = WorkerSettings(_env_file=None)\n"
        "    sources, categories = common.load_registry(policy)\n"
        "    backing = fakes.InMemoryBacking()\n"
        "    async with AsyncExitStack() as stack:\n"
        "        ctx = common.WireContext(mode='worker', settings=settings, policy=policy,\n"
        "            now=fakes.fixed_clock(datetime(2026,12,17,tzinfo=UTC)), seed=7,\n"
        "            sources=sources,\n"
        "            categories=categories, chat=fakes.FakeChat(),\n"
        "            offers=fakes.InMemoryOfferStore(backing), backing=backing, stack=stack,\n"
        "            pools=None, spawn=None)\n"
        "        await wire_ops.provide(ctx, decisions=fakes.InMemoryDecisionStore(backing))\n"
        "asyncio.run(go())\n"
        "assert 'litellm' not in sys.modules, 'litellm imported'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, cwd=ROOT, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("mode", "content", "expected"),
    [
        ("off", False, "false"),
        ("off", True, "false"),
        ("console", True, "false"),
        ("otlp", True, "false"),
        ("langsmith", False, "false"),
        ("langsmith", True, "true"),
    ],
)
def test_s05_ac25_all_tracing_env_names_set(
    mode: str, content: bool, expected: str, settings_factory: Callable[..., Any]
) -> None:
    import os

    for name in NAMES:
        os.environ[name] = "true"  # ambient values, all four
    assert langsmith.utils.tracing_is_enabled() is True  # warms the env-read cache with `true`
    policy = settings_factory(PolicySettings, tracing=mode, trace_content=content)
    client = wire_ops.configure_tracing(
        policy, worker(langsmith_api_key=SecretStr("lsv2_pt_testkey")), auto_batch_tracing=False
    )
    assert env_values() == [expected] * 4
    assert langsmith.utils.tracing_is_enabled() is (expected == "true")
    assert (client is not None) == (expected == "true")


def test_s05_ac25_langsmith_without_key_keeps_auto_tracing_off(
    settings_factory: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    policy = settings_factory(PolicySettings, tracing="langsmith", trace_content=True)
    assert wire_ops.configure_tracing(policy, worker()) is None
    assert env_values() == ["false"] * 4 and "RELAY_LANGSMITH_API_KEY" in caplog.text


def test_s05_ac25_langsmith_hook_masks_auto_traces(settings_factory: Callable[..., Any]) -> None:
    policy = settings_factory(PolicySettings, tracing="langsmith", trace_content=True)
    client = wire_ops.configure_tracing(
        policy, worker(langsmith_api_key=SecretStr("lsv2_pt_testkey")), auto_batch_tracing=False
    )
    assert client is not None
    assert LangChainTracer().client is client  # runtime precedence (D16)
    payload = {
        "messages": [
            "CONTENT-MARKER key lsv2_pt_planted_secret_123 and sk-ant-api03-ABCDEFGHIJKLMNOPQRST"
        ],
        "nested": {"long": "y" * 9000, "num": 3},
    }
    for hook in (client._hide_inputs, client._hide_outputs):
        masked = hook(payload)
        text = repr(masked)
        assert "lsv2_pt_planted_secret_123" not in text and "sk-ant-api03" not in text
        assert "CONTENT-MARKER" in text  # masking, not blanking
        assert len(masked["nested"]["long"]) == 4000 and masked["nested"]["num"] == 3
    assert client._hide_metadata is True


async def test_s05_ac12_looser_source_removed_at_wiring(
    settings_factory: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    policy = settings_factory(PolicySettings)
    async with AsyncExitStack() as stack:
        ctx = make_ctx(worker(), policy, stack)
        loose = ctx.sources["feed:demo-deals"].model_copy(
            update={"budget": m.SourceBudgetOverride(max_tokens=policy.run_max_tokens + 1)}
        )
        ctx = make_ctx(worker(), policy, stack, sources={**ctx.sources, "feed:demo-deals": loose})
        wiring = await wire_ops.provide(ctx, decisions=fakes.InMemoryDecisionStore(ctx.backing))  # type: ignore[arg-type]
    assert "feed:demo-deals" not in wiring.trigger_policy.sources
    assert "supplier:demo-pricelist" in wiring.trigger_policy.sources
    record = next(r for r in caplog.records if "source removed" in r.getMessage())
    assert "feed:demo-deals" in record.getMessage() and "max_tokens" in record.getMessage()


async def test_s05_ac27_slack_poster_built_only_in_socket_or_http(
    settings_factory: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[str] = []

    class Stub:
        async def post_text(self, channel: str, text: str) -> None:
            return None

    monkeypatch.setattr(wire_ops, "slack_poster", lambda token: built.append(token) or Stub())
    reads: list[int] = []

    def spy_token(settings: WorkerSettings, policy: PolicySettings) -> SecretStr:
        reads.append(1)
        return SecretStr("xoxb-spy")

    monkeypatch.setattr(wire_ops, "worker_bot_token", spy_token)

    for mode, channel, expected_built in (
        ("console", "C-OPS", False),
        ("socket", None, False),
        ("socket", "C-OPS", True),
        ("http", "C-OPS", True),
    ):
        built.clear()
        reads.clear()
        policy = settings_factory(PolicySettings, slack_mode=mode, ops_alert_channel=channel)
        async with AsyncExitStack() as stack:
            ctx = make_ctx(worker(), policy, stack)
            wiring = await wire_ops.provide(ctx, decisions=fakes.InMemoryDecisionStore(ctx.backing))  # type: ignore[arg-type]
        assert isinstance(wiring.alerts, OpsAlerts)
        assert bool(built) is expected_built
        if mode == "console":
            assert reads == []  # the worker never even reads the token


async def test_s05_ac12_wire_ops_policy_settings_and_pools(
    settings_factory: Callable[..., Any],
) -> None:
    policy = settings_factory(
        PolicySettings, run_max_tokens=1234, max_items_per_run=7, node_max_attempts=2
    )
    slack = settings_factory(SlackSettings)  # decider settings: no policy values of its own
    pool = object()
    async with AsyncExitStack() as stack:
        ctx = make_ctx(
            slack, policy, stack, mode="decider", pools={"app": pool, "checkpoint": object()}
        )
        wiring = await wire_ops.provide(
            ctx, decisions=fakes.InMemoryDecisionStore(fakes.InMemoryBacking())
        )
    limits = wiring.trigger_policy.global_limits
    assert (limits.max_tokens, limits.max_items_per_run) == (1234, 7)
    assert wiring.guard_policy.node_max_attempts == 2
    assert wiring.guard_policy.retry_exempt == frozenset({"approval"})
    assert isinstance(wiring.ops_state, PostgresOpsState) and wiring.ops_state._pool is pool
    assert wiring.guard.jitter is None and wiring.guard.ops_state is wiring.ops_state
    assert wiring.guard_policy.node_timeout_s == Decimal(policy.node_timeout_s)


async def test_open_ops_only_needs_database_url() -> None:
    async with AsyncExitStack() as stack:
        with pytest.raises(common.SettingsRefused, match="RELAY_DATABASE_URL"):
            await wire_ops.open_ops_only(
                worker(),
                stack=stack,
                now=fakes.fixed_clock(
                    __import__("datetime").datetime.now(__import__("datetime").UTC)
                ),
            )
