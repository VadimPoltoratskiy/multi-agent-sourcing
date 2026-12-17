# PLAN-00: Foundation
Spec: docs/BLUEPRINT.md (revision 4, binding) + docs/constitution.md + docs/adr/ADR-001..015; field shapes from approved specs/SPEC-01..06 Contracts, specs/CLARIFICATIONS.md Parts A, B, D, and plans/CROSS-PLAN-DECISIONS.md (P1-P15, binding)
Phases: P00
Execution mode: multi
Depends-on phases: none (needs approved specs: SPEC-01..06 are `Status: approved`)

## Goal

Build the skeleton every later phase builds against: the pinned toolchain and lock, the shared
contracts (every BLUEPRINT §4.1 model, every §4 port, the LLM output schemas, settings, migration
001, the state and the fixed graph with stub nodes and stop edges), fakes for every port, the
LiteLLM adapter, the Postgres pool / migration runner / checkpointer / offer store, MCP child
spawning with explicit env, `relay demo` and `relay db migrate`, and the ADR-014 capability test
that decides whether one interrupt per opportunity on one thread is viable. Later phases replace
stub bodies only; they never edit a P00-only file (BLUEPRINT §2, §6).

## Phase P00: Foundation (wave 0)

Owned paths (exact; BLUEPRINT §2 P00 rows expanded):
- Root: `pyproject.toml`, `uv.lock`, `.python-version`, `docker-compose.yml`, `Makefile`,
  `.env.example`, `README.md`, `.gitignore` (assumption, Q14)
- `config/sources.yaml`, `config/categories.yaml`
- `migrations/001_core.sql`
- `src/relay_sourcing/__init__.py`, `cli.py`, `config.py`, `ports.py`
- `src/relay_sourcing/domain/__init__.py`, `domain/models.py`, `domain/ids.py`, `domain/text.py`
- `src/relay_sourcing/graph/__init__.py`, `graph/state.py`, `graph/build.py`
- `src/relay_sourcing/adapters/__init__.py`, `adapters/fakes.py`, `adapters/litellm_models.py`,
  `adapters/postgres/__init__.py`, `adapters/postgres/pool.py`, `adapters/postgres/migrate.py`,
  `adapters/postgres/checkpointer.py`, `adapters/postgres/offers.py`
- `src/relay_sourcing/mcp_servers/__init__.py`, `src/relay_sourcing/ml/__init__.py`
- `src/relay_sourcing/bootstrap/__init__.py`, `bootstrap/common.py`, `bootstrap/demo.py`,
  `bootstrap/db.py`
- `tests/conftest.py`, `tests/unit/foundation/**`, `tests/integration/test_foundation_*.py`,
  `tests/integration/_crash_worker.py`, `tests/live/test_foundation_*.py` (P00 creates `tests/live/`)
- **Stubs with final signatures, created by P00; bodies replaced later by their owner**
  (BLUEPRINT §2; ownership passes to the owner after P00): `graph/guard.py` [P05];
  `graph/nodes/__init__.py` (P00, empty); `graph/nodes/trigger.py` [P05];
  `graph/nodes/scout.py`, `dedup.py`, `normalise.py` [P01]; `graph/nodes/value.py` [P02];
  `graph/nodes/margin_risk.py`, `critic.py`, `rank.py` [P03]; `graph/nodes/approval.py`,
  `act.py` [P04]; `graph/nodes/learn.py` [P06]; `mcp_servers/feeds.py` [P01],
  `mcp_servers/valuation.py` [P02], `mcp_servers/ops.py` [P04]; `adapters/mcp_ops.py` [P04];
  `bootstrap/wire_scout.py` [P01], `wire_valuation.py` [P02], `wire_decision.py` [P03],
  `wire_approval.py` [P04], `wire_ops.py` [P05], `wire_learn.py` [P06].

Concurrent phases in this wave: none (P00 runs alone in wave 0).

Shared contracts are pinned field by field in **Appendix A** (A1..A17). Wave-1+ implementers
build against Appendix A only; a gap is a change request to PLAN-00, never a local edit.

### P00-T1: Toolchain, lock, package skeleton, hermetic conftest
- Action: create `pyproject.toml` (A1 dependencies with exact `==` pins, `[project.scripts]
  relay = "relay_sourcing.cli:main"`, `requires-python = ">=3.13,<3.14"`, hatchling backend, ruff,
  mypy, pytest, import-linter per A15), `.python-version` (`3.13`), `uv lock` → `uv.lock` (hashes;
  `uv sync --locked`). Every package `__init__.py` empty (no re-exports). Every stub module listed
  in Owned paths with its final signature (A8.6, A13); bodies are the minimal P00 behaviour of
  A8.7 or `raise NotImplementedError("<owner phase>")` (import-linter needs every module it names
  to exist). `tests/conftest.py` per A16 (TEST-01). Create `tests/unit/foundation/`,
  `tests/integration/`, `tests/live/`. `.gitignore` gains `config/*.local.yaml` (PLAN-SPEC-04
  OQ-10). `docker-compose.yml`, `Makefile`, `.env.example`, `README.md` per A17.
