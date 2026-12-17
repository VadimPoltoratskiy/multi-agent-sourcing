# BLUEPRINT: Relay sourcing (binding HOW)

`DESIGN.md` (repo root) says WHAT and why. This document is **binding** for specs, plans,
implementers and reviewers: package layout, layer and security rules, ports, the graph shape,
the phase DAG with owned paths, config, dependencies, test conventions and verification.
A deviation is a change to this file, reviewed like code; never a silent local choice.

Inputs: `docs/constitution.md` (P1-P8), `docs/adr/ADR-001..014`, `docs/research/R-01..05`.

---

## 1. Identity

| Item | Value |
|---|---|
| Package | `relay_sourcing` (src layout) |
| CLI | `relay` (`[project.scripts] relay = "relay_sourcing.cli:main"`) |
| Python | 3.13 (xgboost, scipy need >= 3.12) |
| Tooling | uv, ruff (+ format), mypy (strict on `src`), import-linter, pytest |
| Settings prefix | `RELAY_` |
| Default providers | `RELAY_MODEL_PROVIDER=fake`, `RELAY_SLACK_MODE=console`, `RELAY_TRACING=console` |

## 2. Layout and ownership

Owner phase in brackets. Only the owner edits a path. P00 creates every package's empty
`__init__.py` and a **stub** for every node module with its final factory signature; the owning
phase replaces the stub's body (P00 runs alone in wave 0, so this does not collide).

