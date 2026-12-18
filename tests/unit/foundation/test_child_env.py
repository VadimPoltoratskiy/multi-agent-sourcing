"""S00-AC-9: child process environments (ADR-010, SEC-SECRET, CROSS-PLAN P8, P17, P18, R4)."""

import dataclasses
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr

from relay_sourcing import config as c
from relay_sourcing.bootstrap import common
from relay_sourcing.domain.text import SECRET_PATTERNS

BASELINE_KEYS = {"PATH", "LANG", "LC_ALL", "TZ", "PYTHONPATH"}
SDK_DEFAULTS = {"HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER"}
SECRET_ENV = {
    "RELAY_VALUATION_DATABASE_URL": "postgresql://valuation@127.0.0.1:5432/v",
    "RELAY_OPS_DATABASE_URL": "postgresql://ops@127.0.0.1:5432/o",
    "RELAY_DECIDER_DATABASE_URL": "postgresql://decider@127.0.0.1:5432/d",
    "RELAY_FACTORY_PROXY_KEY": "factory-key-1",
    "RELAY_FACTORY_PROXY_SECRET": "factory-secret-1",
}
BIG_ENV = {
    "PATH": "/usr/bin:/bin",
    "LANG": "C",
    "LC_ALL": "C",
    "TZ": "UTC",
    "PYTHONPATH": "/x",
    "OPENAI_API_KEY": "sk-proj-aaaaaaaaaaaaaaaaaaaaaaaa",
    "RELAY_ANTHROPIC_API_KEY": "sk-ant-bbbbbbbbbbbbbbbbbbbbbbbb",
    "SLACK_BOT_TOKEN": "xoxb-1-2-abc",
    "RELAY_DATABASE_URL": "postgresql://u:pw@h/db",
    "AWS_SECRET_ACCESS_KEY": "wJalrXUtnFEMI",
    "RELAY_MIN_PRICE": "9",
    "RELAY_SOURCES_FILE": "/evil.yaml",
    **SECRET_ENV,
}


def _worker(**kw: Any) -> c.WorkerSettings:
    return c.WorkerSettings(
        _env_file=None,
        openai_api_key=SecretStr("sk-proj-cccccccccccccccccccccccc"),
        anthropic_api_key=SecretStr("sk-ant-dddddddddddddddddddddddd"),
        slack_bot_token=SecretStr("xoxb-9-8-xyz"),
        database_url=SecretStr("postgresql://worker@127.0.0.1:5432/w"),
        **kw,
    )


def _policy(**kw: Any) -> c.PolicySettings:
    return c.PolicySettings(_env_file=None, **kw)


def _secrets(kind: c.ChildSecretKind) -> c.ChildSecrets:
    fields = c.CHILD_SECRET_FIELDS[kind]
    values = {
        "valuation_database_url": SecretStr(SECRET_ENV["RELAY_VALUATION_DATABASE_URL"]),
        "ops_database_url": SecretStr(SECRET_ENV["RELAY_OPS_DATABASE_URL"]),
        "decider_database_url": SecretStr(SECRET_ENV["RELAY_DECIDER_DATABASE_URL"]),
        "factory_proxy_key": SecretStr("factory-key-1"),
        "factory_proxy_secret": SecretStr("factory-secret-1"),
    }
    return c.ChildSecrets(**{k: v for k, v in values.items() if k in fields})


def _env(kind: Any, extra: Mapping[str, str] | None = None, **kw: Any) -> dict[str, str]:
    return common.child_env(
        kind,
        extra or {},
        settings=kw.pop("settings", _worker()),
        policy=kw.pop("policy", _policy()),
        secrets=kw.pop("secrets", _secrets(kind)),
        base_env=BIG_ENV,
    )


def test_s00_ac9_feeds_child_env_allow_list() -> None:
    env = _env("feeds")
    allowed = common.CHILD_ENV_KEYS["feeds"] | BASELINE_KEYS
    assert set(env) <= allowed
    assert set(env) >= common.CHILD_ENV_KEYS["feeds"]  # every listed key is delivered
    merged = common.merged_child_env(env)
    assert set(merged) <= allowed | SDK_DEFAULTS
    for value in env.values():
        assert not any(p.search(value) for p in SECRET_PATTERNS)
    for name in (
        "RELAY_DATABASE_URL",
        "RELAY_OPENAI_API_KEY",
        "RELAY_SLACK_BOT_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
    ):
        assert name not in env


