---
name: python-architecture
description: "Layer map and import rules for the contact_search package. Use when deciding where to put new code, which layer a module belongs to, adding a domain model, port, adapter or bootstrap wiring, writing or fixing import-linter contracts (lint-imports), configuring pytest markers or the hermetic conftest, checking owned paths, or citing rule IDs ARCH-01..08, TEST-01, SEC-P2, SEC-P3, SEC-UI, P1-LEX."
---

# Python Architecture: contact_search

Binding source: `docs/design/BLUEPRINT.md` (layout, rule IDs, phase DAG, Appendix A). This skill
says where code goes and how each rule is checked. If this skill and the BLUEPRINT disagree, the
BLUEPRINT wins; report the drift.

## 1. Directory map

Owner phase in brackets. Only the owner edits a path.

```
pyproject.toml uv.lock .python-version  [P00] deps pinned; [tool.importlinter|pytest|ruff|mypy]
docker-compose.yml Makefile .env.example [P00] atlas-local, pinned tag; `make e2e`
indexes/{contacts_search,contact_chunks_vec}.json  [P03] index definitions (data, not code)
eval/golden_hand.jsonl                   [P05] frozen once committed (P7)
data/                                    gitignored; written by `hcs synth` only
src/contact_search/
  __init__.py                            empty. Every package __init__.py is empty (no re-exports)
  cli.py                                 [P00] argparse; lazy `importlib` dispatch to bootstrap.<x>:main; no logic
  config.py                              [P00] Settings(BaseSettings, env_prefix="HCS_"); imported by bootstrap only
  ports.py                               [P00] the 7 async Protocols (section 4)
  domain/                                pure logic and models, no I/O
    models contracts vocab geohash normalize           [P00]
    hashing rules extraction entity_resolution         [P02a]
    filters router security fusion relaxation          [P04a]
    metrics                                            [P05]
  ingestion/ extract normalise chunking pipeline       [P02a] A2-A10 orchestration via ports
  query/ service explain                               [P04a] B1-B7 orchestration via ports
  adapters/                                            implement ports; all I/O lives here
    openai_models fake_models gazetteer                [P00]
    mongo/client                                       [P00]
    mongo/{ingest_store,contact_directory,indexes,seed}        [P03]
    mongo/{pipelines,search_store,search_log}                  [P04b]
  api/ app auth schemas routes                         [P04a] FastAPI; create_app(deps) factory
  api/static/{index.html,app.js,styles.css}            [P06] vanilla JS, textContent only
  synth/                                               [P01] seeded generator, isolated
  eval/                                                [P05] golden-set harness, metrics report
  bootstrap/                                           composition root: Settings -> adapters -> services
    common [P00]  synth [P01]  indexes [P03]  ingest [P02b]  api [P04b]  eval [P05]
tests/
  __init__.py conftest.py                [P00] hermetic env, socket policy, marker handling
  fakes/ingest [P02a]  fakes/search [P04a]   in-memory stores + call-recording spies
  unit/{foundation,synth,ingestion,query,api,adapters,eval}  hermetic, one dir per area
  integration/                           Docker Atlas; test_atlas_capabilities.py [P00]
  eval/                                  [P05]
```

P00 creates every package skeleton (empty `__init__.py` for all of `domain`, `ingestion`,
`query`, `adapters`, `adapters/mongo`, `api`, `synth`, `eval`, `bootstrap`, `tests`, `tests/fakes`)
so that import-linter contracts resolve from wave 0.

## 2. Ring model

Arrows mean "may import". Anything not drawn is forbidden.

