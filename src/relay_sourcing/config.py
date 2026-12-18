"""Settings classes (A2, A3) and config-file loaders. Only `bootstrap` and `mcp_servers` use it.

Settings are instantiated inside functions only (never at import). `PolicySettings` is
secret-free by construction; secrets live in the per-process classes (SEC-SECRET).
"""

import os
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from relay_sourcing.domain.models import (
    CATEGORIES,
    UTC_DT,
    Category,
    Dec,
    ModelPrice,
    Money,
    SourceConfig,
    SourceId,
)

_DEFAULT_PRICES: dict[str, ModelPrice] = {
    "anthropic/claude-haiku-5-5": ModelPrice(
        input_per_mtok=Decimal("0.10"), output_per_mtok=Decimal("0.50")
    ),
    "anthropic/claude-sonnet-5-5": ModelPrice(
        input_per_mtok=Decimal("2.00"), output_per_mtok=Decimal("10.00")
    ),
    "text-embedding-3-small": ModelPrice(
        input_per_mtok=Decimal("0.02"), output_per_mtok=Decimal("0.00")
    ),
    "fake/small": ModelPrice(input_per_mtok=Decimal("0.10"), output_per_mtok=Decimal("0.50")),
    "fake/frontier": ModelPrice(input_per_mtok=Decimal("2.00"), output_per_mtok=Decimal("10.00")),
    "fake/hashing-1536": ModelPrice(input_per_mtok=Decimal(0), output_per_mtok=Decimal(0)),
}


def default_model_prices() -> dict[str, ModelPrice]:
    return dict(_DEFAULT_PRICES)


_PROCESS = SettingsConfigDict(
    env_prefix="RELAY_", frozen=True, extra="ignore", env_file=".env", env_file_encoding="utf-8"
)
_CHILD = SettingsConfigDict(env_prefix="RELAY_", frozen=True, extra="ignore", env_file=None)


def _check_dims(value: int) -> int:
    if value != 1536:
        raise ValueError("EMBED_DIMS must equal 1536")
    return value


