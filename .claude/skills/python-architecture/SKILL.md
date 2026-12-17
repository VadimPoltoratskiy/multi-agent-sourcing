---
name: python-architecture
description: "Layer map and import rules for the relay_sourcing package. Use when deciding where to put new code, which layer a module belongs to, adding a domain model, port, adapter, graph node, MCP server or bootstrap wiring, writing or fixing import-linter contracts (lint-imports), configuring pytest markers or the hermetic conftest, checking owned paths, or citing rule IDs ARCH-01..08, TEST-01, IDEM-01."
---

# Python Architecture: relay_sourcing

Binding source: `docs/BLUEPRINT.md` (layout and owners §2, rules §3, ports §4, graph §5, DAG §6,
config §7, deps §8, tests §9). This skill says where code goes and how each rule is checked. If
this skill and the BLUEPRINT disagree, the BLUEPRINT wins; report the drift.

## 1. Ring model

Arrows mean "may import". Anything not drawn is forbidden.

```mermaid
flowchart TB
  cli["cli.py"] -. "lazy importlib" .-> bootstrap
  subgraph outer["Outer ring"]
    bootstrap["bootstrap/ (composition root, wire_*)"]
    servers["mcp_servers/ (feeds, valuation, ops)"]
    adapters["adapters/ (litellm, fakes, postgres, mcp clients, slack, tracing)"]
  end
  graph["graph/ (state, build, guard, nodes)"]
  ml["ml/ (synth, train, stacker, eval)"]
  ports["ports.py (async Protocols)"]
  domain["domain/ (pure)"]
  config["config.py"]

  bootstrap --> config & adapters & graph & ml & ports & domain
  bootstrap -. "build_server (demo/tests only)" .-> servers
  servers --> config & adapters & ports & domain
  adapters --> ports & domain
  graph --> ports & domain
  ml --> ports & domain
  ports --> domain
```

- `graph` never imports `adapters`, `config`, `ml` or `mcp_servers` (ARCH-03).
- Nothing imports `bootstrap`; `cli.py` reaches it by string.
- A node gets its ports through a deps dataclass built in `graph/build.py`; the scout's deps
  are exactly `FeedsClient` + `ChatModel` (SEC-Q1); only `ApprovalDeps` contains `OpsClient`
  (SEC-Q2); operator alerts go through the `Alerts` port.

## 2. Where to put it

Answer in order; stop at the first yes.

1. **Reads env, builds pools/clients, picks fake vs real, spawns MCP servers, wires deps?**
   `bootstrap/wire_<area>.py` (your area) or `bootstrap/<command>.py`.
2. **Talks to Postgres, LiteLLM, vLLM, Slack, HTTP, files, OTel, or an MCP client session?**
   `adapters/`, implementing a port from `ports.py`. SQL builders live next to their adapter.
3. **Exposes tools over MCP?** `mcp_servers/<server>.py` with `build_server(deps)`; business
   logic stays in `domain`/`adapters`.
4. **A step of the sourcing run?** `graph/nodes/<node>.py`: a factory taking its deps and
   returning an async node function. Orchestration only; decisions delegated to `domain`.
5. **A rule, computation, validation or model with no I/O (margin, risk, rank, blend, budget,
   breaker, metrics, offer_id)?** `domain/<topic>.py`. Takes `now` and seeds as arguments.
6. **Training, synthesis, refit, offline evaluation?** `ml/`, data through ports.
7. **A new seam because a test needs a fake?** Only via a port listed in BLUEPRINT §4. Anything
   else: pass a callable or value, or use the real pure function.
8. **Test double?** Port fakes: `adapters/fakes.py` (P00, one module for every port, usable from
   `relay demo` and `wire_*` stubs). Area-only helpers: `tests/unit/<area>/conftest.py`.

If the answer is a path your plan does not own, stop and report it.

## 3. Ports, fakes and contracts

- Exact signatures come from PLAN-00; changing `ports.py` after P00 is a reported blocker.
- Ports speak `domain` types (`Offer`, `Valuation`, `Decision`, `Usage`, `Decimal`); no
  psycopg, litellm, mcp or slack types in signatures.
- Every model-backed port takes an `Allowance` and returns `Usage`, so budgets hold inside long
  nodes too (BLUEPRINT §5.3).
- No ABC hierarchies, DI containers or Protocols for single-implementation pure code.
- Fakes record calls (spies) so tests can assert "never called" (AC-5: no valuation of a seen
  offer) and "called once".
- A real adapter and its fake pass the same contract test (parametrised over both; the real
  one marked `integration` or `live`).

## 4. Config and composition

- `config.py`: one settings class per process (BLUEPRINT §8: `WorkerSettings`, `SlackSettings`,
  `FeedsSettings`, `ValuationSettings`, `OpsSettings`), `env_prefix="RELAY_"`, secrets as
  `SecretStr`; `FeedsSettings` has no secret fields; MCP child settings use `env_file=None`.