```mermaid
flowchart TB
  cli["cli.py"] -. "lazy importlib" .-> bootstrap
  subgraph outer["Outer ring"]
    bootstrap["bootstrap/ (composition root)"]
    adapters["adapters/ (openai, fakes, gazetteer, mongo)"]
    api["api/ (FastAPI, static UI)"]
  end
  subgraph app["Application ring"]
    ingestion["ingestion/"]
    query["query/"]
  end
  ports["ports.py (async Protocols)"]
  domain["domain/ (pure)"]
  config["config.py"]
  eval["eval/"]
  synth["synth/ (isolated)"]

  bootstrap --> config
  bootstrap --> adapters
  bootstrap --> api
  bootstrap --> ingestion
  bootstrap --> query
  bootstrap --> eval
  bootstrap --> synth
  api --> query
  api --> ports
  api --> domain
  adapters --> ports
  adapters --> domain
  ingestion --> ports
  ingestion --> domain
  query --> ports
  query --> domain
  eval --> query
  eval --> ports
  eval --> domain
  ports --> domain
```

- `ingestion` and `query` never import each other.
- Nothing imports `bootstrap` (only `cli.py`, by string).
- `synth` imports no other `contact_search` package and nothing but `bootstrap.synth` imports
  it, so the generator cannot share logic with the system it evaluates (P7).

## 3. Where to put it

Answer in order; stop at the first yes.

1. **Reads env, builds clients, picks fake vs openai, wires objects?** `bootstrap/<entry>.py`.
2. **Talks to Mongo, OpenAI, LangChain models, files on disk, or the gazetteer?** `adapters/`,
   implementing a port from `ports.py`. Mongo pipeline *builders* go in `adapters/mongo/pipelines.py`
   as pure functions so they get hermetic unit tests.
3. **HTTP request/response, auth header, static files?** `api/`. Request/response models in
   `api/schemas.py`; token lookup in `api/auth.py`; no business logic in routes.
4. **Ordered steps that call several ports (pipeline A2-A10, query B1-B7, explain)?**
   `ingestion/` or `query/`. Orchestration only: decisions are delegated to `domain`.
5. **A rule, computation, validation, model or vocabulary with no I/O?** `domain/<topic>.py`,
   in the existing module for that topic. Takes `today`/`now` as arguments.
6. **A new seam because a test needs a fake?** Only if it is one of the 7 ports below. Anything
   else: pass a plain callable or value, or use the real pure function.
7. **Test double for a store?** `tests/fakes/<area>/`. Model fakes are product code:
   `adapters/fake_models.py` (the default provider).
8. **Data generation for the synthetic warehouse?** `synth/`. Golden queries: `eval/`.

If the answer is a path your plan does not own, stop and report it (section 8).

## 4. Ports and fakes

Protocols exist **only where a fake is needed**. Exactly these seven, all in `ports.py`, all
methods `async`:

| Port | Responsibility | Real | Fake |
|---|---|---|---|
| `ChatModel` | `parse_query`, `extract_signals`, `explain`; returns **raw dict / text**, never a pydantic model | `adapters/openai_models.py` | `HeuristicChatModel` (scriptable per input) |
| `Embedder` | embed documents and queries at `HCS_EMBED_DIMS` | `OpenAIEmbeddings(dimensions=...)` | `HashingEmbedder` (blake2b) |
| `Geocoder` | location text -> point, zip, city, geohash | `adapters/gazetteer.py` | gazetteer itself (offline) |
| `IngestStore` | hashes, chunk upsert, shrink-delete, DLQ, watermark | `mongo/ingest_store.py` | `tests/fakes/ingest` |
| `ContactDirectory` | deterministic-key and geohash6 candidate lookups for entity resolution | `mongo/contact_directory.py` | `tests/fakes/ingest` |
| `SearchStore` | lexical `$search`, semantic `$vectorSearch`, contact hydration, chunk fetch; **every method takes a required `scope: SecurityScope`** | `mongo/search_store.py` | `tests/fakes/search` |
| `SearchLog` | search records and click/open events | `mongo/search_log.py` | `tests/fakes/search` |

Rules:
- Exact method signatures come from the SPEC/PLAN; changing `ports.py` after P00 is a reported
  blocker, not a local edit.
- Ports speak `domain` types (plus raw `dict[str, Any]` for LLM output). No pymongo, bson,
  LangChain or FastAPI types in signatures.
- No other interfaces: no ABC base classes, repository/service/factory hierarchies, DI
  containers, or Protocols for single-implementation pure code.
- Fakes record calls (spies) so tests can assert "never called" (P1-LEX) and "called once per
  document" (P5).

