"""S00-AC-16 (settings) and S00-AC-8 (env file ignored): A2 and A3."""

import ast
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from relay_sourcing import config as c

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
P, W, S, F, V, O, T, L, M, C = ["P", "W", "S", "F", "V", "O", "T", "L", "M", "C"]  # noqa: E741

# name -> (default, classes) exactly as the A2 table.
A2: dict[str, tuple[Any, str]] = {
    "model_provider": ("fake", "P V O"),
    "model_prices": (..., "P V"),
    "small_model": ("anthropic/claude-haiku-5-5", "P"),
    "frontier_model": ("anthropic/claude-sonnet-5-5", "P"),
    "embed_model": ("text-embedding-3-small", "P V"),
    "embed_dims": (1536, "P V"),
    "specialist_provider": ("fake", "P V O"),
    "factory_gateway_url": (None, "P V"),
    "factory_timeout_s": (20, "P V"),
    "factory_max_attempts": (3, "P V"),
    "model_timeout_s": (60, "P V"),
    "model_max_attempts": (3, "P V"),
    "scout_max_tokens": (800, "P"),
    "normalise_max_tokens": (600, "P"),
    "critic_max_tokens": (1024, "P"),
    "rag_max_tokens": (1024, "P"),
    "openai_api_key": (None, "W V T L"),
    "anthropic_api_key": (None, "W T L"),
    "factory_proxy_key": (None, "V"),
    "factory_proxy_secret": (None, "V"),
    "database_url": (None, "W V O"),
    "decider_database_url": (None, "S"),
    "train_database_url": (None, "T"),
    "learn_database_url": (None, "L"),
    "admin_database_url": (None, "M"),
    "sources_file": (Path("config/sources.yaml"), "P F"),
    "categories_file": (Path("config/categories.yaml"), "P F V O"),
    "fixtures_dir": (Path("fixtures/feeds"), "P F"),
    "fixture_snapshot": (1, "P F"),
    "max_items_per_run": (50, "P F"),
    "max_fetches_per_run": (20, "P F"),
    "fetch_max_bytes": (1048576, "P F"),
    "fetch_timeout_s": (10, "P F"),
    "page_char_cap": (8000, "P F"),
    "min_price": (Decimal("1.00"), "P"),
    "max_unit_price": (Decimal("20000.00"), "P"),
    "max_quantity": (10000, "P"),
    "est_max_ratio": (Decimal("3.0"), "P V"),
    "run_max_tokens": (200000, "P"),
    "run_max_cost_usd": (Decimal("1.00"), "P"),
    "run_max_steps": (40, "P"),
    "run_deadline_s": (900, "P"),
    "node_timeout_s": (120, "P"),
    "node_max_attempts": (3, "P"),
    "breaker_failures": (3, "P"),
    "breaker_cooldown_s": (1800, "P"),
    "expire_sweep_s": (300, "P"),
    "resume_scan_s": (60, "W"),
    "resume_max_attempts": (3, "P"),
    "schedule_max_concurrent": (4, "W"),
    "fee_table_file": (Path("config/fees.yaml"), "P"),
    "risk_file": (Path("config/risk.yaml"), "P"),
    "min_margin": (Decimal("0.15"), "P"),
    "min_confidence": (Decimal("0.65"), "P"),
    "shortlist_n": (5, "P"),
    "category_cap": (2, "P"),
    "critic_flag_penalty": (Decimal("0.8"), "P"),
    "critic_max_attempts": (2, "P"),
    "stacker_min_n": (50, "P"),
    "comparables_k": (5, "P"),
    "comparables_k_max": (10, "P V"),
    "train_sample": (300, "P"),
    "train_max_cost_usd": (Decimal(10), "P"),
    "holdout_file": (Path("eval/valuation/holdout-v1.json"), "P"),
    "artifacts_dir": (Path("artifacts"), "P V"),
    "data_dir": (Path("data"), "P"),
    "eval_dir": (Path("eval"), "P"),
    "buyers_file": (Path("config/buyers.yaml"), "P O"),
    "approval_ttl_h": (24, "P O"),
    "slack_mode": ("console", "P O"),
    "slack_channel": (None, "P O"),
    "ops_alert_channel": (None, "P"),
    "slack_bot_token": (None, "W S O"),
    "slack_app_token": (None, "S"),
    "slack_signing_secret": (None, "S"),
    "slack_http_host": ("127.0.0.1", "S"),
    "slack_http_port": (3000, "S"),
    "tracing": ("off", "P"),
    "trace_content": (False, "P"),
    "langsmith_api_key": (None, "W S"),
    "refit_min_rows": (200, "L"),
    "refit_tolerance_ratio": (Decimal("0.02"), "L"),
    "eval_min_n": (30, "L"),
    "eval_audit_sample": (20, "L"),
    "eval_max_cost_usd": (Decimal("2.00"), "L"),
    "live_eval_max_cost_usd": (Decimal("1.00"), "L"),
    "eval_window_days": (30, "L"),
    "report_text_cap": (80, "L"),
    "sales_import_max_rows": (10000, "L"),
    "sales_import_max_bytes": (5000000, "L"),
    "synth_sale_lag_min_days": (7, "L"),
    "synth_sale_lag_max_days": (60, "L"),
    "seed": (7, "P F V O"),
    "now": (None, "P F V O"),
    "log_level": ("INFO", "P F V O M"),
}
CLASSES: dict[str, type[Any]] = {
    P: c.PolicySettings,
    W: c.WorkerSettings,
    S: c.SlackSettings,
    F: c.FeedsSettings,
    V: c.ValuationSettings,
    O: c.OpsSettings,
    T: c.TrainSettings,
    L: c.LearnSettings,
    M: c.MigrateSettings,
}
# A2 also lists these per-kind pass-through secrets under class C (ChildSecrets).
CHILD_SECRET_NAMES = {
    "valuation_database_url",
    "ops_database_url",
    "decider_database_url",
    "factory_proxy_key",
    "factory_proxy_secret",
}