- Only `bootstrap` and `mcp_servers` `main()` functions instantiate settings, inside a function.
- The clock is `now: Callable[[], datetime]` injected from bootstrap; `RELAY_NOW` fixes it.
- Pools, clients and MCP subprocesses are created and closed in bootstrap (async context
  managers), never at module import.
- MCP servers get a minimal explicit environment when spawned (ADR-010): feeds-mcp has no DB
  URL and no keys.

## 5. import-linter contracts (`pyproject.toml`, owned by P00)

```toml
[tool.importlinter]
root_package = "relay_sourcing"
include_external_packages = true

[[tool.importlinter.contracts]]
name = "ARCH-01 domain is pure"
type = "forbidden"
source_modules = ["relay_sourcing.domain"]
forbidden_modules = [
  "relay_sourcing.ports", "relay_sourcing.graph", "relay_sourcing.adapters",
  "relay_sourcing.mcp_servers", "relay_sourcing.ml", "relay_sourcing.bootstrap",
  "relay_sourcing.config", "relay_sourcing.cli",
  "langgraph", "litellm", "mcp", "psycopg", "psycopg_pool", "pgvector", "httpx", "slack_bolt",
  "slack_sdk", "httpx2", "httpcore2", "opentelemetry", "langsmith", "xgboost", "numpy", "scipy", "sklearn",
  "pydantic_settings", "yaml", "feedparser",
]

[[tool.importlinter.contracts]]
name = "ARCH-02 ports imports domain only"
type = "forbidden"
source_modules = ["relay_sourcing.ports"]
forbidden_modules = [
  "relay_sourcing.graph", "relay_sourcing.adapters", "relay_sourcing.mcp_servers",
  "relay_sourcing.ml", "relay_sourcing.bootstrap", "relay_sourcing.config", "relay_sourcing.cli",
  "langgraph", "litellm", "mcp", "psycopg", "httpx", "slack_bolt", "xgboost", "numpy",
]

[[tool.importlinter.contracts]]
name = "ARCH-03 graph imports domain, ports and langgraph only"
type = "forbidden"
source_modules = ["relay_sourcing.graph"]
forbidden_modules = [
  "relay_sourcing.adapters", "relay_sourcing.mcp_servers", "relay_sourcing.ml",
  "relay_sourcing.bootstrap", "relay_sourcing.config", "relay_sourcing.cli",
  "litellm", "mcp", "psycopg", "psycopg_pool", "pgvector", "httpx", "slack_bolt", "slack_sdk",
  "xgboost", "numpy", "scipy", "sklearn", "pydantic_settings",
]

[[tool.importlinter.contracts]]
name = "ARCH-04 adapters never import application code"
type = "forbidden"
source_modules = ["relay_sourcing.adapters"]
forbidden_modules = [
  "relay_sourcing.graph", "relay_sourcing.bootstrap", "relay_sourcing.ml",
  "relay_sourcing.mcp_servers", "relay_sourcing.config", "relay_sourcing.cli",
]

[[tool.importlinter.contracts]]
name = "ARCH-05 mcp_servers never import graph or bootstrap"
type = "forbidden"
source_modules = ["relay_sourcing.mcp_servers"]
forbidden_modules = ["relay_sourcing.graph", "relay_sourcing.bootstrap", "relay_sourcing.ml", "relay_sourcing.cli"]

[[tool.importlinter.contracts]]
name = "ARCH-06 only bootstrap and mcp_servers import adapters and config"
type = "forbidden"
source_modules = [
  "relay_sourcing.domain", "relay_sourcing.ports", "relay_sourcing.graph",
  "relay_sourcing.ml", "relay_sourcing.cli",
]
forbidden_modules = ["relay_sourcing.adapters", "relay_sourcing.config", "relay_sourcing.bootstrap"]

[[tool.importlinter.contracts]]
name = "ARCH-07 ml reaches data through ports"
type = "forbidden"
source_modules = ["relay_sourcing.ml"]
forbidden_modules = [
  "relay_sourcing.graph", "relay_sourcing.adapters", "relay_sourcing.mcp_servers",
  "relay_sourcing.config", "relay_sourcing.bootstrap",
  "psycopg", "litellm", "mcp", "httpx", "slack_bolt",
]

[[tool.importlinter.contracts]]
name = "SEC-Q2 only approval and act nodes reach the ops server client"
type = "forbidden"
source_modules = [
  "relay_sourcing.graph.nodes.trigger", "relay_sourcing.graph.nodes.scout",
  "relay_sourcing.graph.nodes.dedup", "relay_sourcing.graph.nodes.normalise",
  "relay_sourcing.graph.nodes.value", "relay_sourcing.graph.nodes.margin_risk",
  "relay_sourcing.graph.nodes.critic", "relay_sourcing.graph.nodes.rank",
  "relay_sourcing.graph.nodes.learn", "relay_sourcing.graph.guard", "relay_sourcing.mcp_servers.feeds",
  "relay_sourcing.mcp_servers.valuation",
]
forbidden_modules = ["relay_sourcing.adapters.mcp_ops", "relay_sourcing.mcp_servers.ops"]
```