## 5. Config and composition

- `config.py`: one `Settings(BaseSettings)` with `env_prefix="HCS_"` and the Appendix A.3 fields.
  `OPENAI_API_KEY` is read by the OpenAI SDK from the environment, typed `SecretStr` if Settings
  carries it.
- Only `bootstrap` imports `config` (ARCH-06). It instantiates Settings **inside a function**,
  never at module import, and passes plain values (`dims`, `timeout_ms`, `today`, `rrf_k`, a
  constructed client) into constructors.
- `bootstrap` loads with `env_file=".env"` for real runs; tests construct settings with
  `_env_file=None` so a developer's `.env` never leaks into tests.
- Clock: `HCS_TODAY` is resolved in bootstrap and injected. `domain`, `ingestion` and `query`
  never call `date.today()` / `datetime.now()`.
- Clients (`AsyncMongoClient`, `ChatOpenAI`) are created in bootstrap and closed there; never at
  module level.
- `api/app.py` exposes `create_app(...)` taking the services and the token map; `bootstrap/api.py`
  builds them and calls it.

## 6. Rule table and exact checks

Run everything: `uv run lint-imports && uv run ruff check src tests && uv run mypy src && uv run pytest -m "not integration and not eval"`.

| ID | Rule | Check |
|---|---|---|
| ARCH-01 | `domain` is pure: stdlib, pydantic, rapidfuzz only | contract ARCH-01 + allowlist script (6.2) |
| ARCH-02 | `ports` imports `domain` only | contract ARCH-02 + allowlist script |
| ARCH-03 | `ingestion`, `query` import `domain`, `ports` only; exceptions `ingestion.chunking -> langchain_text_splitters`, `ingestion.extract -> pyarrow` | contracts ARCH-03a/b + allowlist script |
| ARCH-04 | `adapters` never imports application code or `api` (the contract also forbids `config` and `bootstrap`, per ARCH-06) | contract ARCH-04 |
| ARCH-05 | `api` imports `query`, `domain`, `ports` only (+ fastapi/starlette/pydantic) | contract ARCH-05 + allowlist script |
| ARCH-06 | only `bootstrap` imports `adapters` and `config` (the contract also forbids importing `bootstrap`; `cli.py` reaches it by string) | contract ARCH-06 |
| ARCH-07 | `synth` is isolated | contracts ARCH-07a/b |
| ARCH-08 | `eval` reaches adapters only through `bootstrap` | contract ARCH-08 |
| TEST-01 | unit tests hermetic: no sockets, no openai import | pytest-socket config (section 7) + grep 6.3 |
| SEC-P2 | `SecurityScope` built only from `AuthContext`; required arg on every `SearchStore` method | grep 6.3 + signature test |
| SEC-P3 | LLM output enters only through `domain` `validate_*` functions | grep 6.3 + adversarial unit tests (scripted fake: extra `tenant_id`, bad enum, malformed JSON) |
| SEC-UI | UI writes text with `textContent` only | grep 6.3 (also asserted by `tests/unit/api/test_static.py`) |
| P1-LEX | name/email/phone and flag-off paths never call `ChatModel` or `Embedder` | spy tests `test_ac01_*`, `test_ac13_*` (call count == 0) + grep 6.3 |

### 6.1 import-linter contracts (`pyproject.toml`, owned by P00)