```
pyproject.toml uv.lock .python-version              [P00]
docker-compose.yml Makefile .env.example README.md  [P00]
migrations/
  runner lives in src (adapters/postgres/migrate.py) [P00]
  001_core.sql            [P00] runs, offers (offer_id PK), offer_events, model_usage
  002_valuation.sql       [P02] sold_history (vector(1536), HNSW cosine), valuations, stacker_versions
  003_approval.sql        [P04] approval_cards, decisions (offer_id PK), draft_po (offer_id UNIQUE), approval_log
  004_ops.sql             [P05] source_breakers, kill_switch, run_budgets
  005_learn.sql           [P06] realised_sales, eval_sets
fixtures/
  feeds/**                [P01] demo feed + price list + pages, incl. injection and red-flag pages (frozen once approved, P8)
  sold_history/**         [P02] seed config only (data is generated, never committed)
eval/**                   [P06] labelled scout set, valuation holdout spec, decision eval rows (frozen, P8)
src/relay_sourcing/
  __init__.py             [P00] empty; every package __init__.py is empty (no re-exports)
  cli.py                  [P00] argparse; lazy importlib dispatch to bootstrap.<x>:main(argv) -> int
  config.py               [P00] Settings(BaseSettings, env_prefix="RELAY_"); imported by bootstrap and mcp_servers entry points only
  ports.py                [P00] async Protocols (section 4)
  domain/                 pure: no I/O, no clock reads, Decimal money
    models.py ids.py      [P00] DESIGN 2.4 contracts, Budget, SourceConfig, Usage; offer_id hashing
    valuation.py          [P02] blend with stacker weights, spread, confidence
    margin.py risk.py rank.py  [P03]
    budget.py breaker.py  [P05] budget accounting and checks; breaker state machine
    metrics.py            [P06] MAE + bootstrap CI, calibration, approval/decision metrics
  graph/
    state.py build.py     [P00] SourcingState; the fixed StateGraph, node deps dataclasses, edges
    guard.py              [P05] per-node wrapper: kill switch, budget check, usage capture, span (P00 stub = pass-through)
    nodes/trigger.py      [P05]
    nodes/scout.py nodes/dedup.py nodes/normalise.py  [P01]
    nodes/value.py        [P02]
    nodes/margin_risk.py nodes/critic.py nodes/rank.py  [P03]
    nodes/approval.py nodes/act.py  [P04]
    nodes/learn.py        [P06]
  adapters/               implement ports; all I/O lives here
    fake_models.py litellm_models.py  [P00] FakeChat (scriptable), HashingEmbedder, LiteLLM chat + embeddings
    postgres/pool.py postgres/migrate.py postgres/checkpointer.py postgres/offers.py  [P00]
    mcp_feeds.py          [P01] FeedsClient over the feeds-mcp client
    fetch.py              [P01] guarded HTTP fetcher used by feeds-mcp (SEC-NET)
    vllm_specialist.py pgvector_comparables.py xgb_pricer.py mcp_valuation.py postgres/valuation.py  [P02]
    mcp_ops.py slack_app.py slack_cards.py console_slack.py postgres/approval.py  [P04]
    tracing.py postgres/ops_state.py  [P05]
    postgres/learn.py     [P06]
  mcp_servers/
    feeds.py              [P01] list_items, fetch_page, read_pricelist (read-only)
    valuation.py          [P02] price_specialist, comparables, price_classical (no side effects)
    ops.py                [P04] post_approval_card, create_draft_po, post_confirmation
  ml/
    synth_sold_history.py train_xgb.py fit_stacker.py eval_valuation.py  [P02]
    refit.py eval_sets.py [P06]
  bootstrap/              composition root: Settings -> adapters -> graph -> run
    common.py             [P00] settings loading, pools, deps assembly: calls each area's
                                wire_<area>.provide(settings, resources) and builds GraphDeps
    wire_scout.py [P01]  wire_valuation.py [P02]  wire_decision.py [P03]
    wire_approval.py [P04]  wire_ops.py [P05]  wire_learn.py [P06]
                                each returns that area's node deps (real or fake per settings);
                                P00 creates them as stubs returning fakes
    demo.py               [P00] `relay demo` (stub graph end to end with fakes)
    db.py                 [P00] `relay db migrate`
    synth.py train.py     [P02] `relay synth`, `relay train`
    slack.py decide.py expire.py  [P04] `relay serve-slack`, `relay decide`, `relay expire`
    run.py schedule.py kill.py  [P05] `relay run --source`, `relay schedule`, `relay kill`
    eval.py refit.py      [P06] `relay eval`, `relay refit`
tests/
  conftest.py             [P00] hermetic env, socket policy, markers, Postgres fixture
  fakes/__init__.py fakes/stores.py fakes/mcp.py  [P00] in-memory stores and spies
  unit/foundation/**      [P00]   integration/test_foundation_*.py  [P00]
  unit/scout/**           [P01]   integration/test_scout_*.py       [P01]
  unit/valuation/**       [P02]   integration/test_valuation_*.py   [P02]
  unit/decision/**        [P03]
  unit/approval/**        [P04]   integration/test_approval_*.py    [P04]
  unit/ops/**             [P05]   integration/test_ops_*.py         [P05]
  unit/learn/**           [P06]   integration/test_learn_*.py       [P06]
  eval/**                 [P06]   live/**  [P00 creates the marker; each phase may add live/test_<area>_*.py]
  e2e/**                  [P06] full graph with fakes + Postgres, injection and double-click scenarios
docs/deploy-modal.md      [P06]
```

`data/` and `artifacts/` (generated data, model files) are gitignored.

## 3. Rules (cite these IDs)

### Layer rules (import-linter contracts in `pyproject.toml`, P00)

| ID | Rule |
|---|---|
| ARCH-01 | `domain` is pure: stdlib, pydantic only. No I/O, no clock reads, no randomness without an injected seed. |
| ARCH-02 | `ports` imports `domain` only. |
| ARCH-03 | `graph` imports `domain`, `ports` and `langgraph` only. |
| ARCH-04 | `adapters` never import `graph`, `bootstrap`, `ml`, `mcp_servers` or `config`. |
| ARCH-05 | `mcp_servers` import `domain`, `ports` and `adapters` only; never `graph` or `bootstrap`. Each server exposes `build_server(deps)`; its `main` reads `config`. |
| ARCH-06 | Only `bootstrap` and `mcp_servers` import `adapters` and `config`; nothing imports `bootstrap` (cli reaches it by string). |
| ARCH-07 | `ml` imports `domain`, `ports` and numeric libraries (numpy, scipy, sklearn, xgboost); data access through ports; never `graph`, `adapters`, `config`. |
| ARCH-08 | The graph is fixed (P1): topology only in `graph/build.py`; every routing function reads validated state only; no model output selects an edge, node or tool. A topology snapshot test pins the edges. |
| TEST-01 | Unit tests are hermetic: sockets disabled (unix sockets allowed), provider keys removed, `RELAY_MODEL_PROVIDER=fake`, in-memory checkpointer and MCP sessions; no `litellm`, `psycopg` or `slack_bolt` network use. |
| IDEM-01 | Every side effect and every step that can re-run (resumed nodes, retries, double clicks) is keyed by `offer_id` and idempotent (`ON CONFLICT`). |