class PolicySettings(BaseSettings):
    """Every non-secret tunable shared by processes (CROSS-PLAN P16). No SecretStr here."""

    model_config = _PROCESS

    model_provider: Literal["fake", "litellm"] = "fake"
    small_model: str = "anthropic/claude-haiku-5-5"
    frontier_model: str = "anthropic/claude-sonnet-5-5"
    embed_model: str = "text-embedding-3-small"
    embed_dims: int = 1536
    specialist_provider: Literal["fake", "factory"] = "fake"
    factory_gateway_url: str | None = None
    factory_timeout_s: int = Field(default=20, ge=1)
    factory_max_attempts: int = Field(default=3, ge=1, le=5)
    model_prices: dict[str, ModelPrice] = Field(default_factory=default_model_prices)
    model_timeout_s: int = Field(default=60, ge=1)
    model_max_attempts: int = Field(default=3, ge=1, le=5)
    scout_max_tokens: int = Field(default=800, ge=1)
    normalise_max_tokens: int = Field(default=600, ge=1)
    critic_max_tokens: int = Field(default=1024, ge=1)
    rag_max_tokens: int = Field(default=1024, ge=1)
    sources_file: Path = Path("config/sources.yaml")
    categories_file: Path = Path("config/categories.yaml")
    fixtures_dir: Path = Path("fixtures/feeds")
    fixture_snapshot: int = Field(default=1, ge=1)
    max_items_per_run: int = Field(default=50, ge=1)
    max_fetches_per_run: int = Field(default=20, ge=0)
    fetch_max_bytes: int = Field(default=1048576, ge=1)
    fetch_timeout_s: int = Field(default=10, ge=1)
    page_char_cap: int = Field(default=8000, ge=1)
    min_price: Money = Decimal("1.00")
    max_unit_price: Money = Decimal("20000.00")
    max_quantity: int = Field(default=10000, ge=1)
    est_max_ratio: Dec = Decimal("3.0")
    run_max_tokens: int = Field(default=200000, ge=1)
    run_max_cost_usd: Dec = Decimal("1.00")
    run_max_steps: int = Field(default=40, ge=1)
    run_deadline_s: int = Field(default=900, ge=1)
    node_timeout_s: int = Field(default=120, ge=1)
    node_max_attempts: int = Field(default=3, ge=1, le=10)
    breaker_failures: int = Field(default=3, ge=1)
    breaker_cooldown_s: int = Field(default=1800, ge=1)
    expire_sweep_s: int = Field(default=300, ge=0)
    resume_max_attempts: int = Field(default=3, ge=1)
    fee_table_file: Path = Path("config/fees.yaml")
    risk_file: Path = Path("config/risk.yaml")
    min_margin: Dec = Decimal("0.15")
    min_confidence: Dec = Decimal("0.65")
    shortlist_n: int = Field(default=5, ge=1, le=50)
    category_cap: int = Field(default=2, ge=1)
    critic_flag_penalty: Dec = Decimal("0.8")
    critic_max_attempts: int = Field(default=2, ge=1, le=3)
    stacker_min_n: int = Field(default=50, ge=1)
    comparables_k: int = Field(default=5, ge=1)
    comparables_k_max: int = Field(default=10, ge=1)
    train_sample: int = Field(default=300, ge=1)
    train_max_cost_usd: Dec = Decimal(10)
    holdout_file: Path = Path("eval/valuation/holdout-v1.json")
    artifacts_dir: Path = Path("artifacts")
    data_dir: Path = Path("data")
    eval_dir: Path = Path("eval")
    buyers_file: Path = Path("config/buyers.yaml")
    approval_ttl_h: int = Field(default=24, ge=1)
    slack_mode: Literal["console", "socket", "http"] = "console"
    slack_channel: str | None = None
    ops_alert_channel: str | None = None
    tracing: Literal["off", "console", "otlp", "langsmith"] = "off"
    trace_content: bool = False
    seed: int = 7
    now: UTC_DT | None = None
    log_level: str = "INFO"

    @field_validator("embed_dims")
    @classmethod
    def _dims(cls, value: int) -> int:
        return _check_dims(value)

    @model_validator(mode="after")
    def _cross_field(self) -> "PolicySettings":
        if self.category_cap > self.shortlist_n:
            raise ValueError("CATEGORY_CAP must be <= SHORTLIST_N")
        if self.comparables_k > self.comparables_k_max:
            raise ValueError("COMPARABLES_K must be <= COMPARABLES_K_MAX")
        if not Decimal(0) <= self.min_margin <= 1:
            raise ValueError("MIN_MARGIN must be in [0, 1]")
        if not Decimal(0) <= self.min_confidence <= 1:
            raise ValueError("MIN_CONFIDENCE must be in [0, 1]")
        if not Decimal(0) < self.critic_flag_penalty <= 1:
            raise ValueError("CRITIC_FLAG_PENALTY must be in (0, 1]")
        if self.est_max_ratio <= 1:
            raise ValueError("EST_MAX_RATIO must be > 1")
        return self

    @property
    def expire_sweep_enabled(self) -> bool:
        return self.expire_sweep_s > 0


class WorkerSettings(BaseSettings):
    model_config = _PROCESS

    database_url: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    langsmith_api_key: SecretStr | None = None
    slack_bot_token: SecretStr | None = None
    resume_scan_s: int = Field(default=60, ge=1)
    schedule_max_concurrent: int = Field(default=4, ge=1)


class SlackSettings(BaseSettings):
    model_config = _PROCESS

    decider_database_url: SecretStr | None = None
    slack_bot_token: SecretStr | None = None
    slack_app_token: SecretStr | None = None
    slack_signing_secret: SecretStr | None = None
    langsmith_api_key: SecretStr | None = None
    slack_http_host: str = "127.0.0.1"
    slack_http_port: int = Field(default=3000, ge=1, le=65535)