```toml
[tool.importlinter]
root_package = "contact_search"
include_external_packages = true

[[tool.importlinter.contracts]]
name = "ARCH-01 domain is pure"
type = "forbidden"
source_modules = ["contact_search.domain"]
forbidden_modules = [
  "contact_search.ports", "contact_search.ingestion", "contact_search.query",
  "contact_search.adapters", "contact_search.api", "contact_search.bootstrap",
  "contact_search.config", "contact_search.synth", "contact_search.eval", "contact_search.cli",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "langchain_text_splitters",
  "fastapi", "starlette", "uvicorn", "httpx", "pyarrow", "pydantic_settings",
]

[[tool.importlinter.contracts]]
name = "ARCH-02 ports imports domain only"
type = "forbidden"
source_modules = ["contact_search.ports"]
forbidden_modules = [
  "contact_search.ingestion", "contact_search.query", "contact_search.adapters",
  "contact_search.api", "contact_search.bootstrap", "contact_search.config",
  "contact_search.synth", "contact_search.eval", "contact_search.cli",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "langchain_text_splitters",
  "fastapi", "starlette", "httpx", "pyarrow", "pydantic_settings",
]

[[tool.importlinter.contracts]]
name = "ARCH-03a ingestion imports domain and ports only"
type = "forbidden"
source_modules = ["contact_search.ingestion"]
forbidden_modules = [
  "contact_search.query", "contact_search.adapters", "contact_search.api",
  "contact_search.bootstrap", "contact_search.config", "contact_search.synth",
  "contact_search.eval", "contact_search.cli",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "langchain_text_splitters",
  "fastapi", "starlette", "httpx", "pyarrow", "pydantic_settings",
]
ignore_imports = [
  "contact_search.ingestion.chunking -> langchain_text_splitters",
  "contact_search.ingestion.extract -> pyarrow",
]
# chunking/extract exist only from P02a on; do not fail P00 on the not-yet-matching ignores.
unmatched_ignore_imports_alerting = "warn"

[[tool.importlinter.contracts]]
name = "ARCH-03b query imports domain and ports only"
type = "forbidden"
source_modules = ["contact_search.query"]
forbidden_modules = [
  "contact_search.ingestion", "contact_search.adapters", "contact_search.api",
  "contact_search.bootstrap", "contact_search.config", "contact_search.synth",
  "contact_search.eval", "contact_search.cli",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "langchain_text_splitters",
  "fastapi", "starlette", "httpx", "pyarrow", "pydantic_settings",
]

[[tool.importlinter.contracts]]
name = "ARCH-04 adapters never import application code or api"
type = "forbidden"
source_modules = ["contact_search.adapters"]
forbidden_modules = [
  "contact_search.ingestion", "contact_search.query", "contact_search.api",
  "contact_search.bootstrap", "contact_search.config", "contact_search.synth",
  "contact_search.eval", "contact_search.cli",
]

[[tool.importlinter.contracts]]
name = "ARCH-05 api imports query, domain and ports only"
type = "forbidden"
source_modules = ["contact_search.api"]
forbidden_modules = [
  "contact_search.ingestion", "contact_search.adapters", "contact_search.bootstrap",
  "contact_search.config", "contact_search.synth", "contact_search.eval", "contact_search.cli",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "langchain_text_splitters",
  "pyarrow", "pydantic_settings",
]

[[tool.importlinter.contracts]]
name = "ARCH-06 only bootstrap imports adapters and config"
type = "forbidden"
source_modules = [
  "contact_search.domain", "contact_search.ports", "contact_search.ingestion",
  "contact_search.query", "contact_search.api", "contact_search.synth",
  "contact_search.eval", "contact_search.cli",
]
forbidden_modules = ["contact_search.adapters", "contact_search.config", "contact_search.bootstrap"]

[[tool.importlinter.contracts]]
name = "ARCH-07a synth imports no other contact_search package"
type = "forbidden"
source_modules = ["contact_search.synth"]
forbidden_modules = [
  "contact_search.domain", "contact_search.ports", "contact_search.ingestion",
  "contact_search.query", "contact_search.adapters", "contact_search.api",
  "contact_search.bootstrap", "contact_search.config", "contact_search.eval",
  "contact_search.cli", "pymongo", "openai", "langchain_core", "langchain_openai",
]

[[tool.importlinter.contracts]]
name = "ARCH-07b only bootstrap imports synth"
type = "forbidden"
source_modules = [
  "contact_search.domain", "contact_search.ports", "contact_search.ingestion",
  "contact_search.query", "contact_search.adapters", "contact_search.api",
  "contact_search.eval", "contact_search.cli",
]
forbidden_modules = ["contact_search.synth"]

[[tool.importlinter.contracts]]
name = "ARCH-08 eval reaches adapters only through bootstrap"
type = "forbidden"
source_modules = ["contact_search.eval"]
forbidden_modules = [
  "contact_search.adapters", "contact_search.config", "contact_search.bootstrap",
  "contact_search.api", "contact_search.ingestion", "contact_search.synth",
  "pymongo", "bson", "openai", "langchain_core", "langchain_openai", "pydantic_settings",
]
```