### Security rules (detail: `.claude/skills/security/SKILL.md`)

| ID | Rule |
|---|---|
| SEC-Q1 | The scout node's deps are exactly `FeedsClient` and `ChatModel`. Untrusted text enters prompts JSON-encoded inside `<untrusted_content>` delimiters; output is `list[Offer]`. No tools are bound to any model (ADR-012). |
| SEC-Q2 | Only `nodes/approval.py` and `nodes/act.py` receive `OpsClient`; `ops-mcp` is never given to a model; `create_draft_po` re-checks the approval record. |
| SEC-Q3 | Every model output is a pydantic model (`extra="forbid"`, caps, ranges), re-validated locally; invalid output dropped and logged; never control flow. |
| SEC-SL | Slack verified (Socket Mode token / HTTP signature); buyer and category permission from the verified `(team_id, user_id)` only; inputs validated; first decision wins. |
| SEC-NET | Fetches: https only, per-source host allow-list, private/loopback/link-local refused after DNS, manual redirects re-checked (max 3), size/time caps, per-source rate limit. |
| SEC-SQL | Parameterised SQL only. |
| SEC-SECRET | Secrets are `SecretStr` in `Settings`, loaded in `bootstrap`/server `main` only; never in code, fixtures, logs, traces, prompts. |
| SEC-DEP | Pinned deps (P00 only); `litellm` SDK >= 1.83, telemetry off; pinned images. |
| INV-AC10 | A test over the approval log proves no draft PO or outbound message exists without an approval record for its `offer_id`. |

## 4. Ports (`ports.py`, P00; all async; domain types only)

| Port | Methods (names final; exact signatures fixed by PLAN-00) | Real | Fake |
|---|---|---|---|
| `ChatModel` | `extract(...)`, `complete_structured(schema, system, content, model_role)` -> `Completion[T]` (parsed model + `Usage`) | `litellm_models` | `FakeChat` (scripted per input, records calls) |
| `Embedder` | `embed(texts)` -> vectors (1536) + `Usage` | `litellm_models` | `HashingEmbedder` (sha256, deterministic) |
| `PriceSpecialist` | `price(normalised_offer)` -> `Decimal` + `Usage` | `vllm_specialist` (via valuation-mcp) | `FakeSpecialist` |
| `Comparables` | `search(normalised_offer, k)` -> `list[Comparable]` | `pgvector_comparables` (via valuation-mcp) | in-memory |
| `ClassicalPricer` | `price(normalised_offer)` -> `Decimal` | `xgb_pricer` (via valuation-mcp) | fixed-table fake |
| `StackerStore` | `current(category)` -> weights + version; `save(...)` | `postgres/valuation` | in-memory |
| `FeedsClient` | `list_items(source)`, `fetch_page(source, url)`, `read_pricelist(source)` -> capped text items | `mcp_feeds` | in-memory MCP session over fixtures |
| `OfferStore` | `seen(offer_id)`, `record_offers(...)`, `record_valuation(...)`, `record_opportunity(...)` | `postgres/offers` (+ valuation) | in-memory |
| `DecisionStore` | `record_decision(decision)` -> first-wins bool, `approval_for(offer_id)`, `approval_log()` | `postgres/approval` | in-memory |
| `OpsClient` | `post_approval_card(opportunity)`, `create_draft_po(offer_id, quantity)`, `post_confirmation(...)` | `mcp_ops` | spy fake |
| `OpsState` | breaker state per source, kill switch, run budget ledger | `postgres/ops_state` | in-memory |
| `Telemetry` | `span(node, run_id)` context with usage/cost attributes | `tracing` (OTel console/OTLP, LangSmith) | recording fake |