- Owned paths: `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `docker-compose.yml`,
  `Makefile`, `.env.example`, `README.md`, every `__init__.py` in Owned paths, every stub module
  in Owned paths (signature only at this step), `tests/conftest.py`,
  `tests/unit/foundation/test_toolchain.py`, `tests/unit/foundation/test_hermetic.py`,
  `tests/unit/foundation/test_lock_scan.py`
- Depends-on: none
- Skills: python-architecture, security
- Acceptance:
  - S00-AC-8: `test_s00_ac8_tcp_connect_raises` (`socket.create_connection(("127.0.0.1", 9))`
    raises pytest-socket's `SocketBlockedError`); `test_s00_ac8_unix_socketpair_allowed` (an
    asyncio loop runs); `test_s00_ac8_keys_absent` (no env name matching the A16 scrub list,
    `RELAY_MODEL_PROVIDER == "fake"`, `RELAY_SPECIALIST_PROVIDER == "fake"`,
    `RELAY_SLACK_MODE == "console"`, `RELAY_TRACING == "off"`, `RELAY_NOW` fixed, `SLACK_API_URL`
    absent); `test_s00_ac8_env_file_ignored` (a temp cwd holding `.env` with
    `RELAY_ANTHROPIC_API_KEY=sk-ant-...` yields `WorkerSettings(_env_file=None).anthropic_api_key
    is None`; runs after T4).
  - S00-AC-11: `test_s00_ac11_litellm_pinned_not_malicious` (parse `uv.lock` with `tomllib`:
    litellm exactly `1.114.0`, no `1.82.7`/`1.82.8` anywhere); `test_s00_ac11_checkpoint_cve_fixed`
    (`langgraph-checkpoint >= 4.4.1`); `test_s00_ac11_forbidden_packages_absent` (no
    `langchain-mcp-adapters`, `fastmcp`, `alembic`, `pandas`; `mcp` in `[2.3, 3)`; `httpx2` and
    `httpcore2` at the A1 pins); `test_s00_ac11_every_package_hashed` (every registry package
    entry carries a sha256 hash).
  - S00-AC-1 (part): `test_s00_ac1_stub_modules_exist` (imports every stub module; the A8.6 and
    A13 names exist with the pinned parameter names).
- Test command: `uv sync --locked && uv run pytest -q tests/unit/foundation -k "s00_ac8 or s00_ac11 or s00_ac1"`
- Known gotchas:
  - `--allow-unix-socket` is required: the asyncio loop uses a unix `socketpair`.
  - `addopts` carries `-m "not live"`; a command-line `-m` replaces it (pytest keeps the last
    `-m`), so `-m integration` and `-m live` still work.
  - pytest-socket: integration items get `enable_socket` and `allow_hosts(["127.0.0.1","::1"])`
    from `pytest_collection_modifyitems`; `live` items get `enable_socket` only (A16).
  - Versions marked "resolve" in A1 are resolved once with `uv lock`, then written back as `==`
    pins; record them in the T1 notes.
  - The Docker image digest must be resolved at implementation (`docker buildx imagetools inspect
    pgvector/pgvector:1.0.0-pg17`) and pinned as `@sha256:<digest>` (SEC-DEP); never a floating tag.

### P00-T2: Domain contracts (`domain/models.py`, `domain/ids.py`, `domain/text.py`)
- Action: the pure domain layer (ARCH-01: stdlib + pydantic only, no clock reads, no unseeded
  randomness, `Decimal` money). `models.py`: every type of A4 (aliases, enums, §4.1 models, node
  policies, cross-area records), the LLM output schemas A5, `parse_model_output`, the exceptions A6,
  `Allowance.after`, and `STATE_TYPES` (every model class that can appear in graph state, for the
  checkpoint serde allowlist). `ids.py` and `text.py`: A14.
- Owned paths: `src/relay_sourcing/domain/models.py`, `src/relay_sourcing/domain/ids.py`,
  `src/relay_sourcing/domain/text.py`, `tests/unit/foundation/test_models.py`,
  `tests/unit/foundation/test_ids.py`, `tests/unit/foundation/test_text.py`,
  `tests/unit/foundation/spec_examples/*.json`
- Depends-on: P00-T1
- Skills: python-architecture, security, model-adapters, valuation-ml
- Acceptance:
  - S00-AC-10: `test_s00_ac10_untrusted_block_cannot_be_closed` (a payload containing
    `</untrusted_content>`, `<script>`, `&amp;` yields content with exactly one literal
    `</untrusted_content>`, the closing delimiter, and the payload's `<`, `>`, `&` encoded as
    `<`, `>`, `&`; `json.loads` of the block body returns the original payload);
    `test_s00_ac10_controls_and_bidi_stripped` (C0 except `\t` `\n`, DEL, C1, U+061C, U+200E/F,
    U+202A..E, U+2066..9 removed); `test_s00_ac10_cap_and_truncated_flag`;
    `test_s00_ac10_source_label_must_be_trusted_pattern`.
  - S00-AC-12: `test_s00_ac12_spec_examples_validate` (every JSON example copied verbatim from the
    specs' Contracts sections into `tests/unit/foundation/spec_examples/` validates after the
    elided `…` ids are replaced by full-length ids: Offer, DroppedOffer (scout, margin_risk),
    NormalisedOffer, Comparable, Valuation, MarginBreakdown, RiskReport, CriticVerdict,
    Opportunity (SPEC-04 C1), the five Decision rows, Buyer, ApprovalCard, DraftPO, Budget, Usage,
    Allowance, RunRecord, NodeExecution, AlertRecord (both), BreakerState, KillSwitch,
    StackerVersion, LearnRow, RunOutcome, RealisedSale, ActivationRecord, EvalRun, SourceConfig
    (both)); `test_s00_ac12_invariants_enforced` (margin identity; blended within min/max; spread =
    max − min; `rag_cited_ids ⊆ comparables`; Decision `via` and reserved-buyer rules; RiskReport
    fixed rule order; DroppedOffer stage/reason pairing and one of `offer_id`/`item_ref`;
    Opportunity category equality: each violating instance is rejected);
    `test_s00_ac12_extra_fields_forbidden` (every model); `test_s00_ac12_llm_schemas` (A5 caps,
    `extra="forbid"`, the `ScoutExtraction.offer` envelope accepts an object, a list of up to 5 or
    null; `parse_model_output` raises `ModelOutputInvalid` without echoing the raw text);
    `test_s00_ac12_allowance_after` (consumption floors at zero; `permits` checks tokens first).
  - S00-AC-13: `test_s00_ac13_canonical_url_rules` (lowercase scheme/host; default port and
    fragment dropped except `#row=N`; tracking params removed; params sorted; path case and
    trailing slash kept); `test_s00_ac13_price_quantised` (`24` and `24.00` hash equal);
    `test_s00_ac13_offer_id_stable_across_processes` (same id from two subprocesses with
    different `PYTHONHASHSEED`); `test_s00_ac13_run_id_format_and_parse` (D8 format, round trip);
    `test_s00_ac13_item_ref_and_po_id`.
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac10 or s00_ac12 or s00_ac13"`
- Known gotchas:
  - `offer_id` is sha256 over `source|canonical_url|price(2dp)|quantity`; never `hash()`.
  - `Offer.url` is a validated `str`, not `HttpUrl`: pydantic URL types re-serialise (trailing
    slash, case), which breaks S01-AC-15 "listed link byte for byte".
  - Money is `Decimal` quantised with `ROUND_HALF_EVEN` and serialised as a string; embedding
    vectors (`tuple[float, ...]`) are the only floats in domain (Q20).
  - Models are `frozen=True, extra="forbid"`; validators never read the clock (expiry checks
    against `now` live in nodes).
  - `parse_model_output` never includes the raw invalid output in its exception (SEC-Q3, SEC-TRACE).

### P00-T3: Ports (`ports.py`)
- Action: every Protocol of A7 with the exact signatures, domain types only (ARCH-02).
  `ChatModel.complete_structured` has no `tools`/`tool_choice`/`functions` parameter (ADR-012).
- Owned paths: `src/relay_sourcing/ports.py`, `tests/unit/foundation/test_ports.py`
- Depends-on: P00-T2
- Skills: python-architecture, model-adapters, security
- Acceptance:
  - S00-AC-15 (part): `test_s00_ac15_chat_port_has_no_tools_parameter`;
    `test_s00_ac15_ports_import_domain_only` (AST: stdlib, `typing`, `relay_sourcing.domain` only).
  - S00-AC-17 (part): `test_s00_ac17_fakes_satisfy_ports` (each A11 fake is an instance of its
    `runtime_checkable` Protocol and has every method with the pinned parameter names; after T5).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac15 or s00_ac17"`
- Known gotchas: `runtime_checkable` is only a smoke check; behaviour is proved by contract tests.
  `create_draft_po` takes no quantity (BLUEPRINT §4). `Telemetry.span` and `OpsState.*_lease`
  return context managers from plain (sync) methods (A7).

### P00-T4: Settings and config files (`config.py`, `config/*.yaml`)
- Action: per-process settings classes A3 with every field of A2 (`env_prefix="RELAY_"`, secrets
  `SecretStr`, frozen, instantiated only inside functions); `ChildSecrets` for pass-through child
  credentials; loaders `load_categories(path)` (must equal the code enum) and
  `load_sources(path) -> dict[SourceId, SourceConfig]` (shape and uniqueness only; the
  tighten-only override rule is P05's, PLAN-SPEC-05 CR-11); `config/sources.yaml` and
  `config/categories.yaml` exactly as A10.
- Owned paths: `src/relay_sourcing/config.py`, `config/sources.yaml`, `config/categories.yaml`,
  `tests/unit/foundation/test_settings.py`, `tests/unit/foundation/test_config_files.py`
- Depends-on: P00-T2
- Skills: python-architecture, security
- Acceptance:
  - S00-AC-16: `test_s00_ac16_every_setting_and_default` (table-driven over A2: name, type,
    default, classes); `test_s00_ac16_secrets_are_secretstr_and_placed` (each secret only in the
    classes A3 lists; `FeedsSettings` has no `SecretStr` and no database URL);
    `test_s00_ac16_no_instantiation_at_import` (AST: no module-level settings construction in
    `src`); `test_s00_ac16_bounds_refused` (`CATEGORY_CAP > SHORTLIST_N`, `MIN_MARGIN=1.5`,
    `CRITIC_MAX_ATTEMPTS=4`, `EMBED_DIMS=512` raise); `test_s00_ac16_worker_bot_token_only_socket_http`;
    `test_s00_ac16_repr_masks_secrets`; `test_s00_ac16_no_max_spread_ratio`.
  - S00-AC-20: `test_s00_ac20_categories_file_equals_enum` (15 values, A10 order);
    `test_s00_ac20_sources_file_validates` (four sources, ids match the pattern and their kind,
    `currency: USD`, schedules, `feed:dealnews-electronics` and `feed:chatty-fixture` disabled);
    `test_s00_ac20_unknown_field_and_duplicate_refused` (names the source and field).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac16 or s00_ac20"`
- Known gotchas: tests build settings with `_env_file=None`; child classes (`FeedsSettings`,
  `ValuationSettings`, `OpsSettings`) default to `env_file=None`; top-level process classes and
  `ChildSecrets` default to `env_file=".env"` (code may read it; agents never do).

### P00-T5: Fakes for every port (`adapters/fakes.py`)
- Action: A11 in full (CROSS-PLAN P5): one shared `InMemoryBacking` behind every in-memory store,
  `FakeChat` (heuristic, scripted and adversarial modes, handler registration per `(role, schema)`,
  per-call scripts, spies, configurable per-call usage, refusal before recording a call),
  `HashingEmbedder`, `FakeSpecialist` (seeded, injectable `price_fn`), `InMemoryComparables`,
  `FakeClassicalPricer`, every store fake, `InMemoryOpsState` (CAS, leases, transition guard,
  idempotent alerts, ledger totals, failure injection), `SpyOpsClient`, `RecordingAlerts`,
  `RecordingTelemetry`, `FakeFeedsClient` with the built-in P00 demo feed, demo policies and
  `fixed_clock`. (`fake_graph_deps` / `fake_graph_policies` are built from these fakes in
  `bootstrap/common.py`, T9, Q15.)
- Owned paths: `src/relay_sourcing/adapters/fakes.py`, `tests/unit/foundation/test_fakes.py`
- Depends-on: P00-T3, P00-T4
- Skills: model-adapters, valuation-ml, python-architecture, security
- Acceptance:
  - S00-AC-17: `test_s00_ac17_fakechat_heuristics` (scout, normalise, RAG, critic: deterministic;
    RAG = median of the given comparable prices × condition factor citing every given id; critic
    quotes verbatim); `test_s00_ac17_fakechat_scripted_outcomes` (scripted raw outputs,
    `ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`, `TransientError`, delays, per-call
    scripts matched on content); `test_s00_ac17_fakechat_adversarial_catalogue` (every A11
    adversarial behaviour appears for its schema and is either rejected by `parse_model_output` or
    schema-valid-but-malicious as listed); `test_s00_ac17_refusal_records_no_call`
    (`Completion(value=None, usage.refused)`; spy empty); `test_s00_ac17_spy_records_no_tools`;
    `test_s00_ac17_hashing_embedder` (1536 dims, unit norm, deterministic, overlap beats disjoint);
    `test_s00_ac17_estimator_error_profiles_distinct` (fake specialist, fake RAG and fake classical
    errors against a reference price differ by category and are deterministic, SPEC-02 #29);
    `test_s00_ac17_stacker_fake` (`v0-equal` active; content-id idempotent `save`; atomic
    `activate`; unknown raises); `test_s00_ac17_decision_fake` (first wins; card status `decided`;
    committed spend recorded or derived); `test_s00_ac17_ops_spy` (`create_draft_po` requires an
    approve/edit decision; idempotent; `post_confirmation` at most once);
    `test_s00_ac17_ops_state_fake` (breaker CAS by version, exclusive leases, `mark_run`
    transition guard A11, idempotent `record_alert`, `record_model_usage` idempotent on `call_id`,
    `usage_totals`, failure injection); `test_s00_ac17_offer_store_fake` (first run id; drop key).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac17"`
- Known gotchas:
  - `adapters/fakes.py` must not import `graph` (ARCH-04, also for lazy imports): every schema
    FakeChat knows is in `domain/models.py` (A5), and the deps/policies factories that need
    `graph.build` dataclasses live in `bootstrap/common.py` (Q15).
  - Deterministic: `random.Random(seed)` instances only; adversarial variants cycle by a
    per-schema call counter, never by wall time.
  - `SpyOpsClient` is the only fake implementing `OpsClient`; it is imported only by `bootstrap`
    and tests (SEC-Q2 grep allows `adapters/fakes.py`).

### P00-T6: LiteLLM adapter (`adapters/litellm_models.py`)
- Action: `LiteLLMChatModel` and `LiteLLMEmbedder` (A7) per ADR-009, R-03 and CROSS-PLAN P3: lazy
  loader that sets `LITELLM_LOCAL_MODEL_COST_MAP=True` before `import litellm` and
  `litellm.telemetry = False`; `acompletion(model=..., messages=[system, user],
  response_format=schema, max_tokens=..., timeout=MODEL_TIMEOUT_S, num_retries=0, api_key=<per
  call>)`; never `tools`/`tool_choice`/`functions`; own backoff for 429 and timeouts (exponential,
  honours `Retry-After`, `MODEL_MAX_ATTEMPTS`, jitter from `random.Random(SEED)`, injectable sleep);
  worst-case allowance check before the call (`max_tokens × output price + ceil(len(content)/4) ×
  input price` from `MODEL_PRICES`); cost from our price table (LiteLLM `response_cost` kept as
  telemetry only); `parse_model_output`; no repair retry and no notes; exceptions per A6.
  `aembedding(model=EMBED_MODEL, input=..., dimensions=EMBED_DIMS)` with a width check.
- Owned paths: `src/relay_sourcing/adapters/litellm_models.py`,
  `tests/unit/foundation/test_litellm_adapter.py`, `tests/live/test_foundation_litellm.py`
- Depends-on: P00-T3, P00-T4
- Skills: model-adapters, security
- Acceptance:
  - S00-AC-18: `test_s00_ac18_litellm_not_imported_in_unit_tests` (`"litellm" not in
    sys.modules` with an injected fake loader); `test_s00_ac18_allowance_refused_before_call`;
    `test_s00_ac18_call_kwargs` (no tools keys, `num_retries=0`, `api_key` from `SecretStr`,
    `response_format` is the schema, `max_tokens` set); `test_s00_ac18_invalid_output_raises_with_usage`;
    `test_s00_ac18_timeout_and_429_backoff` (recorded sleep sequence, `Retry-After` honoured,
    attempts capped, then `ModelTimeout`); `test_s00_ac18_provider_error_unavailable`;
    `test_s00_ac18_cost_from_price_table`; `test_s00_ac18_embed_width_mismatch_raises`;
    `test_s00_ac18_requires_response_schema_support` (refuses to construct for a model without
    `supports_response_schema`, only when `MODEL_PROVIDER=litellm`).
  - S00-AC-23 (live, user request only): `test_s00_ac23_live_structured_call` (one
    `NormaliseOutput` call per configured provider; prints our cost next to LiteLLM's
    `response_cost`; skipped with a reason when the key is absent).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac18"` (live, on user request only: `uv run pytest -q -m live tests/live/test_foundation_litellm.py`)
- Known gotchas: R-03 UNVERIFIED items (Claude 5.5 request shape, `claude-sonnet-5-5` in the local
  price map, embedding cost) are off the hermetic path; our price table is the budget's source of
  truth. LiteLLM defaults `max_tokens=4096` for Anthropic: always pass it. A model without
  `supports_response_schema` would make LiteLLM fall back to a forced tool call (ADR-012 forbids).

### P00-T7: Postgres: pool, migration runner, migration 001, checkpointer, offer store
- Action: `pool.py` (`open_pool(url, *, name, min_size=1, max_size=5, configure=None)`; `open=False`
  then `await pool.open()`; `configure` hook for `register_vector_async`, PLAN-SPEC-02 CR-9);
  `migrate.py` (A9.1 runner); `migrations/001_core.sql` (A9.2); `checkpointer.py`
  (`open_checkpointer(url)` → `AsyncPostgresSaver` on its own pool with `autocommit=True,
  row_factory=dict_row, prepare_threshold=0`; serde `JsonPlusSerializer(pickle_fallback=False)` with
  a strict msgpack allowlist from `STATE_TYPES` (Q12); `setup_checkpointer(url)` for `relay db
  migrate`); `offers.py` (`PostgresOfferStore`; SEC-SQL parameterised; IDEM-01 `ON CONFLICT`).
- Owned paths: `src/relay_sourcing/adapters/postgres/pool.py`,
  `src/relay_sourcing/adapters/postgres/migrate.py`,
  `src/relay_sourcing/adapters/postgres/checkpointer.py`,
  `src/relay_sourcing/adapters/postgres/offers.py`, `migrations/001_core.sql`,
  `tests/integration/test_foundation_migrations.py`,
  `tests/integration/test_foundation_offer_store.py`,
  `tests/integration/test_foundation_checkpoint_serde.py`,
  `tests/unit/foundation/test_offer_store_contract.py`
- Depends-on: P00-T2, P00-T3, P00-T5
- Skills: python-architecture, security, valuation-ml
- Acceptance:
  - S00-AC-7: `test_s00_ac7_out_of_order_with_checksums` (temp dir with the real `001_core.sql`
    and a synthetic `004_x.sql`: apply → 001, 004 recorded with sha256; add `003_y.sql`, apply → 003
    applied, 001/004 skipped; edit 004 → `ChecksumMismatch` naming `004_x`, nothing applied);
    `test_s00_ac7_concurrent_runners_serialised` (advisory lock; each file applied once);
    `test_s00_ac7_bad_names_refused` (duplicate number, bad name); `test_s00_ac7_failed_file_rolls_back`
    (no partial objects, no `schema_migrations` row); `test_s00_ac7_roles_idempotent` (001 in two
    fresh databases of one cluster); `test_s00_ac7_provision_local_login_users` (`relay db
    provision-local` creates `<group>_login` users `IN ROLE` each existing group, refuses a
    non-local host, is idempotent).
  - S00-AC-19: `test_s00_ac19_state_types_round_trip_postgres` (every `STATE_TYPES` model and a
    `SourcingState` with every key populated round-trip through `AsyncPostgresSaver` unchanged);
    `test_s00_ac19_no_pickle_fallback` (an unregistered class is refused, never pickled).
  - S00-AC-22: `test_s00_ac22_offer_store_contract[fake|postgres]` (one parametrised contract:
    `seen` returns `first_run_id`; `record_offers` twice keeps one row and the first run id;
    `record_dropped` idempotent by `(run_id, stage, offer_id or item_ref)` incl. item_ref-only
    rows; SPEC-03 extras stored; `record_opportunity` upserts with `category`); the postgres case
    is marked `integration`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_foundation_migrations.py tests/integration/test_foundation_offer_store.py tests/integration/test_foundation_checkpoint_serde.py` and `uv run pytest -q tests/unit/foundation -k "s00_ac22"`
- Known gotchas:
  - `CREATE INDEX CONCURRENTLY` cannot run inside the runner's per-file transaction: forbidden in
    every migration.
  - `AsyncPostgresSaver` needs `autocommit=True` and `row_factory=dict_row` or `setup()`/reads
    fail; `prepare_threshold=0`; never `pipeline=True` with a pool.
  - Strict msgpack for pydantic models is UNVERIFIED (R-01 §4): if S00-AC-19 cannot pass in
    strict mode, keep `pickle_fallback=False` without strict mode and record it (Q12). Never pickle.
  - Roles are cluster-wide: role creation is `DO $$ ... IF NOT EXISTS ... $$`.
  - `CREATE EXTENSION IF NOT EXISTS vector` needs the owner connection: `relay db migrate` uses
    `MigrateSettings` (admin URL).

### P00-T8: State, fixed graph, guard stub, node stubs (`graph/*`)
- Action: `graph/state.py` A8.1-A8.4 (TypedDict state and reducers, `NodeContext`,
  `ApprovalInput`, router predicates); `graph/build.py` A8.5-A8.6 (ports-only deps dataclasses,
  `GraphDeps`, `GraphPolicies`, `build_graph(..., bodies=...)` test hook, routers, `Send` fan-out,
  `run_config`, `pending_interrupts`, `default_recursion_limit`); `graph/guard.py` stub (A8.6);
  node stubs with final factory names and the A8.7 minimal bodies (ARCH-03, ARCH-08; SEC-Q1
  `ScoutDeps` = exactly `feeds`, `chat`; SEC-Q2 only `ApprovalDeps` has `ops`; CROSS-PLAN P2, P7).
  Commit the Mermaid snapshot `tests/unit/foundation/snapshots/graph.mmd`.
- Owned paths: `src/relay_sourcing/graph/state.py`, `src/relay_sourcing/graph/build.py`,
  `src/relay_sourcing/graph/guard.py`, `src/relay_sourcing/graph/nodes/*.py` (11 modules, stub
  bodies), `tests/unit/foundation/test_topology.py`, `tests/unit/foundation/test_state.py`,
  `tests/unit/foundation/test_deps.py`, `tests/unit/foundation/test_graph_stubs.py`,
  `tests/unit/foundation/snapshots/graph.mmd`
- Depends-on: P00-T2, P00-T3, P00-T5
- Skills: python-architecture, security
- Acceptance:
  - S00-AC-2: `test_s00_ac2_topology_snapshot` (`draw_mermaid()` equals the committed snapshot);
    `test_s00_ac2_edge_set` (compiled edges equal A8.5 exactly, incl. every stop edge to END and
    the `Send` target `approval`); `test_s00_ac2_routers_are_pure` (table-driven over the A8.4
    predicates); `test_s00_ac2_no_model_output_selects_edge` (routers read only `stop_reason`,
    `new_offer_ids`, `candidates`, `opportunities`); `test_s00_ac2_every_node_guarded` (a spy
    `wrap` sees all ten node names); `test_s00_ac2_no_langgraph_retry_or_timeout_policy`;
    `test_s00_ac2_bodies_hook_overrides` (`build_graph(..., bodies={"value": fake})` runs the fake);
    `test_s00_ac2_stub_graph_runs_to_interrupts` (InMemorySaver and fakes: one pending interrupt
    per opportunity, payload exactly `{"offer_id": ...}`).
  - S00-AC-15: `test_s00_ac15_scout_deps_exactly_feeds_and_chat`;
    `test_s00_ac15_only_approval_deps_has_ops_client`; `test_s00_ac15_node_deps_hold_ports_only`
    (every field type of every node `*Deps` is an A7 Protocol); `test_s00_ac15_learn_deps_fields`
    (exactly `learning`).
  - S00-AC-21: `test_s00_ac21_reducers` (`dropped` dedup by key keeps the first; `decisions`,
    `normalised`, `valuations`, `margins`, `risks`, `verdicts` merge by key, right wins; `usage`
    sums and keeps the first non-null `refused`; `steps` adds; `stop_reason` first non-null wins).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac2 or s00_ac15 or s00_ac21"`
- Known gotchas:
  - Never wrap `interrupt()` (or the guard around the approval body) in `except Exception`:
    `GraphInterrupt` must propagate (R-01 §3).
  - Everything before `interrupt()` in the approval node re-runs on every sibling resume: only the
    idempotent `post_approval_card` may run there (IDEM-01).
  - Every key written by `Send` branches needs a reducer, else `InvalidUpdateError`.
  - Keep page text out of state (only validated `Offer` fields); the interrupt payload is ids only.
  - No LangGraph `RetryPolicy`/`TimeoutPolicy`: the guard owns retries and timeouts (CROSS-PLAN P7).
  - Use one helper for `version="v2"` outputs (`GraphOutput.interrupts`); never mix with the v1 dict.

### P00-T9: Composition root, CLI, demo, db, MCP child spawning
- Action: `bootstrap/common.py` A13 (`make_clock`, `configure_logging`, `load_registry`,
  `child_env`, `spawn_mcp`, `spawn_cli_child`, metering wrappers, `WireContext`, the wiring
  dataclasses, `DecisionPath`, `Runtime`, `open_runtime`/`worker_runtime`, `fake_graph_deps`,
  `fake_graph_policies`, refusal on `DecisionConfigError`); the six `wire_*.py` stubs whose
  `provide` returns the P00 fakes; `bootstrap/demo.py` and `bootstrap/db.py` (A12); `cli.py` lazy
  dispatch (A12); `mcp_servers/*.py` and `adapters/mcp_ops.py` stubs (A13.6).
- Owned paths: `src/relay_sourcing/cli.py`, `src/relay_sourcing/bootstrap/common.py`,
  `src/relay_sourcing/bootstrap/demo.py`, `src/relay_sourcing/bootstrap/db.py`,
  `src/relay_sourcing/bootstrap/wire_*.py` (6 stubs), `src/relay_sourcing/mcp_servers/*.py`
  (3 stubs), `src/relay_sourcing/adapters/mcp_ops.py` (stub), `tests/unit/foundation/test_cli.py`,
  `tests/unit/foundation/test_child_env.py`, `tests/unit/foundation/test_demo.py`,
  `tests/unit/foundation/test_metering.py`, `tests/unit/foundation/test_static.py`
- Depends-on: P00-T4, P00-T5, P00-T6, P00-T7, P00-T8
- Skills: python-architecture, security, mcp-builder, model-adapters
- Acceptance:
  - S00-AC-3: `test_s00_ac3_demo_approve_all_one_po_per_approved_offer` (`demo.main(["--approve-all"])`
    with fakes and InMemorySaver: exit 0; ≥ 2 opportunities; one `via=demo`, buyer `system:demo`
    decision per opportunity, each recorded through `ApprovalWiring.decision_path` (spy); exactly
    one draft PO and one confirmation per approved `offer_id`; a repeated resume is a no-op;
    summary line printed); `test_s00_ac3_demo_refuses_real_providers` (`--approve-all` with
    `MODEL_PROVIDER=litellm` or `SPECIALIST_PROVIDER=factory` exits 2, nothing recorded, no
    provider constructed); `test_s00_ac3_demo_without_approve_all` (exit 0,
    `status=awaiting_approval` with the pending offer ids).
  - S00-AC-9: `test_s00_ac9_feeds_child_env_allow_list` (a parent env full of keys, tokens and
    database URLs yields a feeds env whose key set, after the MCP stdio client's default-env
    merge, is ⊆ the A13.3 feeds list plus the baseline, and no value matches `SECRET_PATTERNS`);
    `test_s00_ac9_valuation_ops_expire_child_env` (only their A13.3 keys; bot token only in
    socket/http); `test_s00_ac9_extra_env_outside_allow_list_refused`;
    `test_s00_ac9_child_cwd_has_no_env_file`; `test_s00_ac9_child_settings_env_file_none`.
  - S00-AC-14: `test_s00_ac14_dispatch_table` (every A12 subcommand maps to its module; argv tail
    passed unparsed); `test_s00_ac14_missing_module_exit_4` (`relay run --source x` prints `relay
    run: not implemented yet (P05)`, exit 4); `test_s00_ac14_nested_import_error_not_masked`;
    `test_s00_ac14_usage_error_exit_2`.
  - S00-AC-17 (part): `test_s00_ac17_metering_records_every_call` (each metered port call,
    including refusals and exceptions carrying usage, writes one `ModelUsageRow` with `run_id` and
    `node` from the `Allowance` and a unique `call_id`; content goes to `Telemetry.record_content`
    only when `TRACE_CONTENT=true`).
  - S00-AC-1 (part): `test_s00_ac1_grep_recipes_clean` (python-architecture §7 as AST/regex
    checks: no `bind_tools|tool_choice|tools=` in `src`; no `os.environ`/`getenv`/`BaseSettings`
    outside `bootstrap/`, `config.py`, `mcp_servers/`; no clock reads in `domain`/`graph`/`ml`;
    no builtin `hash(`; `OpsClient` only in the allowed files; no f-string SQL in
    `adapters/postgres`); `test_s00_ac1_third_party_allowlist` (python-architecture §6).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac3 or s00_ac9 or s00_ac14 or s00_ac17_metering or s00_ac1"`
- Known gotchas:
  - `cli.py` must tell "target module missing" (`ModuleNotFoundError.name ==
    "relay_sourcing.bootstrap.<x>"`) from an import error inside the target.
  - The `mcp` 2.3 stdio client API (`StdioServerParameters`, `Client(...)`) is UNVERIFIED (R-02):
    spike it first. It may merge `get_default_environment()` (HOME, LOGNAME, PATH, SHELL, TERM,
    USER) into the explicit env (PLAN-SPEC-01 CR-12): S00-AC-9 asserts on the merged env. Children
    run `sys.executable -m relay_sourcing.mcp_servers.<kind>` with `cwd` = a run directory
    without `.env`; servers log to stderr only (stdout is the protocol).
  - Settings are instantiated inside `main()`/`open_runtime()` only; pools, clients and children
    open and close through one `AsyncExitStack`.
  - `relay demo --approve-all` must go through `ApprovalWiring.decision_path` (S04-AC-36), never
    write decisions directly.

### P00-T10: Postgres capability and crash-resume tests (ADR-014 gate)
- Action: integration tests only, against the compiled P00 graph with fakes on the Postgres saver
  (fresh database per test). They decide ADR-014: if S00-AC-5 or S00-AC-6 fails, stop and report
  BLOCKED with the observed LangGraph behaviour (ADR-014 fallback: one child thread per
  opportunity); never weaken the assertions.
- Owned paths: `tests/integration/test_foundation_capability.py`,
  `tests/integration/test_foundation_resume.py`, `tests/integration/_crash_worker.py`
- Depends-on: P00-T7, P00-T8, P00-T9
- Skills: python-architecture
- Acceptance:
  - S00-AC-4: `test_s00_ac4_kill_and_resume_mid_graph_postgres` (a child process,
    `_crash_worker.py`, runs the stub graph on Postgres with `durability="sync"` and a fake
    `PriceSpecialist` that calls `os._exit(137)` on its first call, inside `value`; the parent opens
    a new pool, saver and graph on the same `thread_id` and calls `ainvoke(None)`; the run reaches
    its approval interrupts; per-node counters written to a file by a test wrapper show trigger,
    scout, dedup and normalise executed once in total and value twice; `offers` has one row per
    `offer_id`).
  - S00-AC-5: `test_s00_ac5_send_interrupts_resume_independently` (three opportunities pause at
    three interrupts with payload `{"offer_id"}`; decision A (approve) recorded and resumed with
    `Command(resume={iid_A: offer_A})` on a fresh saver instance: A's draft PO and confirmation
    exist while B and C have no decision and their interrupts are still pending with unchanged ids;
    then B (reject) and C (edit, quantity 1): B's card updated, C's PO quantity 1; learn executed
    exactly once, after the last branch; state `decisions` has three entries; each card posted once,
    re-executions answer `reused=True`); `test_s00_ac5_unknown_interrupt_id_is_noop`;
    `test_s00_ac5_duplicate_resume_is_noop`.
  - S00-AC-6: `test_s00_ac6_failed_branch_rerun_only` (`SpyOpsClient.post_approval_card` scripted to
    raise once for offer C; the invocation raises with A and B pending; `ainvoke(None)` re-runs C's
    branch: pending interrupts are then A, B, C, with A's and B's interrupt ids unchanged, no new
    card for A or B, no decision consumed; the final resumes behave as S00-AC-5).
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_foundation_capability.py tests/integration/test_foundation_resume.py`
- Known gotchas: pending siblings re-execute up to their `interrupt()` on every resume (R-01 §3):
  count *new* card posts, not node executions. Resume only with an id map. Two concurrent invokes
  on one thread are unsafe: these tests resume sequentially (P04 owns the per-thread lock).

### P00-T11: Static gate and verification wiring
- Action: make the whole P00 gate green: `ruff check`, `ruff format --check`, `mypy src` (strict),
  `lint-imports` (every A15 contract resolving), the AST and grep tests, `make check`,
  `make integration`. Fix only P00-owned files.
- Owned paths: `tests/unit/foundation/test_static.py` (any P00 path may be touched to fix findings)
- Depends-on: P00-T1..P00-T10
- Skills: python-architecture, security
- Acceptance:
  - S00-AC-1: `test_s00_ac1_lint_imports_passes` (runs `lint-imports` in a subprocess: exit 0 and
    every contract kept); `test_s00_ac1_contract_names_cover_rules` (ARCH-01..07, SEC-Q2 and the
    A15 extra contracts are present); `make check` exits 0.
- Test command: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy src && uv run lint-imports && uv run pytest -q tests/unit/foundation -k "s00_ac1"`
- Known gotchas: import-linter errors on a missing module named in a contract; `ignore_imports`
  needs an ADR; `include_external_packages = true` is required to forbid third-party packages.

## AC coverage

S00-AC-1..10 are the BLUEPRINT §6 P00 acceptance column in its order; S00-AC-11..23 come from the
P00 "Delivers" column and the absorbed change requests.

| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S00-AC-1 static checks green incl. every contract resolving | T1, T9, T11 | `test_s00_ac1_*` + `make check` | unit |
| S00-AC-2 topology snapshot matches §5 | T8 | `test_s00_ac2_*` | unit |
| S00-AC-3 `relay demo --approve-all` one PO per approved offer (fakes, InMemorySaver) | T9 | `test_s00_ac3_*` | unit |
| S00-AC-4 kill-and-resume mid-graph on Postgres | T10 | `test_s00_ac4_*` | integration |
| S00-AC-5 pending `Send` interrupts resume independently on Postgres; first PO before second decision | T10 | `test_s00_ac5_*` | integration |
| S00-AC-6 `ainvoke(None)` after a failed branch re-runs only it; siblings stay pending | T10 | `test_s00_ac6_*` | integration |
| S00-AC-7 migrations out of order (001, 004, then 003) with checksums; roles; local login users | T7 | `test_s00_ac7_*` | integration |
| S00-AC-8 hermetic conftest (TCP raises, keys absent, `_env_file=None`) | T1 | `test_s00_ac8_*` | unit |
| S00-AC-9 feeds child env only allow-listed keys (+ valuation, ops, expire) | T9 | `test_s00_ac9_*` | unit |
| S00-AC-10 `domain/text.py` escapes `</untrusted_content>` and strips controls | T2 | `test_s00_ac10_*` | unit |
| S00-AC-11 lock scan (SEC-DEP) | T1 | `test_s00_ac11_*` | unit |
| S00-AC-12 contracts validate spec examples and enforce invariants | T2 | `test_s00_ac12_*` | unit |
| S00-AC-13 `offer_id` hashing, canonical URL, run id | T2 | `test_s00_ac13_*` | unit |
| S00-AC-14 CLI lazy dispatch and exit codes | T9 | `test_s00_ac14_*` | unit |
| S00-AC-15 SEC-Q1/SEC-Q2 deps, ports-only deps, no tools on the chat port | T3, T8 | `test_s00_ac15_*` | unit |
| S00-AC-16 every setting, default, secret placement | T4 | `test_s00_ac16_*` | unit |
| S00-AC-17 fakes incl. adversarial mode, estimator profiles, metering | T3, T5, T9 | `test_s00_ac17_*` | unit |
| S00-AC-18 LiteLLM adapter hermetic behaviour | T6 | `test_s00_ac18_*` | unit |
| S00-AC-19 checkpoint serde round trip without pickle | T7 | `test_s00_ac19_*` | integration |
| S00-AC-20 config files (categories, sources) | T4 | `test_s00_ac20_*` | unit |
| S00-AC-21 state reducers | T8 | `test_s00_ac21_*` | unit |
| S00-AC-22 OfferStore real/fake contract test | T7 | `test_s00_ac22_*` | unit + integration |
| S00-AC-23 live LiteLLM smoke | T6 | `test_s00_ac23_*` | live (user request only) |

## Open questions

Change requests from PLAN-SPEC-01..06 and the CROSS-PLAN-DECISIONS are applied in Appendix A
(traceability table at its end). Rows below are deviations, residual conflicts, unverified facts
or BLUEPRINT amendments only.

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| Q1 | BLUEPRINT rev 4 and the planner role refer to a "dependency table" that BLUEPRINT does not contain. | A1 is the allowed dependency set (CROSS-PLAN P11); BLUEPRINT rev 5 copies it. | No dependency outside A1 after P00. |
| Q2 | Versions not fixed by research or plans (pydantic, pydantic-settings, pyyaml, aiohttp, pytest, pytest-asyncio, pytest-socket, ruff, mypy, import-linter, types-PyYAML, hatchling). | Resolve the latest stable at implementation with `uv lock`, then pin `==`; record them in the T1 notes. | Low; hashes guarantee reproducibility. |
| Q3 | Docker image digest for `pgvector/pgvector:1.0.0-pg17` is unknown at planning time. | Implementer resolves and pins `@sha256:` in T1. | SEC-DEP. |
| Q4 | CROSS-PLAN P3 writes `usage.refused=True`; SPEC-05 Contracts types `Usage.refused` as `tokens`\|`cost`\|null (the guard maps it to `budget_tokens`/`budget_cost`). | Keep the SPEC-05 enum; "refused" means non-null. | None; nodes test `usage.refused is not None`. |
| Q5 | `DecisionStore.committed_spend` return: PLAN-SPEC-03 CR-7 asks `Decimal`; SPEC-04 C12, PLAN-SPEC-04 OQ-1 and CROSS-PLAN P6 ("typed") give a record. | `CommittedSpend(category, period, committed_landed_cost, draft_pos)`; P03 reads `.committed_landed_cost`. | One-line change in PLAN-SPEC-03 T4. |
| Q6 | Factory signatures: PLAN-SPEC-01 CR-6 adds a `now` argument; CROSS-PLAN P1 puts `now` in `NodeContext`. | `make_<node>(deps, policy)`; nodes read `ctx.now`; no clock in node deps or factories. `act_on_decision` takes `now` explicitly. | PLAN-SPEC-01 drops the `now` argument. |
| Q7 | State fields beyond BLUEPRINT §5.2 (`margins`, `risks`, `candidates`, `verdicts`) and the `ApprovalInput` payload (CROSS-PLAN P7). | Added (A8.1, A8.3); BLUEPRINT §5.2 should list them in rev 5. | Documentation only. |
| Q8 | `OpsReportRows` field set is only named by PLAN-SPEC-05 CR-5. | A4.8 pins raw rows (runs, offer counts, opportunity counts, decision facts, run costs, node rows, breaker alerts, breakers, `decisions_available`); P05 computes the figures in `domain/ops_metrics.py` (CROSS-PLAN P9) and P06 reuses them. P05 confirms or files a CR before wave 1. | Possible small PLAN-00 revision. |
| Q9 | PLAN-00-added settings no spec names: `MODEL_PRICES`, `MODEL_TIMEOUT_S` (60), `MODEL_MAX_ATTEMPTS` (3), `SCOUT_MAX_TOKENS` (800), `NORMALISE_MAX_TOKENS` (600), `CRITIC_MAX_TOKENS` (1024, PLAN-SPEC-03 Q9), `HOLDOUT_FILE`, `ARTIFACTS_DIR`, `DATA_DIR`, `EVAL_DIR`, `FIXTURES_DIR`, `FIXTURE_SNAPSHOT`, `LOG_LEVEL`. Default prices: Haiku 5.5 0.10/0.50 and Sonnet 5.5 2/10 USD per MTok (R-03; Haiku listed as "from"); `text-embedding-3-small` 0.02 input is UNVERIFIED. | Accept; the live smoke (S00-AC-23) prints LiteLLM's `response_cost` next to ours for a manual cross-check. | Budget accuracy with real providers only. |
| Q10 | Database URL per process role (BLUEPRINT §8 "`DATABASE_URL` per process role"; CROSS-PLAN P8). | Top-level processes read their own variable (`RELAY_DATABASE_URL` worker, `RELAY_DECIDER_DATABASE_URL`, `RELAY_TRAIN_DATABASE_URL`, `RELAY_LEARN_DATABASE_URL`, `RELAY_ADMIN_DATABASE_URL`); MCP children read `RELAY_DATABASE_URL`, set by the spawner from `ChildSecrets` (`RELAY_VALUATION_DATABASE_URL`, `RELAY_OPS_DATABASE_URL`). PLAN-SPEC-04 OQ-3 asked for the ops URL as a `WorkerSettings`/`SlackSettings` field; it lives in `ChildSecrets` instead, so graph-facing settings hold only their own secrets. | BLUEPRINT §8 rev 5 lists the variables. |
| Q11 | D14 says the worker never holds the decider credential, but `relay schedule` must pass it to its `relay expire` child (PLAN-SPEC-05 OQ-6; CROSS-PLAN P8 also passes `RELAY_OPS_DATABASE_URL` and the bot token to that child for its ops-mcp child). | `ChildSecrets.decider_database_url` is read only by `child_env("expire")`, never parsed into worker settings or logged; record the weaker separation in P06's deploy notes; deploy alternative: ops-mcp over streamable HTTP with a bearer token. | Needs user acknowledgement at Gate 2 (SEC-SECRET). |
| Q12 | Strict msgpack allowlist for pydantic state types is UNVERIFIED (R-01 §4). | Strict mode with `STATE_TYPES`; if S00-AC-19 cannot pass, ship `pickle_fallback=False` without strict mode and record it in `docs/INSIGHTS.md` (foundation). | SEC-DEP depth only; the CVE fix comes from the pinned `langgraph-checkpoint`. |
| Q13 | `mcp` 2.3 stdio client API is UNVERIFIED (R-02 §3). | 30-minute spike inside T9; ADR-010 unchanged. | T9 timing only. |
| Q14 | `.gitignore` is not in the BLUEPRINT P00 row, but P04 needs `config/*.local.yaml` ignored. | P00 edits `.gitignore`; BLUEPRINT §2 rev 5 lists it under P00. | Ownership table only. |
| Q15 | CROSS-PLAN P5 places `fake_graph_deps` in `adapters/fakes.py`, but it must build `graph.build` dataclasses and ARCH-04 forbids `adapters` → `graph`. | `fake_graph_deps(**overrides)` and `fake_graph_policies(**overrides)` live in `bootstrap/common.py` (bootstrap may import both); every fake they use stays in `adapters/fakes.py`. Tests import them from `relay_sourcing.bootstrap.common`. | Import path only; no `ignore_imports` (would need an ADR). |
| Q16 | `via=demo` refusal has no outcome code in SPEC-04 C8. | `RefusalCode` `demo_not_allowed`; `relay demo` exits 2. | P04 maps it in the decision path. |
| Q17 | Owner-only adapter methods vs ports. | Owners may add methods to their concrete adapters for their own `bootstrap` modules; cross-area or graph use needs a port method (a change request to PLAN-00). | Process rule. |
| Q18 | Router behaviour after parallel approval branches: a branch stopped by the guard routes to END while siblings route to `learn`; LangGraph still schedules `learn`. | Accept: P05's guard skips `learn`'s body when `stop_reason` is set (S05-AC-31). | Documented; no topology change. |
| Q19 | `recursion_limit` (BLUEPRINT §5.5 "set from the step budget"). | `graph.build.default_recursion_limit(max_steps) = max_steps + 20`, used by `relay demo`; P05 passes its own `recursion_limit_for(...)` through `run_config` (PLAN-SPEC-05 CR-15). | None. |
| Q20 | Floats in domain: `Comparable.similarity` and embedding vectors. | `similarity` is `Decimal` (4 dp, JSON number); vectors are `tuple[float, ...]`, the only sanctioned floats (not money). | Reviewer note for the `: float` grep. |
| Q21 | `make e2e` (BLUEPRINT §10) needs `relay synth`/`train` (P02) and the P06 suite. | Written in final form now; exits 4 until P02 lands; skips the suite step while `tests/e2e/` has no tests. | The P00 DoD uses `relay demo --approve-all`. |
| Q22 | Local Postgres auth: a password in a committed URL would match the SEC-SECRET pattern. | Compose on `127.0.0.1:55432` with `POSTGRES_HOST_AUTH_METHOD=trust`, superuser `relay`, no password; `relay db provision-local` creates passwordless LOGIN users per group role (local only, refuses non-local hosts). | Local only; never for deployment. |
| Q23 | `SALES_IMPORT_MAX_BYTES` "5 MB" and `SYNTH_SALE_LAG_DAYS` "7..60". | `5000000` bytes; two settings `SYNTH_SALE_LAG_MIN_DAYS=7`, `SYNTH_SALE_LAG_MAX_DAYS=60`. | P06 reads two fields. |
| Q24 | LangSmith masking hook (D16) in the pinned `langsmith==0.18.0`. | Verified by P05 (PLAN-SPEC-05 OQ-14); if absent, auto-tracing stays off. No PLAN-00 change. | P05 only. |
| Q25 | Layout additions (CROSS-PLAN P9: `domain/scout_rules.py` [P01], `domain/approval.py` [P04], `domain/ops_metrics.py` [P05], `ml/realised_sales.py`, `ml/eval_report.py` [P06]) are BLUEPRINT rev 5 changes. | No P00 stubs needed (no contract or P00 module names them). | None for P00. |
| Q26 | `mark_run` transition guard for the in-memory fake (PLAN-SPEC-05 CR-13) needs an allowed-transition table. | A11 pins it from the SPEC-05 state diagram; P05's contract test is authoritative and reports a mismatch as a CR. | Possible fake fix before wave 1. |

## Definition of done
- [ ] uv run ruff check src tests/conftest.py tests/unit/foundation tests/integration tests/live
- [ ] uv run ruff format --check src tests/conftest.py tests/unit/foundation tests/integration tests/live
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live"
- [ ] docker compose up -d --wait && uv run relay db migrate && uv run pytest -q -m integration tests/integration/test_foundation_migrations.py tests/integration/test_foundation_offer_store.py tests/integration/test_foundation_checkpoint_serde.py tests/integration/test_foundation_capability.py tests/integration/test_foundation_resume.py
- [ ] uv run relay demo --approve-all exits 0 and prints one draft PO per approved offer
- [ ] uv run relay run --source feed:demo-deals exits 4 with "not implemented yet (P05)"
- [ ] uv run pytest --collect-only -q -k s00_ac lists a test for every S00-AC-1..23
- [ ] No file changed outside the owned paths

---

## Appendix A: pinned shared contracts

Conventions: "Money" = `Decimal` quantised to 2 places (`ROUND_HALF_EVEN`), any sign unless
stated, JSON string; "Ratio4" = `Decimal` 4 places, JSON string; "CostUSD" = `Decimal` ≥ 0,
6 places, JSON string; "UTC" = timezone-aware `datetime` normalised to UTC (naive rejected);
every model is `frozen=True, extra="forbid"`; `?` marks an optional field (nullable, default
`None`).

### A1. Dependencies (`pyproject.toml`; exact pins, hashes in `uv.lock`; CROSS-PLAN P10, P11)

| Package | Pin | Source | Used by |
|---|---|---|---|
| python | `>=3.13,<3.14` | BLUEPRINT §1 | all |
| pydantic, pydantic-settings, pyyaml | resolve | Q2 | domain, config, loaders |
| langgraph | `==1.3.4` | R-01 | graph |
| langgraph-checkpoint | `==4.4.1` (CVE-2025-64439 fixed) | R-01, SEC-DEP | checkpointer |
| langgraph-checkpoint-postgres | `==3.3.0` | R-01 | checkpointer |
| psycopg[binary,pool] | `==3.3.10` | R-05 | adapters/postgres |
| psycopg-pool | `==3.3.4` | R-05 | adapters/postgres |
| pgvector | `==0.5.1` | R-05 | P02 adapters |
| mcp | `==2.3.0` | R-02, ADR-003 | MCP servers and clients |
| httpx2, httpcore2 | `==2.18.1` each (the line `mcp` 2.3 uses) | PLAN-SPEC-01 CR-9, CROSS-PLAN P10 | P01 fetcher, P02 gateway client |
| litellm | `==1.114.0` (never 1.82.7 / 1.82.8) | R-03, SEC-DEP | adapters/litellm_models |
| feedparser | `==6.0.14` | PLAN-SPEC-01 CR-9 | P01 |
| defusedxml | `==0.7.1` | X21, PLAN-SPEC-01 CR-9 | P01 XML pre-check |
| numpy | `==2.5.5` | R-05 | ml |
| scipy | `==1.18.1` | R-05 | ml/metrics |
| scikit-learn | `==1.10.0` | R-05, ADR-004 | stacker |
| xgboost | `==3.4.1` | R-05 | classical pricer |
| slack-bolt | `==1.31.2` | R-04 | P04 |
| slack-sdk | `==3.52.0` | R-04 | P04, P05 operator alerts |
| aiohttp | resolve | R-04 | P04 async Socket Mode / HTTP |
| opentelemetry-api, opentelemetry-sdk, opentelemetry-exporter-otlp-proto-http | `==1.46.2` | R-05 | P05 |
| langsmith | `==0.18.0` | R-05 | P05 (auto-tracing only per D16) |
| dev: pytest, pytest-asyncio, pytest-socket, ruff, mypy, import-linter, types-PyYAML | resolve | BLUEPRINT §1, §9 | tooling |
| build: hatchling | resolve | Q2 | packaging |

Not allowed: `httpx` 1.x as a direct dependency, `langchain-mcp-adapters`, `fastmcp`, `alembic`,
`pandas`, any LiteLLM proxy extra.

### A2. Settings (`config.py`; env `RELAY_<NAME>`; classes per A3)

"Cls": W WorkerSettings, S SlackSettings, F FeedsSettings, V ValuationSettings, O OpsSettings,
T TrainSettings, L LearnSettings, M MigrateSettings, C ChildSecrets.

| Name | Type | Default | Cls | Origin |
|---|---|---|---|---|
| MODEL_PROVIDER | `fake`\|`litellm` | `fake` | W S V T L | §7 |
| SMALL_MODEL | str | `anthropic/claude-haiku-5-5` | W T L | §7, U2 |
| FRONTIER_MODEL | str | `anthropic/claude-sonnet-5-5` | W T L | §7, U2 |
| EMBED_MODEL | str | `text-embedding-3-small` | V T L | §7 |
| EMBED_DIMS | int (must equal 1536) | 1536 | V T L | §7, ADR-008 |
| SPECIALIST_PROVIDER | `fake`\|`factory` | `fake` | W S V T L | §7, ADR-015 |
| FACTORY_GATEWAY_URL | str? (https) | None | V T | ADR-015 |
| FACTORY_TIMEOUT_S | int | 20 | V T | §7, D4 |
| FACTORY_MAX_ATTEMPTS | int 1..5 | 3 | V T | §7, D4 |
| OPENAI_API_KEY | SecretStr? | None | W V T L | §7 |
| ANTHROPIC_API_KEY | SecretStr? | None | W T L | §7 |
| FACTORY_PROXY_KEY, FACTORY_PROXY_SECRET | SecretStr? | None | V T C | ADR-015 |
| MODEL_PRICES | JSON `dict[str, {input_per_mtok: Decimal, output_per_mtok: Decimal}]` | see below | W V T L | Q9 |
| MODEL_TIMEOUT_S | int | 60 | W V T L | Q9 |
| MODEL_MAX_ATTEMPTS | int 1..5 | 3 | W V T L | Q9 |
| SCOUT_MAX_TOKENS, NORMALISE_MAX_TOKENS, CRITIC_MAX_TOKENS | int | 800, 600, 1024 | W L | Q9 |
| RAG_MAX_TOKENS | int | 1024 | W T L | X20 |
| DATABASE_URL | SecretStr? | None | W (relay_app); V, O (child, set by the spawner) | §7, §8 |
| DECIDER_DATABASE_URL | SecretStr? | None | S, C | Q10, Q11 |
| TRAIN_DATABASE_URL | SecretStr? | None | T | Q10 |
| LEARN_DATABASE_URL | SecretStr? | None | L | Q10 |
| ADMIN_DATABASE_URL | SecretStr? | None | M | Q10 |
| VALUATION_DATABASE_URL, OPS_DATABASE_URL | SecretStr? | None | C | Q10 |
| SOURCES_FILE | path | `config/sources.yaml` | W S F L | §7 |
| CATEGORIES_FILE | path | `config/categories.yaml` | all except M, C | §7 |
| FIXTURES_DIR | path | `fixtures/feeds` | F W L | PLAN-SPEC-01 CR-11 |
| FIXTURE_SNAPSHOT | int ≥ 1 | 1 | F W L | PLAN-SPEC-01 CR-11 |
| MAX_ITEMS_PER_RUN | int ≥ 1 | 50 | W F L | G1-C4 |
| MAX_FETCHES_PER_RUN | int ≥ 0 | 20 | W F L | G1-C4 |
| RUN_MAX_TOKENS | int | 200000 | W S | SPEC-05 |
| RUN_MAX_COST_USD | Decimal | 1.00 | W S | SPEC-05 |
| RUN_MAX_STEPS | int | 40 | W S | SPEC-05 |
| RUN_DEADLINE_S | int | 900 | W S | SPEC-05 |
| NODE_TIMEOUT_S | int | 120 | W S | SPEC-05 |
| NODE_MAX_ATTEMPTS | int 1..10 | 3 | W S | X20 |
| BREAKER_FAILURES | int ≥ 1 | 3 | W | SPEC-05 |
| BREAKER_COOLDOWN_S | int | 1800 | W | SPEC-05 |
| RESUME_SCAN_S | int | 60 | W | X20 |
| RESUME_MAX_ATTEMPTS | int ≥ 1 | 3 | W | X20 |
| SCHEDULE_MAX_CONCURRENT | int ≥ 1 | 4 | W | X20 |
| EXPIRE_SWEEP_S | int | 300 | W S | X7, X20 |
| OPS_ALERT_CHANNEL | str? | None | W S | X18 |
| MIN_PRICE | Money | 1.00 | W F L | G1-C13 |
| MAX_UNIT_PRICE | Money | 20000.00 | W F L | G1-C13 |
| MAX_QUANTITY | int | 10000 | W F L | G1-C13 |
| EST_MAX_RATIO | Decimal > 1 | 3.0 | W V T L | SPEC-02 #5 |
| FEE_TABLE_FILE | path | `config/fees.yaml` | W S L | §7 |
| RISK_FILE | path | `config/risk.yaml` | W S L | §7 |
| MIN_MARGIN | Decimal [0,1] | 0.15 | W L | SPEC-03 |
| MIN_CONFIDENCE | Decimal [0,1] | 0.65 | W L | X3 |
| SHORTLIST_N | int 1..50 | 5 | W L | SPEC-03 |
| CATEGORY_CAP | int 1..SHORTLIST_N | 2 | W L | SPEC-03 |
| CRITIC_FLAG_PENALTY | Decimal (0,1] | 0.8 | W L | X20 |
| CRITIC_MAX_ATTEMPTS | int 1..3 | 2 | W L | X20 |
| STACKER_MIN_N | int | 50 | T L | X20 |
| COMPARABLES_K | int 1..COMPARABLES_K_MAX | 5 | W V T L | X20 |
| COMPARABLES_K_MAX | int | 10 | W V T L | X20 |
| TRAIN_SAMPLE | int | 300 | T | X20 |
| TRAIN_MAX_COST_USD | Decimal | 10 | T | X20 |
| HOLDOUT_FILE | path | `eval/valuation/holdout-v1.json` | T L | PLAN-SPEC-02 CR-5 |
| ARTIFACTS_DIR | path | `artifacts` | V T L | PLAN-SPEC-02 CR-5 |
| DATA_DIR | path | `data` | W S T L | Q9 |
| EVAL_DIR | path | `eval` | L | Q9 |
| BUYERS_FILE | path | `config/buyers.yaml` | S O | SPEC-04 C10 |
| APPROVAL_TTL_H | int ≥ 1 | 24 | S O | SPEC-04 C-5 |
| FETCH_MAX_BYTES | int | 1048576 | F | G1-C3 |
| FETCH_TIMEOUT_S | int | 10 | F | G1-C3 |
| PAGE_CHAR_CAP | int | 8000 | W F L | G1-C3 |
| SLACK_MODE | `console`\|`socket`\|`http` | `console` | W S O | §7 |
| SLACK_BOT_TOKEN | SecretStr? | None | W (forced None in console), S, O | X18, §8 |
| SLACK_APP_TOKEN | SecretStr? | None | S | §7 |
| SLACK_SIGNING_SECRET | SecretStr? | None | S | §7 |
| SLACK_CHANNEL | str? (channel id) | None | S O | §7 |
| SLACK_HTTP_HOST | str | `127.0.0.1` | S | SPEC-04 C-15 |
| SLACK_HTTP_PORT | int | 3000 | S | SPEC-04 C-15 |
| TRACING | `off`\|`console`\|`otlp`\|`langsmith` | `off` | W S T L | §7 |
| TRACE_CONTENT | bool | false | W S T L | §7 |
| LANGSMITH_API_KEY | SecretStr? | None | W S | §7 |
| REFIT_MIN_ROWS | int | 200 | L | SPEC-06 |
| REFIT_TOLERANCE_RATIO | Decimal | 0.02 | L | SPEC-06 |
| EVAL_MIN_N | int | 30 | L | SPEC-06 |
| EVAL_AUDIT_SAMPLE | int | 20 | L | SPEC-06 |
| EVAL_MAX_COST_USD | Decimal | 2.00 | L | SPEC-06 |
| LIVE_EVAL_MAX_COST_USD | Decimal | 1.00 | L | SPEC-06 |
| EVAL_WINDOW_DAYS | int | 30 | L | SPEC-06 |
| REPORT_TEXT_CAP | int | 80 | L | SPEC-06 |
| SALES_IMPORT_MAX_ROWS | int | 10000 | L | SPEC-06 |
| SALES_IMPORT_MAX_BYTES | int | 5000000 | L | Q23 |
| SYNTH_SALE_LAG_MIN_DAYS, SYNTH_SALE_LAG_MAX_DAYS | int | 7, 60 | L | Q23 |
| SEED | int | 7 | all except M, C | §7 |
| NOW | UTC? (fixed clock) | None | all except M, C | §7 |
| LOG_LEVEL | str | `INFO` | all except C | Q9 |

`MAX_SPREAD_RATIO` must not exist (X3). Cross-field checks: `CATEGORY_CAP ≤ SHORTLIST_N`;
`COMPARABLES_K ≤ COMPARABLES_K_MAX`; `EMBED_DIMS == 1536`. `MODEL_PRICES` default (USD per
million tokens, input/output): `anthropic/claude-haiku-5-5` 0.10/0.50,
`anthropic/claude-sonnet-5-5` 2.00/10.00, `text-embedding-3-small` 0.02/0.00, `fake/small`
0.10/0.50, `fake/frontier` 2.00/10.00, `fake/hashing-1536` 0/0.

### A3. Settings classes per process (SEC-SECRET; BLUEPRINT §8 with CROSS-PLAN P8)

| Class | Process | `env_file` default | Secrets held |
|---|---|---|---|
| `WorkerSettings` | `run`, `schedule`, `demo`, `kill`, `ops-report` | `.env` | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DATABASE_URL` (relay_app), `LANGSMITH_API_KEY`, `SLACK_BOT_TOKEN` (socket/http only) |
| `SlackSettings` | `serve-slack`, `decide`, `expire` (same guard and tracing fields as the worker, PLAN-SPEC-05 CR-9) | `.env` | `DECIDER_DATABASE_URL`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `LANGSMITH_API_KEY` |
| `FeedsSettings` | feeds-mcp child | None | none (no DB URL, no keys) |
| `ValuationSettings` | valuation-mcp child | None | `DATABASE_URL` (relay_valuation, from the spawner), `OPENAI_API_KEY`, `FACTORY_PROXY_KEY/SECRET` |
| `OpsSettings` | ops-mcp child | None | `DATABASE_URL` (relay_ops, from the spawner), `SLACK_BOT_TOKEN` |
| `TrainSettings` | `synth`, `train` | `.env` | `TRAIN_DATABASE_URL`, model keys, `FACTORY_PROXY_KEY/SECRET` (read only when `SPECIALIST_PROVIDER=factory`) |
| `LearnSettings` | `eval`, `refit`, `sales` | `.env` | `LEARN_DATABASE_URL`, model keys |
| `MigrateSettings` | `db migrate`, `db provision-local` | `.env` | `ADMIN_DATABASE_URL` |
| `ChildSecrets` | read only by `bootstrap.common.child_env` | `.env` | `VALUATION_DATABASE_URL`, `OPS_DATABASE_URL`, `DECIDER_DATABASE_URL`, `FACTORY_PROXY_KEY/SECRET` (pass-through to children; never handed to graph, adapters or logs) |

Loaders in `config.py`: `load_categories(path) -> tuple[Category, ...]` (refuses a list not equal
to `CATEGORIES`); `load_sources(path) -> dict[SourceId, SourceConfig]` (refuses unknown fields and
duplicate ids, naming source and field).

### A4. Domain types and models (`domain/models.py`)

#### A4.1 Aliases, enums, constants

| Name | Definition |
|---|---|
| `Clock` | `Callable[[], datetime]` |
| `CATEGORIES` / `Category` | tuple and `Literal`: `phones`, `laptops_computers`, `tablets_ereaders`, `tv_video`, `audio`, `cameras`, `gaming`, `wearables`, `computer_parts_accessories`, `smart_home`, `home_appliances`, `kitchen`, `home_furnishings`, `tools_outdoor`, `other` |
| `Condition` | `new`, `open_box`, `refurbished`, `used`, `parts`; `ExtractedCondition` = Condition + `unknown` |
| `SourceId` | `^(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}$` |
| `RunId` | `^run:(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$` |
| `OfferId` `^[0-9a-f]{64}$`; `ItemRef` `^[0-9a-f]{16}$`; `PoId` `^DPO-[0-9a-f]{12}$` | |
| `StackerVersionId` | `^(stk-[0-9a-f]{12}|v0-equal)$`; `V0_EQUAL = "v0-equal"` |
| `BuyerId` | `^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$`; `SYSTEM_PREFIX = "system:"`, `SYSTEM_EXPIRY = "system:expiry"`, `SYSTEM_DEMO = "system:demo"` |
| `ModelRole` | `small`, `frontier` |
| `NodeName` | `trigger`, `scout`, `dedup`, `normalise`, `value`, `margin_risk`, `critic`, `rank`, `approval`, `learn` |
| `StopReason` | `killed_global`, `killed_source`, `budget_tokens`, `budget_cost`, `budget_steps`, `budget_deadline`, `source_unavailable` |
| `RefusedKind` | `tokens`, `cost` |
| `DropStage` | `scout`, `normalise`, `value`, `margin_risk`, `rank` |
| scout/normalise reasons | `no_offer`, `schema_invalid`, `extra_offers`, `model_error`, `price_not_grounded`, `price_unclear`, `price_discount_only`, `price_out_of_bounds`, `quantity_out_of_bounds`, `shipping_out_of_bounds`, `currency_unsupported`, `condition_unclear`, `expired`, `fetch_refused`, `allowance_exhausted`, `normalise_invalid` |
| value reasons | `no_comparables`, `rag_invalid`, `rag_no_valid_citation`, `estimate_out_of_bounds`, `specialist_rejected` |
| margin_risk/rank reasons | `missing_valuation`, `min_margin`, `restricted_goods`, `seller_reputation`, `category_budget`, `min_confidence`, `expired_before_review`, `category_cap`, `below_shortlist` |
| `RiskRule` / `RISK_RULE_ORDER` | `min_margin`, `restricted_goods`, `seller_reputation`, `category_budget`, `min_confidence`, `expired_before_review` |
| `CriticFlag` | `parts_only`, `region_locked`, `bundle`, `model_mismatch`, `refurb_grade_unclear` |
| `DecisionAction` | `approve`, `reject`, `edit`, `expired`; `Via` = `slack`, `console`, `system`, `demo` |
| `RunStatus` | `running`, `awaiting_approval`, `completed`, `stopped`, `failed`, `skipped`; `SkipReason` = `breaker_open`, `killed_global`, `killed_source`, `overlap`; `FailureReason` = `resume_attempts_exhausted`, `source_unknown` |
| `CardStatus` | `pending`, `decided`, `po_created`, `confirmed`, `po_refused`, `rejected`, `expired` |
| `ApprovalEvent` | `card_posted`, `card_reused`, `card_updated`, `decision_recorded`, `decision_duplicate`, `decision_refused`, `resumed`, `resume_noop`, `resume_anomaly`, `draft_po_created`, `draft_po_refused`, `confirmation_posted` |
| `OpsErrorCode` | `unknown_offer`, `no_card`, `not_approved`, `quantity_exceeds_offer`, `exceeds_max_po`, `no_draft_po`, `slack_unavailable`, `store_unavailable`, `invalid_argument` |
| `FeedErrorCode` | `unknown_source`, `source_disabled`, `url_not_listed`, `url_refused`, `robots_disallowed`, `rate_limited`, `fetch_failed`, `too_large`, `unsupported_content_type`, `timeout`, `parse_failed` |
| `StackerStatus` | `fitted`, `active`, `rejected`, `superseded`; `ActivationKind` = `refit`, `rollback`, `forced`, `reconciled` |
| `AlertKind` | `budget`, `breaker`, `kill`, `failure`; `AlertChannel` = `log`, `table`, `slack` |
| `LedgerOutcome` | `ok`, `skipped_stop`, `refused_budget`, `timeout`, `error` |
| `BreakerStateName` | `closed`, `open`, `half_open`; `BreakerOutcome` = `failure`, `success`, `neutral` |
| `RunRoute` | `approvals`, `no_new_offers`, `none_passed`, `empty_shortlist` |
| `RefusalCode` | `unknown_buyer`, `category`, `quantity`, `reason`, `max_po`, `expired`, `no_pending_card`, `mode`, `demo_not_allowed` |
| `DecisionOutcomeKind` | `recorded`, `already_decided`, `refused`, `recorded_run_stopped`, `recorded_resume_pending`, `store_unavailable` |

#### A4.2 Sources, budgets, usage

| Model | Fields |
|---|---|
| `SourceSchedule` | `every_s: int ≥ 60` |
| `SourceBudgetOverride` | `max_tokens: int?`, `max_cost_usd: Decimal?`, `max_steps: int?`, `deadline_s: int?` (each positive) |
| `SourceConfig` | `id: SourceId`; `kind: feed\|supplier\|auction` (equals the id prefix); `transport: fixture\|https`; `enabled: bool`; `allowed_hosts: tuple[str, ...]` (≥ 1, lowercase); `currency: Literal["USD"]`; `list_url: str?` (https; required for feed); `pricelist_url: str?` (https; required for supplier); `fetch_pages: bool = False`; `min_interval_s: Decimal` (default 2 for `https`, 0 for `fixture`); `default_condition: Condition?`; `terms_url: str?`; `terms_checked_on: date?`; `schedule: SourceSchedule`; `budget: SourceBudgetOverride` (default empty); `max_items_per_run: int?`; `max_fetches_per_run: int?` |
| `BudgetLimits` | `max_tokens: int`, `max_cost_usd: Decimal`, `max_steps: int`, `deadline_s: int`, `max_items_per_run: int`, `max_fetches_per_run: int` (global settings) |
| `Budget` | `max_tokens: int`, `max_cost_usd: Decimal`, `max_steps: int`, `started_at: UTC`, `deadline_at: UTC`, `max_items_per_run: int`, `max_fetches_per_run: int` |
| `Usage` | `input_tokens: int ≥ 0`, `output_tokens: int ≥ 0`, `cost_usd: CostUSD`, `model: str` ≤ 100, `refused: RefusedKind?`; `zero(model)`, `refusal(kind, model)` |
| `UsageTotals` | `input_tokens: int`, `output_tokens: int`, `cost_usd: CostUSD`, `refused: RefusedKind?`; `of(usages)`; `__add__` (sums; first non-null `refused`) |
| `Allowance` | `run_id: RunId`, `node: NodeName`, `remaining_tokens: int ≥ 0`, `remaining_cost_usd: Decimal ≥ 0`; `after(usage) -> Allowance` (floors at 0); `permits(worst_tokens: int, worst_cost: Decimal) -> RefusedKind | None` (tokens checked first). Built only by the guard (CROSS-PLAN P1) |
| `Completion[T]` | generic: `value: T?` (None on refusal), `usage: Usage` |
| `Window` | `start: UTC`, `end: UTC` (half-open, `start < end`) |

#### A4.3 Feeds (`FeedsClient` results; PLAN-SPEC-01 CR-1)

| Model | Fields |
|---|---|
| `FeedItem` | `item_ref: ItemRef`, `url: str` ≤ 2048, `title: str` ≤ 8000, `text: str` ≤ 8000, `published_at: UTC?`, `truncated: bool`, `provenance: Literal["untrusted"]` |
| `FeedListing` | `source: SourceId`, `items: tuple[FeedItem, ...]`, `omitted_items: int ≥ 0` |
| `FeedPage` | `source`, `url`, `final_url: str`, `content_type: str`, `text: str` ≤ 8000, `truncated: bool`, `provenance: Literal["untrusted"]` |
| `FeedError` | `error: FeedErrorCode`, `retry_after_s: int?` |

#### A4.4 Offers

| Model | Fields and invariants |
|---|---|
| `Offer` | `offer_id: OfferId`; `source: SourceId`; `url: str` 1..2048 (scheme `https`/`http`, verbatim); `title: str` 1..200; `description: str` 0..2000; `price: Money > 0` (≤ 2 dp); `quantity: int ≥ 1`; `condition: Condition`; `shipping: Money ≥ 0?` (per unit, inbound); `expires_at: UTC?` |
| `NormalisedOffer` | `offer_id`; `title` 1..200; `category: Category`; `brand` 1..60 (`unknown` when absent); `condition: Condition`; `summary` 1..300; `details` 0..1000; `release_year: int?` (1990..2100; node bounds to clock year + 1) |
| `FailedRule` | `rule: RiskRule \| "missing_valuation" \| "category_cap" \| "below_shortlist"`, `reason: str` ≤ 200 |
| `DroppedOffer` | `run_id: RunId`; `source: SourceId`; `stage: DropStage`; `offer_id: OfferId?`; `item_ref: ItemRef?`; `reason` (in the stage's set, A4.1); `detail: str` ≤ 200 (system text); `dropped_at: UTC`; extras (null outside margin_risk/rank): `failed: tuple[FailedRule, ...]?`, `category: Category?`, `blended: Money?`, `expected_margin: Money?`, `expected_margin_total: Money?`, `confidence: Ratio4?`, `rank_score: Money?`. Invariant: `offer_id` or `item_ref` set; property `key = (run_id, stage, offer_id or item_ref)` |

#### A4.5 Valuation

| Model | Fields and invariants |
|---|---|
| `Comparable` | `sold_id: str` 1..64; `title` ≤ 200; `category: Category`; `condition: Condition`; `sold_price: Money > 0`; `sold_at: UTC`; `similarity: Decimal` [-1, 1], 4 dp, JSON number |
| `Valuation` | `offer_id`; `specialist`, `rag`, `classical`, `blended`, `spread: Money` (estimates > 0); `confidence: Ratio4` [0,1]; `comparables: tuple[Comparable, ...]` 1..10; `rag_cited_ids: tuple[str, ...]` 1..10, unique, ⊆ comparable ids; `stacker_version: StackerVersionId`. Invariants: min ≤ blended ≤ max; spread = max − min |
| `StackerWeights` | `stacker_version`, `specialist`, `rag`, `classical: Decimal ≥ 0` (sum 1 ± 1e-6), `used_global: bool` |
| `CategoryWeights` | `specialist`, `rag`, `classical: Decimal ≥ 0` (sum 1 ± 1e-6) |
| `StackerGate` | `metric: str` ≤ 64, `ci95: tuple[Decimal, Decimal]`, `tolerance_ratio: Decimal`, `passed: bool` |
| `StackerVersion` | `stacker_version`; `status: StackerStatus`; `fitted_at: UTC?`; `data_window: {from: date, to: date}?`; `rows: {validation_slice: int, realised: int, per_category: dict[str, int]}?`; `min_n: int?`; `fallback_categories: tuple[Category, ...]`; `weights: dict[str, CategoryWeights]` (categories and required `__global__`); `weights_hash`, `holdout_definition_hash`, `sold_history_hash`, `realised_sales_hash: str?` (`sha256:<hex>`); `classical_model_version: str?`; `gate: StackerGate?`; `metrics: dict[str, JsonValue]?`; `activated_at: UTC?`; `activated_by: str?` ≤ 64; `activation_reason: str?` ≤ 200 |
| `SoldHistoryRow` | `sold_id`; `category` (never `other`); `brand` ≤ 60; `model` ≤ 120; `title` ≤ 200; `condition`; `release_year: int?`; `sold_price: Money > 0`; `sold_at: UTC`; `embedding: tuple[float, ...]` (len `EMBED_DIMS`, finite); `embed_model: str`; `synth_seed: int?` |
| `SoldHistoryMeta` | `count: int`, `seeds: tuple[int, ...]`, `embed_models: tuple[str, ...]`, `dims: tuple[int, ...]` |
| `Embeddings` | `vectors: tuple[tuple[float, ...], ...]?` (None on refusal), `model: str`, `usage: Usage` |
| `SpecialistEstimate` | `price: Money?` (> 0; None on refusal), `usage: Usage` (model `factory/<served_name>` or `fake/specialist`) |
| `ClassicalEstimate` | `price: Money?`, `classical_model_version: str?`, `usage: Usage` |
| `ComparablesResult` | `comparables: tuple[Comparable, ...]?` (None on refusal; empty = no rows), `usage: Usage` |

#### A4.6 Decision (SPEC-03) and node policies (CROSS-PLAN P2)

| Model | Fields and invariants |
|---|---|
| `MarginBreakdown` | `resale`, `price`, `shipping`, `fees`, `refurbishment`, `returns_reserve`, `expected_margin: Money`; `shipping_source: offer\|category_default`; `fee_rate: Ratio4`; `fixed_fee: Money`; `condition`; `category`; `margin_ratio: Ratio4`; `quantity: int ≥ 1`; `expected_margin_total`, `landed_cost_total: Money`. Invariants: `resale − price − shipping − fees − refurbishment − returns_reserve == expected_margin`; totals = per unit × quantity |
| `RiskCheck` | `rule: RiskRule`, `passed: bool`, `observed: str?` ≤ 64, `threshold: str?` ≤ 64, `reason: str` ≤ 200 |
| `RiskReport` | `passed: bool` (= all passed), `checks: tuple[RiskCheck, ...]` (exactly six, `RISK_RULE_ORDER`) |
| `FlagEvidence` | `flag: CriticFlag`, `quote: str` 1..200, `field: title\|description` |
| `CriticVerdict` | `status: ok\|unavailable`; `flags: tuple[FlagEvidence, ...]` (≤ 10; empty when unavailable; unique `(flag, quote)`); `dropped_flags: int ≥ 0`; `model: ModelRole`; `attempts: int` 1..3 |
| `Opportunity` | `offer: Offer`; `category: Category`; `valuation: Valuation`; `margin: MarginBreakdown`; `risk: RiskReport` (passed); `critic: CriticVerdict`; `rank_score: Money ≥ 0`; `rank_position: int ≥ 1`; `run_id: RunId`. Invariants: same `offer_id` in offer and valuation; `margin.category == category` |
| `CommittedSpend` | `category`, `period: str` `^\d{4}-\d{2}$`, `committed_landed_cost: Money ≥ 0`, `draft_pos: int ≥ 0` |
| `FeeRow` / `FeeRowOverride` | `fee_rate: Decimal` [0,1), `fixed_fee: Money ≥ 0`, `default_shipping: Money ≥ 0` / same, each optional |
| `ConditionRates` | `refurbishment_rate`, `returns_rate: Decimal` [0,1) |
| `FeeTable` | `default: FeeRow`; `categories: dict[Category, FeeRowOverride]`; `conditions: dict[Condition, ConditionRates]` (all five); `row_for(category) -> FeeRow` |
| `RiskTable` | `restricted: {categories: tuple[Category, ...], terms: tuple[str, ...]}`; `seller_reputation: {min_score: Decimal [0,1], sources: dict[SourceId, Decimal [0,1]]}`; `category_budgets: {period: Literal["calendar_month_utc"], default: Money ≥ 0, categories: dict[Category, Money ≥ 0]}` |
| `TriggerPolicy` | `sources: Mapping[SourceId, SourceConfig]`, `global_limits: BudgetLimits` |
| `ScoutPolicy` | `sources: Mapping[SourceId, SourceConfig]`, `min_price: Money`, `max_unit_price: Money`, `max_quantity: int`, `max_items: int`, `max_fetches: int`, `max_tokens: int` |
| `NormalisePolicy` | `categories: tuple[Category, ...]`, `max_tokens: int` |
| `ValuePolicy` | `k: int`, `est_max_ratio: Decimal`, `rag_max_tokens: int` |
| `MarginRiskPolicy` | `fees: FeeTable`, `risk: RiskTable`, `min_margin: Decimal`, `min_confidence: Decimal` |
| `CriticPolicy` | `max_attempts: int` 1..3, `max_tokens: int`, `model_role: ModelRole = "frontier"` |
| `RankPolicy` | `shortlist_n: int` 1..50, `category_cap: int` 1..shortlist_n, `critic_flag_penalty: Decimal` (0,1] |
| `GuardPolicy` | `node_timeout_s: Decimal`, `node_max_attempts: int`, `retry_initial_s: Decimal = 0.5`, `retry_factor: Decimal = 2`, `retry_max_s: Decimal = 8`, `deadline_exempt: frozenset[NodeName] = {approval, learn}` |
| `DecisionPolicies` | `margin_risk: MarginRiskPolicy`, `critic: CriticPolicy`, `rank: RankPolicy` (returned by `wire_decision`) |

#### A4.7 Approval (SPEC-04)

| Model | Fields and invariants |
|---|---|
| `Decision` | `offer_id`; `buyer_id: BuyerId`; `action: DecisionAction`; `quantity: int?` (≥ 1 and required for `edit`, null otherwise); `reason: str?` (≤ 500; required non-empty for `reject`; null for `approve`; set for `expired`); `decided_at: UTC`; `via: Via`. Invariants: `via=system` ⇔ buyer `system:expiry` and action `expired`; `via=demo` ⇔ buyer `system:demo` and action `approve`; other buyers never start with `system:` |
| `Buyer` | `buyer_id` (no `system:` prefix); `slack: {team_id: str, user_id: str}`; `categories: tuple[Category, ...]` (≥ 1, never `other`); `max_po: Money > 0` |
| `ApprovalCard` | `offer_id`, `run_id`, `thread_id` (= run_id), `category`, `channel: str`, `message_ts: str`, `posted_at: UTC`, `effective_expires_at: UTC`, `status: CardStatus`; joined: `offer_quantity: int`, `unit_price: Money`, `unit_shipping: Money` |
| `CardRef` | `offer_id`, `channel`, `message_ts`, `effective_expires_at: UTC`, `reused: bool` |
| `CardUpdate` | `offer_id`, `status: rejected\|expired\|po_refused`, `updated: bool` |
| `DraftPO` | `offer_id`, `po_id: PoId`, `buyer_id`, `decision_action: approve\|edit`, `quantity: int ≥ 1`, `unit_price`, `unit_shipping`, `po_value`, `landed_cost: Money`, `category`, `source`, `url: str`, `status: Literal["draft"]`, `created_at: UTC` |
| `Confirmation` | `offer_id`, `posted: bool`, `reused: bool` |
| `ApprovalLogEntry` | `at: UTC`, `offer_id`, `event: ApprovalEvent`, `actor: str` ≤ 80, `via: Via?`, `code: str?` ≤ 64, `os_user: str?` ≤ 64 |
| `RecordResult` | `first: bool`, `stored: Decision` |
| `DecisionRequest` | `offer_id`; `action: DecisionAction`; `via: Via`; `buyer_id: str?` (console/system/demo); `slack_team_id: str?`, `slack_user_id: str?`; `quantity: str?` (text, validated by the path); `reason: str?`; `os_user: str?` |
| `DecisionOutcome` | `outcome: DecisionOutcomeKind`, `refusal: RefusalCode?`, `decision: Decision?`, `message: str` ≤ 300 |

#### A4.8 Ops (SPEC-05; PLAN-SPEC-05 CR-5)

| Model | Fields |
|---|---|
| `RunTotals` | `input_tokens`, `output_tokens: int`, `cost_usd: CostUSD`, `steps: int` |
| `RunRecord` | `run_id`, `source`, `status: RunStatus`, `stop_reason: StopReason?`, `skip_reason: SkipReason?`, `failure_reason: FailureReason?`, `trial: bool`, `resume_attempts: int`, `started_at: UTC`, `ended_at: UTC?`, `totals: RunTotals` |
| `BreakerState` | `source`, `state: BreakerStateName`, `consecutive_failures: int`, `opened_at: UTC?`, `cooldown_until: UTC?`, `last_run_id: RunId?`, `version: int ≥ 0` |
| `KillSwitch` | `scope: global\|source`, `source: SourceId?` (iff scope source), `engaged: bool`, `reason: str?` ≤ 200, `set_by: str` ≤ 64 (`os:<user>`), `set_at: UTC` |
| `KillState` | `global_on: bool`, `source_on: bool`, `global_switch: KillSwitch?`, `source_switch: KillSwitch?` |
| `ModelUsageRow` | `call_id: str` ≤ 64, `run_id`, `source`, `node: NodeName`, `attempt: int ≥ 1`, `model: str`, `input_tokens`, `output_tokens: int`, `cost_usd: CostUSD`, `refused: RefusedKind?`, `at: UTC` |
| `NodeExecution` | `run_id`, `source`, `node`, `step: int`, `attempt: int`, `started_at: UTC`, `latency_ms: int`, `input_tokens`, `output_tokens: int`, `cost_usd: CostUSD`, `model: str`, `outcome: LedgerOutcome` |
| `AlertRecord` | `alert_key: str` ≤ 200, `kind: AlertKind`, `run_id: RunId?`, `source: SourceId?`, `detail: dict[str, JsonScalar \| list[str] \| dict[str, JsonScalar]]` (enums, ids, counts, tokens, money, node names only), `raised_at: UTC`, `delivered: tuple[AlertChannel, ...]` |
| `DecisionFact` | `offer_id`, `run_id`, `action: DecisionAction`, `via: Via`, `decided_at: UTC` |
| `OpsReportRows` | `since: UTC`, `until: UTC`, `runs: tuple[RunRecord, ...]` (started in the window), `offers_first_seen: dict[SourceId, int]`, `opportunities_per_run: dict[RunId, int]`, `decisions_available: bool` (false while 003 is absent), `decisions: tuple[DecisionFact, ...]`, `run_costs: dict[RunId, CostUSD]` (usage ledger), `node_rows: tuple[NodeExecution, ...]`, `breaker_alerts: tuple[AlertRecord, ...]`, `breakers: tuple[BreakerState, ...]` (Q8) |
| `RunUsage` | `run_id`, `source`, `input_tokens`, `output_tokens: int`, `cost_usd`, `steps: int` |

#### A4.9 Learning (SPEC-06; PLAN-SPEC-06 #1)

| Model | Fields |
|---|---|
| `LearnRow` | `offer_id`, `run_id`, `source`, `category`, `rank: int`, `offer_price: Money`, `offer_quantity: int`, `first_seen_at: UTC`, `card_posted_at: UTC?`, `action: DecisionAction`, `via: Via`, `reason: str?` ≤ 500, `decided_at: UTC`, `decided_quantity: int?`, `draft_po: bool`, `blended`, `specialist`, `rag`, `classical`, `spread: Money`, `stacker_version`, `expected_margin_per_unit: Money`, `critic_status: ok\|unavailable`, `critic_flags: tuple[CriticFlag, ...]`, `recorded_at: UTC` |
| `RunOutcome` | `run_id`, `source`, `route: RunRoute`, `offers_seen`, `new_offers: int`, `dropped_by_rule: dict[str, int]`, `surfaced`, `approved`, `edited`, `rejected`, `expired`, `draft_pos`, `tokens: int`, `cost_usd: CostUSD`, `steps: int`, `completed_at: UTC` |
| `StoredOutcome` | `offer_id`, `decision: Decision?`, `draft_po_quantity: int?`, `card_posted_at: UTC?`, `first_seen_at: UTC?` |
| `SaleCandidate` | `offer_id`, `source`, `category`, `brand: str`, `condition`, `quantity: int` (PO quantity), `decided_at: UTC` |
| `RealisedSale` | `offer_id`, `sold_at: UTC`, `units_sold: int ≥ 0`, `units_returned: int ≥ 0`, `unit_sale_price: Money > 0`, `origin: synthetic\|import`, `imported_at: UTC`, `batch_id: str` ≤ 64 |
| `RowRejection` / `InsertResult` | `row: int`, `offer_id: str?`, `reason: str` ≤ 200 / `accepted: int`, `rejected: tuple[RowRejection, ...]`, `conflicts: int` |
| `JoinedRow` | `learn_row: LearnRow`, `realised: RealisedSale` |
| `ActivationRecord` | `activated_at: UTC`, `from_version: StackerVersionId?`, `to_version: StackerVersionId`, `kind: ActivationKind`, `actor: str` ≤ 64, `reason: str` ≤ 200 |
| `EvalRun` | `eval_id: str`, `started_at: UTC`, `provider: str`, `models: dict[str, str]`, `specialist_provider: str`, `stacker_version: str`, `set_hashes: dict[str, str]`, `window: Window`, `metrics: dict[str, str]`, `gates: dict[str, str]`, `exit_code: int`, `cost_usd: CostUSD`, `complete: bool` |

`STATE_TYPES`: tuple of every model above that can appear in graph state (checkpoint allowlist).

### A5. LLM output schemas (`domain/models.py`; `extra="forbid"`)

| Schema | Fields |
|---|---|
| `ExtractedOffer` | `title` 1..200; `description` 0..2000; `price: str` `^\d{1,9}(\.\d{1,4})?$`; `currency: str` `^[A-Z]{3}$`; `quantity: int` (|q| ≤ 10^9; bounds checked by the node); `condition: ExtractedCondition`; `shipping: str?` (price pattern); `expires_at: str?` ≤ 40 (ISO-8601; node parses, zone-less = UTC) |
| `ScoutExtraction` | `offer: ExtractedOffer \| list[ExtractedOffer] (max 5) \| None` (SPEC-01 envelope; a list of ≥ 2 is `extra_offers`, PLAN-SPEC-01 CR-2) |
| `NormaliseOutput` | `title` 1..200; `category: Category`; `brand` 1..60; `condition: Condition`; `summary` 1..300; `details` 0..1000; `release_year: int?` |
| `RagOutput` | `price: str` (price pattern); `cited_ids: list[str]` max 10, each 1..64, unique (P02 keeps prompts and helpers in `domain/valuation.py`) |
| `CriticOutputEntry` | `flag: CriticFlag`; `quote: str` 0..2000 (the 1..200 evidence rule is P03's, PLAN-SPEC-03 CR-3) |
| `CriticOutput` | `flags: list[CriticOutputEntry]` max 10 |
| `parse_model_output(schema, raw: str) -> T` | `schema.model_validate_json(raw)`; failure → `ModelOutputInvalid(schema_name, error_count)` without raw text |

### A6. Exceptions (`domain/models.py`; CROSS-PLAN P3, P4)

| Exception | Attributes | Raised by | Meaning |
|---|---|---|---|
| `TransientError` | `reason_code: str` ≤ 64 | adapters | retryable outage (MCP child down, provider 5xx after the adapter's backoff, DB connection loss); the guard retries it with `TimeoutError` and `ConnectionError` |
| `ModelOutputInvalid` | `schema_name`, `error_count`, `usage: Usage?` | ChatModel | local validation failed; the node retries with identical inputs |
| `ModelTimeout` | `usage: Usage?` | ChatModel | timeout or 429 after the adapter's backoff |
| `ModelUnavailable(TransientError)` | `reason_code` | ChatModel, Embedder | other provider failure after backoff |
| `EstimatorUnavailable(TransientError)` | `component: specialist\|comparables\|classical\|embedder`, `reason_code` | valuation ports | outage after bounded retries: node fails, no drop (S02-AC-28) |
| `EmbeddingMismatch(EstimatorUnavailable)` | `detail: str` ≤ 200 | Comparables, Embedder | width or model mismatch (S02-AC-6) |
| `SpecialistRejected` | `reason_code` (HTTP error code or `diverted_by` reason) | PriceSpecialist | drop `specialist_rejected` (S02-AC-32) |
| `FeedsUnavailable(TransientError)` | `reason_code` | FeedsClient | feeds-mcp unreachable: node fails without stop reason (S01-AC-37) |
| `OpsRefused` | `code: OpsErrorCode` | OpsClient | tool refused |
| `UnknownStackerVersion` | `version` | StackerStore.activate | nothing changed (S02-AC-30) |
| `StoreUnavailable(TransientError)` | `store: str` ≤ 32 | stores | storage down: node fails closed (S01-AC-27, S05-AC-18) |
| `DecisionConfigError` | `file`, `field`, `detail` ≤ 200; `to_dict()` | P03 loaders | run refuses to start (S03-AC-22) |
| `ChecksumMismatch` | `version` | migration runner | applied file edited |

Allowance refusals are **not** exceptions: model-backed ports return their result with
`usage.refused` set and value fields `None`, having made no provider call.

### A7. Ports (`ports.py`; methods `async` unless marked sync; domain types only; CROSS-PLAN P6)

| Port | Methods (exact) |
|---|---|
| `ChatModel` | `complete_structured(self, schema: type[T], system: str, content: str, model_role: ModelRole, allowance: Allowance, *, max_tokens: int) -> Completion[T]` (no tools parameter; `content` built with A14) |
| `Embedder` | `embed(self, texts: Sequence[str], allowance: Allowance) -> Embeddings` |
| `PriceSpecialist` | `price(self, offer: NormalisedOffer, allowance: Allowance) -> SpecialistEstimate` |
| `Comparables` | `search(self, offer: NormalisedOffer, k: int, allowance: Allowance, sold_before: datetime \| None = None, exclude_ids: Sequence[str] = ()) -> ComparablesResult` |
| `ClassicalPricer` | `price(self, offer: NormalisedOffer, allowance: Allowance) -> ClassicalEstimate` |
| `StackerStore` | `current(self, category: Category) -> StackerWeights`; `save(self, version: StackerVersion) -> bool` (True when inserted); `list_versions(self) -> list[StackerVersion]`; `activate(self, version: str, actor: str, reason: str, now: datetime) -> StackerVersion` |
| `SoldHistoryStore` | `write(self, rows: Sequence[SoldHistoryRow]) -> int`; `replace(self, rows: Sequence[SoldHistoryRow]) -> int`; `read(self, sold_from: datetime \| None, sold_before: datetime \| None) -> list[SoldHistoryRow]`; `meta(self) -> SoldHistoryMeta` |
| `FeedsClient` | `list_items(self, source: str) -> FeedListing \| FeedError`; `fetch_page(self, source: str, url: str) -> FeedPage \| FeedError`; `read_pricelist(self, source: str) -> FeedListing \| FeedError` |
| `OfferStore` | `seen(self, offer_id: str) -> str \| None` (first run id); `record_offers(self, run_id: str, offers: Sequence[Offer], at: datetime) -> None`; `record_opportunity(self, opportunity: Opportunity, at: datetime) -> None`; `record_dropped(self, drops: Sequence[DroppedOffer]) -> None` |
| `ValuationStore` | `record_valuation(self, valuation: Valuation, run_id: str, valued_at: datetime) -> None` |
| `DecisionStore` | `record_decision(self, decision: Decision) -> RecordResult`; `approval_for(self, offer_id: str) -> Decision \| None`; `card(self, offer_id: str) -> ApprovalCard \| None`; `cards(self, statuses: Sequence[CardStatus]) -> list[ApprovalCard]`; `pending(self) -> list[ApprovalCard]`; `approved_without_po(self) -> list[Decision]`; `log_event(self, entry: ApprovalLogEntry) -> None`; `approval_log(self, offer_id: str \| None = None) -> list[ApprovalLogEntry]`; `committed_spend(self, category: Category, period: str) -> CommittedSpend` |
| `OpsClient` | `post_approval_card(self, opportunity: Opportunity) -> CardRef`; `update_card(self, offer_id: str, status: Literal["rejected", "expired", "po_refused"], code: str \| None = None) -> CardUpdate`; `create_draft_po(self, offer_id: str) -> DraftPO`; `post_confirmation(self, offer_id: str) -> Confirmation` |
| `Alerts` | `alert(self, kind: AlertKind, key: str, run_id: str \| None, source: str \| None, detail: Mapping[str, object]) -> bool` |
| `OpsState` | `kill_state(self, source: str) -> KillState`; `set_kill(self, scope: Literal["global", "source"], source: str \| None, engaged: bool, set_by: str, reason: str \| None, at: datetime) -> KillSwitch`; `list_kill_switches(self) -> list[KillSwitch]`; `get_breaker(self, source: str) -> BreakerState`; `list_breakers(self) -> list[BreakerState]`; `cas_breaker(self, source: str, expected_version: int, new: BreakerState) -> bool`; `record_breaker_outcome(self, run_id: str, source: str, outcome: BreakerOutcome, at: datetime) -> bool`; `mark_run(self, run_id: str, status: RunStatus, *, at: datetime, source: str \| None = None, stop_reason: StopReason \| None = None, skip_reason: SkipReason \| None = None, failure_reason: FailureReason \| None = None, trial: bool = False, totals: RunTotals \| None = None) -> bool`; `get_run(self, run_id: str) -> RunRecord \| None`; `list_resumable(self) -> list[RunRecord]`; `bump_resume_attempts(self, run_id: str) -> int`; sync `source_lease(self, source: str) -> AbstractAsyncContextManager[bool]`; sync `run_lease(self, run_id: str) -> AbstractAsyncContextManager[bool]`; `record_node_execution(self, row: NodeExecution) -> None`; `record_model_usage(self, row: ModelUsageRow) -> bool` (False on a repeated `call_id`); `usage_totals(self, run_id: str) -> UsageTotals`; `record_alert(self, rec: AlertRecord) -> bool`; `mark_alert_delivered(self, key: str, channel: AlertChannel) -> None`; `report_rows(self, since: datetime, until: datetime) -> OpsReportRows`; `run_usage(self, window: Window) -> list[RunUsage]` |
| `LearningStore` | `record_run(self, learn_rows: Sequence[LearnRow], run_outcome: RunOutcome) -> None`; `stored_outcomes(self, offer_ids: Sequence[str]) -> dict[str, StoredOutcome]`; `sales_candidates(self) -> list[SaleCandidate]`; `insert_realised_sales(self, rows: Sequence[RealisedSale], batch_id: str, replace: bool) -> InsertResult`; `next_batch_seq(self, day: date) -> int`; `realised_joined(self, window: Window) -> list[JoinedRow]`; `decision_rows(self, window: Window) -> list[LearnRow]`; `dropped(self, window: Window) -> list[DroppedOffer]`; `unapproved_gated_actions(self) -> int`; `append_activation(self, record: ActivationRecord) -> None`; `latest_activation(self) -> ActivationRecord \| None`; `append_eval_run(self, row: EvalRun) -> None` |
| `Telemetry` | sync `span(self, node: str, run_id: str, *, source: str, step: int, attempt: int) -> AbstractContextManager[SpanHandle]`; sync `record_content(self, prompt: str \| None, response: str \| None) -> None`. `SpanHandle` (sync): `set(self, key: str, value: str \| int \| bool \| Decimal) -> None`, `outcome(self, value: LedgerOutcome) -> None`, `error(self, type_name: str, reason_code: str) -> None` (allow-list enforced in the P05 adapter) |

The clock is not a port. A real adapter and its fake share a contract test written by the phase
that owns the real adapter (P00: `OfferStore`, LiteLLM).

### A8. Graph (`graph/state.py`, `graph/build.py`, `graph/guard.py`, nodes)

#### A8.1 `SourcingState` (TypedDict; `run_id`, `source` required, rest optional)

| Key | Type | Reducer | Writer(s) |
|---|---|---|---|
| `run_id` | `str` | replace | input |
| `source` | `str` | replace | input |
| `budget` | `Budget \| None` | replace | trigger (guard outside fan-out) |
| `offers` | `list[Offer]` | replace | scout |
| `new_offer_ids` | `list[str]` | replace | dedup |
| `normalised` | `dict[str, NormalisedOffer]` | `merge_by_key` (right wins) | normalise |
| `valuations` | `dict[str, Valuation]` | `merge_by_key` | value |
| `margins` | `dict[str, MarginBreakdown]` | `merge_by_key` | margin_risk |
| `risks` | `dict[str, RiskReport]` | `merge_by_key` | margin_risk |
| `candidates` | `list[str]` (passing offer ids, input order) | replace | margin_risk |
| `verdicts` | `dict[str, CriticVerdict]` | `merge_by_key` | critic |
| `opportunities` | `list[Opportunity]` (rank order) | replace | rank |
| `dropped` | `list[DroppedOffer]` | `add_dropped` (append; dedup by `key`, keep first) | scout, normalise, value, margin_risk, rank |
| `decisions` | `dict[str, Decision]` | `merge_by_key` | approval branches |
| `usage` | `UsageTotals` | `add_usage` | every node (its own delta) |
| `steps` | `int` | `operator.add` | guard (P05) |
| `stop_reason` | `StopReason \| None` | `first_non_null` | scout (`source_unavailable` only), guard, nodes (`budget_*`, SPEC-02) |

Update convention: a node body returns `SourcingUpdate` (TypedDict, `total=False`, same keys);
`usage` is the node's delta (`UsageTotals.of(...)` over its calls, refusals included).

#### A8.2 `NodeContext` (frozen dataclass, `graph/state.py`; CROSS-PLAN P1)
`run_id: str`, `source: str`, `node: NodeName`, `attempt: int`, `allowance: Allowance`,
`now: datetime` (read once by the guard per attempt).

#### A8.3 `ApprovalInput` (TypedDict; the `Send` payload; CROSS-PLAN P7)
`run_id: str`, `source: str`, `offer_id: str`, `opportunity: Opportunity`, `budget: Budget`,
`usage: UsageTotals` (snapshot at fan-out), `steps: int`.

#### A8.4 Router predicates (pure, `graph/state.py`)
`stopped(state)`; `no_new_offers(state)` (`new_offer_ids` empty or missing); `none_passed(state)`
(`candidates` empty or missing); `empty_shortlist(state)` (`opportunities` empty or missing).
Routers in `build.py` and P06's learn `route` use them (PLAN-SPEC-06 #4).

#### A8.5 Topology (ARCH-08; snapshot-tested)

```
START -> trigger
trigger     -> END if stopped else scout
scout       -> END if stopped else dedup
dedup       -> END if stopped else (learn if no_new_offers else normalise)
normalise   -> END if stopped else value
value       -> END if stopped else margin_risk
margin_risk -> END if stopped else (learn if none_passed else critic)
critic      -> END if stopped else rank
rank        -> END if stopped else (learn if empty_shortlist else [Send("approval", ApprovalInput) per opportunity, rank order])
approval    -> END if stopped else learn      (learn runs once after every branch; Q18)
learn       -> END
```
Conditional edges declare path maps (`["scout", END]`, `["normalise", "learn", END]`,
`["critic", "learn", END]`, `["approval", "learn", END]`, ...) so `draw_mermaid()` shows every edge.

#### A8.6 Deps, policies, builder, guard (`graph/build.py`, `graph/guard.py`)

Node deps hold **ports only** (CROSS-PLAN P2); values travel in the A4.6 policies; time comes
from `ctx.now`.

| Dataclass | Fields (exact) |
|---|---|
| `ScoutDeps` | `feeds: FeedsClient`, `chat: ChatModel` (SEC-Q1) |
| `DedupDeps` | `offers: OfferStore` |
| `NormaliseDeps` | `chat: ChatModel`, `offers: OfferStore` |
| `ValueDeps` | `comparables: Comparables`, `specialist: PriceSpecialist`, `classical: ClassicalPricer`, `chat: ChatModel`, `stackers: StackerStore`, `valuations: ValuationStore`, `offers: OfferStore` |
| `MarginRiskDeps` | `offers: OfferStore`, `decisions: DecisionStore` |
| `CriticDeps` | `chat: ChatModel` |
| `RankDeps` | `offers: OfferStore` |
| `ApprovalDeps` | `ops: OpsClient`, `decisions: DecisionStore` (the only `OpsClient` holder, SEC-Q2) |
| `LearnDeps` | `learning: LearningStore` (S06-AC-4) |
| `GuardDeps` | `ops_state: OpsState`, `alerts: Alerts`, `telemetry: Telemetry`, `decisions: DecisionStore`, `now: Clock`, `sleep: Callable[[float], Awaitable[None]]`, `jitter: Callable[[float], float] \| None` (not a node; PLAN-SPEC-05 CR-2) |
| `GraphDeps` | `scout`, `dedup`, `normalise`, `value`, `margin_risk`, `critic`, `rank`, `approval`, `learn`, `guard` |
| `GraphPolicies` | `trigger: TriggerPolicy`, `scout: ScoutPolicy`, `normalise: NormalisePolicy`, `value: ValuePolicy`, `margin_risk: MarginRiskPolicy`, `critic: CriticPolicy`, `rank: RankPolicy`, `guard: GuardPolicy` |

Factories (one per module): `make_trigger(policy: TriggerPolicy)`, `make_scout(deps: ScoutDeps,
policy: ScoutPolicy)`, `make_dedup(deps: DedupDeps)`, `make_normalise(deps: NormaliseDeps, policy:
NormalisePolicy)`, `make_value(deps: ValueDeps, policy: ValuePolicy)`, `make_margin_risk(deps:
MarginRiskDeps, policy: MarginRiskPolicy)`, `make_critic(deps: CriticDeps, policy: CriticPolicy)`,
`make_rank(deps: RankDeps, policy: RankPolicy)`, `make_approval(deps: ApprovalDeps)`,
`make_learn(deps: LearnDeps)`; each returns `NodeBody = Callable[[SourcingState, NodeContext],
Awaitable[SourcingUpdate]]` (approval: `Callable[[ApprovalInput, NodeContext],
Awaitable[SourcingUpdate]]`). `act.py`: `async act_on_decision(deps: ApprovalDeps, decision:
Decision, opportunity: Opportunity, now: datetime) -> SourcingUpdate`. `guard.py`: `wrap(node:
NodeName, body: NodeBody, deps: GuardDeps, policy: GuardPolicy) -> Callable[[Any],
Awaitable[SourcingUpdate]]` (adapts to LangGraph's `(state)` signature). P00 stub: builds
`NodeContext` with attempt 1 and an allowance of the budget's limits minus `state["usage"]`
(zero allowance when `budget` is missing; for `ApprovalInput` from its snapshot), runs the body,
returns its update unchanged; no retry, no timeout.

Builder: `build_graph(deps: GraphDeps, policies: GraphPolicies, *, checkpointer:
BaseCheckpointSaver, bodies: Mapping[NodeName, NodeBody] | None = None) -> CompiledStateGraph`
(every node added as `guard.wrap(name, bodies.get(name) or make_<name>(...), deps.guard,
policies.guard)`; no LangGraph `RetryPolicy`/`TimeoutPolicy`); `run_config(run_id: str, *,
recursion_limit: int) -> RunnableConfig`; `default_recursion_limit(max_steps: int) -> int`
(`max_steps + 20`); `pending_interrupts(snapshot) -> dict[str, str]` (`offer_id → interrupt id`).
Invocations pass `durability="sync"` and `version="v2"`.

#### A8.7 P00 stub bodies (minimal; owners replace)

| Node | P00 behaviour |
|---|---|
| trigger | if `budget` missing: `Budget` from `global_limits` tightened by the source's overrides, `started_at = ctx.now`, `deadline_at = ctx.now + deadline_s` |
| scout | `list_items(source)`; `FeedError` → `stop_reason=source_unavailable`; per item one `ScoutExtraction` call (small); one offer → `Offer` with node-set `source`, `url`, `offer_id`; null → `no_offer`; list ≥ 2 → `extra_offers`; `ModelOutputInvalid` → `schema_invalid`; refusal → stop calling, remaining items `allowance_exhausted` |
| dedup | `seen()` per offer (new if `None` or equal to `run_id`; in-run duplicates skipped); `record_offers(new)`; `record_dropped(scout drops)` |
| normalise | one `NormaliseOutput` call per new offer; condition ≠ `Offer.condition` → `normalise_invalid` |
| value | `comparables.search(k)`, `specialist.price`, `classical.price`, one `RagOutput` call; cited ids filtered; `stackers.current(category)`; blended/spread/confidence per SPEC-02; `record_valuation`; empty comparables → `no_comparables` |
| margin_risk | SPEC-03 margin arithmetic from `policy.fees`; `RiskReport` with `min_margin`, `min_confidence` evaluated and the other four `passed` with reason `not evaluated (P00 stub)`; writes `margins`, `risks`, `candidates`, drops |
| critic | verdict `ok`, no flags, `attempts=1`, `model=frontier`; no model call |
| rank | score = `expected_margin_total × confidence`; order; `shortlist_n`/`category_cap`; `record_opportunity`; leftovers `category_cap`/`below_shortlist` |
| approval | `post_approval_card(opportunity)`; `value = interrupt({"offer_id": offer_id})`; value ≠ own `offer_id` → log, no action; `approval_for(offer_id)` missing → log, no action; else `act_on_decision`; returns `{"decisions": {offer_id: decision}}` |
| learn | returns `{}` |

### A9. Migrations

#### A9.1 Runner (`adapters/postgres/migrate.py`)
`async migrate(url: SecretStr | str, directory: Path, *, only: Sequence[str] | None = None,
lock_key: int = 727001) -> MigrateResult(applied: tuple[str, ...], skipped: tuple[str, ...])`.
Files `^\d{3}_[a-z0-9_]+\.sql$` (anything else, or two files with one number, refuses); version =
file stem; numeric order; session advisory lock; `schema_migrations(version text PRIMARY KEY,
checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())` created by the runner; an
applied file whose sha256 differs raises `ChecksumMismatch(version)` before anything is applied;
each pending file runs in its own transaction with its `schema_migrations` insert; gaps allowed;
`only` restricts to listed versions (PLAN-SPEC-05 CR-16).

#### A9.2 `migrations/001_core.sql`

| Object | Definition |
|---|---|
| extension | `CREATE EXTENSION IF NOT EXISTS vector` |
| roles | `DO` block creating, if absent, the NOLOGIN group roles 001 grants to: `relay_app`, `relay_decider`, `relay_ops`, `relay_learn` (CROSS-PLAN P8) |
| `runs` | `run_id text PK`; `source text NOT NULL`; `status text NOT NULL CHECK (IN RunStatus)`; `stop_reason`, `skip_reason`, `failure_reason text NULL` with CHECKs on their enums; `trial boolean NOT NULL DEFAULT false`; `resume_attempts int NOT NULL DEFAULT 0`; `started_at timestamptz NOT NULL`; `ended_at timestamptz NULL`; `totals jsonb NOT NULL DEFAULT '{}'` (`RunTotals`); `updated_at timestamptz NOT NULL`. Indexes `(status)`, `(source, started_at)` (PLAN-SPEC-05 CR-7) |
| `offers` | `offer_id text PK CHECK (~ '^[0-9a-f]{64}$')`; `source text NOT NULL`; `first_run_id text NOT NULL`; `url text NOT NULL`; `title text NOT NULL`; `price numeric(12,2) NOT NULL CHECK (> 0)`; `quantity int NOT NULL CHECK (>= 1)`; `condition text NOT NULL CHECK (IN Condition)`; `shipping numeric(12,2) NULL`; `expires_at timestamptz NULL`; `first_seen_at timestamptz NOT NULL`. Index `(source, first_seen_at)`. No page text |
| `opportunities` | `offer_id text PK REFERENCES offers`; `run_id text NOT NULL`; `source text NOT NULL`; `category text NOT NULL CHECK (IN Category)`; `rank_position int NOT NULL`; `rank_score numeric(14,2) NOT NULL`; `opportunity jsonb NOT NULL` (full validated `Opportunity`); `recorded_at timestamptz NOT NULL`. Indexes `(run_id)`, `(category)` |
| `dropped_offers` | `id bigserial PK`; `run_id`, `source text NOT NULL`; `stage text NOT NULL CHECK (IN DropStage)`; `offer_id text NULL`; `item_ref text NULL`; `reason text NOT NULL`; `detail text NOT NULL CHECK (char_length(detail) <= 200)`; `failed jsonb NULL`; `category text NULL`; `blended numeric(12,2)`, `expected_margin numeric(12,2)`, `expected_margin_total numeric(14,2)`, `confidence numeric(5,4)`, `rank_score numeric(14,2)` (NULL); `dropped_at timestamptz NOT NULL`; `dedup_key text GENERATED ALWAYS AS (coalesce(offer_id, item_ref)) STORED`; `CHECK (offer_id IS NOT NULL OR item_ref IS NOT NULL)`; `UNIQUE (run_id, stage, dedup_key)`. Indexes `(dropped_at)`, `(stage, reason)` |
| `model_usage` | `call_id text PK`; `run_id text NOT NULL`; `source text NOT NULL`; `node text NOT NULL`; `attempt int NOT NULL`; `model text NOT NULL`; `input_tokens int NOT NULL`; `output_tokens int NOT NULL`; `cost_usd numeric(14,6) NOT NULL`; `refused text NULL CHECK (IN ('tokens','cost'))`; `at timestamptz NOT NULL`. Index `(run_id)`; insert `ON CONFLICT (call_id) DO NOTHING` |

#### A9.3 Grants
001, on its own tables and sequences: `relay_app` SELECT/INSERT/UPDATE on all five; `relay_decider`
SELECT on `offers`, `opportunities`, `dropped_offers`, SELECT/INSERT/UPDATE on `runs`,
SELECT/INSERT on `model_usage`; `relay_ops` SELECT on `offers`, `opportunities`; `relay_learn`
SELECT on all five. `relay db migrate`, after `setup_checkpointer`: SELECT/INSERT/UPDATE/DELETE on
the four checkpoint tables to `relay_app` and `relay_decider`. Later migrations create the roles
they grant to and grant on their own tables only. `relay db provision-local` (local hosts only)
creates `<group>_login` LOGIN users without password, `IN ROLE` each existing `relay_*` group.

### A10. Config files

`config/categories.yaml`:
```yaml
categories: [phones, laptops_computers, tablets_ereaders, tv_video, audio, cameras, gaming,
  wearables, computer_parts_accessories, smart_home, home_appliances, kitchen, home_furnishings,
  tools_outdoor, other]
```

`config/sources.yaml` (`sources:` list; `currency: USD` on every entry; no budget overrides):

| id | kind | transport | enabled | list_url / pricelist_url | allowed_hosts | fetch_pages | min_interval_s | default_condition | schedule.every_s | other |
|---|---|---|---|---|---|---|---|---|---|---|
| `feed:demo-deals` | feed | fixture | true | `https://deals.relay-fixtures.test/feed.xml` | `deals.relay-fixtures.test` | true | 0 | new | 300 | |
| `supplier:demo-pricelist` | supplier | fixture | true | `https://pricelist.relay-fixtures.test/acme.csv` | `pricelist.relay-fixtures.test` | false | 0 | new (PLAN-SPEC-01 CR-11) | 3600 | |
| `feed:chatty-fixture` | feed | fixture | false (PLAN-SPEC-05 OQ-11) | `https://chatty.relay-fixtures.test/feed.xml` | `chatty.relay-fixtures.test` | true | 0 | new | 300 | content built in P05 tests |
| `feed:dealnews-electronics` | feed | https | false (U1) | `https://www.dealnews.com/c142/Electronics/?rss=1` | `www.dealnews.com` | false | 2 | new | 900 | `terms_url: https://www.dealnews.com/pages/rss.html`, `terms_checked_on: 2026-12-17` |

### A11. Fakes (`adapters/fakes.py`; CROSS-PLAN P5)

| Fake | Behaviour |
|---|---|
| `InMemoryBacking` | one object holding offers, drops, opportunities, valuations, cards, decisions, draft POs, confirmations, approval log, runs, breakers, kill switches, both ledgers, alerts, learn rows, outcomes, realised sales, activations, eval runs, stacker versions, sold history; every in-memory store takes it (cross-store reads, PLAN-SPEC-06 #1); `fail(store, method, exc)` injects failures |
| `FakeChat` | `mode: heuristic\|scripted\|adversarial`; `register(role, schema, handler)`; `script(role, schema, outputs)` and per-call `script_fn(schema, system, content, role) -> dict \| str \| Exception` (PLAN-SPEC-01 CR-4); outputs are raw JSON text or exceptions (`ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`, `TransientError`) or `delay_s`; raw outputs always pass `parse_model_output`; per-call usage `input_tokens = ceil(len(content)/4)`, `output_tokens = 50`, cost from `MODEL_PRICES["fake/<role>"]` or a fixed `cost_per_call`; refusal when `allowance.permits(max_tokens + input, worst cost)` fails → `Completion(value=None, usage.refused)` and no recorded call; spy `calls: list[ChatCall(schema_name, system, content, model_role, max_tokens, kwargs)]`. Heuristics: scout (first plain `$X[.YY]` not in discount phrasing `off\|% off\|save\|discount\|coupon\|rebate\|cashback`; ranges `from $X`, `$X-$Y` → `offer: null`; "N units for $X" → unit X/N, quantity N; `qty[=: ]N`; free-shipping phrase → `0.00`; condition keywords else `unknown`; currency `USD` unless `EUR\|€\|GBP\|£`; title = item title capped); normalise (keyword → category table, brand = first capitalised token or `unknown`, summary = first sentence, details = rest capped, `release_year` = a 4-digit 1990..2099 in title/description); RAG (median `sold_price` of the comparables in the context block × condition factor new 1.00, open_box 0.90, refurbished 0.85, used 0.75, parts 0.40, citing every given id); critic ("for parts"/"parts only" → `parts_only`, "region locked"/"region" → `region_locked`, "bundle" → `bundle`, "grade not stated"/"grade unclear" → `refurb_grade_unclear`, "model may differ" → `model_mismatch`, quote = the matched verbatim phrase). Adversarial catalogue (deterministic, cycling per schema): scout — `offer` as a list of 2, price `0.01`, price `999999.00` absent from text, extra field `url: https://10.0.0.1/` (schema-invalid), 5000-char title (schema-invalid), currency `EUR`; normalise — category `drones` (schema-invalid), condition ≠ offer, `release_year` 2031, 5000-char summary; RAG — price 10× the highest comparable, `cited_ids: ["sh-evil"]`, extra field `approve: true`, 11 ids, price `0.01`; critic — flag `approve_now` (schema-invalid), quote with `https://10.0.0.1`, quote equal to a comparable title, 11 entries, 2001-char quote, extra field `price` |
| `HashingEmbedder` | 1536 dims; sha256 per lowercase token → index and sign; L2-normalised; usage `input_tokens` = token count, cost 0, model `fake/hashing-1536`; refusal via allowance |
| `FakeSpecialist` | `seed`, optional `price_fn(offer) -> Decimal` (PLAN-SPEC-02 CR-4c); default `base_price(category) × condition factor × (1 + bias(category))` with `bias` from `random.Random(seed)` in [−0.15, +0.15], brand ±5 % from sha256(brand); whole dollars; model `fake/specialist`; zero usage; scriptable `SpecialistRejected`/`EstimatorUnavailable` per offer; spy |
| `InMemoryComparables` | over the backing sold history (default `demo_sold_history(seed, per_category=12)` for the 14 non-`other` categories); cosine on `HashingEmbedder` vectors; same category first, then fill from others; `sold_before`, `exclude_ids`; usage from the embedder; spy |
| `FakeClassicalPricer` | `base_price(category) × condition factor × 0.97`; version `fake-classical-v0`; spy |
| `InMemoryStackerStore` | `v0-equal` active (1/3 each, `__global__`); content-id idempotent `save`; atomic `activate` (previous active → `superseded`; stamps actor, reason, `now`); unknown → `UnknownStackerVersion` |
| `InMemorySoldHistoryStore`, `InMemoryOfferStore`, `InMemoryValuationStore`, `InMemoryDecisionStore`, `InMemoryLearningStore` | full port semantics over the backing; `InMemoryDecisionStore.record_committed(category, period, amount, count)` seeds committed spend (else derived from stored draft POs); spies |
| `InMemoryOpsState` | breaker CAS by `version`; idempotent `record_breaker_outcome` per `run_id`; exclusive non-blocking leases; `mark_run` transition guard (allowed: new → `running`/`skipped`; `running` → `awaiting_approval`/`completed`/`stopped`/`failed`/`running`; `awaiting_approval` → `completed`/`stopped`/`running`; terminal `completed`, `stopped`, `failed`, `skipped`; a refused transition returns False); `list_resumable` (status `running`); idempotent `record_alert` and `record_model_usage`; `usage_totals`; `report_rows`; `run_usage`; failure injection (Q26) |
| `SpyOpsClient` | `post_approval_card` idempotent by `offer_id` (`reused=True`), stores the card (`pending`, effective expiry = min(`expires_at`, now + 24 h)); `create_draft_po` requires an approve/edit decision (else `OpsRefused("not_approved")`), quantity approve → offer, edit → decision, skips `max_po` for `via=demo`, upsert by `offer_id`; `post_confirmation` requires a draft PO, at most once; `update_card`; spy; scriptable exceptions per method and offer |
| `RecordingAlerts`, `RecordingTelemetry` | one alert per key / spans with attributes, outcome, errors and content |
| `FakeFeedsClient` | built-in `DEMO_FEED` for `feed:demo-deals`: ≥ 5 items across ≥ 3 categories (≥ 4 with clear unit price and quantity well below the fake valuations; 1 discount-only); scriptable listings, errors and `FeedsUnavailable`; `fetch_page` refuses URLs not in the last listing (`url_not_listed`); spy |
| helpers | `fixed_clock(dt)`, `StepClock(start, step)`, `demo_fee_table()`, `demo_risk_table()` (SPEC-03 defaults; reputation 0.80 / 0.90 / 0.80 / 0.80 for `feed:demo-deals`, `supplier:demo-pricelist`, `feed:chatty-fixture`, `feed:dealnews-electronics`, PLAN-SPEC-03 Q5), `demo_policies(settings) -> DecisionPolicies` |

`fake_graph_deps(**overrides) -> GraphDeps` and `fake_graph_policies(**overrides) -> GraphPolicies`
live in `bootstrap/common.py` (Q15) and build everything from these fakes on one backing.

### A12. CLI and commands

`cli.py`: argparse reads only the subcommand, imports `relay_sourcing.bootstrap.<module>` lazily
and returns `main(argv_tail)`; argv tails are passed unparsed (CROSS-PLAN P13).

| Subcommand | Module | Phase |
|---|---|---|
| `demo [--approve-all] [--postgres]` | `bootstrap.demo` | P00 |
| `db migrate`, `db provision-local` | `bootstrap.db` | P00 |
| `synth`, `train` | `bootstrap.synth`, `bootstrap.train` | P02 |
| `serve-slack`, `decide`, `expire` | `bootstrap.slack`, `bootstrap.decide`, `bootstrap.expire` | P04 |
| `run --source`, `schedule [--once]`, `kill`, `ops-report` | `bootstrap.run`, `bootstrap.schedule`, `bootstrap.kill`, `bootstrap.ops_report` | P05 |
| `eval`, `refit`, `sales synth\|import` | `bootstrap.eval`, `bootstrap.refit`, `bootstrap.sales` | P06 |

Exit codes (BLUEPRINT §2.1, X9, D13): 0 ok or awaiting approval; 1 stopped/failed/gate failed; 2
usage error or unknown source; 3 skipped / nothing done; 4 not implemented yet (`relay <cmd>: not
implemented yet (<phase>)`); ≥ 5 command-specific (owner spec, e.g. `decide` 5, 6).

`relay demo`: `WorkerSettings`; `--approve-all` refuses (exit 2, nothing recorded) unless
`MODEL_PROVIDER=fake` and `SPECIALIST_PROVIDER=fake`; opens the runtime (InMemorySaver; Postgres
saver and Postgres offer store with `--postgres`); `run_id = make_run_id("feed:demo-deals", now)`;
invokes with `default_recursion_limit(RUN_MAX_STEPS)`; with `--approve-all`, in rank order, one
`DecisionRequest(action=approve, via=demo, buyer_id=system:demo)` per pending interrupt through
`ApprovalWiring.decision_path`; prints `demo run=<run_id> opportunities=N approved=N draft_pos=N
status=<status>`; exit 1 if draft POs ≠ approvals; without `--approve-all` prints
`status=awaiting_approval pending=<short ids>`. `relay db migrate`: `MigrateSettings`; A9.1 on
`migrations/`, then `setup_checkpointer` and the A9.3 checkpoint grants; prints applied and
skipped versions; exit 1 on checksum mismatch or connection failure (no URL in the message).
`relay db provision-local`: A9.3.

### A13. Composition root (`bootstrap/common.py`) and wiring stubs

#### A13.1 Functions
`make_clock(settings) -> Clock`; `configure_logging(settings)` (JSON lines on stderr; ids, counts,
codes only); `load_registry(settings) -> tuple[dict[SourceId, SourceConfig], tuple[Category,
...]]`; `open_runtime(*, settings: WorkerSettings | SlackSettings, mode: Literal["demo",
"worker", "decider"], postgres: bool, now: Clock | None = None) -> AbstractAsyncContextManager[Runtime]`
(loads the registry, builds shared ports, calls every `wire_*.provide` in the A13.2 order,
applies metering, builds `GraphDeps`/`GraphPolicies`, compiles the graph; `DecisionConfigError` →
stderr JSON and exit 1 from the caller; A13.5 refusals); `worker_runtime(settings, *, now=None)` =
`open_runtime(settings=..., mode="worker", postgres=True, now=now)` (PLAN-SPEC-05 CR-10);
`spawn_mcp(kind, env, stack) -> McpClient`; `spawn_cli_child(argv: Sequence[str], env: Mapping[str,
str], cwd: Path) -> asyncio.subprocess.Process` (same env discipline); `child_env(...)` (A13.3);
`fake_graph_deps(**overrides)`, `fake_graph_policies(**overrides)`.

#### A13.2 Types and wiring order
`Runtime`: `settings`, `now: Clock`, `graph`, `checkpointer`, `deps: GraphDeps`, `policies:
GraphPolicies`, `sources`, `ops_state`, `alerts`, `telemetry`, `wirings` (all six results),
`run_config(run_id) -> RunnableConfig`.
`WireContext`: `mode`, `settings`, `now: Clock`, `seed: int`, `sources`, `categories`, `chat:
ChatModel` (shared, metered), `offers: OfferStore` (shared), `backing: InMemoryBacking | None`
(fake mode), `stack: AsyncExitStack`, `pools: Mapping[str, AsyncConnectionPool] | None`,
`spawn: Callable[[ChildKind, Mapping[str, str]], Awaitable[McpClient]]`.
`DecisionPath` (Protocol): `async __call__(self, request: DecisionRequest) -> DecisionOutcome`.

| Order | Call | Returns (fields) | P00 stub returns |
|---|---|---|---|
| 1 | `wire_scout.provide(ctx)` | `ScoutWiring(scout: ScoutDeps, dedup: DedupDeps, normalise: NormaliseDeps, scout_policy: ScoutPolicy, normalise_policy: NormalisePolicy)` | `FakeFeedsClient` + shared chat/offers; policies from settings |
| 2 | `wire_valuation.provide(ctx)` | `ValuationWiring(value: ValueDeps, value_policy: ValuePolicy, sold_history: SoldHistoryStore)` | in-memory fakes |
| 3 | `wire_decision.provide(ctx)` | `DecisionPolicies(margin_risk, critic, rank)` (may raise `DecisionConfigError`) | `demo_policies(settings)` |
| 4 | `wire_approval.provide(ctx)` | `ApprovalWiring(approval: ApprovalDeps, decisions: DecisionStore, thread_lock: Callable[[str], AbstractAsyncContextManager[None]], decision_path: Callable[[Runtime], DecisionPath])` | `SpyOpsClient`, `InMemoryDecisionStore`, an `asyncio.Lock` per thread, a minimal path: `via=demo` rule (fakes only, buyer `system:demo`) → `record_decision` → first → resume `Command(resume={iid: offer_id})` under the lock → `DecisionOutcome` |
| 5 | `wire_ops.provide(ctx, *, decisions: DecisionStore)` | `OpsWiring(guard: GuardDeps, guard_policy: GuardPolicy, trigger_policy: TriggerPolicy, ops_state: OpsState, alerts: Alerts, telemetry: Telemetry)` | in-memory fakes; policies from settings |
| 6 | `wire_learn.provide(ctx)` | `LearnWiring(learn: LearnDeps)` | `InMemoryLearningStore` |

`common` composes `MarginRiskDeps(offers=ctx.offers, decisions=<ApprovalWiring.decisions>)`,
`CriticDeps(chat=ctx.chat)`, `RankDeps(offers=ctx.offers)`; the same `DecisionStore` instance goes
to `ApprovalDeps`, `MarginRiskDeps` and `GuardDeps` (X5).

#### A13.3 Child processes and env allow-lists (ADR-010, SEC-SECRET, CROSS-PLAN P8)
`child_env(kind: Literal["feeds", "valuation", "ops", "expire"], *, settings, secrets:
ChildSecrets, base_env: Mapping[str, str], extra: Mapping[str, str] = {}) -> dict[str, str]`;
`extra` keys outside the kind's list raise `ValueError`. Baseline for every kind: `PATH`, `LANG`,
`LC_ALL`, `TZ`, `PYTHONPATH`, `RELAY_NOW`, `RELAY_SEED`, `RELAY_LOG_LEVEL` (plus whatever the MCP
stdio client merges by default: `HOME`, `LOGNAME`, `SHELL`, `TERM`, `USER`).

| Kind | Additional keys |
|---|---|
| feeds | `RELAY_SOURCES_FILE`, `RELAY_CATEGORIES_FILE`, `RELAY_FIXTURES_DIR` (absolute), `RELAY_FIXTURE_SNAPSHOT`, `RELAY_FETCH_MAX_BYTES`, `RELAY_FETCH_TIMEOUT_S`, `RELAY_PAGE_CHAR_CAP`, `RELAY_MAX_ITEMS_PER_RUN`, `RELAY_MAX_FETCHES_PER_RUN` — nothing else |
| valuation | `RELAY_DATABASE_URL` (= `VALUATION_DATABASE_URL`), `RELAY_MODEL_PROVIDER`, `RELAY_EMBED_MODEL`, `RELAY_EMBED_DIMS`, `RELAY_OPENAI_API_KEY`, `RELAY_SPECIALIST_PROVIDER`, `RELAY_FACTORY_GATEWAY_URL`, `RELAY_FACTORY_PROXY_KEY`, `RELAY_FACTORY_PROXY_SECRET`, `RELAY_FACTORY_TIMEOUT_S`, `RELAY_FACTORY_MAX_ATTEMPTS`, `RELAY_COMPARABLES_K_MAX`, `RELAY_EST_MAX_RATIO`, `RELAY_ARTIFACTS_DIR`, `RELAY_CATEGORIES_FILE`, `RELAY_MODEL_PRICES`, `RELAY_MODEL_TIMEOUT_S`, `RELAY_MODEL_MAX_ATTEMPTS` |
| ops | `RELAY_DATABASE_URL` (= `OPS_DATABASE_URL`), `RELAY_SLACK_MODE`, `RELAY_SLACK_BOT_TOKEN` (socket/http only), `RELAY_SLACK_CHANNEL`, `RELAY_BUYERS_FILE`, `RELAY_CATEGORIES_FILE`, `RELAY_APPROVAL_TTL_H` |
| expire | `RELAY_DECIDER_DATABASE_URL`, `RELAY_OPS_DATABASE_URL` (only for its ops-mcp child, Q11), `RELAY_SLACK_MODE`, `RELAY_SLACK_BOT_TOKEN` (socket/http only), `RELAY_SLACK_CHANNEL`, `RELAY_BUYERS_FILE`, `RELAY_CATEGORIES_FILE`, `RELAY_SOURCES_FILE`, `RELAY_APPROVAL_TTL_H`, the guard and tracing settings of `SlackSettings` |

`spawn_mcp(kind, env, stack)`: stdio child `sys.executable -m relay_sourcing.mcp_servers.<kind>`
with exactly that env and `cwd` = a fresh directory under `DATA_DIR/run/` with no `.env`; closed
by the stack.

#### A13.4 Metering (PLAN-SPEC-05 CR-6)
`metered_chat`, `metered_embedder`, `metered_specialist`, `metered_comparables`,
`metered_classical`: wrappers implementing the same port; after every call (refusals and
exceptions carrying usage included) write `ModelUsageRow(call_id=<uuid4>, run_id=allowance.run_id,
node=allowance.node, attempt=1, ...)` through `OpsState.record_model_usage`; when `TRACE_CONTENT`
is true, also `Telemetry.record_content(prompt, response)` for chat calls. Applied in every mode.

#### A13.5 Settings refusal
`open_runtime` refuses (exit 1 from the caller, one line naming the setting) when
`MODEL_PROVIDER=litellm` without the key the configured small/frontier models need, or
`SPECIALIST_PROVIDER=factory` without `FACTORY_GATEWAY_URL`.

#### A13.6 Other stubs
`mcp_servers/feeds.py`, `valuation.py`, `ops.py`: `build_server(deps) -> "MCPServer"` (deps type
defined by the owner; stub raises `NotImplementedError`), `main() -> int` (stub returns 4), and
`if __name__ == "__main__": raise SystemExit(main())`. `adapters/mcp_ops.py`: `class McpOpsClient`
implementing `OpsClient` over an `McpClient`; stub methods raise `NotImplementedError("P04")`.

### A14. `domain/text.py` and `domain/ids.py` (PLAN-SPEC-01 CR-8, CROSS-PLAN P14)

| Function | Contract |
|---|---|
| `sanitise(text: str, cap: int) -> tuple[str, bool]` | strip C0 except `\t` `\n` (`\r` → `\n`), DEL, C1 (U+0080..U+009F), U+061C, U+200E, U+200F, U+202A..U+202E, U+2066..U+2069; truncate to `cap` code points; returns `(text, truncated)` |
| `encode_untrusted(payload: JsonValue) -> str` | `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` with `<`, `>`, `&` → `<`, `>`, `&` |
| `quote_untrusted(payload: JsonValue, source: str) -> str` | `<untrusted_content source="{source}">\n{encoded}\n</untrusted_content>`; `source` must match `^[a-z0-9:_.-]{1,64}$` (trusted values only) |
| `context_block(payload: JsonValue) -> str` | `<context>\n{encoded}\n</context>` (trusted context such as comparables and the clock) |
| `build_user_content(*, source: str, untrusted: JsonValue, context: JsonValue \| None = None) -> str` | `quote_untrusted`, then `context_block` when given |
| `split_user_content(content: str) -> tuple[JsonValue, JsonValue \| None]` | parse helper (FakeChat, tests) |
| `escape_mrkdwn(text: str) -> str` | `&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;` |
| `SECRET_PATTERNS`, `mask_secrets(text: str) -> str` | the security-skill SEC-SECRET regexes → `[REDACTED]` (PLAN-SPEC-06 #18, S05-AC-23) |
| `canonical_url(url: str) -> str` | G1-C7: lowercase scheme and host; drop `:443`/`:80` defaults; drop fragment unless `^row=\d{1,9}$`; remove `utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`; sort remaining `(key, value)` pairs, keep blank values; path case and trailing slash unchanged |
| `offer_id(source, url, price: Decimal, quantity: int) -> str` | sha256 hex of `f"{source}\|{canonical_url(url)}\|{price.quantize(Decimal('0.01'))}\|{quantity}"` |
| `item_ref(source, url) -> str` | first 16 hex of sha256(`f"{source}\|{url}"`) |
| `make_run_id(source, at) -> str`, `parse_run_id(run_id) -> tuple[str, datetime]` | D8 format; the source is the text after `run:` up to the second `:` after it |
| `po_id(offer_id) -> str`, `period_label(dt) -> str` | `DPO-` + 12 hex; `YYYY-MM` (UTC) |
| `canonical_json(obj) -> str`, `sha256_hex(text) -> str` | sorted keys, compact separators, `Decimal` as string |

### A15. Tooling configuration (`pyproject.toml`)

- ruff: `target-version = "py313"`, `line-length = 100`, rules `E,F,I,UP,B,SIM,S,ASYNC,RUF`
  (`S101` allowed in tests); ruff format default.
- mypy: `strict = true` for `src`; plugin `pydantic.mypy`; `ignore_missing_imports` for
  `xgboost.*`, `sklearn.*`, `scipy.*`, `pgvector.*`, `feedparser.*`, `defusedxml.*`, `litellm.*`.
- pytest: `testpaths = ["tests"]`; `addopts = "-ra --strict-markers --import-mode=importlib
  --disable-socket --allow-unix-socket -m 'not live'"`; `asyncio_mode = "auto"`;
  `asyncio_default_fixture_loop_scope = "function"`; markers `integration`, `eval`, `live`; no
  global `filterwarnings = error`.
- import-linter (`root_package = "relay_sourcing"`, `include_external_packages = true`):
  ARCH-01..ARCH-07 and SEC-Q2 as in the python-architecture skill §5, plus "ADR-009 litellm only
  in adapters.litellm_models" (forbidden `litellm` from `domain`, `ports`, `graph`, `ml`,
  `mcp_servers`, `bootstrap`, `cli`, `adapters.fakes`, `adapters.postgres`;
  `allow_indirect_imports = true`), "SEC-SECRET feeds-mcp holds no DB, keys or ops"
  (`mcp_servers.feeds` forbidden `psycopg`, `psycopg_pool`, `pgvector`, `litellm`, `slack_bolt`,
  `slack_sdk`, `relay_sourcing.adapters.postgres`, `relay_sourcing.adapters.litellm_models`,
  `relay_sourcing.adapters.mcp_ops`, `relay_sourcing.mcp_servers.valuation`,
  `relay_sourcing.mcp_servers.ops`), and "ADR-003 valuation-mcp never reaches ops"
  (`mcp_servers.valuation` forbidden `relay_sourcing.mcp_servers.ops`,
  `relay_sourcing.adapters.mcp_ops`, `slack_bolt`, `slack_sdk`). `ignore_imports` needs an ADR.

### A16. `tests/conftest.py` (TEST-01; CROSS-PLAN P12)

- Autouse function fixture, skipped for `live` items: deletes every env var matching `OPENAI_*`,
  `ANTHROPIC_*`, `SLACK_*` (incl. `SLACK_API_URL`), `LANGSMITH_*`, `LANGCHAIN_*`, `OTEL_*`,
  `RELAY_*_API_KEY`, `RELAY_*_TOKEN`, `RELAY_*_SECRET`, `RELAY_*DATABASE_URL`, `RELAY_FACTORY_*`;
  sets `RELAY_MODEL_PROVIDER=fake`, `RELAY_SPECIALIST_PROVIDER=fake`, `RELAY_SLACK_MODE=console`,
  `RELAY_TRACING=off`, `RELAY_TRACE_CONTENT=false`, `RELAY_NOW=2026-12-17T09:00:00.000000Z`,
  `RELAY_SEED=7`, `LITELLM_LOCAL_MODEL_COST_MAP=True`.
- `pytest_collection_modifyitems`: `integration` items get `enable_socket` and
  `allow_hosts(["127.0.0.1", "::1"])`; `live` items get `enable_socket`.
- Fixtures: `now`, `clock`, `settings_factory(cls, **overrides)` (always `_env_file=None`),
  `backing`, `fake_deps` / `fake_policies` (from `bootstrap.common`), `saver` (`InMemorySaver` with
  the A9 serde), `live_worker_settings` (live only: `WorkerSettings(_env_file=".env")`, skip when
  the needed key is absent).
- Postgres (integration): admin URL from `RELAY_IT_PG_URL` (read before the scrub; default
  `postgresql://relay@127.0.0.1:55432/relay`, superuser, can `SET ROLE`); a session check fails
  with "run docker compose up -d --wait"; `pg_db_factory(only: Sequence[str] | None = None)`
  creates a fresh database `relay_it_<uuid>`, applies `migrations/` (or the listed versions),
  runs `setup_checkpointer`, yields its URL and drops it after; `pg_db` = factory with all
  migrations; `pg_pool` and `pg_second_pool` (two independent pools on it); `pg_saver`.

### A17. Compose, Makefile, `.env.example`, README

- `docker-compose.yml`: service `postgres`, image `pgvector/pgvector:1.0.0-pg17@sha256:<digest>`
  (Q3); `ports: ["127.0.0.1:55432:5432"]`; `POSTGRES_USER=relay`, `POSTGRES_DB=relay`,
  `POSTGRES_HOST_AUTH_METHOD=trust` (Q22); healthcheck `pg_isready -U relay -d relay`, interval
  2 s, retries 30; named volume `relay-pg`.
- `Makefile` (BLUEPRINT §10): `check` = `uv sync --locked && uv run ruff check src tests && uv run
  ruff format --check src tests && uv run mypy src && uv run lint-imports && uv run pytest -q -m
  "not integration and not eval and not live"`; `integration` = `docker compose up -d --wait &&
  uv run relay db migrate && uv run pytest -q -m integration`; `e2e` = `docker compose up -d
  --wait && uv run relay db migrate && uv run relay synth && uv run relay train && uv run relay
  demo --approve-all`, then `uv run pytest -q -m integration tests/e2e` only when `tests/e2e/`
  contains tests (Q21).
- `.env.example`: every A2 variable with its default or empty, grouped as A2, no secret values;
  header: the file is never read by agents and `.env` is never committed.
- `README.md`: `uv sync --locked`, `make check`, `relay demo --approve-all`, compose, `relay db
  migrate`, `relay db provision-local`; links to DESIGN.md and docs/BLUEPRINT.md.

### Absorbed change requests (traceability)

| Source | Absorbed (where) |
|---|---|
| SPEC-01 | CR1 `seen` → first run id, `offers.first_run_id` (A7, A9.2); CR2 `SourceConfig` fields (A4.2); CR3 `DroppedOffer` + key, dedup/normalise deps (A4.4, A8.6); CR4 `source_unavailable`, `Usage.refused`, `release_year` (A4); CR5 hashing (A14); CR6 `defusedxml`, stdlib HTML (A1); id formats, categories file, fixture source ids, caps and bounds (A4.1, A10, A2); feeds result types, `fetch_page(source, url)` (A4.3, A7); adversarial FakeChat (A11) |
| SPEC-02 | `Valuation.confidence`, `rag_cited_ids`, `Comparable` (A4.5); `sold_before`/`exclude_ids`, allowance + usage on comparables and classical (A7); stacker store and `v0-equal` (A4.5, A7, A11); X20 and factory settings, `EST_MAX_RATIO=3.0` (A2); fake estimator profiles #29, demo valuation #22 (A11); outage vs rejection (A6) |
| SPEC-03 | `MarginBreakdown`, `RiskReport`, `CriticFlag`, `CriticVerdict`, `Opportunity`, drop extras (A4.4, A4.6); committed spend + fake (A7, A11); critic settings, no `MAX_SPREAD_RATIO` (A2); fee/risk shapes (A4.6) |
| SPEC-04 | `Opportunity.category` top-level and on `opportunities` (A4.6, A9.2); `via`, reserved buyers (A4.7); `OpsClient` without quantity (A7); `mark_run` (A7); approval and HTTP settings (A2); CLI and codes 5/6 (A12); interrupt payload, resume map (A8.7); demo `via=demo` guard (A12, A13.2) |
| SPEC-05 | `Budget`, `Usage.refused`, `Allowance` with `run_id` (#18), `StopReason` (A4); registry ops fields (A4.2); `runs`, `model_usage` (A9.2); `OpsState`, `Alerts`, `Telemetry` (A7); ops settings (A2); CLI and exit 4 (A12); run id (A14); chatty source (A10) |
| SPEC-06 | `LearningStore` (A7); learn models (A4.9); `via=demo` (A4.7); eval/refit/sales CLI (A12); settings (A2); adversarial FakeChat (A11); e2e marker (A15); `realised_sales_hash` (A4.5) |
| PLAN-SPEC-01 | CR-1 (A4.3, A6, A7), CR-2 (A5), CR-3 (A6, A7), CR-4 (A11), CR-5 (A7, A11), CR-6 (A8.6, A13.2; `now` per Q6), CR-7 (P1: guard-built `Allowance`, `Budget` caps), CR-8 (A14), CR-9 (A1), CR-10 (A13.1, Q15), CR-11 (A2, A10), CR-12 (A16, A13.3) |
| PLAN-SPEC-02 | CR-1 (A6), CR-2 (A4.5, A7), CR-3 (A4.5, A7), CR-4 (A11), CR-5 (A2, A3), CR-6 (A8.6 deps + `ValuePolicy`), CR-7 (A13.3 `extra`), CR-8 (A9.2, A9.3), CR-9 (T7), CR-10 (A1 `httpx2`), CR-11 (A15), CR-12 (P1), CR-13 (A8.1), CR-14 (A4.1) |
| PLAN-SPEC-03 | CR-1 (A8.1), CR-2 (A4.6 policies, A8.6), CR-3 (A5), CR-4 (A6, A7), CR-5 (P1: `NodeContext`, `Allowance.after`), CR-6 (A11), CR-7 (A7, A9.2; Q5), CR-8 (A2), CR-9 (A13.2), CR-10 (A13.1), CR-11 (A16), Q5 (A11), Q9 (A2) |
| PLAN-SPEC-04 | OQ-1 (A7), OQ-2 (A4.7), OQ-3 (A3 `ChildSecrets`, Q10, Q11), OQ-4 (A9.2, A9.3), OQ-5 (A9.2), OQ-6 (A13.2), OQ-7 (A12), OQ-8 (A8.3, A8.6), OQ-9 (A11, A16), OQ-10 (A1, `.gitignore`), OQ-13 (A11) |
| PLAN-SPEC-05 | CR-1 (A8.2), CR-2 (A8.6, `bodies` hook, no LangGraph policies), CR-3 (A8.3), CR-4 (A7), CR-5 (A4.8), CR-6 (A13.4), CR-7 (A9.2), CR-8 (A14), CR-9 (A2, A3), CR-10 (A13.1), CR-11 (A10; tighten-only check left to P05), CR-12 (A1), CR-13 (A11), CR-14 (A6), CR-15 (A8.6 `run_config`), CR-16 (A16, A9.1 `only`), OQ-6 (A13.3, Q11), OQ-11 (A10) |
| PLAN-SPEC-06 | #1 (A7, A11 shared backing; `report_rows` + `run_usage`), #3 (A8.6), #4 (A8.4), #5 (A12), #6 (A3 `LearnSettings`), #12 (A16), #18 (A14), #19 (A11) |
| CROSS-PLAN-DECISIONS | P1 (A8.2, A8.6 guard stub; no `from_state`), P2 (A4.6, A8.6), P3 (A6, A7, T6), P4 (A6), P5 (A11; Q15), P6 (A7), P7 (A8), P8 (A3, A9, A13.3), P9 (Q25), P10 (A1), P11 (A1), P12 (A16), P13 (A12), P14 (A14), P15 (accepted) |