class FeedsSettings(BaseSettings):
    model_config = _CHILD

    sources_file: Path = Path("config/sources.yaml")
    categories_file: Path = Path("config/categories.yaml")
    fixtures_dir: Path = Path("fixtures/feeds")
    fixture_snapshot: int = Field(default=1, ge=1)
    fetch_max_bytes: int = Field(default=1048576, ge=1)
    fetch_timeout_s: int = Field(default=10, ge=1)
    page_char_cap: int = Field(default=8000, ge=1)
    max_items_per_run: int = Field(default=50, ge=1)
    max_fetches_per_run: int = Field(default=20, ge=0)
    seed: int = 7
    now: UTC_DT | None = None
    log_level: str = "INFO"


class ValuationSettings(BaseSettings):
    model_config = _CHILD

    database_url: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    factory_proxy_key: SecretStr | None = None
    factory_proxy_secret: SecretStr | None = None
    model_provider: Literal["fake", "litellm"] = "fake"
    embed_model: str = "text-embedding-3-small"
    embed_dims: int = 1536
    specialist_provider: Literal["fake", "factory"] = "fake"
    factory_gateway_url: str | None = None
    factory_timeout_s: int = Field(default=20, ge=1)
    factory_max_attempts: int = Field(default=3, ge=1, le=5)
    comparables_k_max: int = Field(default=10, ge=1)
    est_max_ratio: Dec = Decimal("3.0")
    artifacts_dir: Path = Path("artifacts")
    categories_file: Path = Path("config/categories.yaml")
    model_prices: dict[str, ModelPrice] = Field(default_factory=default_model_prices)
    model_timeout_s: int = Field(default=60, ge=1)
    model_max_attempts: int = Field(default=3, ge=1, le=5)
    seed: int = 7
    now: UTC_DT | None = None
    log_level: str = "INFO"

    @field_validator("embed_dims")
    @classmethod
    def _dims(cls, value: int) -> int:
        return _check_dims(value)


class OpsSettings(BaseSettings):
    model_config = _CHILD

    database_url: SecretStr | None = None
    slack_bot_token: SecretStr | None = None
    slack_mode: Literal["console", "socket", "http"] = "console"
    model_provider: Literal["fake", "litellm"] = "fake"
    specialist_provider: Literal["fake", "factory"] = "fake"
    slack_channel: str | None = None
    buyers_file: Path = Path("config/buyers.yaml")
    categories_file: Path = Path("config/categories.yaml")
    approval_ttl_h: int = Field(default=24, ge=1)
    seed: int = 7
    now: UTC_DT | None = None
    log_level: str = "INFO"


class TrainSettings(BaseSettings):
    model_config = _PROCESS

    train_database_url: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None


class LearnSettings(BaseSettings):
    model_config = _PROCESS

    learn_database_url: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    refit_min_rows: int = Field(default=200, ge=1)
    refit_tolerance_ratio: Dec = Decimal("0.02")
    eval_min_n: int = Field(default=30, ge=1)
    eval_audit_sample: int = Field(default=20, ge=0)
    eval_max_cost_usd: Dec = Decimal("2.00")
    live_eval_max_cost_usd: Dec = Decimal("1.00")
    eval_window_days: int = Field(default=30, ge=1)
    report_text_cap: int = Field(default=80, ge=1)
    sales_import_max_rows: int = Field(default=10000, ge=1)
    sales_import_max_bytes: int = Field(default=5000000, ge=1)
    synth_sale_lag_min_days: int = Field(default=7, ge=0)
    synth_sale_lag_max_days: int = Field(default=60, ge=0)


class MigrateSettings(BaseSettings):
    model_config = _PROCESS

    admin_database_url: SecretStr | None = None
    log_level: str = "INFO"


ProcessSettings = WorkerSettings | SlackSettings | TrainSettings | LearnSettings