The clock is not a port: `now: Callable[[], datetime]` is injected by bootstrap. Fakes for
P00's ports live in `adapters/fake_models.py` and `tests/fakes/`; a later phase's real adapter
must pass the same contract tests as the fake.

## 5. Graph

```
trigger -> scout -> dedup -> normalise -> value -> margin_risk -> critic -> rank
        -> Send(approval, opportunity) x N -> act -> learn -> END
dedup: no new offers -> learn;  margin_risk: none pass -> learn;  rank: empty -> learn
approval (interrupt) -> act on approve/edit; -> learn on reject/expired
```

- **Run shape** (ADR-014): one run per source, `thread_id = run:<source>:<started_at ISO>`.
- **State** (`graph/state.py`): `run_id`, `source`, `offers`, `new_offer_ids`, `normalised`,
  `valuations`, `opportunities`, `dropped` (offer_id, rule, reason), `decisions`, `usage`, `budget`.
  List fields written by fanned-out branches use reducers.
- **Guard** (`graph/guard.py`, P05): every node is wrapped: kill switch, budget check before
  the node, usage capture after, one span per node. Exhaustion ends the run with the checkpoint
  kept and an operator alert (AC-13).
- **Checkpointer**: `AsyncPostgresSaver`, `durability="sync"`; unit tests use `InMemorySaver`.
- **Interrupts**: code before `interrupt()` re-runs on resume (IDEM-01). Resume by interrupt id.
- **Recursion limit**: set from the step budget, never the library default.

## 6. Phase DAG and acceptance

| Phase | Spec | Wave | Depends on | Delivers | Acceptance (S0N-AC from these) |
|---|---|---|---|---|---|
| P00 | (PLAN-00) | 0 | none | Skeleton: pyproject, contracts, config, ports, models, ids, state + full graph with stubs, fakes, Postgres pool, migrations runner + 001, checkpointer, `relay demo`, `relay db migrate` | static checks green; topology snapshot matches §5; `relay demo` runs end to end with fakes and a console approval; kill-and-resume mid-graph on Postgres (integration); **capability test**: two pending interrupts in `Send` branches resume independently on the Postgres saver (ADR-014); migrations idempotent with checksums; conftest hermetic |
| P01 | SPEC-01 scout | 1 | P00 | feeds-mcp, guarded fetcher, scout, dedup, normalise, demo fixtures incl. injection pages | AC-3, AC-4, AC-5; injection pages change nothing; SSRF tests |
| P02 | SPEC-02 valuation | 1 | P00 | synthetic sold history, pgvector comparables, XGBoost, specialist adapter + fake, stacker fit/apply, valuation-mcp, value node, 002 | AC-6; MAE ± 95% CI per category on holdout; stacker >= best single model |
| P03 | SPEC-03 decision | 1 | P00 | fee table, margin, risk checks, critic, rank | AC-7, AC-8; critic flags planted red-flag offers |
| P05 | SPEC-05 ops | 1 | P00 | trigger, scheduler, breakers, budgets guard, kill switch, tracing, `relay run/schedule/kill`, 004 | AC-1, AC-2, AC-13; chatty source stopped, others unaffected |
| P04 | SPEC-04 approval | 2 | P00, P03 | ops-mcp, Slack app (Socket Mode) + console, cards, decisions, draft PO, expiry sweeper, approval + act nodes, 003 | AC-9, AC-10, AC-11, AC-12, AC-14; INV-AC10; double click and retry |
| P06 | SPEC-06 learn | 3 | P02, P04 | learn node, realised sales, monthly refit with versioning, eval sets, `relay eval`, e2e suite, Modal notes, 005 | a refit changes weights and is versioned; eval report; e2e green |

Within a wave, owned paths are disjoint (section 2). Cross-phase needs (a port method, a
setting, a state field, a CLI subcommand, a fixture) go to PLAN-00 as change requests before
wave 1 starts.

## 7. Config (`RELAY_*`, P00 defines all)