def test_s00_ac9_values_come_from_settings_not_env() -> None:
    feeds = _env("feeds")
    assert feeds["RELAY_SOURCES_FILE"] == os.path.abspath("config/sources.yaml")  # not /evil.yaml
    assert "RELAY_MIN_PRICE" not in feeds
    expire = _env("expire")
    assert expire["RELAY_MIN_PRICE"] == "1.00"  # the parent's PolicySettings, not RELAY_MIN_PRICE=9
    assert expire["RELAY_SOURCES_FILE"] == os.path.abspath("config/sources.yaml")
    custom = _env("feeds", policy=_policy(page_char_cap=1234, trace_content=True))
    assert custom["RELAY_PAGE_CHAR_CAP"] == "1234"
    full = _env("expire", policy=_policy(trace_content=True, seed=11, node_timeout_s=90))
    assert full["RELAY_TRACE_CONTENT"] == "true" and full["RELAY_SEED"] == "11"
    assert full["RELAY_NOW"] == "2026-12-17T09:00:00.000000Z"  # the conftest's fixed clock


def test_s00_ac9_paths_absolute(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for kind in ("feeds", "valuation", "ops", "expire"):
        env = _env(kind)
        paths = {k: v for k, v in env.items() if k.endswith(("_FILE", "_DIR"))}
        assert paths or kind == "ops"
        for key, value in paths.items():
            assert os.path.isabs(value), key
            assert value.startswith(os.path.abspath(".")), key


def test_s00_ac9_valuation_ops_expire_child_env() -> None:
    valuation = _env("valuation")
    assert valuation["RELAY_DATABASE_URL"] == SECRET_ENV["RELAY_VALUATION_DATABASE_URL"]
    assert valuation["RELAY_OPENAI_API_KEY"].startswith("sk-proj-")
    assert (valuation["RELAY_FACTORY_PROXY_KEY"], valuation["RELAY_FACTORY_PROXY_SECRET"]) == (
        "factory-key-1",
        "factory-secret-1",
    )
    assert set(valuation) <= common.CHILD_ENV_KEYS["valuation"] | BASELINE_KEYS
    assert "RELAY_SLACK_BOT_TOKEN" not in valuation and "RELAY_MODEL_PRICES" in valuation
    ops = _env("ops")
    assert ops["RELAY_DATABASE_URL"] == SECRET_ENV["RELAY_OPS_DATABASE_URL"]
    assert "RELAY_SLACK_BOT_TOKEN" not in ops  # console mode: no bot token
    assert "RELAY_OPENAI_API_KEY" not in ops and "RELAY_FACTORY_PROXY_KEY" not in ops
    assert set(ops) <= common.CHILD_ENV_KEYS["ops"] | BASELINE_KEYS
    socket_ops = _env("ops", policy=_policy(slack_mode="socket"))
    assert socket_ops["RELAY_SLACK_BOT_TOKEN"] == "xoxb-9-8-xyz"
    expire = _env("expire")
    assert expire["RELAY_DECIDER_DATABASE_URL"] == SECRET_ENV["RELAY_DECIDER_DATABASE_URL"]
    assert expire["RELAY_OPS_DATABASE_URL"] == SECRET_ENV["RELAY_OPS_DATABASE_URL"]
    assert "RELAY_DATABASE_URL" not in expire  # never under the generic name (P8)
    assert "RELAY_SLACK_BOT_TOKEN" not in expire
    assert "RELAY_FACTORY_PROXY_KEY" not in expire and "RELAY_OPENAI_API_KEY" not in expire
    assert set(expire) <= common.CHILD_ENV_KEYS["expire"] | BASELINE_KEYS
    assert (
        _env("expire", policy=_policy(slack_mode="http"))["RELAY_SLACK_BOT_TOKEN"] == "xoxb-9-8-xyz"
    )
    assert "RELAY_LANGSMITH_API_KEY" not in expire
    for kind in ("feeds", "ops", "expire"):  # the factory secrets belong to the valuation kind only
        assert "RELAY_FACTORY_PROXY_SECRET" not in _env(kind)


def test_s00_ac9_child_class_fields_equal_allow_list() -> None:
    for kind, cls in (
        ("feeds", c.FeedsSettings),
        ("valuation", c.ValuationSettings),
        ("ops", c.OpsSettings),
    ):
        keys = {
            k.removeprefix("RELAY_") for k in common.CHILD_ENV_KEYS[kind] if k.startswith("RELAY_")
        }  # type: ignore[index]
        assert {f.upper() for f in cls.model_fields} == keys, kind


def test_s00_ac9_extra_env_outside_allow_list_refused() -> None:
    with pytest.raises(ValueError, match="RELAY_DATABASE_URL"):
        _env("feeds", {"RELAY_DATABASE_URL": "postgresql://x"})
    with pytest.raises(ValueError, match="AWS_SECRET_ACCESS_KEY"):
        _env("valuation", {"AWS_SECRET_ACCESS_KEY": "x"})
    overridden = _env(
        "feeds", {"RELAY_PAGE_CHAR_CAP": "77", "RELAY_SOURCES_FILE": "rel/sources.yaml"}
    )
    assert overridden["RELAY_PAGE_CHAR_CAP"] == "77"
    assert overridden["RELAY_SOURCES_FILE"] == os.path.abspath("rel/sources.yaml")


def test_s00_ac9_child_cwd_has_no_env_file(tmp_path: Path) -> None:
    env = _env("feeds")
    params = common.child_params("feeds", env, tmp_path / "run")
    cwd = Path(params.cwd)
    assert cwd.is_dir() and cwd.parent == tmp_path / "run" and list(cwd.iterdir()) == []
    assert not (cwd / ".env").exists()
    assert params.command == sys.executable
    assert params.args == ["-m", "relay_sourcing.mcp_servers.feeds"]
    assert params.env == env


def test_s00_ac9_child_settings_env_file_none() -> None:
    for cls in (c.FeedsSettings, c.ValuationSettings, c.OpsSettings):
        assert cls.model_config["env_file"] is None
    for cls in (
        c.PolicySettings,
        c.WorkerSettings,
        c.SlackSettings,
        c.TrainSettings,
        c.LearnSettings,
        c.MigrateSettings,
        *c._CHILD_LOADERS.values(),
    ):
        assert cls.model_config["env_file"] == ".env"


def test_s00_ac9_child_env_refuses_foreign_secrets() -> None:
    foreign = c.ChildSecrets(
        decider_database_url=SecretStr("postgresql://decider-secret@127.0.0.1/d")
    )
    with pytest.raises(ValueError, match="decider_database_url") as caught:
        common.child_env(
            "valuation", {}, settings=_worker(), policy=_policy(), secrets=foreign, base_env={}
        )
    assert "decider-secret" not in str(caught.value)
    with pytest.raises(ValueError, match="valuation_database_url"):
        common.child_env(
            "ops",
            {},
            settings=_worker(),
            policy=_policy(),
            base_env={},
            secrets=c.ChildSecrets(valuation_database_url=SecretStr("postgresql://v@h/d")),
        )


def test_s00_ac9_spawn_loads_only_its_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in SECRET_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("RELAY_ENV_FILE", "")
    # With secrets=None the child env loads exactly the kind's secrets.
    env = common.child_env("ops", {}, settings=_worker(), policy=_policy(), base_env={})
    assert env["RELAY_DATABASE_URL"] == SECRET_ENV["RELAY_OPS_DATABASE_URL"]
    assert "RELAY_DECIDER_DATABASE_URL" not in env
    feeds = common.child_env("feeds", {}, settings=_worker(), policy=_policy(), base_env={})
    assert not any("DATABASE_URL" in k for k in feeds)


def _walk(obj: Any, needle: str, seen: set[int], depth: int = 0) -> bool:
    if depth > 8 or id(obj) in seen:
        return False
    seen.add(id(obj))
    if isinstance(obj, SecretStr):
        return needle in obj.get_secret_value()
    if isinstance(obj, str):
        return needle in obj
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return any(
            _walk(getattr(obj, f.name), needle, seen, depth + 1) for f in dataclasses.fields(obj)
        )
    if isinstance(obj, BaseModel):
        return any(_walk(v, needle, seen, depth + 1) for v in obj.__dict__.values())
    if isinstance(obj, dict):
        return any(_walk(v, needle, seen, depth + 1) for v in obj.values())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_walk(v, needle, seen, depth + 1) for v in obj)
    return False


