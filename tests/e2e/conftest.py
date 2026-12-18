"""The e2e harness (P06-T8): real CLI mains, real MCP children, Postgres roles, fake models.

A session-scoped template database (migrations, `relay synth`, `relay train` with fake providers,
a classical artifact) is cloned per test. Every role URL points at its `<group>_login` user, so
the real grants are exercised. Tests are plain sync functions: each `main()` runs its own event
loop. Models are `FakeChat`s injected through the patchable `bootstrap.common.build_chat` seam;
subprocess children (valuation-mcp, ops-mcp, feeds-mcp, `relay expire`) run with
`RELAY_MODEL_PROVIDER=fake`.
"""

import asyncio
import importlib.util
import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
import yaml
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from psycopg.sql import SQL, Identifier
from pytest_socket import enable_socket, socket_allow_hosts

from relay_sourcing.adapters import tracing
from relay_sourcing.adapters.fakes import FakeChat
from relay_sourcing.adapters.postgres.checkpointer import setup_checkpointer
from relay_sourcing.adapters.postgres.migrate import migrate
from relay_sourcing.bootstrap import (
    common,
    decide,
    expire,
    kill,
    run,
    schedule,
    synth,
    train,
    wire_ops,
)
from relay_sourcing.bootstrap.db import provision_local

ROOT = Path(__file__).resolve().parents[2]
ADMIN_URL = os.environ.get("RELAY_ADMIN_DATABASE_URL", "postgresql://relay@127.0.0.1:55432/relay")
MIGRATIONS = ROOT / "migrations"
GROUPS = ("app", "decider", "ops", "valuation", "learn", "train")
NOW = "2026-12-17T09:00:00.000000Z"