def _build(cls: type[Any]) -> Any:
    return cls(_env_file=None)


@pytest.mark.parametrize("name", sorted(A2))
def test_s00_ac16_every_setting_and_default(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RELAY_NOW")  # the conftest fixes the clock; the default is None
    default, tags = A2[name]
    for tag in tags.split():
        instance = _build(CLASSES[tag])
        value = getattr(instance, name)
        if default is ...:
            continue  # MODEL_PRICES has its own test
        if isinstance(default, Decimal):
            assert Decimal(value) == default
        elif default is None:
            assert value is None
        else:
            assert value == default


def test_s00_ac16_model_prices_default() -> None:
    prices = c.PolicySettings(_env_file=None).model_prices
    assert prices["anthropic/claude-haiku-5-5"].input_per_mtok == Decimal("0.10")
    assert prices["anthropic/claude-haiku-5-5"].output_per_mtok == Decimal("0.50")
    assert prices["anthropic/claude-sonnet-5-5"].input_per_mtok == Decimal("2.00")
    assert prices["anthropic/claude-sonnet-5-5"].output_per_mtok == Decimal("10.00")
    assert prices["text-embedding-3-small"].input_per_mtok == Decimal("0.02")
    assert set(prices) == {
        "anthropic/claude-haiku-5-5",
        "anthropic/claude-sonnet-5-5",
        "text-embedding-3-small",
        "fake/small",
        "fake/frontier",
        "fake/hashing-1536",
    }


def test_s00_ac16_class_field_sets_exact() -> None:
    for tag, cls in CLASSES.items():
        expected = {n for n, (_, tags) in A2.items() if tag in tags.split()}
        assert set(cls.model_fields) == expected, tag
    assert set(c.ChildSecrets.model_fields) == CHILD_SECRET_NAMES


def test_s00_ac16_policy_settings_secret_free() -> None:
    import re

    for name, info in c.PolicySettings.model_fields.items():
        assert "SecretStr" not in repr(info.annotation), name
        assert not re.search(r"(_api_key|_proxy_key|_token|_secret|database_url)$", name), name


def test_s00_ac16_secrets_are_secretstr_and_placed() -> None:
    secret_names = {
        n
        for n, (default, tags) in A2.items()
        if n.endswith(("_api_key", "_token", "_secret", "_url"))
        and default is None
        and n != "factory_gateway_url"
    } - {"factory_gateway_url"}
    for name in secret_names | {"slack_app_token", "slack_signing_secret"}:
        for tag in A2[name][1].split():
            assert isinstance(
                getattr(_build(CLASSES[tag]), name, SecretStr("x")), (SecretStr, type(None))
            )
    for cls in CLASSES.values():
        for name, info in cls.model_fields.items():
            is_secret = "SecretStr" in repr(info.annotation)
            should = name.endswith(("_api_key", "_token", "_secret", "database_url", "_proxy_key"))
            assert is_secret == should, f"{cls.__name__}.{name}"
    assert not [
        n
        for n in c.FeedsSettings.model_fields
        if "SecretStr" in repr(c.FeedsSettings.model_fields[n].annotation)
    ]
    assert "database_url" not in c.FeedsSettings.model_fields
    for cls in (c.TrainSettings, c.LearnSettings):
        assert not [n for n in cls.model_fields if n.startswith("factory")]


@pytest.mark.whole_tree
def test_s00_ac16_no_instantiation_at_import() -> None:
    names = {cls.__name__ for cls in CLASSES.values()} | {"ChildSecrets"}
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            for sub in (
                ast.walk(node)
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                else []
            ):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id in names
                ):
                    offenders.append(f"{path.name}:{sub.lineno}")
    assert offenders == []