ChildSecretKind = Literal["feeds", "valuation", "ops", "expire", "demo_decider"]

CHILD_SECRET_FIELDS: Mapping[ChildSecretKind, frozenset[str]] = {
    "feeds": frozenset(),
    "valuation": frozenset({"valuation_database_url", "factory_proxy_key", "factory_proxy_secret"}),
    "ops": frozenset({"ops_database_url"}),
    "expire": frozenset({"decider_database_url", "ops_database_url"}),
    "demo_decider": frozenset({"decider_database_url"}),
}


class ChildSecrets(BaseModel):
    """Pass-through credentials for one child kind. Not a BaseSettings: nothing loads it whole."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valuation_database_url: SecretStr | None = None
    ops_database_url: SecretStr | None = None
    decider_database_url: SecretStr | None = None
    factory_proxy_key: SecretStr | None = None
    factory_proxy_secret: SecretStr | None = None


class _ValuationSecrets(BaseSettings):
    model_config = _PROCESS

    valuation_database_url: SecretStr | None = None
    factory_proxy_key: SecretStr | None = None
    factory_proxy_secret: SecretStr | None = None


class _OpsSecrets(BaseSettings):
    model_config = _PROCESS

    ops_database_url: SecretStr | None = None


class _ExpireSecrets(BaseSettings):
    model_config = _PROCESS

    decider_database_url: SecretStr | None = None
    ops_database_url: SecretStr | None = None


class _DemoDeciderSecrets(BaseSettings):
    model_config = _PROCESS

    decider_database_url: SecretStr | None = None


_CHILD_LOADERS: dict[str, type[BaseSettings]] = {
    "valuation": _ValuationSecrets,
    "ops": _OpsSecrets,
    "expire": _ExpireSecrets,
    "demo_decider": _DemoDeciderSecrets,
}


def env_file() -> str | None:
    """`RELAY_ENV_FILE` switch: unset means `.env`, an empty value means no file."""
    value = os.environ.get("RELAY_ENV_FILE", ".env")
    return value or None


def load_settings[S: BaseSettings](cls: type[S]) -> S:
    return cls(_env_file=env_file())


def load_child_secrets(kind: ChildSecretKind) -> ChildSecrets:
    """Load only the fields `kind` forwards (CROSS-PLAN R4); every other field stays None."""
    loader = _CHILD_LOADERS.get(kind)
    if loader is None:
        return ChildSecrets()
    loaded = load_settings(loader)
    values = {name: getattr(loaded, name) for name in CHILD_SECRET_FIELDS[kind]}
    return ChildSecrets(**values)


def worker_bot_token(settings: WorkerSettings, policy: PolicySettings) -> SecretStr | None:
    if policy.slack_mode in ("socket", "http"):
        return settings.slack_bot_token
    return None


class ConfigFileError(ValueError):
    """A config file is malformed. Messages name the file section and field, never contents."""


def load_categories(path: Path) -> tuple[Category, ...]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    values = data.get("categories") if isinstance(data, dict) else None
    if not isinstance(values, list) or tuple(values) != CATEGORIES:
        raise ConfigFileError("categories file must list exactly the code categories in order")
    return tuple(values)


def load_sources(path: Path) -> dict[SourceId, SourceConfig]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    entries = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ConfigFileError("sources file must hold a `sources:` list")
    result: dict[SourceId, SourceConfig] = {}
    for index, entry in enumerate(entries):
        name = entry.get("id", f"#{index}") if isinstance(entry, dict) else f"#{index}"
        try:
            config = SourceConfig.model_validate(entry)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first["loc"]) or "?"
            raise ConfigFileError(f"source {name}: field {where}: {first['type']}") from None
        if config.id in result:
            raise ConfigFileError(f"source {config.id}: duplicate id")
        result[config.id] = config
    return result


def parse_now(value: str) -> datetime:
    """Parse a fixed-clock value (RELAY_NOW format)."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