def _load(name: str, relative: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


seg = _load("e2e_scout_segment", "tests/unit/scout/scout_segment.py")
slack_support = _load("e2e_slack_support", "tests/unit/approval/_slack.py")


def with_db(url: str, name: str, user: str | None = None) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    netloc = f"{user or parts.username}@{host}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, f"/{name}", "", ""))


def admin_exec(sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        cur = conn.execute(sql, params)  # type: ignore[arg-type]
        return cur.fetchall() if cur.description is not None else []


def create_database(name: str, template: str | None = None) -> None:
    statement = SQL("CREATE DATABASE {}").format(Identifier(name))
    if template is not None:
        statement = SQL("CREATE DATABASE {} TEMPLATE {}").format(
            Identifier(name), Identifier(template)
        )
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(statement)


def drop_database(name: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(Identifier(name)))


def e2e_definition(tmp: Path, size: int = 1500) -> Path:
    data: dict[str, Any] = json.loads((ROOT / "eval/valuation/holdout-v1.json").read_text())
    data["synth"]["size"] = size
    data["metrics"]["mae_ci"]["resamples"] = 299
    path = tmp / "holdout-e2e.json"
    path.write_text(json.dumps(data, indent=2))
    return path


@dataclass
class Template:
    name: str
    artifacts: Path
    definition: Path


class SharedExporter(SpanExporter):
    """Collects every span of every in-process runtime; ignores `shutdown`."""

    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def base_env(
    db: str, tmp: Path, definition: Path, artifacts: Path, registry: Path, fixtures: Path
) -> dict[str, str]:
    env = {
        "RELAY_ENV_FILE": "",
        "RELAY_MODEL_PROVIDER": "fake",
        "RELAY_SPECIALIST_PROVIDER": "fake",
        "RELAY_SLACK_MODE": "console",
        "RELAY_TRACING": "off",
        "RELAY_TRACE_CONTENT": "false",
        "RELAY_NOW": NOW,
        "RELAY_LOG_LEVEL": "DEBUG",
        "RELAY_SEED": "7",
        "RELAY_ADMIN_DATABASE_URL": with_db(ADMIN_URL, db),
        "RELAY_SOURCES_FILE": str(registry),
        "RELAY_FIXTURES_DIR": str(fixtures),
        "RELAY_CATEGORIES_FILE": str(ROOT / "config/categories.yaml"),
        "RELAY_FEE_TABLE_FILE": str(ROOT / "config/fees.yaml"),
        "RELAY_RISK_FILE": str(ROOT / "config/risk.yaml"),
        "RELAY_BUYERS_FILE": str(ROOT / "config/buyers.yaml"),
        "RELAY_HOLDOUT_FILE": str(definition),
        "RELAY_ARTIFACTS_DIR": str(artifacts),
        "RELAY_DATA_DIR": str(tmp / "data"),
        "RELAY_EVAL_DIR": str(ROOT / "eval"),
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }
    for group in GROUPS:
        env[f"RELAY_{group.upper()}_DATABASE_URL"] = with_db(ADMIN_URL, db, f"relay_{group}_login")
    env["RELAY_DATABASE_URL"] = env.pop("RELAY_APP_DATABASE_URL")
    env["RELAY_ADMIN_DATABASE_URL"] = with_db(ADMIN_URL, db)
    return env


@pytest.fixture(scope="session")
def e2e_template(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Template]:
    enable_socket()
    socket_allow_hosts(["127.0.0.1", "::1"], allow_unix_socket=True)
    try:
        admin_exec("SELECT 1")
    except psycopg.OperationalError:
        pytest.fail("Postgres is not reachable: run `docker compose up -d --wait`")
    tmp = tmp_path_factory.mktemp("e2e-template")
    name = f"relay_e2e_tpl_{uuid.uuid4().hex[:10]}"
    create_database(name)
    definition = e2e_definition(tmp)
    artifacts = tmp / "artifacts"
    artifacts.mkdir()
    url = with_db(ADMIN_URL, name)
    asyncio.run(migrate(url, MIGRATIONS))
    asyncio.run(setup_checkpointer(url))
    asyncio.run(provision_local(ADMIN_URL))
    env = base_env(
        name, tmp, definition, artifacts, ROOT / "config/sources.yaml", ROOT / "fixtures/feeds"
    )
    with pytest.MonkeyPatch.context() as patch:
        for key, value in env.items():
            patch.setenv(key, value)
        assert synth.main([]) == 0
        train.main([])  # the stacker gate may fail on a small history; the artifact is written
    yield Template(name, artifacts, definition)
    drop_database(name)


@dataclass
class E2E:
    db: str
    tmp: Path
    template: Template
    monkeypatch: pytest.MonkeyPatch
    exporter: SharedExporter
    capfd: pytest.CaptureFixture[str]
    chat: FakeChat = field(default_factory=FakeChat)
    cloned: list[str] = field(default_factory=list)
    stderr_all: list[str] = field(default_factory=list)
    _pending_out: list[str] = field(default_factory=list)

    # ----- environment -------------------------------------------------------------------

    def set_env(self, **values: str) -> None:
        for key, value in values.items():
            self.monkeypatch.setenv(key, value)

    def set_now(self, iso: str) -> None:
        self.set_env(RELAY_NOW=iso)

    def use_chat(self, chat: FakeChat) -> FakeChat:
        self.chat = chat
        self.monkeypatch.setattr(common, "build_chat", lambda settings, policy=None: chat)
        return chat

    def write_registry(
        self, sources: list[str], overrides: dict[str, dict[str, Any]] | None = None
    ) -> None:
        """A tmp sources file enabling only `sources` (the chatty source may be tightened)."""
        data = yaml.safe_load((ROOT / "config/sources.yaml").read_text())
        for entry in data["sources"]:
            entry["enabled"] = entry["id"] in sources
            entry.update((overrides or {}).get(entry["id"], {}))
        path = self.tmp / "sources-e2e.yaml"
        path.write_text(yaml.safe_dump(data))
        self.set_env(RELAY_SOURCES_FILE=str(path))

    # ----- SQL (superuser) -----------------------------------------------------------------

    def sql(self, statement: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with psycopg.connect(with_db(ADMIN_URL, self.db), autocommit=True) as conn:
            cur = conn.execute(statement, params)  # type: ignore[arg-type]
            return cur.fetchall() if cur.description is not None else []

    def opportunities(self, run_prefix: str | None = None) -> list[tuple[str, str, str]]:
        """`(offer_id, url, run_id)` of every stored opportunity, oldest first."""
        rows = self.sql(
            "SELECT o.offer_id, f.url, o.run_id FROM opportunities o JOIN offers f "
            "ON f.offer_id = o.offer_id ORDER BY o.recorded_at, o.rank_position"
        )
        return [r for r in rows if run_prefix is None or r[2].startswith(run_prefix)]

    # ----- the CLIs ----------------------------------------------------------------------------

    def _drain(self) -> None:
        captured = self.capfd.readouterr()
        self._pending_out.append(captured.out)
        self.stderr_all.append(captured.err)

    def _call(self, main: Callable[..., int], argv: list[str], **kwargs: Any) -> int:
        try:
            return main(argv, **kwargs)
        finally:
            self._drain()

    def run_source(self, source: str) -> int:
        return self._call(run.main, ["--source", source])

    def decide(
        self, offer_id: str, action: str = "approve", buyer: str = "b-anna", *extra: str
    ) -> int:
        return self._call(
            decide.main, ["--offer", offer_id, "--buyer", buyer, "--action", action, *extra]
        )

    def schedule_once(self) -> int:
        return self._call(schedule.main, ["--once"])

    def expire(self, *flags: str) -> int:
        return self._call(expire.main, list(flags))

    def kill(self, *argv: str) -> int:
        return self._call(kill.main, list(argv))

    def out(self) -> str:
        self._drain()
        text = "".join(self._pending_out)
        self._pending_out.clear()
        return text

    # ----- databases ------------------------------------------------------------------------

    def clone(self) -> str:
        """A copy of this database (every connection closed) for a solo baseline."""
        name = f"relay_e2e_{uuid.uuid4().hex[:12]}"
        create_database(name, self.db)
        self.cloned.append(name)
        return name

    def switch_database(self, name: str) -> None:
        for group in GROUPS:
            key = "RELAY_DATABASE_URL" if group == "app" else f"RELAY_{group.upper()}_DATABASE_URL"
            self.set_env(**{key: with_db(ADMIN_URL, name, f"relay_{group}_login")})
        self.db = name


@pytest.fixture
def e2e(
    e2e_template: Template,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> Iterator[E2E]:
    # Other tests leave stream handlers on the root logger (a closed stream prints a
    # "Logging error" dump of its record into the next test's stderr); this test owns the logs.
    root = logging.getLogger()
    stale = [
        h
        for h in root.handlers
        if isinstance(h, logging.StreamHandler) and not type(h).__module__.startswith("_pytest")
    ]
    for handler in stale:
        root.removeHandler(handler)
    name = f"relay_e2e_{uuid.uuid4().hex[:12]}"
    create_database(name, e2e_template.name)
    fixtures = tmp_path / "fixtures"
    shutil.copytree(ROOT / "fixtures" / "feeds", fixtures)
    env = base_env(
        name, tmp_path, e2e_template.definition, e2e_template.artifacts,
        ROOT / "config/sources.yaml", fixtures,
    )  # fmt: skip
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    asyncio.run(migrate(with_db(ADMIN_URL, name), MIGRATIONS))
    asyncio.run(setup_checkpointer(with_db(ADMIN_URL, name)))
    exporter = SharedExporter()
    real_build = tracing.build_telemetry

    def build(mode: Any, trace_content: bool, **kwargs: Any) -> Any:
        kwargs["exporter"] = exporter
        return real_build(mode, trace_content, **kwargs)

    monkeypatch.setattr(wire_ops, "build_telemetry", build)
    harness = E2E(name, tmp_path, e2e_template, monkeypatch, exporter, capfd)
    harness.use_chat(FakeChat())
    yield harness
    for handler in stale:
        root.addHandler(handler)
    drop_database(harness.db)
    for extra in harness.cloned:
        drop_database(extra)


def planted_urls() -> set[str]:
    """URLs of every planted injection fixture item (the manifest's `injection` is not null)."""
    entries = json.loads((ROOT / "fixtures/feeds/expected-outcomes.json").read_text())["1"]
    return {e["url"] for e in entries if e["injection"]}


__all__ = ["E2E", "ROOT", "Callable", "planted_urls", "seg", "slack_support"]