def test_s00_ac16_bounds_refused() -> None:
    bad: list[dict[str, Any]] = [
        {"category_cap": 6, "shortlist_n": 5},
        {"min_margin": "1.5"},
        {"min_confidence": "-0.1"},
        {"critic_max_attempts": 4},
        {"embed_dims": 512},
        {"comparables_k": 11, "comparables_k_max": 10},
        {"node_max_attempts": 11},
        {"expire_sweep_s": -1},
        {"est_max_ratio": "1"},
        {"critic_flag_penalty": "0"},
        {"slack_mode": "webhook"},
    ]
    for overrides in bad:
        with pytest.raises(ValidationError):
            c.PolicySettings(_env_file=None, **overrides)


def test_s00_ac16_worker_bot_token_only_socket_http() -> None:
    worker = c.WorkerSettings(_env_file=None, slack_bot_token=SecretStr("xoxb-test"))
    console = c.PolicySettings(_env_file=None)
    assert c.worker_bot_token(worker, console) is None
    socket_policy = c.PolicySettings(_env_file=None, slack_mode="socket")
    token = c.worker_bot_token(worker, socket_policy)
    assert token is not None and token.get_secret_value() == "xoxb-test"


def test_s00_ac16_repr_masks_secrets() -> None:
    worker = c.WorkerSettings(
        _env_file=None,
        anthropic_api_key=SecretStr("sk-ant-REALLYSECRET1234567890"),
        database_url=SecretStr("postgresql://u:pw@h/db"),
    )
    shown = repr(worker) + str(worker) + worker.model_dump_json()
    assert "REALLYSECRET" not in shown and "pw@h" not in shown


def test_s00_ac16_no_max_spread_ratio() -> None:
    for cls in CLASSES.values():
        assert "max_spread_ratio" not in cls.model_fields


def test_s00_ac16_expire_sweep_zero_disables() -> None:
    assert c.PolicySettings(_env_file=None, expire_sweep_s=0).expire_sweep_enabled is False
    assert c.PolicySettings(_env_file=None).expire_sweep_enabled is True
    with pytest.raises(ValidationError):
        c.PolicySettings(_env_file=None, expire_sweep_s=-1)