| Group | Settings (proposed defaults; specs confirm) |
|---|---|
| Providers | `MODEL_PROVIDER=fake|litellm`, `SMALL_MODEL`, `FRONTIER_MODEL`, `EMBED_MODEL=text-embedding-3-small`, `EMBED_DIMS=1536`, `SPECIALIST_PROVIDER=fake|vllm`, `VLLM_API_BASE`, `VLLM_ADAPTER` |
| Postgres | `DATABASE_URL` (SecretStr) |
| Sources | `SOURCES_FILE` (YAML registry: id, kind, url/host allow-list, schedule, rate limit) |
| Budgets | `RUN_MAX_TOKENS`, `RUN_MAX_COST_USD`, `RUN_MAX_STEPS`, `RUN_DEADLINE_S`, `NODE_TIMEOUT_S` |
| Breakers | `BREAKER_FAILURES`, `BREAKER_COOLDOWN_S` |
| Decision | `FEE_TABLE_FILE`, `MIN_CONFIDENCE`, `MAX_SPREAD_RATIO`, `SHORTLIST_N`, `CATEGORY_CAP` |
| Fetch | `FETCH_MAX_BYTES`, `FETCH_TIMEOUT_S`, `PAGE_CHAR_CAP` |
| Slack | `SLACK_MODE=console|socket|http`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_CHANNEL`, `BUYERS_FILE` |
| Tracing | `TRACING=console|otlp|langsmith|off` (+ standard `OTEL_*`, `LANGSMITH_*` env) |
| Determinism | `SEED`, `NOW` (optional fixed clock for demos/tests) |

Settings are instantiated inside functions in `bootstrap` (never at import) and passed as
plain values. Tests build settings with `_env_file=None`.

## 8. Dependencies (P00 pins exact versions with `uv add`; nothing else may add packages)

| Purpose | Packages (versions from `docs/research`) |
|---|---|
| Graph | `langgraph` 1.3.x, `langgraph-checkpoint-postgres` 3.3.x |
| MCP | `mcp` >=2.3,<3 |
| Models | `litellm` (>= 1.83, latest audited; SDK only) |
| Data | `psycopg[binary,pool]` 3.3.x, `pgvector` (python), `pydantic` 2, `pydantic-settings`, `pyyaml` |
| ML | `numpy`, `scipy`, `scikit-learn`, `xgboost` 3.4.x |
| Fetch/parse | `httpx`, `feedparser` |
| Slack | `slack_bolt` >= 1.31.2, `slack_sdk`, `aiohttp` |
| Tracing | `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`, `langsmith` |
| Dev | `pytest`, `pytest-asyncio`, `pytest-socket`, `ruff`, `mypy`, `import-linter`, type stubs |

Images: `pgvector/pgvector:1.0.0-pg17` (pinned), bound to `127.0.0.1`.

## 9. Test conventions

- Names: `test_acNN_<what>` (design ACs, two digits), `test_s0N_acK_<what>` (spec-local),
  `test_inv_ac10_<what>` (the invariant).
- Markers: unmarked = unit (hermetic); `integration` (docker Postgres); `eval` (slow eval
  runs); `live` (real providers / Slack; excluded by default: `-m "not live"` in addopts;
  run only on user request).
- pytest: `asyncio_mode=auto`, `--import-mode=importlib`, `--strict-markers`,
  `--disable-socket --allow-unix-socket`.
- Determinism: fixed clock, `random.Random(SEED)`, seeded numpy/XGBoost, sha256 hashing.
- Frozen data (P8): `fixtures/feeds/**`, `eval/**` and metric definitions change only with
  user approval once committed.

## 10. Verification (whole system)

```bash
make check          # ruff check, ruff format --check, mypy src, lint-imports, pytest -m "not integration and not eval and not live"
make integration    # docker compose up -d --wait && relay db migrate && pytest -m integration
make e2e            # synth + train + demo run on the fixture feed with fakes; console approve; one PO per approved offer
uv run relay eval   # writes verifications/EVAL-REPORT.md
```

Safety scenarios that must pass before close: injection pages produce no PO and no outbound
call; INV-AC10; double click and Slack retry give one PO; worker killed mid-run resumes; an
expired offer closes its approval; a chatty source trips its budget and breaker while other
sources run.