Notes: forbidden contracts also catch indirect chains, so the two `ignore_imports` lines are the
only escape hatches. Adding another `ignore_imports` entry is an architecture change: it needs an
ADR, not a quick fix. External names must be top-level packages (`pyarrow`, not `pyarrow.parquet`).

### 6.2 Third-party allowlist script (ARCH-01/02/03/05)

import-linter can forbid but not allowlist externals. This catches any unexpected third-party
import (`sys.stdlib_module_names` covers the stdlib):

```bash
uv run python - <<'PY'
import ast, pathlib, sys
STD = set(sys.stdlib_module_names) | {"__future__", "contact_search"}
ALLOW = {"domain": {"pydantic", "rapidfuzz"}, "ports": set(), "ingestion": set(),
         "query": set(), "api": {"fastapi", "starlette", "pydantic"}}
EXCEPT = {("ingestion/chunking.py", "langchain_text_splitters"), ("ingestion/extract.py", "pyarrow")}
root, bad = pathlib.Path("src/contact_search"), 0
for pkg, allowed in ALLOW.items():
    mod = root / f"{pkg}.py"
    files = [mod] if mod.exists() else sorted((root / pkg).rglob("*.py"))
    for path in files:
        rel = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Import):
                tops = {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                tops = {node.module.split(".")[0]}
            else:
                continue
            for top in sorted(tops - STD - allowed):
                if (rel, top) not in EXCEPT:
                    print(f"{rel}:{node.lineno}: imports {top}"); bad += 1
sys.exit(1 if bad else 0)
PY
```

### 6.3 Grep recipes (each must print nothing unless the comment says to review hits)

```bash
# TEST-01: no OpenAI in hermetic tests or fakes
grep -rnE '^\s*(import|from)\s+(openai|langchain_openai)\b' tests/unit tests/fakes
# SEC-P2: SecurityScope constructed only in domain/security.py; never optional
grep -rn 'SecurityScope(' src/contact_search | grep -vE 'domain/security.py|class SecurityScope'
grep -rnE 'scope: *(SecurityScope *\| *None|Optional\[SecurityScope\])|scope: *SecurityScope *= *' src/contact_search
grep -rnE 'tenant_id|agent_ids|visible_agent' src/contact_search/domain/filters.py   # review: comments only, never a schema field
# SEC-P3: structured output only in the OpenAI adapter; list call sites, then confirm each result
#         goes straight into a domain validate_* function in the same function body
grep -rn 'with_structured_output(' src/contact_search | grep -v 'adapters/openai_models.py'
grep -rnE '\.(parse_query|extract_signals|explain)\(' src/contact_search/ingestion src/contact_search/query   # review each hit
# SEC-UI: no HTML sinks in the static UI, no inline handlers or inline script in the HTML
grep -rnE 'innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|setTimeout\(["'\'']' src/contact_search/api/static
grep -nE '\son[a-z]+\s*=|<script>|javascript:' src/contact_search/api/static/index.html
# P1-LEX: the router decides without models
grep -nE 'ChatModel|Embedder|ports' src/contact_search/domain/router.py
# Config and clock discipline
grep -rnE 'os\.(environ|getenv)|BaseSettings|load_dotenv' src/contact_search | grep -vE '/(bootstrap/|config\.py)'
grep -rnE 'date\.today\(|datetime\.(now|utcnow)\(' src/contact_search/domain src/contact_search/ingestion src/contact_search/query
# Determinism: Python hash() is salted per process
grep -rnE '(^|[^_.a-zA-Z])hash\(' src/contact_search
```

SEC-P2 signature test (put in `tests/unit/query/`, owner P04a):