P00 creates stubs for every module named here (BLUEPRINT §2), because import-linter errors on
missing modules. Forbidden contracts catch indirect chains too. `OpsClient` (the Protocol) lives in `ports.py`,
so SEC-Q2 at the Protocol level is checked by the scout/critic deps dataclasses (test) and the
grep in section 7, not by import-linter. Adding an `ignore_imports` entry needs an ADR.

## 6. Third-party allowlist script (ARCH-01/02/03)

import-linter can forbid but not allowlist externals. This catches any unexpected import:

```bash
uv run python - <<'PY'
import ast, pathlib, sys
STD = set(sys.stdlib_module_names) | {"__future__", "relay_sourcing"}
ALLOW = {"domain": {"pydantic"}, "ports": {"pydantic"}, "graph": {"langgraph", "pydantic", "typing_extensions"}}
root, bad = pathlib.Path("src/relay_sourcing"), 0
for pkg, allowed in ALLOW.items():
    mod = root / f"{pkg}.py"
    files = [mod] if mod.exists() else sorted((root / pkg).rglob("*.py"))
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Import):
                tops = {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops = {node.module.split(".")[0]}
            else:
                continue
            for top in sorted(tops - STD - allowed):
                print(f"{path}:{node.lineno}: imports {top}"); bad += 1
sys.exit(1 if bad else 0)
PY
```

## 7. Grep recipes (each must print nothing unless the comment says to review hits)

```bash
S=src/relay_sourcing
# TEST-01: no real clients in unit tests
grep -rnE '^\s*(import|from)\s+(litellm|psycopg|slack_bolt)\b' tests/unit
# SEC-Q1: scout deps are exactly feeds + chat (review the dataclass)
grep -nA6 'class ScoutDeps' $S/graph/build.py
# SEC-Q2: OpsClient referenced only where allowed
grep -rln 'OpsClient' $S | grep -vE 'ports.py|graph/build.py|nodes/(approval|act).py|adapters/(mcp_ops|fakes).py|bootstrap/'
# ARCH-08: no model binds tools; routing reviewed by hand
grep -rnE 'bind_tools|tool_choice|tools=' $S
# Config and clock discipline
grep -rnE 'os\.(environ|getenv)|BaseSettings|load_dotenv' $S | grep -vE '/(bootstrap/|config\.py|mcp_servers/)'
grep -rnE 'date\.today\(|datetime\.(now|utcnow)\(|time\.time\(' $S/domain $S/graph $S/ml
# Determinism: Python hash() is salted per process; money is Decimal
grep -rnE '(^|[^_.a-zA-Z])hash\(' $S
grep -rnE ': float\b|float\(' $S/domain
# SEC-SQL / IDEM-01
grep -rnE 'f"(SELECT|INSERT|UPDATE|DELETE)|\.format\(' $S/adapters/postgres
grep -rnE 'INSERT INTO' $S/adapters | grep -v 'ON CONFLICT'        # review: each must be idempotent or append-only log
```

## 8. Tests: markers, naming, hermetic conftest

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers --import-mode=importlib --disable-socket --allow-unix-socket -m 'not live'"
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
markers = [
  "integration: needs docker compose Postgres (docker compose up -d --wait)",
  "eval: evaluation runs; slow",
  "live: real model providers or Slack; run only on explicit user request",
]
```

- `--allow-unix-socket` is required: the asyncio event loop uses a unix `socketpair`.
- Integration tests re-enable TCP to `127.0.0.1` only (fixture), never the internet.
- `tests/conftest.py` (P00): sets `RELAY_MODEL_PROVIDER=fake`, `RELAY_SLACK_MODE=console`,
  `RELAY_TRACING=off`, deletes provider keys (`OPENAI_*`, `ANTHROPIC_*`, `RELAY_*_API_KEY`),
  `SLACK_*`, `LANGSMITH_*`, `OTEL_*`; fixes `RELAY_NOW`; builds settings with `_env_file=None`.
- Names: `test_acNN_*`, `test_s0N_acK_*`, `test_inv_ac10_*`.
- Graph tests use `InMemorySaver`; resume tests use `Command(resume={interrupt_id: decision})`.
- MCP servers are tested through the SDK's in-memory client against `build_server(fake deps)`.

## 9. Owned paths

The owner table is BLUEPRINT §2. Before editing a path, confirm your phase owns it; if not,
report BLOCKED with the path and the owning phase. Shared needs (a port method, a setting, a
state field, a fixture) are change requests to PLAN-00, never local edits.