@pytest.mark.whole_tree
async def test_s00_ac9_runtime_loads_child_secrets_per_kind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in SECRET_ENV.items():
        monkeypatch.setenv(name, value)
    kinds: list[str] = []
    original = common.load_child_secrets

    def spy(kind: c.ChildSecretKind) -> c.ChildSecrets:
        kinds.append(kind)
        return original(kind)

    monkeypatch.setattr(common, "load_child_secrets", spy)
    captured: dict[str, Any] = {}

    async def fake_spawn(
        kind: Any, env: Mapping[str, str], stack: Any, *, run_root: Any = None
    ) -> str:
        captured[kind] = dict(env)
        return f"client-{kind}"

    monkeypatch.setattr(common, "spawn_mcp", fake_spawn)
    from relay_sourcing.bootstrap import wire_scout

    holder: dict[str, Any] = {}
    real_provide = wire_scout.provide

    async def grab(ctx: Any) -> Any:
        holder["ctx"] = ctx
        return await real_provide(ctx)

    monkeypatch.setattr(wire_scout, "provide", grab)
    for mode in ("demo", "worker"):
        kinds.clear()
        async with common.open_runtime(
            settings=_worker(),
            mode=mode,
            postgres=False,
            policy=_policy(),  # type: ignore[arg-type]
        ) as runtime:
            # Nothing is loaded until a child is spawned; the worker spawns feeds-mcp in provide().
            initial = ["feeds"] if mode == "worker" else []
            assert kinds == initial
            ctx = holder["ctx"]
            for kind in ("valuation", "ops", "feeds"):
                await ctx.spawn(kind, {})
            assert kinds == [*initial, "valuation", "ops", "feeds"]
            assert "expire" not in kinds and "demo_decider" not in kinds
            decider = SECRET_ENV["RELAY_DECIDER_DATABASE_URL"]
            for holder_obj in (
                runtime.settings,
                runtime.policy,
                runtime.deps,
                runtime.policies,
                runtime.wirings,
                ctx,
            ):
                assert not _walk(holder_obj, decider, set()), type(holder_obj).__name__
    assert captured["valuation"]["RELAY_DATABASE_URL"] == SECRET_ENV["RELAY_VALUATION_DATABASE_URL"]
    assert captured["ops"]["RELAY_DATABASE_URL"] == SECRET_ENV["RELAY_OPS_DATABASE_URL"]
    assert not any("DATABASE_URL" in k for k in captured["feeds"])
    with pytest.raises(ValueError, match="RELAY_ANTHROPIC_API_KEY"):
        await ctx.spawn("feeds", {"RELAY_ANTHROPIC_API_KEY": "x"})