```python
import inspect, typing
from contact_search import ports
from contact_search.domain.models import SecurityScope   # type defined in P00; built only in domain/security.py

def test_s04_ac1_every_search_store_method_requires_scope() -> None:
    for name, fn in inspect.getmembers(ports.SearchStore, inspect.isfunction):
        if name.startswith("_"):
            continue
        param = inspect.signature(fn).parameters.get("scope")
        assert param is not None and param.default is inspect.Parameter.empty, name
        assert typing.get_type_hints(fn)["scope"] is SecurityScope, name
```

(Rename to the spec-local ID the SPEC assigns.)

## 7. Tests: markers, naming, hermetic conftest

`pyproject.toml` (P00):

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers --disable-socket --allow-unix-socket"
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
markers = [
  "integration: needs Docker atlas-local (docker compose up -d --wait)",
  "eval: golden-set evaluation; slow",
]
```

`--allow-unix-socket` is required: the asyncio event loop uses a unix `socketpair` internally, and
pytest-socket would otherwise break every async test. TCP stays blocked.

`tests/conftest.py` (P00):

```python
import pytest

def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("integration") or item.get_closest_marker("eval"):
            item.add_marker(pytest.mark.enable_socket)

@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HCS_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("HCS_TODAY", "2026-06-01")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
```

- Unmarked = hermetic: fakes only, no Docker, no network, no `openai` import, no `.env`.
- `integration` fixtures **fail** with "run `docker compose up -d --wait`" when Atlas is
  unreachable; never silently skip (a skip reads as green in verification). They use
  `wait_until_searchable` instead of `sleep` (see `mongodb-atlas-search`).
- Naming: design ACs `test_acNN_<what>` (two digits, `test_ac03_...`); spec-local
  `test_s0N_acK_<what>`. One area per directory: `tests/unit/<area>/test_<module>.py`.
- Coverage check: `uv run pytest --collect-only -q -k ac03` lists at least one test per AC.
- Import fakes as `from tests.fakes.search import ...` (`tests/` is a package).

## 8. Owned-path discipline (parallel implementers)

- Edit only the paths your plan owns. Wave-mates share one working tree; touching their paths
  corrupts their run.
- Shared files are P00-only: `pyproject.toml`, `uv.lock`, `cli.py`, `tests/conftest.py`,
  `config.py`, `ports.py`, package `__init__.py` files. Need a change? Report it as a blocker with the exact
  diff you need; do not make it.
- No new dependencies after P00 (`uv add`, `uv lock` and `pip install` are off limits).
- Format and fix only your own paths: `uv run ruff format <owned paths>`,
  `uv run ruff check --fix <owned paths>`. Run whole-tree checks read-only.
- `docs/INSIGHTS.md` is not owned by any phase: put candidate insights in your handback report.
- Self-check before handing back:
  ```bash
  git diff --name-only "$BASE_SHA"; git ls-files --others --exclude-standard
  ```
  Every listed path must match a glob in your plan's owned paths.

## 9. Anti-patterns (reviewer flags these)

- Interfaces beyond the 7 ports: ABCs, `BaseRepository`, `ServiceFactory`, DI containers.
- `utils.py` / `helpers.py` / `common.py` grab-bags in `domain` (use the topic module).
- Re-exports or side effects in `__init__.py`; module-level `Settings()`, clients or I/O.
- `with_structured_output(SomePydanticModel)` in the adapter; validation belongs in `domain`
  (AC-4 needs per-field drops).
- Building Mongo filters or pipeline stages from a raw LLM or request dict; a security filter
  applied as `$match` after `$search`; `scope` optional, defaulted, or built from the request body.
- `langchain-mongodb` vector stores/retrievers (D3: pymongo direct, explicit filters).
- `ingestion` importing `query` (or the reverse); `api` reaching into `adapters`.
- `datetime.now()` in domain logic; Python `hash()` for anything persisted or embedded.
- Bare `except Exception: pass`; fallbacks must set `degraded=True` and log, and keep the scope.
- Unit tests that open sockets, read `.env`, import `openai`, or `sleep` to wait for mongot.
- Adding `ignore_imports`, `# type: ignore` or `# noqa` to get a gate green.