_ALL_CHILD_ENV = {
    "RELAY_VALUATION_DATABASE_URL": "postgresql://v@127.0.0.1/db",
    "RELAY_OPS_DATABASE_URL": "postgresql://o@127.0.0.1/db",
    "RELAY_DECIDER_DATABASE_URL": "postgresql://d@127.0.0.1/db",
    "RELAY_FACTORY_PROXY_KEY": "key-1",
    "RELAY_FACTORY_PROXY_SECRET": "secret-1",
}


def test_s00_ac16_child_secrets_loaded_per_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in _ALL_CHILD_ENV.items():
        monkeypatch.setenv(name, value)
    assert not issubclass(c.ChildSecrets, c.BaseSettings)
    for kind, fields in c.CHILD_SECRET_FIELDS.items():
        secrets = c.load_child_secrets(kind)
        present = {n for n in c.ChildSecrets.model_fields if getattr(secrets, n) is not None}
        assert present == set(fields), kind
    assert c.CHILD_SECRET_FIELDS["feeds"] == frozenset()
    assert c.CHILD_SECRET_FIELDS["demo_decider"] == frozenset({"decider_database_url"})
    # A spy on the per-kind loader classes: nothing outside the kind's fields is read.
    seen: list[set[str]] = []
    for loader in c._CHILD_LOADERS.values():
        original = loader.__init__  # type: ignore[misc]

        def spy(self: Any, *a: Any, _o: Any = original, **kw: Any) -> None:
            _o(self, *a, **kw)
            seen.append(set(type(self).model_fields))

        monkeypatch.setattr(loader, "__init__", spy)
    c.load_child_secrets("demo_decider")
    assert seen == [{"decider_database_url"}]


def test_s00_ac8_env_file_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text(
        "RELAY_ANTHROPIC_API_KEY=sk-ant-NOT-A-REAL-KEY-0000000000\nRELAY_MIN_PRICE=9\n"
        "RELAY_DECIDER_DATABASE_URL=postgresql://d@127.0.0.1/db\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert c.WorkerSettings(_env_file=None).anthropic_api_key is None
    # Sanity: an explicit read of the file would see the key.
    assert c.WorkerSettings(_env_file=".env").anthropic_api_key is not None
    # Under the conftest (RELAY_ENV_FILE=""), the loaders never read it.
    assert c.env_file() is None
    assert c.load_settings(c.WorkerSettings).anthropic_api_key is None
    assert c.load_settings(c.PolicySettings).min_price == Decimal("1.00")
    assert c.load_child_secrets("expire").decider_database_url is None
    monkeypatch.setenv("RELAY_ENV_FILE", ".env")
    assert c.load_settings(c.PolicySettings).min_price == Decimal("9.00")


def test_s00_ac16_model_prices_json_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "RELAY_MODEL_PRICES",
        json.dumps({"x/y": {"input_per_mtok": "1.5", "output_per_mtok": "2"}}),
    )
    prices = c.PolicySettings(_env_file=None).model_prices
    assert prices == {
        "x/y": c.ModelPrice(input_per_mtok=Decimal("1.5"), output_per_mtok=Decimal(2))
    }


def test_s00_ac16_embed_dims_accepts_env_string(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAY_EMBED_DIMS", "1536")
    assert c.ValuationSettings(_env_file=None).embed_dims == 1536
    assert c.PolicySettings(_env_file=None).embed_dims == 1536
    monkeypatch.setenv("RELAY_EMBED_DIMS", "512")
    for cls in (c.ValuationSettings, c.PolicySettings):
        with pytest.raises(ValidationError):
            cls(_env_file=None)


def test_s00_ac9_valuation_child_env_loads_in_child_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from relay_sourcing.bootstrap import common

    env = common.child_env(
        "valuation", {}, settings=c.WorkerSettings(_env_file=None),
        policy=c.PolicySettings(_env_file=None), secrets=c.ChildSecrets(), base_env={},
    )  # fmt: skip
    for key in [k for k in list(__import__("os").environ) if k.startswith("RELAY_")]:
        monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    child = c.ValuationSettings()
    assert child.embed_dims == 1536 and child.model_prices