@pytest.mark.whole_tree
def test_s00_ac9_demo_postgres_requests_demo_decider_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from relay_sourcing.bootstrap import demo

    kinds: list[str] = []
    original = demo.load_child_secrets

    def spy(kind: c.ChildSecretKind) -> c.ChildSecrets:
        kinds.append(kind)
        return original(kind)

    monkeypatch.setattr(demo, "load_child_secrets", spy)
    monkeypatch.setenv("RELAY_DATABASE_URL", "postgresql://app@127.0.0.1:55432/relay")
    monkeypatch.setenv(
        "RELAY_DECIDER_DATABASE_URL", "postgresql://decider@db.example.com:5432/relay"
    )
    assert demo.main(["--postgres"]) == 2
    assert kinds == ["demo_decider"]


@pytest.mark.whole_tree
async def test_s00_ac9_open_runtime_clears_ambient_tracing_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = (
        "LANGSMITH_TRACING",
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_TRACING",
    )
    for name in names:
        monkeypatch.setenv(name, "true")
    seen: list[set[str]] = []
    real_build = common.build_graph

    def spy(*args: Any, **kwargs: Any) -> Any:
        # P05's `configure_tracing` turns the ambient values into an explicit `false`.
        seen.append({n for n in names if os.environ.get(n) not in (None, "false")})
        return real_build(*args, **kwargs)

    monkeypatch.setattr(common, "build_graph", spy)
    async with common.open_runtime(
        settings=_worker(), mode="demo", postgres=False, policy=_policy(tracing="off")
    ):
        pass
    assert seen == [set()]
    for kind in ("feeds", "valuation", "ops", "expire"):
        for name in names:
            assert name not in _env(kind)


@pytest.mark.whole_tree
async def test_s00_ac9_spawn_takes_extra_only(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_spawn(
        kind: Any, env: Mapping[str, str], stack: Any, *, run_root: Any = None
    ) -> str:
        captured[kind] = dict(env)
        return "client"

    monkeypatch.setattr(common, "spawn_mcp", fake_spawn)
    from relay_sourcing.bootstrap import wire_scout

    holder: dict[str, Any] = {}
    real_provide = wire_scout.provide

    async def grab(ctx: Any) -> Any:
        holder["ctx"] = ctx
        return await real_provide(ctx)

    monkeypatch.setattr(wire_scout, "provide", grab)
    settings, policy = _worker(), _policy()
    async with common.open_runtime(settings=settings, mode="demo", postgres=False, policy=policy):
        ctx = holder["ctx"]
        await ctx.spawn("feeds", {})
        expected = common.child_env(
            "feeds",
            {},
            settings=settings,
            policy=policy,
            secrets=c.ChildSecrets(),
            base_env=os.environ,
        )
        assert captured["feeds"] == expected  # built through child_env, nothing else
        with pytest.raises(ValueError, match="allow-list"):
            await ctx.spawn("feeds", dict(BIG_ENV))  # a full env passed as `extra` is refused
        assert "RELAY_OPENAI_API_KEY" not in captured["feeds"]
