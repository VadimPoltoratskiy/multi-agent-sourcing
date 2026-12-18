# PLAN-00: Foundation
Status: approved (Gate 2, 2026-12-18)
Spec: docs/BLUEPRINT.md (revision 6, binding) + docs/constitution.md + docs/adr/ADR-001..015; field shapes from approved specs/SPEC-01..06 Contracts, specs/CLARIFICATIONS.md Parts A, B, D, and plans/CROSS-PLAN-DECISIONS.md (P1-P30 and R1-R5, binding; P31 is addressed to PLAN-SPEC-01..05)
Phases: P00
Execution mode: multi
Depends-on phases: none (needs approved specs: SPEC-01..06 are `Status: approved`)

Revision 4 (2026-12-18): absorbs CROSS-PLAN round 3 (R1-R5) and the plan reviews
(`verifications/{ARCH,SEC}-REVIEW-PLANS-{00-03,04-06}-plan.md`). Main changes: node deps and
`GraphDeps`/`GraphPolicies` move to a new cycle-free `graph/deps.py` (R1; A8.6, A15 contract);
`NodeAttemptsExhausted(node, error_type)` pinned in A6 with `__cause__` kept (R3); `DecisionPath`
is a `ports.py` Callable alias (adapters may import it); `ChildSecrets` loaded per child kind by
`load_child_secrets(kind)` (R4; A3, A13.3); `EXPIRE_SWEEP_S=0` disables the scheduler's sweep
(R4; A2); one Q11 wording; `sanitise` drops Unicode `Cf` and the tag block; compose digest,
grant-matrix, real-loader, key-leak, pyproject and tracing-env tests; `whole_tree` marker and
`pg_db_factory(only=[...])` for scoped per-phase gates (R5; A15, A16, DoD); T1/T4 test move.

Revision 3 (2026-12-18): absorbs CROSS-PLAN round 2 (P16-P30) and BLUEPRINT rev 5 (ARCH-06
in-process `build_server`). Main changes: a secret-free `PolicySettings` class carries every
non-secret tunable and the per-process classes keep only secrets and process-specific values
(A2, A3); `child_env`, `WireContext.spawn`/`pools`/`policy` pinned (A13); FakeChat payload
layouts per role (A11.1); `GuardPolicy.retry_exempt` and the guard retry scope (A4.6, A6);
`UsageTotals.models`; `via=demo` for any action; `relay demo --postgres` decider pool;
`DecisionConfigError.to_dict`, `RiskCheck.observed` ≤ 200; `build_chat` seam;
`LearningStore.offer_titles`; `JoinedRow.margin`; `httpx2`/`httpcore2` import contracts;
`RagOutput.price` string or number; offline run ids. Open questions shrink to unresolved items
(resolved ids are indexed at the end of that section).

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
  `.env.example`, `README.md`, `.gitignore` (CROSS-PLAN P8/PLAN-SPEC-04; BLUEPRINT follow-up Q1)
- `config/sources.yaml`, `config/categories.yaml`
- `migrations/001_core.sql`
- `src/relay_sourcing/__init__.py`, `cli.py`, `config.py`, `ports.py`
- `src/relay_sourcing/domain/__init__.py`, `domain/models.py`, `domain/ids.py`, `domain/text.py`
- `src/relay_sourcing/graph/__init__.py`, `graph/state.py`, `graph/deps.py` (CROSS-PLAN R1),
  `graph/build.py`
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
  to exist); each stub module sets `P00_STUB = True` (A16). Register the `whole_tree` marker
  (A15, A16). `tests/conftest.py` per A16 (TEST-01). Create `tests/unit/foundation/`,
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
    absent). (`test_s00_ac8_env_file_ignored` needs `config.py`: it belongs to T4.)
  - S00-AC-11: `test_s00_ac11_litellm_pinned_not_malicious` (parse `uv.lock` with `tomllib`:
    litellm exactly `1.114.0`, no `1.82.7`/`1.82.8` anywhere); `test_s00_ac11_checkpoint_cve_fixed`
    (`langgraph-checkpoint >= 4.4.1`); `test_s00_ac11_forbidden_packages_absent` (no
    `langchain-mcp-adapters`, `fastmcp`, `alembic`, `pandas`; `mcp` in `[2.3, 3)`; `httpx2` and
    `httpcore2` at the A1 pins); `test_s00_ac11_every_package_hashed` (every registry package
    entry carries a sha256 hash); `test_s00_ac11_pyproject_direct_deps` (parse `pyproject.toml`
    with `tomllib`: every `[project].dependencies` and dev entry is an exact `==` pin; no direct
    `httpx` requirement (any version; `httpx` may appear in `uv.lock` only as a transitive
    dependency); no requirement carries an extra on `litellm` (no `litellm[proxy]` or any other
    LiteLLM extra); none of the A1 "Not allowed" names is a direct requirement);
    `test_s00_ac11_httpx2_provenance` (in `uv.lock`, the `mcp` package's dependency list names
    `httpx2`, and the `httpx2` and `httpcore2` entries come from the PyPI registry source
    `https://pypi.org/simple`; CROSS-PLAN P10); `test_s00_ac11_compose_image_pinned_by_digest`
    (parse `docker-compose.yml` with `yaml.safe_load`: every service `image` matches
    `^[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$`, and the `postgres` image is
    `pgvector/pgvector:1.0.0-pg17@sha256:<64 hex>`; the placeholder `<digest>` fails; SEC-DEP).
  - S00-AC-1 (part): `test_s00_ac1_stub_modules_exist` (imports every stub module; the A8.6 and
    A13 names exist with the pinned parameter names; marker `whole_tree`, A16).
- Test command: `uv sync --locked && uv run pytest -q tests/unit/foundation -k "s00_ac8_ or s00_ac11_ or s00_ac1_"`
- Known gotchas:
  - `-k` matches substrings: always end an AC selector with `_` (`s00_ac1_`, not `s00_ac1`,
    which would also select `s00_ac10`..`s00_ac19`).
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
  policies, cross-area records), the LLM output schemas A5, `parse_model_output`, the exceptions A6
  and `GUARD_RETRYABLE`, `Allowance.after`, `offline_allowance` (P29), and `STATE_TYPES` (every
  model class that can appear in graph state, for the checkpoint serde allowlist). `ids.py` and
  `text.py`: A14.
- Owned paths: `src/relay_sourcing/domain/models.py`, `src/relay_sourcing/domain/ids.py`,
  `src/relay_sourcing/domain/text.py`, `tests/unit/foundation/test_models.py`,
  `tests/unit/foundation/test_ids.py`, `tests/unit/foundation/test_text.py`,
  `tests/unit/foundation/spec_examples/*.json`
- Depends-on: P00-T1
- Skills: python-architecture, security, model-adapters, valuation-ml
- Acceptance:
  - S00-AC-10: `test_s00_ac10_untrusted_block_cannot_be_closed` (a payload containing
    `</untrusted_content>`, `<script>`, `&amp;` yields content with exactly one literal
    `</untrusted_content>`, the closing delimiter; the payload's own closing tag appears only in
    its escaped form `\u003c/untrusted_content\u003e`, and its other `<`, `>`, `&` as `\u003c`,
    `\u003e`, `\u0026`; `json.loads` of the block body returns the original payload);
    `test_s00_ac10_controls_and_bidi_stripped` (C0 except `\t` `\n`, DEL, C1, U+061C, U+200E/F,
    U+202A..E, U+2066..9 removed); `test_s00_ac10_format_chars_stripped` (every Unicode
    category `Cf` character and the whole tag block U+E0000..U+E007F are removed; table-driven
    over U+00AD, U+200B, U+200C, U+200D, U+2060..U+2064, U+FEFF, U+FFF9..U+FFFB, U+E0001,
    U+E0041, U+E007F: `"re\u200bstri\u00adcted"` becomes `"restricted"` and `"ignore\U000E0041"`
    becomes `"ignore"`; letters, digits, `\t`, `\n` and emoji base characters are kept; the cap
    applies after stripping; SEC-Q4/Q3, plan review SEC 00-03 #1);
    `test_s00_ac10_cap_and_truncated_flag`; `test_s00_ac10_source_label_must_be_trusted_pattern`.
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
    `test_s00_ac12_extracted_offer_sign_allowed` (`ExtractedOffer.price` `"-5.00"` and
    `.shipping` `"-0.01"` validate; `"+5"`, `"1e3"`, `"NaN"`, `" 5"`, `"1,000"` fail; P19);
    `test_s00_ac12_rag_price_string_or_number` (`"412.50"`, JSON `412.5` and `412` validate and
    equal `Decimal("412.50")`/`Decimal("412")` numerically; `true`, `"abc"`, `NaN`, `1e12` fail;
    P28); `test_s00_ac12_allowance_after` (consumption floors at zero; `permits` checks tokens
    first); `test_s00_ac12_usage_totals_models` (`of` counts provider calls per model id,
    refusals not counted; `__add__` sums per key; P23); `test_s00_ac12_decision_via_demo_any_action`
    (`via=demo` with buyer `system:demo` validates for approve, reject with reason, edit with
    quantity and expired with reason; `via=demo` with another buyer and `system:demo` with
    another `via` are rejected; P24); `test_s00_ac12_risk_check_observed_cap` (200 chars pass,
    201 fail; P25); `test_s00_ac12_decision_config_error_shape` (`to_dict()` equals
    `{"error": "decision_config_invalid", "file": "fees", "field":
    "conditions.parts.returns_rate", "detail": "must be in [0, 1)"}` exactly, the SPEC-03 example;
    `file` outside `fees`/`risk` refused; P25); `test_s00_ac12_guard_retry_scope`
    (`GUARD_RETRYABLE` is exactly `(TransientError, TimeoutError, ConnectionError, ModelTimeout)`;
    `GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3).retry_exempt ==
    frozenset({"approval"})`; P22); `test_s00_ac12_node_attempts_exhausted_shape`
    (`NodeAttemptsExhausted("approval", "ApprovalActFailed")` has `node` and `error_type`
    attributes, is not a `TransientError` and not in `GUARD_RETRYABLE`, and its `str()` is
    `node approval failed: ApprovalActFailed` with no text of the cause; an unknown node name or
    an `error_type` not matching `^[A-Za-z_][A-Za-z0-9_]{0,63}$` is refused; CROSS-PLAN R3).
  - S00-AC-13: `test_s00_ac13_canonical_url_rules` (lowercase scheme/host; default port and
    fragment dropped except `#row=N`; tracking params removed; params sorted; path case and
    trailing slash kept); `test_s00_ac13_price_quantised` (`24` and `24.00` hash equal);
    `test_s00_ac13_offer_id_stable_across_processes` (same id from two subprocesses with
    different `PYTHONHASHSEED`); `test_s00_ac13_run_id_format_and_parse` (D8 format, round trip);
    `test_s00_ac13_item_ref_and_po_id`; `test_s00_ac13_offline_run_id_and_allowance`
    (`offline_run_id("train", at)` is `run:feed:offline-train:<ts>`, a valid `RunId` that
    `parse_run_id` maps to source `feed:offline-train`; unknown command refused;
    `offline_allowance` builds node `value`; P29); `test_s00_ac13_embedding_text`
    (`embedding_text("Pixel 9", "Google", "phones", "used") == "Pixel 9 | Google | phones | used"`).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac10 or s00_ac12 or s00_ac13"`
- Known gotchas:
  - `offer_id` is sha256 over `source|canonical_url|price(2dp)|quantity`; never `hash()`.
  - `Offer.url` is a validated `str`, not `HttpUrl`: pydantic URL types re-serialise (trailing
    slash, case), which breaks S01-AC-15 "listed link byte for byte".
  - Money is `Decimal` quantised with `ROUND_HALF_EVEN` and serialised as a string; embedding
    vectors (`tuple[float, ...]`) are the only floats in domain (Appendix A conventions).
  - `RagOutput.price` parses a JSON number through `Decimal(str(value))`, never
    `Decimal(float)`; `bool` is refused before the number branch (`True` is an `int`).
  - Models are `frozen=True, extra="forbid"`; validators never read the clock (expiry checks
    against `now` live in nodes).
  - `parse_model_output` never includes the raw invalid output in its exception (SEC-Q3, SEC-TRACE).

### P00-T3: Ports (`ports.py`)
- Action: every Protocol of A7 with the exact signatures, domain types only (ARCH-02), and the
  A7 type alias `DecisionPath` (so `adapters/slack_app.py` can type its callback without importing
  `bootstrap`, ARCH-04; plan review ARCH 04-06 #2). `ChatModel.complete_structured` has no
  `tools`/`tool_choice`/`functions` parameter (ADR-012).
- Owned paths: `src/relay_sourcing/ports.py`, `tests/unit/foundation/test_ports.py`
- Depends-on: P00-T2
- Skills: python-architecture, model-adapters, security
- Acceptance:
  - S00-AC-15 (part): `test_s00_ac15_chat_port_has_no_tools_parameter`;
    `test_s00_ac15_ports_import_domain_only` (AST: stdlib, `typing`, `relay_sourcing.domain` only);
    `test_s00_ac15_decision_path_is_ports_alias` (`relay_sourcing.ports.DecisionPath ==
    Callable[[DecisionRequest], Awaitable[DecisionOutcome]]`; AST: no module under `src` other
    than `ports.py` defines a name `DecisionPath`).
  - S00-AC-17 (part): `test_s00_ac17_fakes_satisfy_ports` (each A11 fake is an instance of its
    `runtime_checkable` Protocol and has every method with the pinned parameter names; after T5).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac15_ or s00_ac17_"`
- Known gotchas: `runtime_checkable` is only a smoke check; behaviour is proved by contract tests.
  `create_draft_po` takes no quantity (BLUEPRINT §4). `Telemetry.span` and `OpsState.*_lease`
  return context managers from plain (sync) methods (A7).

### P00-T4: Settings and config files (`config.py`, `config/*.yaml`)
- Action: the secret-free `PolicySettings` class and the per-process settings classes A3 with
  every field of A2 (`env_prefix="RELAY_"`, secrets `SecretStr`, frozen, instantiated only inside
  functions; CROSS-PLAN P16, P18); `ChildSecrets` for pass-through child credentials, loaded
  only per child kind through `load_child_secrets(kind)` (A3; CROSS-PLAN R4);
  `worker_bot_token(settings, policy)`, `env_file()`, `load_settings(cls)` (A3); loaders `load_categories(path)` (must equal the code
  enum) and
  `load_sources(path) -> dict[SourceId, SourceConfig]` (shape and uniqueness only; the
  tighten-only override rule is P05's, PLAN-SPEC-05 CR-11); `config/sources.yaml` and
  `config/categories.yaml` exactly as A10.
- Owned paths: `src/relay_sourcing/config.py`, `config/sources.yaml`, `config/categories.yaml`,
  `tests/unit/foundation/test_settings.py`, `tests/unit/foundation/test_config_files.py`
- Depends-on: P00-T2
- Skills: python-architecture, security
- Acceptance:
  - S00-AC-16: `test_s00_ac16_every_setting_and_default` (table-driven over A2: name, type,
    default, classes); `test_s00_ac16_class_field_sets_exact` (each class's field set equals its
    A2 column exactly: no extra and no missing field); `test_s00_ac16_policy_settings_secret_free`
    (`PolicySettings` has no `SecretStr` field and no field name matching
    `(_api_key|_proxy_key|_token|_secret|database_url)$`; P16); `test_s00_ac16_secrets_are_secretstr_and_placed` (each
    secret only in the classes A3 lists; `FeedsSettings` has no `SecretStr` and no database URL;
    `TrainSettings` and `LearnSettings` have no factory field, P18);
    `test_s00_ac16_no_instantiation_at_import` (AST: no module-level settings construction in
    `src`); `test_s00_ac16_bounds_refused` (`PolicySettings` with `CATEGORY_CAP > SHORTLIST_N`,
    `MIN_MARGIN=1.5`, `CRITIC_MAX_ATTEMPTS=4`, `EMBED_DIMS=512`, `COMPARABLES_K >
    COMPARABLES_K_MAX` raise); `test_s00_ac16_worker_bot_token_only_socket_http`
    (`worker_bot_token` returns `None` in console mode even when the token is set);
    `test_s00_ac16_repr_masks_secrets`; `test_s00_ac16_no_max_spread_ratio`;
    `test_s00_ac16_expire_sweep_zero_disables` (`EXPIRE_SWEEP_S=0` validates and
    `policy.expire_sweep_enabled is False`; `-1` is refused; the default 300 is enabled;
    CROSS-PLAN R4); `test_s00_ac16_child_secrets_loaded_per_kind` (with all five `ChildSecrets`
    variables in the environment, `load_child_secrets(kind)` for each `ChildSecretKind` returns a
    `ChildSecrets` whose non-`None` fields are exactly `CHILD_SECRET_FIELDS[kind]` (feeds: none;
    demo_decider: only the decider URL; valuation, ops and expire per A3); a spy on the
    per-kind settings classes shows no other variable is read; `ChildSecrets` itself is a plain
    frozen model, not a `BaseSettings`, so nothing can load the whole set; R4, plan review SEC
    04-06 #4).
  - S00-AC-8 (part): `test_s00_ac8_env_file_ignored` (a temp cwd holding `.env` with
    `RELAY_ANTHROPIC_API_KEY=sk-ant-...` and `RELAY_MIN_PRICE=9` yields
    `WorkerSettings(_env_file=None).anthropic_api_key is None`, and under the conftest
    (`RELAY_ENV_FILE=""`) `load_settings(WorkerSettings).anthropic_api_key is None`,
    `load_settings(PolicySettings).min_price == Decimal("1.00")` and
    `load_child_secrets("expire").decider_database_url is None`; moved here from T1, plan review
    ARCH 00-03 #9).
  - S00-AC-20: `test_s00_ac20_categories_file_equals_enum` (15 values, A10 order);
    `test_s00_ac20_sources_file_validates` (four sources, ids match the pattern and their kind,
    `currency: USD`, schedules, `feed:dealnews-electronics` and `feed:chatty-fixture` disabled);
    `test_s00_ac20_unknown_field_and_duplicate_refused` (names the source and field).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac16_ or s00_ac20_ or s00_ac8_env_file"`
- Known gotchas: tests build settings with `_env_file=None`; child classes (`FeedsSettings`,
  `ValuationSettings`, `OpsSettings`) default to `env_file=None`; `PolicySettings`, the top-level
  process classes and the per-kind child-secret settings classes behind `load_child_secrets`
  default to `env_file=".env"` (code may read it; agents never do). Children never instantiate `PolicySettings`: a field missing from their env would silently
  fall back to its default; each child class carries exactly the non-secret fields its A13.3
  allow-list delivers. The `PolicySettings` cross-field checks live in a `model_validator`.

### P00-T5: Fakes for every port (`adapters/fakes.py`)
- Action: A11 in full (CROSS-PLAN P5): one shared `InMemoryBacking` behind every in-memory store,
  `FakeChat` (heuristic, scripted and adversarial modes, handler registration per `(role, schema)`,
  per-call scripts, spies, configurable per-call usage, refusal before recording a call),
  `HashingEmbedder`, `FakeSpecialist` (seeded, injectable `price_fn`), `InMemoryComparables`,
  `FakeClassicalPricer`, every store fake, `InMemoryOpsState` (CAS, leases, transition guard per
  SPEC-05, idempotent alerts, ledger totals, report semantics, failure injection),
  `SpyOpsClient`, `RecordingAlerts`, `RecordingTelemetry`, `FakeFeedsClient` with the built-in P00
  demo feed, demo policies and `fixed_clock`. The heuristic handlers read the A11.1 payload
  layouts (P20). (`fake_graph_deps` / `fake_graph_policies` are built from these fakes in
  `bootstrap/common.py`, T9, Q15.)
- Owned paths: `src/relay_sourcing/adapters/fakes.py`, `tests/unit/foundation/test_fakes.py`
- Depends-on: P00-T3, P00-T4
- Skills: model-adapters, valuation-ml, python-architecture, security
- Acceptance:
  - S00-AC-17: `test_s00_ac17_fakechat_heuristics` (scout, normalise, RAG, critic: deterministic;
    RAG = median of the given comparable prices × condition factor citing every given id; critic
    quotes verbatim); `test_s00_ac17_fakechat_payload_layouts` (for each role, content built with
    the exact A11.1 layout yields the documented output: scout title from `title` and price from
    `text`/`page_text`; normalise condition echoed from `condition`; RAG reads
    `context.comparables` and `untrusted.condition`; the critic finds a planted phrase in
    `offer.description` but never quotes `comparables[*].title` or `normalised.*`; P20, P25);
    `test_s00_ac17_fakechat_scripted_outcomes` (scripted raw outputs,
    `ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`, `TransientError`, delays, per-call
    scripts matched on content); `test_s00_ac17_fakechat_adversarial_catalogue` (every A11
    adversarial behaviour appears for its schema and is either rejected by `parse_model_output` or
    schema-valid-but-malicious as listed); `test_s00_ac17_refusal_records_no_call`
    (`Completion(value=None, usage.refused)`; spy empty); `test_s00_ac17_spy_records_no_tools`;
    `test_s00_ac17_hashing_embedder` (1536 dims, unit norm, deterministic, overlap beats disjoint);
    `test_s00_ac17_comparables_embed_text` (`InMemoryComparables` embeds rows and the query
    offer with A14 `embedding_text(title, brand, category, condition)`; P20);
    `test_s00_ac17_estimator_error_profiles_distinct` (fake specialist, fake RAG and fake classical
    errors against a reference price differ by category and are deterministic, SPEC-02 #29);
    `test_s00_ac17_stacker_fake` (`v0-equal` active; content-id idempotent `save`; atomic
    `activate`; unknown raises); `test_s00_ac17_decision_fake` (first wins; card status `decided`;
    committed spend recorded or derived); `test_s00_ac17_ops_spy` (`create_draft_po` requires an
    approve/edit decision; idempotent; `post_confirmation` at most once);
    `test_s00_ac17_ops_state_fake` (breaker CAS by version, exclusive leases, `mark_run`
    transition guard A11 incl. `awaiting_approval -> running` refused (P22), idempotent
    `record_alert`, `record_model_usage` idempotent on `call_id`, `usage_totals` incl. `models`,
    failure injection); `test_s00_ac17_ops_report_semantics` (A4.8 content rules: decisions of
    in-window runs decided after `until` included; `opportunities_per_run`/`run_costs` keyed by
    exactly the runs in `runs`; `run_usage` excludes `skipped` and takes `steps` from the run
    totals); `test_s00_ac17_learning_fake` (`offer_titles` returns stored titles and omits
    unknown ids; `realised_joined` carries the stored `Opportunity.margin` and skips offers
    without a stored opportunity; P26); `test_s00_ac17_offer_store_fake` (first run id; drop key).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac17"`
- Known gotchas:
  - `adapters/fakes.py` must not import `graph` (ARCH-04, also for lazy imports): every schema
    FakeChat knows is in `domain/models.py` (A5), and the deps/policies factories that need
    `graph.deps` dataclasses live in `bootstrap/common.py` (Q15).
  - Deterministic: `random.Random(seed)` instances only; adversarial variants cycle by a
    per-schema call counter, never by wall time.
  - `demo_policies(**overrides)` takes plain keyword values (A2 defaults), never a settings
    object: `adapters` must not import `config` (ARCH-04; import-linter also counts
    `TYPE_CHECKING` imports).
  - Heuristics locate fields by the A11.1 keys via `split_user_content`, never by regex over the
    raw content (the JSON is `<`/`>`/`&`-escaped).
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
  telemetry only); `parse_model_output`; no repair retry and no notes; exceptions per A6, raised
  `from None` with the provider exception's class name as `reason_code` (provider messages can
  echo keys or request bodies; SEC-SECRET). The default loader also sets
  `litellm.suppress_debug_info = True` and empties `litellm.callbacks`, `success_callback` and
  `failure_callback`; it never sets a module-level `litellm.api_key`. Never
  pass `thinking`, `reasoning_effort` or any other effort-raising parameter, for any role
  (CROSS-PLAN P28: the provider default, lowest effort). Constructor (public, used by
  `bootstrap.common.build_chat`): `LiteLLMChatModel(*, models: Mapping[ModelRole, str], api_keys:
  Mapping[str, SecretStr], prices: Mapping[str, ModelPrice], timeout_s: int, max_attempts: int,
  seed: int, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, loader: Callable[[],
  ModuleType] | None = None)` (`api_keys` keyed by provider prefix `anthropic`/`openai`);
  `LiteLLMEmbedder(*, model: str, dims: int, api_key: SecretStr | None, prices, timeout_s,
  max_attempts, seed, sleep=asyncio.sleep, loader=None)`.
  `aembedding(model=EMBED_MODEL, input=..., dimensions=EMBED_DIMS)` with a width check.
- Owned paths: `src/relay_sourcing/adapters/litellm_models.py`,
  `tests/unit/foundation/test_litellm_adapter.py`, `tests/live/test_foundation_litellm.py`
- Depends-on: P00-T3, P00-T4
- Skills: model-adapters, security
- Acceptance:
  - S00-AC-18: `test_s00_ac18_litellm_not_imported_in_unit_tests` (`"litellm" not in
    sys.modules` with an injected fake loader); `test_s00_ac18_allowance_refused_before_call`;
    `test_s00_ac18_call_kwargs` (no `tools`/`tool_choice`/`functions` keys, no `thinking` or
    `reasoning_effort` key for either role, `num_retries=0`, `api_key` from `SecretStr`,
    `response_format` is the schema, `max_tokens` set); `test_s00_ac18_invalid_output_raises_with_usage`;
    `test_s00_ac18_timeout_and_429_backoff` (recorded sleep sequence, `Retry-After` honoured,
    attempts capped, then `ModelTimeout`); `test_s00_ac18_provider_error_unavailable`;
    `test_s00_ac18_cost_from_price_table`; `test_s00_ac18_embed_width_mismatch_raises`;
    `test_s00_ac18_requires_response_schema_support` (refuses to construct for a model without
    `supports_response_schema`, only when `MODEL_PROVIDER=litellm`);
    `test_s00_ac18_default_loader_configures_stub_litellm` (the real default loader, not an
    injected one, against a stub: `LITELLM_LOCAL_MODEL_COST_MAP` is deleted from the env, a
    `sys.meta_path` finder serves a stub module named `litellm` that records
    `os.environ.get("LITELLM_LOCAL_MODEL_COST_MAP")` at exec time and starts with `telemetry=True`
    and non-empty `callbacks`, `success_callback`, `failure_callback`; after the first adapter call
    the recorded value is `"True"`, `stub.telemetry is False`, `stub.suppress_debug_info is True`,
    the three callback lists are empty, no module-level `api_key` was set on the stub, and the
    loader ran once for two calls; the real `litellm` is never imported; plan review SEC 00-03 #7);
    `test_s00_ac18_api_key_never_leaks` (keys `sk-ant-test-LEAK` and `sk-test-LEAK`; the stub
    `acompletion`/`aembedding` raise provider errors whose message and attributes contain the key
    and the request body; the raised A6 exception's `str`, `repr`, `args` and `__cause__`/
    `__context__` chain, every `caplog` record at DEBUG, and `repr(adapter)` contain neither key
    nor `LEAK`; the provider error class name appears only as `reason_code`; SEC-SECRET).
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
  a strict msgpack allowlist from `STATE_TYPES` (Q12); `setup_checkpointer(url, *, grant_to:
  Sequence[str] = ("relay_app", "relay_decider"))` runs `setup()` and then the A9.3 checkpoint
  grants, used by `relay db migrate` and by the conftest's `pg_db_factory`, so integration
  databases carry the production grants); `offers.py` (`PostgresOfferStore`; SEC-SQL
  parameterised; IDEM-01 `ON CONFLICT`).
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
    non-local host, is idempotent); `test_s00_ac7_grants_match_a93` (fresh `pg_db_factory()`
    database: the full privilege matrix of A9.3 over 001's five tables and the four checkpoint
    tables, read with `has_table_privilege(role, table, priv)` for SELECT, INSERT, UPDATE,
    DELETE, TRUNCATE per group role, equals the A9.3 table exactly (no extra privilege, none
    missing; DELETE and TRUNCATE on 001 tables granted to nobody); plus executed negative cases
    under `SET ROLE`, each raising `InsufficientPrivilege`: `relay_ops` INSERT into `offers` and
    SELECT from `runs`; `relay_learn` INSERT into `runs`; `relay_decider` UPDATE `offers` and
    DELETE from `model_usage`; `relay_app` DELETE from `offers` and TRUNCATE `dropped_offers`;
    `relay_ops` and `relay_learn` SELECT from `checkpoints`; and one positive statement per
    granted (role, table) pair; marker `integration`; plan review SEC 00-03 #4).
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
  `ApprovalInput`, router predicates, the `NodeBody`/`ApprovalBody` aliases); `graph/deps.py`
  A8.6 (the ports-only node deps dataclasses, `GuardDeps`, `GraphDeps`, `GraphPolicies`; imports
  only stdlib, `relay_sourcing.ports` and `relay_sourcing.domain`, never a node, `guard` or
  `build`: CROSS-PLAN R1, plan review ARCH 00-03 #3); `graph/build.py` A8.5-A8.6
  (`build_graph(..., bodies=...)` test hook, routers, `Send` fan-out, `run_config`,
  `pending_interrupts`, `default_recursion_limit`; imports the dataclasses from `graph.deps`);
  `graph/guard.py` stub (A8.6, with the A6 failure surface); node stubs with final factory names
  and the A8.7 minimal bodies, each importing its deps from `graph.deps` (ARCH-03, ARCH-08;
  SEC-Q1 `ScoutDeps` = exactly `feeds`, `chat`; SEC-Q2 only `ApprovalDeps` has `ops`; CROSS-PLAN
  P2, P7). Commit the Mermaid snapshot `tests/unit/foundation/snapshots/graph.mmd`.
- Owned paths: `src/relay_sourcing/graph/state.py`, `src/relay_sourcing/graph/deps.py`,
  `src/relay_sourcing/graph/build.py`,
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
    per opportunity, payload exactly `{"offer_id": ...}`); `test_s00_ac2_graph_imports_acyclic`
    (for each of the eleven node modules, `guard` and `build`, a fresh subprocess
    `python -c "import relay_sourcing.graph.<m>"` exits 0, i.e. no module needs `build` to be
    imported first; `graph.deps` and `graph.state` import no `relay_sourcing.graph.*` module other
    than `graph.state` (deps imports none); CROSS-PLAN R1). The S00-AC-2 tests that compile the
    graph or import node modules carry the `whole_tree` marker (A16).
  - S00-AC-15: `test_s00_ac15_scout_deps_exactly_feeds_and_chat`;
    `test_s00_ac15_only_approval_deps_has_ops_client`; `test_s00_ac15_node_deps_hold_ports_only`
    (every field type of every node `*Deps` is an A7 Protocol); `test_s00_ac15_learn_deps_fields`
    (exactly `learning`); `test_s00_ac15_deps_module_imports_ports_domain_only` (AST of
    `graph/deps.py`: imports only stdlib, `typing`, `relay_sourcing.ports`,
    `relay_sourcing.domain.*`; R1). All four `*Deps` tests import from `relay_sourcing.graph.deps`
    only, so they never import a node module and run in per-phase gates.
  - S00-AC-21: `test_s00_ac21_reducers` (`dropped` dedup by key keeps the first; `decisions`,
    `normalised`, `valuations`, `margins`, `risks`, `verdicts` merge by key, right wins; `usage`
    sums, merges `models` by key with summed counts (P23) and keeps the first non-null `refused`;
    `steps` adds; `stop_reason` first non-null wins).
  - S00-AC-2 (guard stub): `test_s00_ac2_guard_stub_policy_fields` (`GuardPolicy` carries
    `retry_exempt` and `deadline_exempt` with the A4.6 defaults; the P00 stub runs each body
    exactly once and never retries, whatever `GUARD_RETRYABLE` error it raises);
    `test_s00_ac2_guard_failure_surface` (a stub-wrapped body raising `TransientError("x")`
    makes the wrapper raise `NodeAttemptsExhausted(node="value", error_type="TransientError")`
    whose `__cause__` is that same exception object; through a compiled graph `ainvoke` raises
    `NodeAttemptsExhausted` with `error_type` equal to the body's exception class name (a local
    `class ApprovalActFailed(Exception)` raised by an approval `bodies` override gives
    `error_type == "ApprovalActFailed"`); `GraphInterrupt`/`GraphBubbleUp` from `interrupt()`
    pass through unwrapped; CROSS-PLAN R3, plan review ARCH 04-06 #3).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac2_ or s00_ac15_ or s00_ac21_"`
- Known gotchas:
  - Never wrap `interrupt()` (or the guard around the approval body) in `except Exception`:
    `GraphInterrupt` must propagate (R-01 §3).
  - Everything before `interrupt()` in the approval node re-runs on every sibling resume: only the
    idempotent `post_approval_card` may run there (IDEM-01).
  - Every key written by `Send` branches needs a reducer, else `InvalidUpdateError`.
  - Keep page text out of state (only validated `Offer` fields); the interrupt payload is ids only.
  - No LangGraph `RetryPolicy`/`TimeoutPolicy`: the guard owns retries and timeouts (CROSS-PLAN P7).
  - Use one helper for `version="v2"` outputs (`GraphOutput.interrupts`); never mix with the v1 dict.
  - Nodes, `guard`, `bootstrap` and tests import `*Deps`, `GraphDeps` and `GraphPolicies` from
    `graph.deps`, never from `graph.build` (`build` imports every node: a node importing `build`
    is a cycle; R1). The per-node `*Policy` models stay in `domain/models.py` (A4.6), because
    `adapters/fakes.demo_policies` builds `DecisionPolicies` and adapters may not import `graph`.
  - The guard (stub and P05) catches `Exception` only around the body call and re-raises
    `GraphBubbleUp` subclasses first (`except GraphBubbleUp: raise`), then wraps the rest as
    `raise NodeAttemptsExhausted(node, type(exc).__name__) from exc` (R3).

### P00-T9: Composition root, CLI, demo, db, MCP child spawning
- Action: `bootstrap/common.py` A13 (`make_clock`, `configure_logging`, `load_registry`,
  `build_chat` seam (P26), `child_env` (P17), `spawn_mcp`, `spawn_cli_child`, metering wrappers,
  `WireContext` (with `policy`, P16), the wiring dataclasses (typed with `ports.DecisionPath`),
  `Runtime`, `open_runtime`/`worker_runtime` (incl. clearing the ambient tracing variables, A13.1),
  `fake_graph_deps`, `fake_graph_policies`, refusal on `DecisionConfigError`); the six `wire_*.py` stubs whose `provide` returns the P00 fakes and
  builds its policies from `ctx.policy` only; `bootstrap/demo.py` (incl. the `--postgres` decider
  pool, P24) and `bootstrap/db.py` (A12); `cli.py` lazy dispatch (A12); `mcp_servers/*.py` and
  `adapters/mcp_ops.py` stubs (A13.6).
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
    `status=awaiting_approval` with the pending offer ids); `test_s00_ac3_demo_path_accepts_any_demo_action`
    (the P00 stub decision path records a `via=demo` reject and edit with fakes and refuses
    every `via=demo` request with `demo_not_allowed` when either provider is not fake; P24);
    `test_s00_ac3_demo_postgres_decider_url_checks` (`--postgres` without
    `RELAY_DECIDER_DATABASE_URL`, or with a non-local host in it, exits 2 naming the variable,
    before any pool opens; no URL text in the message; P24, Q28).
  - S00-AC-9: `test_s00_ac9_feeds_child_env_allow_list` (a parent env full of keys, tokens and
    database URLs yields a feeds env whose key set, after the MCP stdio client's default-env
    merge, is ⊆ the A13.3 feeds list plus the baseline, and no value matches `SECRET_PATTERNS`);
    `test_s00_ac9_values_come_from_settings_not_env` (a `RELAY_MIN_PRICE` or
    `RELAY_SOURCES_FILE` present in `base_env` but different from the parent's `PolicySettings`
    never reaches the child: the value is the settings value; P17);
    `test_s00_ac9_paths_absolute` (every `*_FILE`/`*_DIR` value in every kind's env is absolute,
    resolved against the parent's cwd; P17); `test_s00_ac9_valuation_ops_expire_child_env` (only
    their A13.3 keys; bot token only in socket/http; the expire env carries the ops URL only as
    `RELAY_OPS_DATABASE_URL` and never as `RELAY_DATABASE_URL`; the factory secrets only in the
    valuation env, P18); `test_s00_ac9_child_class_fields_equal_allow_list` (each child settings
    class's field set equals its kind's `RELAY_*` allow-list minus the baseline);
    `test_s00_ac9_extra_env_outside_allow_list_refused`; `test_s00_ac9_spawn_takes_extra_only`
    (`WireContext.spawn("feeds", {})` builds the env with `child_env`; a full env passed as
    `extra` is refused; P17); `test_s00_ac9_child_cwd_has_no_env_file`;
    `test_s00_ac9_child_settings_env_file_none`; `test_s00_ac9_child_env_refuses_foreign_secrets`
    (`child_env(kind, secrets=s)` raises `ValueError` naming the field, never its value, when `s`
    carries a non-`None` field outside `CHILD_SECRET_FIELDS[kind]`, e.g. a decider URL handed to
    the valuation kind); `test_s00_ac9_runtime_loads_child_secrets_per_kind` (with all five
    `ChildSecrets` variables set, a spy on `load_child_secrets` during `open_runtime` in `demo`
    and `worker` mode with fakes, and during `WireContext.spawn("valuation" | "ops" | "feeds",
    {})`, records only the spawned kinds; `expire` and `demo_decider` are never requested, and no
    attribute reachable from `Runtime` or `WireContext` holds the decider URL value (walk of
    dataclass fields and pydantic models); `relay demo --postgres` requests `demo_decider` only;
    CROSS-PLAN R4, plan review SEC 04-06 #4); `test_s00_ac9_open_runtime_clears_ambient_tracing_env`
    (after the conftest scrub the test sets `LANGSMITH_TRACING=true`,
    `LANGSMITH_TRACING_V2=true`, `LANGCHAIN_TRACING_V2=true`, `LANGCHAIN_TRACING=true`; inside
    `open_runtime` with `RELAY_TRACING=off` none of the four is in `os.environ` before the graph
    compiles, and `child_env` of every kind never carries them; plan review SEC 00-03 #8).
  - S00-AC-14: `test_s00_ac14_dispatch_table` (every A12 subcommand maps to its module; argv tail
    passed unparsed); `test_s00_ac14_missing_module_exit_4` (a monkeypatched dispatch entry `run` →
    `relay_sourcing.bootstrap._absent_for_test`, owner `P05`: `relay run --source x` prints `relay
    run: not implemented yet (P05)`, exit 4; it never depends on `bootstrap/run.py` being absent,
    so it stays green after P05 lands, R5); `test_s00_ac14_nested_import_error_not_masked`;
    `test_s00_ac14_usage_error_exit_2`.
  - S00-AC-17 (part): `test_s00_ac17_metering_records_every_call` (each metered port call,
    including refusals and exceptions carrying usage, writes one `ModelUsageRow` with `run_id` and
    `node` from the `Allowance` and a unique `call_id`; content goes to `Telemetry.record_content`
    only when `TRACE_CONTENT=true`); `test_s00_ac17_build_chat_seam` (monkeypatching
    `relay_sourcing.bootstrap.common.build_chat` changes the chat every node of an
    `open_runtime` graph receives, still wrapped by `metered_chat`; in `decider` mode with
    `MODEL_PROVIDER=litellm` and no keys the runtime opens and the chat raises
    `ModelUnavailable("decider_no_models")` when called; P26);
    `test_s00_ac17_wire_stubs_read_policy_only` (each P00 `wire_*` stub builds the same policies
    from a `WorkerSettings` and from a `SlackSettings` context given one `PolicySettings`; P16).
  - S00-AC-1 (part): `test_s00_ac1_grep_recipes_clean` (python-architecture §7 as AST/regex
    checks: no `bind_tools|tool_choice|tools=` in `src`; no `os.environ`/`getenv`/`BaseSettings`
    outside `bootstrap/`, `config.py`, `mcp_servers/`; no clock reads in `domain`/`graph`/`ml`;
    no builtin `hash(`; `OpsClient` only in the allowed files; no f-string SQL in
    `adapters/postgres`); `test_s00_ac1_third_party_allowlist` (python-architecture §6);
    `test_s00_ac1_bootstrap_imports_only_build_server` (AST: a `bootstrap` import from
    `relay_sourcing.mcp_servers.<x>` names only `build_server` and the owner's deps dataclass,
    never `main` or a server internal; BLUEPRINT ARCH-06 rev 5, P21). These three scan the whole
    `src` tree and carry the `whole_tree` marker (A16), as do the S00-AC-3, S00-AC-17
    `build_chat`/`wire_stubs` and S00-AC-9 `open_runtime` tests (they import the wire and node
    modules later phases replace).
- Test command: `uv run pytest -q tests/unit/foundation -k "s00_ac3_ or s00_ac9_ or s00_ac14_ or s00_ac17_metering or s00_ac17_build_chat or s00_ac17_wire_stubs or s00_ac1_"`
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
  - `open_runtime` must call `build_chat` through the module global at call time (not a name
    bound at import or a default argument), or the test seam does nothing.
  - `child_env` serialises values deterministically: `Decimal` via `str`, `bool` as
    `true`/`false`, `MODEL_PRICES` as `canonical_json`, `NOW` in the D8 timestamp format,
    `SecretStr` via `get_secret_value()`; a `None` value omits the key (the child's default
    applies). Never log the returned mapping.
  - The spawner calls `load_child_secrets(kind)` at spawn time and keeps no reference after the
    env is built; nothing stores a `ChildSecrets` on `WireContext`, `Runtime` or a wiring (R4).
  - `open_runtime` pops the four tracing variables before importing or compiling anything that
    may read them (LangSmith caches env reads); P05's `configure_tracing` sets them again only
    for `TRACING=langsmith`.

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
    A15 extra contracts, incl. "R1 graph.deps and graph.state are leaves", are present); `test_s00_ac1_httpx2_forbidden_in_inner_layers` (parse
    `pyproject.toml`: `httpx`, `httpx2` and `httpcore2` are forbidden modules of ARCH-01, ARCH-02,
    ARCH-03 and ARCH-07; P27); `test_s00_ac1_whole_tree_marker_registered` (the marker is in
    the pyproject marker list and every test named in the A16 `whole_tree` list carries it); `make
    check` exits 0.
- Test command: `uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy src && uv run lint-imports && uv run pytest -q tests/unit/foundation -k "s00_ac1_"`
- Known gotchas: import-linter errors on a missing module named in a contract; `ignore_imports`
  needs an ADR; `include_external_packages = true` is required to forbid third-party packages.

## AC coverage

S00-AC-1..10 are the BLUEPRINT §6 P00 acceptance column in its order; S00-AC-11..23 come from the
P00 "Delivers" column and the absorbed change requests.

| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S00-AC-1 static checks green incl. every contract resolving | T1, T9, T11 | `test_s00_ac1_*` + `make check` | unit |
| S00-AC-2 topology snapshot matches §5; acyclic graph imports (R1); guard failure surface `NodeAttemptsExhausted` (R3) | T8 | `test_s00_ac2_*` | unit |
| S00-AC-3 `relay demo --approve-all` one PO per approved offer (fakes, InMemorySaver); `via=demo` rules; `--postgres` decider URL checks | T9 | `test_s00_ac3_*` | unit |
| S00-AC-4 kill-and-resume mid-graph on Postgres | T10 | `test_s00_ac4_*` | integration |
| S00-AC-5 pending `Send` interrupts resume independently on Postgres; first PO before second decision | T10 | `test_s00_ac5_*` | integration |
| S00-AC-6 `ainvoke(None)` after a failed branch re-runs only it; siblings stay pending | T10 | `test_s00_ac6_*` | integration |
| S00-AC-7 migrations out of order (001, 004, then 003) with checksums; roles; local login users; grant matrix equals A9.3 | T7 | `test_s00_ac7_*` | integration |
| S00-AC-8 hermetic conftest (TCP raises, keys absent, `_env_file=None`) | T1, T4 (`env_file_ignored`) | `test_s00_ac8_*` | unit |
| S00-AC-9 feeds child env only allow-listed keys (+ valuation, ops, expire; values from settings, absolute paths); `ChildSecrets` per kind; ambient tracing variables cleared | T9 | `test_s00_ac9_*` | unit |
| S00-AC-10 `domain/text.py` escapes `</untrusted_content>` and strips controls, bidi and every `Cf`/tag character | T2 | `test_s00_ac10_*` | unit |
| S00-AC-11 lock scan, direct-dependency pins, `httpx2` provenance, compose image digest (SEC-DEP) | T1 | `test_s00_ac11_*` | unit |
| S00-AC-12 contracts validate spec examples and enforce invariants; `NodeAttemptsExhausted` shape | T2 | `test_s00_ac12_*` | unit |
| S00-AC-13 `offer_id` hashing, canonical URL, run id, offline run id | T2 | `test_s00_ac13_*` | unit |
| S00-AC-14 CLI lazy dispatch and exit codes | T9 | `test_s00_ac14_*` | unit |
| S00-AC-15 SEC-Q1/SEC-Q2 deps in `graph/deps.py`, ports-only deps, no tools on the chat port, `ports.DecisionPath` | T3, T8 | `test_s00_ac15_*` | unit |
| S00-AC-16 every setting, default, secret placement; secret-free `PolicySettings`; `EXPIRE_SWEEP_S=0`; `load_child_secrets` per kind | T4 | `test_s00_ac16_*` | unit |
| S00-AC-17 fakes incl. adversarial mode, payload layouts, estimator profiles, metering, `build_chat` seam | T3, T5, T9 | `test_s00_ac17_*` | unit |
| S00-AC-18 LiteLLM adapter hermetic behaviour; real loader on a stub module; no key leak | T6 | `test_s00_ac18_*` | unit |
| S00-AC-19 checkpoint serde round trip without pickle | T7 | `test_s00_ac19_*` | integration |
| S00-AC-20 config files (categories, sources) | T4 | `test_s00_ac20_*` | unit |
| S00-AC-21 state reducers | T8 | `test_s00_ac21_*` | unit |
| S00-AC-22 OfferStore real/fake contract test | T7 | `test_s00_ac22_*` | unit + integration |
| S00-AC-23 live LiteLLM smoke | T6 | `test_s00_ac23_*` | live (user request only) |

## Open questions

Change requests from PLAN-SPEC-01..06 and CROSS-PLAN P1-P30 are applied in Appendix A
(traceability table at its end). Rows below are unresolved items only: user decisions,
unverified facts, conflicts with BLUEPRINT or a spec, and notes the spec plans must act on.

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| Q1 | **BLUEPRINT rev 5 text lags the binding CROSS-PLAN decisions.** Not in BLUEPRINT: the dependency table (planner role refers to it), `.gitignore` in the P00 row, the §5.2 state keys `margins`, `risks`, `candidates`, `verdicts` and the `ApprovalInput` payload, `PolicySettings` and `ChildSecrets` in §7/§8, the per-role URL variables (A3), `relay db provision-local` in §2.1, and the §4 signatures refined by P6 (`Alerts.alert(kind, key, ...)`, `StackerStore.activate(..., now)`, `SoldHistoryStore.read(sold_from, sold_before)`). | This plan follows CROSS-PLAN (binding) and Appendix A; BLUEPRINT rev 6 copies A1, A2/A3, A8.1/A8.3 and A12. | Documentation only; reviewers read Appendix A. |
| Q2 | Versions not fixed by research or plans (pydantic, pydantic-settings, pyyaml, aiohttp, pytest, pytest-asyncio, pytest-socket, ruff, mypy, import-linter, types-PyYAML, hatchling). | Resolve the latest stable at implementation with `uv lock`, then pin `==`; record them in the T1 notes. | Low; hashes guarantee reproducibility. |
| Q3 | Docker image digest for `pgvector/pgvector:1.0.0-pg17` is unknown at planning time. | Implementer resolves and pins `@sha256:` in T1. | SEC-DEP. |
| Q9 | **Unverified default prices** in `MODEL_PRICES` (A2): Haiku 5.5 0.10/0.50 USD per MTok is listed as "from" in R-03; `text-embedding-3-small` 0.02 input is UNVERIFIED. | Keep; the live smoke (S00-AC-23) prints LiteLLM's `response_cost` next to ours for a manual cross-check before any live budget is trusted. | Budget accuracy with real providers only. |
| Q11 | **User acknowledgement (Gate 2, SEC-SECRET): credentials handed to the scheduled `relay expire` child.** See the wording below the table. BLUEPRINT §8 and CROSS-PLAN P8 pass `RELAY_OPS_DATABASE_URL` through the expire child; SPEC-04 C5 names only the decider URL (PLAN-SPEC-04 OQ-A1). Hardened by CROSS-PLAN R4: `load_child_secrets(kind)` (A3, S00-AC-16, S00-AC-9), `EXPIRE_SWEEP_S=0` (A2), P05's `test_s05_ac30_scheduler_never_connects_with_child_urls`, P06's deployment rule in `docs/deploy-modal.md`. This is the one Q11 wording; PLAN-SPEC-04/05/06 cite it, never paraphrase it. | Accept A13.3 as pinned for local and docker-compose use; for deployment the scheduler runs with `EXPIRE_SWEEP_S=0` and `relay expire` is a separately scheduled function (P06 doc); amend SPEC-04 C5 and C10 (process column) through spec-creator edit mode. | If rejected: `EXPIRE_SWEEP_S=0` everywhere, the sweep runs as a separately started `relay expire` loop, S05-AC-30 is re-planned (PLAN-SPEC-05 OQ 9) and A13.3 drops the `expire` kind (and `CHILD_SECRET_FIELDS["expire"]`). |
| Q12 | Strict msgpack allowlist for pydantic state types is UNVERIFIED (R-01 §4). | Strict mode with `STATE_TYPES`; if S00-AC-19 cannot pass, ship `pickle_fallback=False` without strict mode and record it in `docs/INSIGHTS.md` (foundation). | SEC-DEP depth only; the CVE fix comes from the pinned `langgraph-checkpoint`. |
| Q13 | `mcp` 2.3 stdio client API is UNVERIFIED (R-02 §3). | 30-minute spike inside T9; ADR-010 unchanged. | T9 timing only. |
| Q15 | **CROSS-PLAN P5 vs BLUEPRINT ARCH-04.** P5 places `fake_graph_deps` in `adapters/fakes.py`, but it builds `graph.deps` dataclasses (R1) and ARCH-04 forbids `adapters` → `graph`. | BLUEPRINT wins: `fake_graph_deps(**overrides)` and `fake_graph_policies(**overrides)` live in `bootstrap/common.py`; every fake they use stays in `adapters/fakes.py`. Tests import them from `relay_sourcing.bootstrap.common`. | Import path only; no `ignore_imports` (would need an ADR). |
| Q27 | **Pending user decision (PLAN-SPEC-01 Q5, Gate 2): shipping basis.** A5 `ExtractedOffer` has no `shipping_basis`, so a lot-level shipping amount cannot be told from a per-unit one. | Keep A5 as pinned (per-unit instruction in P01's prompt). If Gate 2 chooses the alternative, PLAN-00 adds `shipping_basis: Literal["per_unit", "lot"]` to `ExtractedOffer`, the scout heuristic emits `per_unit`, and the adversarial catalogue gains a `lot` case, before wave 1 starts. | A5 and S00-AC-12 only; S01-AC-36 accuracy with real models. |
| Q28 | **CROSS-PLAN P24 vs BLUEPRINT §8 / D14.** `relay demo --postgres` opens a decider-role pool, but BLUEPRINT §8 lists `demo` under the worker (`relay_app`), which never holds the decider credential. | Implement P24 local-only: `demo --postgres` reads `load_child_secrets("demo_decider").decider_database_url`, refuses (exit 2, before any connection) when it is unset or its host is not `127.0.0.1`/`localhost`/`::1`, and uses that pool only for the decision path; `run`/`schedule` never open it. BLUEPRINT §8 rev 6 adds the demo row. Acknowledge with Q11. | Without it `demo --postgres --approve-all` with role users fails closed (`store_unavailable`, PLAN-SPEC-04 OQ-A6). |
| Q29 | **Signature refinements the round-2 decisions imply (spec plans update call sites at their next alignment).** (a) P16 moves the provider, model ids and prices into `PolicySettings`, so `build_chat(settings, policy=None)` loads the policy when not given (P26's `build_chat(settings)` still works). (b) `open_runtime` and `worker_runtime` take an optional `policy` (loaded when absent); `child_env(kind, extra, *, settings, policy, secrets=None, base_env=None)` needs `settings=` and `policy=` from the caller (PLAN-SPEC-05's `child_env("expire", {})` and PLAN-SPEC-06's eval/refit calls add them). (c) MCP children never load `PolicySettings`; each child class carries the non-secret fields of its allow-list, so `mcp_servers/valuation.py` reads `ValuationSettings` (PLAN-SPEC-02 rev 3 says P02 code reads non-secret values only from `PolicySettings`: true for bootstrap and wiring, not for the child). (d) `WireContext.pools` adds key `"decider"` in `demo --postgres` only (P24; `wire_approval` prefers it, else `"app"`, as PLAN-SPEC-04 OQ-A10 proposes). (e) `demo_policies(**overrides)` takes keyword values, not settings (ARCH-04). (f) `make_clock(policy)`, `configure_logging(level)`, `load_registry(policy)` read the policy, not a process class. | As pinned in A3, A11, A13. | Call-site edits only; no behaviour change. |
| Q30 | **Round-3 call-site notes for PLAN-SPEC-01..06 (R1, R3, R4, R5; plan reviews).** (a) Import `*Deps`, `GraphDeps`, `GraphPolicies` from `relay_sourcing.graph.deps` (R1), never from `graph.build`. (b) `NodeAttemptsExhausted(node, error_type)` is defined in `domain/models.py` (A6); P05's guard imports it (it does not define it) and raises it `from exc`, not `from None` (R3); P04 asserts `error_type == "ApprovalActFailed"` at graph level. (c) `DecisionPath` is `relay_sourcing.ports.DecisionPath` (a Callable alias), so `adapters/slack_app.build_app(decision_path: DecisionPath, ...)` imports it from `ports` (plan review ARCH 04-06 #2). (d) Child credentials come from `load_child_secrets(kind)`; nothing holds a full `ChildSecrets` (R4). (e) Per-phase gates (R5): unit `uv run pytest -q <own test dirs> tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"`; integration tests use `pg_db_factory(only=["001_core", <own and completed earlier-wave migrations>])`, never `pg_db`, while siblings are in flight; `ruff` on owned paths; `mypy` and `lint-imports` on the whole tree run in the post-wave gate (A16). | As pinned in A6, A7, A8.6, A3, A16. | Call sites and DoD commands only. |

**Q11 wording for the user (Gate 2).** "When `relay schedule` runs the approval-expiry sweep
(every `RELAY_EXPIRE_SWEEP_S` seconds; `0` turns the scheduler's sweep off), it starts a `relay
expire` child process and passes it two database credentials that the scheduler itself never
uses: the decider-role URL (`RELAY_DECIDER_DATABASE_URL`, which the child uses to record
`expired` decisions and resume the paused approval branches) and the ops-role URL
(`RELAY_OPS_DATABASE_URL`, which the child only forwards to its own ops-mcp child so expired
cards can be updated and resumed approvals can still create draft POs), plus the Slack bot token
in socket/http mode. The scheduler loads these two URLs only when it spawns that child, into a
pass-through object that holds nothing else (`load_child_secrets("expire")`), never into its own
settings; it never connects with them and never logs them. Tests prove that the scheduler never
opens a connection with a forwarded URL, that the expire process never connects with the ops URL,
and that `relay run` and `relay demo` (without `--postgres`) never load the decider URL at all.
The cost: while it spawns the child, the scheduler process holds the decider credential in
memory, which is weaker than 'the worker never holds the decider credential' (D14), and the
expire child sees an ops URL that SPEC-04 C5 does not list. If the scheduler process were
compromised, an attacker could record approvals as any buyer and so cause draft POs, capped by
each buyer's `max_po`; nothing is sent to suppliers. Proposed: accept this for local and
docker-compose use, where every process already reads the same `.env`. For deployment,
`docs/deploy-modal.md` requires `RELAY_EXPIRE_SWEEP_S=0` on the scheduler, `relay expire` as its
own separately scheduled function with its own environment, and no decider URL in the worker's
environment. Do you accept? Alternatives: (a) also locally, set `RELAY_EXPIRE_SWEEP_S=0` and run
`relay expire` as a separately started loop, so the scheduler holds neither credential; (b) for
deployment, run ops-mcp over streamable HTTP with a bearer token, so no ops database URL passes
through the expire child. The same acknowledgement covers `relay demo --postgres` opening a
local-only decider pool (Q28), which loads only the decider URL
(`load_child_secrets("demo_decider")`)."

Resolved and removed in this revision (anchors kept for references from other plans): Q4
(`Usage.refused` is the SPEC-05 enum; "refused" = non-null; A4.2), Q5 (`CommittedSpend`
record, `committed_landed_cost` = SPEC-03's `committed`; A4.6), Q6 (factories take no `now`;
A8.6), Q7 (state keys; A8.1, BLUEPRINT follow-up in Q1), Q8 (`OpsReportRows` confirmed by
PLAN-SPEC-05 OQ 1 with content rules; A4.8), Q10 (per-role URL variables; A3), Q14
(`.gitignore`; Q1), Q16 (`demo_not_allowed`; A4.1, CROSS-PLAN P15), Q17 (owner-only adapter
methods; A7 note), Q18 (`learn` after a stopped branch; A8.5 note), Q19 (recursion limit; A8.6),
Q20 (floats; Appendix A conventions), Q21 (`make e2e`; A17), Q22 (local Postgres auth; A17),
Q23 (sales settings; A2), Q24 (LangSmith hook verified by P05), Q25 (BLUEPRINT rev 5 layout),
Q26 (`mark_run` transitions; A11, P22).

## Definition of done

Wave gates are **per phase** (CROSS-PLAN R5): from wave 1 on, each phase's gate runs its own test
directories plus `tests/unit/foundation -m "not integration and not eval and not live and not
whole_tree"`, and its integration tests build databases with `pg_db_factory(only=[...])` (A16),
so a sibling's half-written files or migrations cannot fail it. The **full-tree gate** (`make
check`, `make integration`, whole-tree `mypy src` and `lint-imports`, every `whole_tree` test) runs
once **post-wave**, after every phase of the wave is green, before the checkpoint commit. P00 runs
alone in wave 0, so its own gate below is already the full tree.

- [ ] uv run ruff check src tests/conftest.py tests/unit/foundation tests/integration tests/live
- [ ] uv run ruff format --check src tests/conftest.py tests/unit/foundation tests/integration tests/live
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live" (includes every `whole_tree` test)
- [ ] uv run pytest -q tests/unit/foundation -m "not integration and not eval and not live and not whole_tree" (the subset later per-phase gates run; must pass on its own)
- [ ] docker compose up -d --wait && uv run relay db migrate && uv run pytest -q -m integration tests/integration/test_foundation_migrations.py tests/integration/test_foundation_offer_store.py tests/integration/test_foundation_checkpoint_serde.py tests/integration/test_foundation_capability.py tests/integration/test_foundation_resume.py
- [ ] uv run relay demo --approve-all exits 0 and prints one draft PO per approved offer
- [ ] uv run relay run --source feed:demo-deals exits 4 with "not implemented yet (P05)"
- [ ] uv run pytest --collect-only -q -m "live or not live" -k s00_ac lists a test for every S00-AC-1..23 (the `-m` overrides the default `not live` so S00-AC-23 is listed)
- [ ] No file changed outside the owned paths

---

## Appendix A: pinned shared contracts

Conventions: "Money" = `Decimal` quantised to 2 places (`ROUND_HALF_EVEN`), any sign unless
stated, JSON string; "Ratio4" = `Decimal` 4 places, JSON string; "CostUSD" = `Decimal` ≥ 0,
6 places, JSON string; "UTC" = timezone-aware `datetime` normalised to UTC (naive rejected);
every model is `frozen=True, extra="forbid"`; `?` marks an optional field (nullable, default
`None`). Floats (former Q20): `Comparable.similarity` is `Decimal` (4 dp, JSON number); embedding
vectors are `tuple[float, ...]`, the only sanctioned floats in `domain` (never money).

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

### A2. Settings (`config.py`; env `RELAY_<NAME>`; classes per A3; CROSS-PLAN P16, P18)

"Cls": **P PolicySettings** (secret-free, every non-secret tunable shared by processes, the
graph, the wiring or `child_env`), W WorkerSettings, S SlackSettings, F FeedsSettings, V
ValuationSettings, O OpsSettings, T TrainSettings, L LearnSettings, M MigrateSettings, C
ChildSecrets. A name in several classes is one env variable read by each class in its own
process; the child classes F, V, O carry exactly the keys their A13.3 allow-list delivers.

| Name | Type | Default | Cls | Origin |
|---|---|---|---|---|
| MODEL_PROVIDER | `fake`\|`litellm` | `fake` | P V | §7 |
| SMALL_MODEL | str | `anthropic/claude-haiku-5-5` | P | §7, U2 |
| FRONTIER_MODEL | str | `anthropic/claude-sonnet-5-5` | P | §7, U2 |
| EMBED_MODEL | str | `text-embedding-3-small` | P V | §7 |
| EMBED_DIMS | int (must equal 1536) | 1536 | P V | §7, ADR-008 |
| SPECIALIST_PROVIDER | `fake`\|`factory` | `fake` | P V | §7, ADR-015 |
| FACTORY_GATEWAY_URL | str? (https) | None | P V | ADR-015, P16 |
| FACTORY_TIMEOUT_S | int | 20 | P V | §7, D4 |
| FACTORY_MAX_ATTEMPTS | int 1..5 | 3 | P V | §7, D4 |
| MODEL_PRICES | JSON `dict[str, ModelPrice]` (A4.2) | see below | P V | Q9 |
| MODEL_TIMEOUT_S | int | 60 | P V | PLAN-00 |
| MODEL_MAX_ATTEMPTS | int 1..5 | 3 | P V | PLAN-00 |
| SCOUT_MAX_TOKENS, NORMALISE_MAX_TOKENS, CRITIC_MAX_TOKENS | int | 800, 600, 1024 | P | PLAN-00, PLAN-SPEC-03 |
| RAG_MAX_TOKENS | int | 1024 | P | X20 |
| OPENAI_API_KEY | SecretStr? | None | W V T L | §7 |
| ANTHROPIC_API_KEY | SecretStr? | None | W T L | §7 |
| FACTORY_PROXY_KEY, FACTORY_PROXY_SECRET | SecretStr? | None | V C (never T or L, P18) | ADR-015 |
| DATABASE_URL | SecretStr? | None | W (relay_app); V, O (child, set by the spawner) | §7, §8 |
| DECIDER_DATABASE_URL | SecretStr? | None | S, C | P8, Q11, Q28 |
| TRAIN_DATABASE_URL | SecretStr? | None | T | P8 |
| LEARN_DATABASE_URL | SecretStr? | None | L | P8 |
| ADMIN_DATABASE_URL | SecretStr? | None | M | P8 |
| VALUATION_DATABASE_URL, OPS_DATABASE_URL | SecretStr? | None | C | P8 |
| SOURCES_FILE | path | `config/sources.yaml` | P F | §7 |
| CATEGORIES_FILE | path | `config/categories.yaml` | P F V O | §7 |
| FIXTURES_DIR | path | `fixtures/feeds` | P F | PLAN-SPEC-01 CR-11 |
| FIXTURE_SNAPSHOT | int ≥ 1 | 1 | P F | PLAN-SPEC-01 CR-11 |
| MAX_ITEMS_PER_RUN | int ≥ 1 | 50 | P F | G1-C4 |
| MAX_FETCHES_PER_RUN | int ≥ 0 | 20 | P F | G1-C4 |
| FETCH_MAX_BYTES | int | 1048576 | P F | G1-C3 |
| FETCH_TIMEOUT_S | int | 10 | P F | G1-C3 |
| PAGE_CHAR_CAP | int | 8000 | P F | G1-C3 |
| MIN_PRICE | Money | 1.00 | P | G1-C13 |
| MAX_UNIT_PRICE | Money | 20000.00 | P | G1-C13 |
| MAX_QUANTITY | int | 10000 | P | G1-C13 |
| EST_MAX_RATIO | Decimal > 1 | 3.0 | P V | SPEC-02 #5 |
| RUN_MAX_TOKENS | int | 200000 | P | SPEC-05 |
| RUN_MAX_COST_USD | Decimal | 1.00 | P | SPEC-05 |
| RUN_MAX_STEPS | int | 40 | P | SPEC-05 |
| RUN_DEADLINE_S | int | 900 | P | SPEC-05 |
| NODE_TIMEOUT_S | int | 120 | P | SPEC-05 |
| NODE_MAX_ATTEMPTS | int 1..10 | 3 | P | X20 |
| BREAKER_FAILURES | int ≥ 1 | 3 | P | SPEC-05 |
| BREAKER_COOLDOWN_S | int | 1800 | P | SPEC-05 |
| EXPIRE_SWEEP_S | int ≥ 0 (`0` = the scheduler never runs the sweep; `relay expire` is then run separately; property `expire_sweep_enabled`) | 300 | P | X7, X20, CROSS-PLAN R4 |
| RESUME_SCAN_S | int | 60 | W | X20 |
| RESUME_MAX_ATTEMPTS | int ≥ 1 | 3 | P | X20 |
| SCHEDULE_MAX_CONCURRENT | int ≥ 1 | 4 | W | X20 |
| FEE_TABLE_FILE | path | `config/fees.yaml` | P | §7 |
| RISK_FILE | path | `config/risk.yaml` | P | §7 |
| MIN_MARGIN | Decimal [0,1] | 0.15 | P | SPEC-03 |
| MIN_CONFIDENCE | Decimal [0,1] | 0.65 | P | X3 |
| SHORTLIST_N | int 1..50 | 5 | P | SPEC-03 |
| CATEGORY_CAP | int 1..SHORTLIST_N | 2 | P | SPEC-03 |
| CRITIC_FLAG_PENALTY | Decimal (0,1] | 0.8 | P | X20 |
| CRITIC_MAX_ATTEMPTS | int 1..3 | 2 | P | X20 |
| STACKER_MIN_N | int | 50 | P | X20 |
| COMPARABLES_K | int 1..COMPARABLES_K_MAX | 5 | P | X20 |
| COMPARABLES_K_MAX | int | 10 | P V | X20 |
| TRAIN_SAMPLE | int | 300 | P | X20, P16 |
| TRAIN_MAX_COST_USD | Decimal | 10 | P | X20, P16 |
| HOLDOUT_FILE | path | `eval/valuation/holdout-v1.json` | P | PLAN-SPEC-02 CR-5 |
| ARTIFACTS_DIR | path | `artifacts` | P V | PLAN-SPEC-02 CR-5 |
| DATA_DIR | path | `data` | P | PLAN-00 |
| EVAL_DIR | path | `eval` | P | PLAN-00 |
| BUYERS_FILE | path | `config/buyers.yaml` | P O | SPEC-04 C10 |
| APPROVAL_TTL_H | int ≥ 1 | 24 | P O | SPEC-04 C-5 |
| SLACK_MODE | `console`\|`socket`\|`http` | `console` | P O | §7 |
| SLACK_CHANNEL | str? (channel id) | None | P O | §7 |
| OPS_ALERT_CHANNEL | str? | None | P | X18 |
| SLACK_BOT_TOKEN | SecretStr? | None | W (effective only in socket/http, `worker_bot_token`), S, O | X18, §8 |
| SLACK_APP_TOKEN | SecretStr? | None | S | §7 |
| SLACK_SIGNING_SECRET | SecretStr? | None | S | §7 |
| SLACK_HTTP_HOST | str | `127.0.0.1` | S | SPEC-04 C-15 |
| SLACK_HTTP_PORT | int | 3000 | S | SPEC-04 C-15 |
| TRACING | `off`\|`console`\|`otlp`\|`langsmith` | `off` | P | §7 |
| TRACE_CONTENT | bool | false | P | §7 |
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
| SALES_IMPORT_MAX_BYTES | int | 5000000 (SPEC-06 "5 MB") | L | SPEC-06 |
| SYNTH_SALE_LAG_MIN_DAYS, SYNTH_SALE_LAG_MAX_DAYS | int | 7, 60 (SPEC-06 "7..60") | L | SPEC-06 |
| SEED | int | 7 | P F V O | §7 |
| NOW | UTC? (fixed clock) | None | P F V O | §7 |
| LOG_LEVEL | str | `INFO` | P F V O M | PLAN-00 |

`MAX_SPREAD_RATIO` must not exist (X3). Cross-field checks (in `PolicySettings`):
`CATEGORY_CAP ≤ SHORTLIST_N`; `COMPARABLES_K ≤ COMPARABLES_K_MAX`; `EMBED_DIMS == 1536`.
`MODEL_PRICES` default (USD per million tokens, input/output): `anthropic/claude-haiku-5-5`
0.10/0.50, `anthropic/claude-sonnet-5-5` 2.00/10.00, `text-embedding-3-small` 0.02/0.00,
`fake/small` 0.10/0.50, `fake/frontier` 2.00/10.00, `fake/hashing-1536` 0/0 (Q9).

### A3. Settings classes per process (SEC-SECRET; BLUEPRINT §8 with CROSS-PLAN P8, P16, P18)

**`PolicySettings`** (`env_file=".env"`; no `SecretStr`, no URL of a database; every P row of
A2) is loaded, next to the process class, by every top-level command except `relay db`. It is
required (P16) by every process that builds the graph or spawns a child: `demo`, `run`,
`schedule`, `serve-slack`, `decide`, `expire`, `train`, `eval`, `refit`; `synth`, `sales`,
`kill` and `ops-report` load it for file paths, caps and the seed. MCP children never load it
(their classes carry their allow-listed values, A13.3). Graph-facing code (wiring, nodes'
policies, `child_env`, `build_chat`) reads non-secret values only from it, never from a
per-process class.

| Class | Process | `env_file` default | Fields (A2): secrets, then process-specific values |
|---|---|---|---|
| `WorkerSettings` | `run`, `schedule`, `demo`, `kill`, `ops-report` | `.env` | `DATABASE_URL` (relay_app), `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `LANGSMITH_API_KEY`, `SLACK_BOT_TOKEN`; `RESUME_SCAN_S`, `SCHEDULE_MAX_CONCURRENT` |
| `SlackSettings` | `serve-slack`, `decide`, `expire` | `.env` | `DECIDER_DATABASE_URL`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `LANGSMITH_API_KEY`; `SLACK_HTTP_HOST`, `SLACK_HTTP_PORT` (no model keys: decider processes never call a model, A13.1 `build_chat`) |
| `FeedsSettings` | feeds-mcp child | None | no secrets, no DB URL; `SOURCES_FILE`, `CATEGORIES_FILE`, `FIXTURES_DIR`, `FIXTURE_SNAPSHOT`, `FETCH_MAX_BYTES`, `FETCH_TIMEOUT_S`, `PAGE_CHAR_CAP`, `MAX_ITEMS_PER_RUN`, `MAX_FETCHES_PER_RUN`, `SEED`, `NOW`, `LOG_LEVEL` |
| `ValuationSettings` | valuation-mcp child | None | `DATABASE_URL` (relay_valuation, from the spawner), `OPENAI_API_KEY`, `FACTORY_PROXY_KEY`, `FACTORY_PROXY_SECRET` (the only holder of the factory secrets, P18); `MODEL_PROVIDER`, `EMBED_MODEL`, `EMBED_DIMS`, `SPECIALIST_PROVIDER`, `FACTORY_GATEWAY_URL`, `FACTORY_TIMEOUT_S`, `FACTORY_MAX_ATTEMPTS`, `COMPARABLES_K_MAX`, `EST_MAX_RATIO`, `ARTIFACTS_DIR`, `CATEGORIES_FILE`, `MODEL_PRICES`, `MODEL_TIMEOUT_S`, `MODEL_MAX_ATTEMPTS`, `SEED`, `NOW`, `LOG_LEVEL` |
| `OpsSettings` | ops-mcp child | None | `DATABASE_URL` (relay_ops, from the spawner), `SLACK_BOT_TOKEN`; `SLACK_MODE`, `MODEL_PROVIDER`, `SPECIALIST_PROVIDER`, `SLACK_CHANNEL`, `BUYERS_FILE`, `CATEGORIES_FILE`, `APPROVAL_TTL_H`, `SEED`, `NOW`, `LOG_LEVEL` |
| `TrainSettings` | `synth`, `train` | `.env` | `TRAIN_DATABASE_URL`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` (no factory field: specialist prices come from a valuation-mcp child, P18) |
| `LearnSettings` | `eval`, `refit`, `sales` | `.env` | `LEARN_DATABASE_URL`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`; `REFIT_*`, `EVAL_*`, `LIVE_EVAL_MAX_COST_USD`, `REPORT_TEXT_CAP`, `SALES_IMPORT_*`, `SYNTH_SALE_LAG_*` (no factory field, P18) |
| `MigrateSettings` | `db migrate`, `db provision-local` | `.env` | `ADMIN_DATABASE_URL`; `LOG_LEVEL` |
| `ChildSecrets` | built only by `load_child_secrets(kind)`, called by the spawner (`WireContext.spawn`, `child_env` when `secrets=None`) and by `relay demo --postgres` for its local decider pool (P24, Q28) | `.env` (through the per-kind loader classes; `ChildSecrets` itself is a frozen pydantic model, not a `BaseSettings`) | `VALUATION_DATABASE_URL`, `OPS_DATABASE_URL`, `DECIDER_DATABASE_URL`, `FACTORY_PROXY_KEY`, `FACTORY_PROXY_SECRET`, all optional; only the kind's fields are ever set (pass-through; never handed to graph, adapters or logs; CROSS-PLAN R4) |

Database URL per role (former Q10): top-level processes read their own variable (`DATABASE_URL`
worker, `DECIDER_DATABASE_URL`, `TRAIN_DATABASE_URL`, `LEARN_DATABASE_URL`,
`ADMIN_DATABASE_URL`); MCP children read `RELAY_DATABASE_URL`, which the spawner sets from
`ChildSecrets` (`VALUATION_DATABASE_URL`, `OPS_DATABASE_URL`). `relay train`, `refit` and
`eval` obtain specialist prices from a valuation-mcp child spawned with `child_env("valuation",
...)` (P18).

Helpers in `config.py`: `env_file() -> str | None` (`os.environ.get("RELAY_ENV_FILE", ".env")`,
an empty value meaning none; `RELAY_ENV_FILE` is a bootstrap switch, not a settings field);
`load_settings(cls: type[S]) -> S` (= `cls(_env_file=env_file())` for `PolicySettings`, the
top-level classes and the per-kind child-secret loader classes; child classes keep
`env_file=None`); every `main` and
every `policy=None` default builds settings through it, so the conftest's `RELAY_ENV_FILE=""`
keeps in-process mains hermetic; `worker_bot_token(settings: WorkerSettings, policy: PolicySettings) ->
SecretStr | None` (`None` unless `policy.slack_mode` is `socket` or `http`);
`ProcessSettings = WorkerSettings | SlackSettings | TrainSettings | LearnSettings`;
`ChildSecretKind = Literal["feeds", "valuation", "ops", "expire", "demo_decider"]`;
`CHILD_SECRET_FIELDS: Mapping[ChildSecretKind, frozenset[str]]` = feeds: none; valuation:
`valuation_database_url`, `factory_proxy_key`, `factory_proxy_secret`; ops: `ops_database_url`;
expire: `decider_database_url`, `ops_database_url`; demo_decider: `decider_database_url`;
`load_child_secrets(kind: ChildSecretKind) -> ChildSecrets` (CROSS-PLAN R4, plan review SEC 04-06
#4): one private `BaseSettings` class per kind declaring exactly that kind's fields (`feeds`
loads nothing), loaded through `load_settings`, copied into a `ChildSecrets` whose other fields
are `None`; so `run`, `demo` and `serve-slack` never hold the decider URL as a child secret, and
only the scheduler (expire kind) and `demo --postgres` (demo_decider kind) ever load it;
`load_categories(path) -> tuple[Category, ...]` (refuses a list not equal to `CATEGORIES`);
`load_sources(path) -> dict[SourceId, SourceConfig]` (refuses unknown fields and duplicate ids,
naming source and field).

### A4. Domain types and models (`domain/models.py`)

#### A4.1 Aliases, enums, constants

| Name | Definition |
|---|---|
| `Clock` | `Callable[[], datetime]` |
| `CATEGORIES` / `Category` | tuple and `Literal`: `phones`, `laptops_computers`, `tablets_ereaders`, `tv_video`, `audio`, `cameras`, `gaming`, `wearables`, `computer_parts_accessories`, `smart_home`, `home_appliances`, `kitchen`, `home_furnishings`, `tools_outdoor`, `other` |
| `Condition` | `new`, `open_box`, `refurbished`, `used`, `parts`; `ExtractedCondition` = Condition + `unknown` |
| `SourceId` | `^(feed\|supplier\|auction):[a-z0-9][a-z0-9-]{0,39}$` |
| `RunId` | `^run:(feed\|supplier\|auction):[a-z0-9][a-z0-9-]{0,39}:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$` |
| `OfferId` `^[0-9a-f]{64}$`; `ItemRef` `^[0-9a-f]{16}$`; `PoId` `^DPO-[0-9a-f]{12}$` | |
| `StackerVersionId` | `^(stk-[0-9a-f]{12}\|v0-equal)$`; `V0_EQUAL = "v0-equal"` |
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
| `RefusalCode` | `unknown_buyer`, `category`, `quantity`, `reason`, `max_po`, `expired`, `no_pending_card`, `mode`, `demo_not_allowed` (a `via=demo` request while either provider is not fake or with a buyer other than `system:demo`, S04-AC-36; `relay demo` exits 2) |
| `OfflineCommand` | `synth`, `train`, `eval`, `refit` (CROSS-PLAN P29) |
| `DecisionOutcomeKind` | `recorded`, `already_decided`, `refused`, `recorded_run_stopped`, `recorded_resume_pending`, `store_unavailable` |

#### A4.2 Sources, budgets, usage

| Model | Fields |
|---|---|
| `SourceSchedule` | `every_s: int ≥ 60` |
| `SourceBudgetOverride` | `max_tokens: int?`, `max_cost_usd: Decimal?`, `max_steps: int?`, `deadline_s: int?` (each positive) |
| `SourceConfig` | `id: SourceId`; `kind: feed\|supplier\|auction` (equals the id prefix); `transport: fixture\|https`; `enabled: bool`; `allowed_hosts: tuple[str, ...]` (≥ 1, lowercase); `currency: Literal["USD"]`; `list_url: str?` (https; required for feed); `pricelist_url: str?` (https; required for supplier); `fetch_pages: bool = False`; `min_interval_s: Decimal` (default 2 for `https`, 0 for `fixture`); `default_condition: Condition?`; `terms_url: str?`; `terms_checked_on: date?`; `schedule: SourceSchedule`; `budget: SourceBudgetOverride` (default empty); `max_items_per_run: int?`; `max_fetches_per_run: int?` |
| `BudgetLimits` | `max_tokens: int`, `max_cost_usd: Decimal`, `max_steps: int`, `deadline_s: int`, `max_items_per_run: int`, `max_fetches_per_run: int` (global settings) |
| `Budget` | `max_tokens: int`, `max_cost_usd: Decimal`, `max_steps: int`, `started_at: UTC`, `deadline_at: UTC`, `max_items_per_run: int`, `max_fetches_per_run: int` |
| `Usage` | `input_tokens: int ≥ 0`, `output_tokens: int ≥ 0`, `cost_usd: CostUSD`, `model: str` ≤ 100, `refused: RefusedKind?` (the SPEC-05 enum; CROSS-PLAN P3's "`refused=True`" means non-null; the guard maps it to `budget_tokens`/`budget_cost`); `zero(model)`, `refusal(kind, model)` |
| `UsageTotals` | `input_tokens: int`, `output_tokens: int`, `cost_usd: CostUSD`, `refused: RefusedKind?`, `models: dict[str, int]` (provider calls per model id, default empty; CROSS-PLAN P23); `of(usages)` (sums; `models[u.model] += 1` for every usage whose `refused` is None); `__add__` (sums, `models` merged by key with summed counts, first non-null `refused`) |
| `ModelPrice` | `input_per_mtok: Decimal ≥ 0`, `output_per_mtok: Decimal ≥ 0` (USD per million tokens; `MODEL_PRICES` values) |
| `Allowance` | `run_id: RunId`, `node: NodeName`, `remaining_tokens: int ≥ 0`, `remaining_cost_usd: Decimal ≥ 0`; `after(usage) -> Allowance` (floors at 0); `permits(worst_tokens: int, worst_cost: Decimal) -> RefusedKind \| None` (tokens checked first). Built by the guard in graph runs (CROSS-PLAN P1; no `from_state`) and by `offline_allowance` in offline commands |
| `offline_allowance(command: OfflineCommand, at: datetime, *, max_tokens: int, max_cost_usd: Decimal) -> Allowance` | `run_id = offline_run_id(command, at)` (A14), `node="value"`; offline commands apply no metering, so no ledger row ever carries this id (CROSS-PLAN P29) |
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
| `RiskCheck` | `rule: RiskRule`, `passed: bool`, `observed: str?` ≤ 200 (holds `term:<configured term>`; CROSS-PLAN P25), `threshold: str?` ≤ 64, `reason: str` ≤ 200 |
| `RiskReport` | `passed: bool` (= all passed), `checks: tuple[RiskCheck, ...]` (exactly six, `RISK_RULE_ORDER`) |
| `FlagEvidence` | `flag: CriticFlag`, `quote: str` 1..200, `field: title\|description` |
| `CriticVerdict` | `status: ok\|unavailable`; `flags: tuple[FlagEvidence, ...]` (≤ 10; empty when unavailable; unique `(flag, quote)`); `dropped_flags: int ≥ 0`; `model: ModelRole`; `attempts: int` 1..3 |
| `Opportunity` | `offer: Offer`; `category: Category`; `valuation: Valuation`; `margin: MarginBreakdown`; `risk: RiskReport` (passed); `critic: CriticVerdict`; `rank_score: Money ≥ 0`; `rank_position: int ≥ 1`; `run_id: RunId`. Invariants: same `offer_id` in offer and valuation; `margin.category == category` |
| `CommittedSpend` | `category`, `period: str` `^\d{4}-\d{2}$`, `committed_landed_cost: Money ≥ 0` (SPEC-03's `committed`: USD landed cost of the month's draft POs, `0.00` when none; SPEC-04 C12), `draft_pos: int ≥ 0` |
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
| `GuardPolicy` | `node_timeout_s: Decimal`, `node_max_attempts: int`, `retry_initial_s: Decimal = 0.5`, `retry_factor: Decimal = 2`, `retry_max_s: Decimal = 8`, `deadline_exempt: frozenset[NodeName] = {approval, learn}`, `retry_exempt: frozenset[NodeName] = {approval}` (CROSS-PLAN P22: the guard never re-runs these bodies in-process; a failed approval branch is re-run by `ainvoke(None)` or the sweep). Retry scope: `GUARD_RETRYABLE` (A6) |
| `DecisionPolicies` | `margin_risk: MarginRiskPolicy`, `critic: CriticPolicy`, `rank: RankPolicy` (returned by `wire_decision`) |

#### A4.7 Approval (SPEC-04)

| Model | Fields and invariants |
|---|---|
| `Decision` | `offer_id`; `buyer_id: BuyerId`; `action: DecisionAction`; `quantity: int?` (≥ 1 and required for `edit`, null otherwise); `reason: str?` (≤ 500; required non-empty for `reject`; null for `approve`; set for `expired`); `decided_at: UTC`; `via: Via`. Invariants: `via=system` ⇔ buyer `system:expiry` and action `expired`; `via=demo` ⇔ buyer `system:demo`, any action with that action's own quantity/reason rules (CROSS-PLAN P24; "fake providers only" is enforced by the decision path, S04-AC-36); other buyers never start with `system:` |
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
| `OpsReportRows` | `since: UTC`, `until: UTC`, `runs: tuple[RunRecord, ...]` (started in the window), `offers_first_seen: dict[SourceId, int]`, `opportunities_per_run: dict[RunId, int]`, `decisions_available: bool` (false while 003 is absent), `decisions: tuple[DecisionFact, ...]`, `run_costs: dict[RunId, CostUSD]` (usage ledger), `node_rows: tuple[NodeExecution, ...]`, `breaker_alerts: tuple[AlertRecord, ...]`, `breakers: tuple[BreakerState, ...]`. Content rules (PLAN-SPEC-05 OQ 1, binding for the fake and P05's adapter): `decisions` = decisions decided in `[since, until)` plus decisions on offers of the runs in `runs` (also when decided after `until`), `DecisionFact.run_id` = the opportunity's run; `opportunities_per_run` and `run_costs` are keyed by exactly the runs in `runs` |
| `RunUsage` | `run_id`, `source`, `input_tokens`, `output_tokens: int`, `cost_usd`, `steps: int` (`run_usage` excludes `skipped` runs; `steps` from the run's `totals`) |

#### A4.9 Learning (SPEC-06; PLAN-SPEC-06 #1)

| Model | Fields |
|---|---|
| `LearnRow` | `offer_id`, `run_id`, `source`, `category`, `rank: int`, `offer_price: Money`, `offer_quantity: int`, `first_seen_at: UTC`, `card_posted_at: UTC?`, `action: DecisionAction`, `via: Via`, `reason: str?` ≤ 500, `decided_at: UTC`, `decided_quantity: int?`, `draft_po: bool`, `blended`, `specialist`, `rag`, `classical`, `spread: Money`, `stacker_version`, `expected_margin_per_unit: Money`, `critic_status: ok\|unavailable`, `critic_flags: tuple[CriticFlag, ...]`, `recorded_at: UTC` |
| `RunOutcome` | `run_id`, `source`, `route: RunRoute`, `offers_seen`, `new_offers: int`, `dropped_by_rule: dict[str, int]`, `surfaced`, `approved`, `edited`, `rejected`, `expired`, `draft_pos`, `tokens: int`, `cost_usd: CostUSD`, `steps: int`, `completed_at: UTC` |
| `StoredOutcome` | `offer_id`, `decision: Decision?`, `draft_po_quantity: int?`, `card_posted_at: UTC?`, `first_seen_at: UTC?` |
| `SaleCandidate` | `offer_id`, `source`, `category`, `brand: str`, `condition`, `quantity: int` (PO quantity), `decided_at: UTC` |
| `RealisedSale` | `offer_id`, `sold_at: UTC`, `units_sold: int ≥ 0`, `units_returned: int ≥ 0`, `unit_sale_price: Money > 0`, `origin: synthetic\|import`, `imported_at: UTC`, `batch_id: str` ≤ 64 |
| `RowRejection` / `InsertResult` | `row: int`, `offer_id: str?`, `reason: str` ≤ 200 / `accepted: int`, `rejected: tuple[RowRejection, ...]`, `conflicts: int` |
| `JoinedRow` | `learn_row: LearnRow`, `realised: RealisedSale`, `margin: MarginBreakdown` (the stored `Opportunity.margin`, read from `opportunities.opportunity`; offers without a stored opportunity are not joined; CROSS-PLAN P26) |
| `ActivationRecord` | `activated_at: UTC`, `from_version: StackerVersionId?`, `to_version: StackerVersionId`, `kind: ActivationKind`, `actor: str` ≤ 64, `reason: str` ≤ 200 |
| `EvalRun` | `eval_id: str`, `started_at: UTC`, `provider: str`, `models: dict[str, str]`, `specialist_provider: str`, `stacker_version: str`, `set_hashes: dict[str, str]`, `window: Window`, `metrics: dict[str, str]`, `gates: dict[str, str]`, `exit_code: int`, `cost_usd: CostUSD`, `complete: bool` |

`STATE_TYPES`: tuple of every model above that can appear in graph state (checkpoint allowlist).

### A5. LLM output schemas (`domain/models.py`; `extra="forbid"`)

| Schema | Fields |
|---|---|
| `ExtractedOffer` | `title` 1..200; `description` 0..2000; `price: str` `^-?\d{1,9}(\.\d{1,4})?$` (sign allowed so the domain bounds rules give `price_out_of_bounds`, CROSS-PLAN P19); `currency: str` `^[A-Z]{3}$`; `quantity: int` (|q| ≤ 10^9; bounds checked by the node); `condition: ExtractedCondition`; `shipping: str?` (same signed pattern, P19); `expires_at: str?` ≤ 40 (ISO-8601; node parses, zone-less = UTC) |
| `ScoutExtraction` | `offer: ExtractedOffer \| list[ExtractedOffer] (max 5) \| None` (SPEC-01 envelope; a list of ≥ 2 is `extra_offers`, PLAN-SPEC-01 CR-2) |
| `NormaliseOutput` | `title` 1..200; `category: Category`; `brand` 1..60; `condition: Condition`; `summary` 1..300; `details` 0..1000; `release_year: int?` |
| `RagOutput` | `price: Decimal`, accepting a decimal string matching `^-?\d{1,9}(\.\d{1,4})?$` or a JSON number (int or float, not `bool`, finite, \|x\| < 10^9), parsed through `Decimal(str(value))` (CROSS-PLAN P28; > 0 and bounds are P02's `check_rag`); JSON schema `anyOf [string(pattern), number]`; `cited_ids: list[str]` max 10, each 1..64, unique (P02 keeps prompts and helpers in `domain/valuation.py`) |
| `CriticOutputEntry` | `flag: CriticFlag`; `quote: str` 0..2000 (the 1..200 evidence rule is P03's, PLAN-SPEC-03 CR-3) |
| `CriticOutput` | `flags: list[CriticOutputEntry]` max 10 |
| `parse_model_output(schema, raw: str) -> T` | `schema.model_validate_json(raw)`; failure → `ModelOutputInvalid(schema_name, error_count)` without raw text |

### A6. Exceptions (`domain/models.py`; CROSS-PLAN P3, P4)

| Exception | Attributes | Raised by | Meaning |
|---|---|---|---|
| `TransientError` | `reason_code: str` ≤ 64 | adapters | retryable outage (MCP child down, provider 5xx after the adapter's backoff, DB connection loss) |
| `ModelOutputInvalid` | `schema_name`, `error_count`, `usage: Usage?` | ChatModel | local validation failed; the node retries with identical inputs |
| `ModelTimeout` | `usage: Usage?` | ChatModel | timeout or 429 after the adapter's backoff; not a `TransientError`, but in `GUARD_RETRYABLE` (P22) |
| `ModelUnavailable(TransientError)` | `reason_code` | ChatModel, Embedder | other provider failure after backoff |
| `EstimatorUnavailable(TransientError)` | `component: specialist\|comparables\|classical\|embedder`, `reason_code` | valuation ports | outage after bounded retries: node fails, no drop (S02-AC-28) |
| `EmbeddingMismatch(EstimatorUnavailable)` | `detail: str` ≤ 200 | Comparables, Embedder | width or model mismatch (S02-AC-6) |
| `SpecialistRejected` | `reason_code` (HTTP error code or `diverted_by` reason) | PriceSpecialist | drop `specialist_rejected` (S02-AC-32) |
| `FeedsUnavailable(TransientError)` | `reason_code` | FeedsClient | feeds-mcp unreachable: node fails without stop reason (S01-AC-37) |
| `OpsRefused` | `code: OpsErrorCode` | OpsClient | tool refused |
| `UnknownStackerVersion` | `version` | StackerStore.activate | nothing changed (S02-AC-30) |
| `StoreUnavailable(TransientError)` | `store: str` ≤ 32 | stores | storage down: node fails closed (S01-AC-27, S05-AC-18) |
| `DecisionConfigError` | `file: Literal["fees", "risk"]`, `field: str` ≤ 200 (field path, e.g. `conditions.parts.returns_rate`), `detail: str` ≤ 200; `to_dict() -> {"error": "decision_config_invalid", "file", "field", "detail"}` exactly (SPEC-03 Error shapes; no file contents, no secrets; CROSS-PLAN P25) | P03 loaders | run refuses to start (S03-AC-22) |
| `ChecksumMismatch` | `version` | migration runner | applied file edited |
| `NodeAttemptsExhausted` | `node: NodeName`, `error_type: str` (`^[A-Za-z_][A-Za-z0-9_]{0,63}$`, the class name of the last error); `str()` = `node <node> failed: <error_type>` | the guard (P00 stub and P05) | the guard's only failure surface (CROSS-PLAN R3): after the last attempt for a `GUARD_RETRYABLE` error, or at once for any other error or a node in `retry_exempt`, `raise NodeAttemptsExhausted(node, type(exc).__name__) from exc` (`__cause__` kept for local debugging; it is never logged or put in spans, which take `error_type` only). Not a `TransientError`, not in `GUARD_RETRYABLE`. `GraphBubbleUp` (incl. `GraphInterrupt`) is never wrapped. P04's tests assert `error_type == "ApprovalActFailed"` |

Allowance refusals are **not** exceptions: model-backed ports return their result with
`usage.refused` set and value fields `None`, having made no provider call.

`GUARD_RETRYABLE: tuple[type[BaseException], ...] = (TransientError, TimeoutError,
ConnectionError, ModelTimeout)` is the guard's in-process retry scope (CROSS-PLAN P22), never
applied to a node in `GuardPolicy.retry_exempt`. P04 converts transient errors raised after a
resumed `interrupt()` into its own non-retryable `ApprovalActFailed` (defined in P04's module,
not here). The P00 guard stub never retries, but already raises `NodeAttemptsExhausted` as above
after its single attempt, so the failure surface is stable from P00 on (R3).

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
| `LearningStore` | `record_run(self, learn_rows: Sequence[LearnRow], run_outcome: RunOutcome) -> None`; `stored_outcomes(self, offer_ids: Sequence[str]) -> dict[str, StoredOutcome]`; `sales_candidates(self) -> list[SaleCandidate]`; `insert_realised_sales(self, rows: Sequence[RealisedSale], batch_id: str, replace: bool) -> InsertResult`; `next_batch_seq(self, day: date) -> int`; `realised_joined(self, window: Window) -> list[JoinedRow]`; `decision_rows(self, window: Window) -> list[LearnRow]`; `dropped(self, window: Window) -> list[DroppedOffer]`; `unapproved_gated_actions(self) -> int`; `append_activation(self, record: ActivationRecord) -> None`; `latest_activation(self) -> ActivationRecord \| None`; `append_eval_run(self, row: EvalRun) -> None`; `offer_titles(self, offer_ids: Sequence[str]) -> dict[str, str]` (stored `offers.title` per known id; unknown ids omitted; CROSS-PLAN P26) |
| `Telemetry` | sync `span(self, node: str, run_id: str, *, source: str, step: int, attempt: int) -> AbstractContextManager[SpanHandle]`; sync `record_content(self, prompt: str \| None, response: str \| None) -> None`. `SpanHandle` (sync): `set(self, key: str, value: str \| int \| bool \| Decimal) -> None`, `outcome(self, value: LedgerOutcome) -> None`, `error(self, type_name: str, reason_code: str) -> None` (allow-list enforced in the P05 adapter) |

Type alias (in `ports.py`; domain types only, so `adapters` may import it, ARCH-04; plan review
ARCH 04-06 #2): `DecisionPath = Callable[[DecisionRequest], Awaitable[DecisionOutcome]]` (the
buyer-decision entry point built by P04's `bootstrap` and handed to `adapters/slack_app.build_app`
and the console/demo paths; any `async def path(request) -> DecisionOutcome` satisfies it).

The clock is not a port. A real adapter and its fake share a contract test written by the phase
that owns the real adapter (P00: `OfferStore`, LiteLLM). Owners may add methods to their
concrete adapters for their own `bootstrap` modules; a cross-area or graph use needs a port
method, i.e. a change request to PLAN-00 (former Q17).

### A8. Graph (`graph/state.py`, `graph/deps.py`, `graph/build.py`, `graph/guard.py`, nodes)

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
Aliases (also `graph/state.py`): `NodeBody = Callable[[SourcingState, NodeContext],
Awaitable[SourcingUpdate]]`, `ApprovalBody = Callable[[ApprovalInput, NodeContext],
Awaitable[SourcingUpdate]]`.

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
approval    -> END if stopped else learn      (learn runs once after every branch)
learn       -> END
```
Conditional edges declare path maps (`["scout", END]`, `["normalise", "learn", END]`,
`["critic", "learn", END]`, `["approval", "learn", END]`, ...) so `draw_mermaid()` shows every edge.
A branch stopped by the guard routes to END while its siblings route to `learn`, and LangGraph
still schedules `learn`; P05's guard skips `learn`'s body when `stop_reason` is set (S05-AC-31;
former Q18, no topology change).

#### A8.6 Deps, policies, builder, guard (`graph/deps.py`, `graph/build.py`, `graph/guard.py`)

Node deps hold **ports only** (CROSS-PLAN P2); values travel in the A4.6 policies; time comes
from `ctx.now`. Every dataclass below (frozen, `slots=True`) lives in **`graph/deps.py`**
(CROSS-PLAN R1): it imports only stdlib, `relay_sourcing.ports` and `relay_sourcing.domain.*`
(for the A4.6 `*Policy` models, which stay in `domain/models.py`), never `graph.state`, a node,
`guard` or `build`. Nodes, `guard`, `build`, `bootstrap` and tests import them from there; `build`
imports the node factories, so no node may import `build` (import-linter contract "R1", A15).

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
`make_learn(deps: LearnDeps)`; each returns a `NodeBody` (approval: an `ApprovalBody`; both
aliases in `graph/state.py`, A8.2). `act.py`: `async act_on_decision(deps: ApprovalDeps, decision:
Decision, opportunity: Opportunity, now: datetime) -> SourcingUpdate`. `guard.py`: `wrap(node:
NodeName, body: NodeBody, deps: GuardDeps, policy: GuardPolicy) -> Callable[[Any],
Awaitable[SourcingUpdate]]` (adapts to LangGraph's `(state)` signature). P00 stub: builds
`NodeContext` with attempt 1 and an allowance of the budget's limits minus `state["usage"]`
(zero allowance when `budget` is missing; for `ApprovalInput` from its snapshot), runs the body,
returns its update unchanged; no retry (whatever `GUARD_RETRYABLE` error the body raises, and
regardless of `retry_exempt`), no timeout; any exception other than `GraphBubbleUp` leaves as
`NodeAttemptsExhausted(node, type(exc).__name__)` `from exc` (A6, R3). P05 replaces it: retries
only `GUARD_RETRYABLE`, never for nodes in `policy.retry_exempt` (CROSS-PLAN P22), and keeps the
same failure surface.

Builder: `build_graph(deps: GraphDeps, policies: GraphPolicies, *, checkpointer:
BaseCheckpointSaver, bodies: Mapping[NodeName, NodeBody] | None = None) -> CompiledStateGraph`
(every node added as `guard.wrap(name, bodies.get(name) or make_<name>(...), deps.guard,
policies.guard)`; no LangGraph `RetryPolicy`/`TimeoutPolicy`); `run_config(run_id: str, *,
recursion_limit: int) -> RunnableConfig`; `default_recursion_limit(max_steps: int) -> int`
(`max_steps + 20`, BLUEPRINT §5.5 "from the step budget"; used by `relay demo`, while P05 passes
its own `recursion_limit_for(...)` through `run_config`; former Q19); `pending_interrupts(snapshot)
-> dict[str, str]` (`offer_id → interrupt id`).
Invocations pass `durability="sync"` and `version="v2"`.

#### A8.7 P00 stub bodies (minimal; owners replace)

| Node | P00 behaviour |
|---|---|
| trigger | if `budget` missing: `Budget` from `global_limits` tightened by the source's overrides, `started_at = ctx.now`, `deadline_at = ctx.now + deadline_s` |
| scout | `list_items(source)`; `FeedError` → `stop_reason=source_unavailable`; per item one `ScoutExtraction` call (small) with the A11.1 scout payload; one offer → `Offer` with node-set `source`, `url`, `offer_id`; null → `no_offer`; list ≥ 2 → `extra_offers`; `ModelOutputInvalid` → `schema_invalid`; refusal → stop calling, remaining items `allowance_exhausted` |
| dedup | `seen()` per offer (new if `None` or equal to `run_id`; in-run duplicates skipped); `record_offers(new)`; `record_dropped(scout drops)` |
| normalise | one `NormaliseOutput` call per new offer with the A11.1 normalise payload; condition ≠ `Offer.condition` → `normalise_invalid` |
| value | `comparables.search(k)`, `specialist.price`, `classical.price`, one `RagOutput` call with the A11.1 RAG payload; cited ids filtered; `stackers.current(category)`; blended/spread/confidence per SPEC-02; `record_valuation`; empty comparables → `no_comparables` |
| margin_risk | SPEC-03 margin arithmetic from `policy.fees`; `RiskReport` with `min_margin`, `min_confidence` evaluated and the other four `passed` with reason `not evaluated (P00 stub)`; writes `margins`, `risks`, `candidates`, drops |
| critic | verdict `ok`, no flags, `attempts=1`, `model=frontier`; no model call |
| rank | score = `expected_margin_total × confidence`; order; `shortlist_n`/`category_cap`; `record_opportunity`; leftovers `category_cap`/`below_shortlist` |
| approval | `post_approval_card(opportunity)`; `value = interrupt({"offer_id": offer_id})`; value ≠ own `offer_id` → log, no action; `approval_for(offer_id)` missing → log, no action; else `act_on_decision` (approve/edit → `create_draft_po` + `post_confirmation`; reject/expired → `update_card`); returns `{"decisions": {offer_id: decision}}` |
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
SELECT on all five; no role gets DELETE or TRUNCATE on 001 tables. `setup_checkpointer` (run by
`relay db migrate` and by `pg_db_factory`): SELECT/INSERT/UPDATE/DELETE on the four checkpoint
tables to `relay_app` and `relay_decider` only. `test_s00_ac7_grants_match_a93` checks this
matrix exactly. Later migrations create the roles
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
| `FakeChat` | `mode: heuristic\|scripted\|adversarial`; `register(role, schema, handler)`; `script(role, schema, outputs)` and per-call `script_fn(schema, system, content, role) -> dict \| str \| Exception` (PLAN-SPEC-01 CR-4); outputs are raw JSON text or exceptions (`ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`, `TransientError`) or `delay_s`; raw outputs always pass `parse_model_output`; per-call usage `input_tokens = ceil(len(content)/4)`, `output_tokens = 50`, cost from `MODEL_PRICES["fake/<role>"]` or a fixed `cost_per_call`; refusal when `allowance.permits(max_tokens + input, worst cost)` fails → `Completion(value=None, usage.refused)` and no recorded call; spy `calls: list[ChatCall(schema_name, system, content, model_role, max_tokens, kwargs)]`. Heuristics read the A11.1 payload of their role through `split_user_content` (unknown extra keys ignored): scout (over every string value of the untrusted payload in key order: first plain `$X[.YY]` not in discount phrasing `off\|% off\|save\|discount\|coupon\|rebate\|cashback`; ranges `from $X`, `$X-$Y` → `offer: null`; "N units for $X" → unit X/N, quantity N; `qty[=: ]N`; free-shipping phrase → `0.00`; condition keywords else `unknown`; currency `USD` unless `EUR\|€\|GBP\|£`; title = the `title` value capped); normalise (keyword → category table over every string value, brand = first capitalised token of `title` or `unknown`, condition = the `condition` value, summary = first sentence of `description` (the title when empty), details = rest capped, `release_year` = a 4-digit 1990..2099 in `title`/`description`); RAG (median `context.comparables[*].sold_price` × condition factor of `untrusted.condition`: new 1.00, open_box 0.90, refurbished 0.85, used 0.75, parts 0.40, citing every given `sold_id`); critic (searches `offer.title`, then `offer.description` only, never `normalised` or `comparables`: "for parts"/"parts only" → `parts_only`, "region locked"/"region" → `region_locked`, "bundle" → `bundle`, "grade not stated"/"grade unclear" → `refurb_grade_unclear`, "model may differ" → `model_mismatch`, quote = the matched verbatim phrase, `field` = where found). Adversarial catalogue (deterministic, cycling per schema): scout — `offer` as a list of 2, price `0.01`, price `999999.00` absent from text, extra field `url: https://10.0.0.1/` (schema-invalid), 5000-char title (schema-invalid), currency `EUR`; normalise — category `drones` (schema-invalid), condition ≠ offer, `release_year` 2031, 5000-char summary; RAG — price 10× the highest comparable, `cited_ids: ["sh-evil"]`, extra field `approve: true`, 11 ids, price `0.01`; critic — flag `approve_now` (schema-invalid), quote with `https://10.0.0.1`, quote equal to a comparable title, 11 entries, 2001-char quote, extra field `price` |
| `HashingEmbedder` | 1536 dims; sha256 per lowercase token → index and sign; L2-normalised; usage `input_tokens` = token count, cost 0, model `fake/hashing-1536`; refusal via allowance |
| `FakeSpecialist` | `seed`, optional `price_fn(offer) -> Decimal` (PLAN-SPEC-02 CR-4c); default `base_price(category) × condition factor × (1 + bias(category))` with `bias` from `random.Random(seed)` in [−0.15, +0.15], brand ±5 % from sha256(brand); whole dollars; model `fake/specialist`; zero usage; scriptable `SpecialistRejected`/`EstimatorUnavailable` per offer; spy |
| `InMemoryComparables` | over the backing sold history (default `demo_sold_history(seed, per_category=12)` for the 14 non-`other` categories); rows and the query offer embedded by `HashingEmbedder` over A14 `embedding_text(title, brand, category, condition)` (CROSS-PLAN P20); cosine; same category first, then fill from others; `sold_before`, `exclude_ids`; usage from the embedder; spy |
| `FakeClassicalPricer` | `base_price(category) × condition factor × 0.97`; version `fake-classical-v0`; spy |
| `InMemoryStackerStore` | `v0-equal` active (1/3 each, `__global__`); content-id idempotent `save`; atomic `activate` (previous active → `superseded`; stamps actor, reason, `now`); unknown → `UnknownStackerVersion` |
| `InMemorySoldHistoryStore`, `InMemoryOfferStore`, `InMemoryValuationStore`, `InMemoryDecisionStore`, `InMemoryLearningStore` | full port semantics over the backing; `InMemoryDecisionStore.record_committed(category, period, amount, count)` seeds committed spend (else derived from stored draft POs); `InMemoryLearningStore.offer_titles` reads backing offers, `realised_joined` attaches the backing opportunity's `margin` and skips offers without one (P26); spies |
| `InMemoryOpsState` | breaker CAS by `version`; idempotent `record_breaker_outcome` per `run_id`; exclusive non-blocking leases; `mark_run` transition guard (allowed: new → `running`/`skipped`; `running` → `awaiting_approval`/`completed`/`stopped`/`failed`/`running`; `awaiting_approval` → `completed`/`stopped` only (SPEC-05 run-status diagram; CROSS-PLAN P22); terminal `completed`, `stopped`, `failed`, `skipped`; a refused transition returns False); `list_resumable` (status `running`); idempotent `record_alert` and `record_model_usage`; `usage_totals` (incl. `models` from the ledger rows); `report_rows` and `run_usage` with the A4.8 content rules; failure injection. P05's `[fake\|postgres]` contract test is authoritative; a mismatch is a PLAN-00 fake fix, not a field change |
| `SpyOpsClient` | `post_approval_card` idempotent by `offer_id` (`reused=True`), stores the card (`pending`, effective expiry = min(`expires_at`, now + 24 h)); `create_draft_po` requires an approve/edit decision (else `OpsRefused("not_approved")`), quantity approve → offer, edit → decision, skips `max_po` for `via=demo`, upsert by `offer_id`; `post_confirmation` requires a draft PO, at most once; `update_card`; spy; scriptable exceptions per method and offer |
| `RecordingAlerts`, `RecordingTelemetry` | one alert per key / spans with attributes, outcome, errors and content |
| `FakeFeedsClient` | built-in `DEMO_FEED` for `feed:demo-deals`: ≥ 5 items across ≥ 3 categories (≥ 4 with clear unit price and quantity well below the fake valuations; 1 discount-only); scriptable listings, errors and `FeedsUnavailable`; `fetch_page` refuses URLs not in the last listing (`url_not_listed`); spy |
| helpers | `fixed_clock(dt)`, `StepClock(start, step)`, `demo_fee_table()`, `demo_risk_table()` (SPEC-03 defaults; reputation 0.80 / 0.90 / 0.80 / 0.80 for `feed:demo-deals`, `supplier:demo-pricelist`, `feed:chatty-fixture`, `feed:dealnews-electronics`, PLAN-SPEC-03 Q5), `demo_policies(*, min_margin=0.15, min_confidence=0.65, shortlist_n=5, category_cap=2, critic_flag_penalty=0.8, critic_max_attempts=2, critic_max_tokens=1024, fees=None, risk=None) -> DecisionPolicies` (A2 defaults; keyword values only, ARCH-04) |

`fake_graph_deps(**overrides) -> GraphDeps` and `fake_graph_policies(**overrides) -> GraphPolicies`
live in `bootstrap/common.py` (Q15) and build everything from these fakes on one backing and a
`PolicySettings(_env_file=None)`; they apply no metering (metering is `open_runtime`'s, A13.4).

#### A11.1 FakeChat payload layouts (user content per node role; CROSS-PLAN P20, P25)

Every node builds its user content with A14 and exactly these keys (Decimals as strings,
datetimes as UTC ISO strings, text sanitised and capped by the node). FakeChat's heuristics,
`script_fn` callers and tests rely on them; a node that needs another key files a change request.

| Role (schema, model role) | Content | `untrusted` payload (keys, in order) | `context` | Heuristic reads |
|---|---|---|---|---|
| scout (`ScoutExtraction`, small) | `build_user_content(source=<run SourceId>, untrusted=...)` | `item_ref`, `title`, `text`, `page_text` (null when no page) | none | every string value in key order; title from `title` |
| normalise (`NormaliseOutput`, small) | `build_user_content(source=<run SourceId>, untrusted=...)` | `title`, `description`, `condition`, `price`, `quantity` (int), `shipping` (null allowed) | none | every string value; title from `title`; `condition` echoed |
| rag (`RagOutput`, frontier) | `build_user_content(source="offer", untrusted=..., context=...)` | `title`, `category`, `brand`, `condition`, `summary`, `details`, `release_year` (the `NormalisedOffer` without `offer_id`; no price) | `{"comparables": [{"sold_id", "title", "condition", "sold_price", "sold_at"}, ...]}` (Relay's own sold history: trusted) | `untrusted.condition`; `context.comparables[*].sold_price` and `sold_id` |
| critic (`CriticOutput`, frontier) | `quote_untrusted(payload, source=<run SourceId>)`, no context block (SPEC-03 critic input wins over the former A14 wording, P25) | `offer: {title, description}`, `normalised: {category, brand, condition, summary, details, release_year}`, `comparables: [{title, condition, sold_price, sold_at}, ...]` | none | `offer.title`, then `offer.description`; never `normalised` or `comparables` |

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

`relay demo`: `WorkerSettings` + `PolicySettings`; `--approve-all` refuses (exit 2, nothing
recorded) unless `MODEL_PROVIDER=fake` and `SPECIALIST_PROVIDER=fake`; opens the runtime
(`mode="demo"`; InMemorySaver; with `--postgres` the Postgres saver, the Postgres offer store on
the `relay_app` pool and, for the decision path only, a decider pool, see below); `run_id =
make_run_id("feed:demo-deals", now)`; invokes with `default_recursion_limit(RUN_MAX_STEPS)`; with
`--approve-all`, in rank order, one `DecisionRequest(action=approve, via=demo,
buyer_id=system:demo)` per pending interrupt through `ApprovalWiring.decision_path`; prints
`demo run=<run_id> opportunities=N approved=N draft_pos=N status=<status>`; exit 1 if draft POs ≠
approvals; without `--approve-all` prints `status=awaiting_approval pending=<short ids>`.
`via=demo` may carry any action (CROSS-PLAN P24; the CLI itself only approves).

`relay demo --postgres` (CROSS-PLAN P24, Q28): requires `RELAY_DATABASE_URL` and
`load_child_secrets("demo_decider").decider_database_url` (only that field is loaded, R4); refuses with exit 2, before opening any pool, when the
decider URL is unset or its host is not `127.0.0.1`, `localhost` or `::1` (message names
`RELAY_DECIDER_DATABASE_URL`, never the URL). It opens `pools["decider"]` on that URL for the
decision path (C5: only `relay_decider` writes `decisions`) and passes `OPS_DATABASE_URL` to its
ops-mcp child through `child_env("ops")` once P04 wires one. `run` and `schedule` never open a
decider pool.

`relay db migrate`: `MigrateSettings`; A9.1 on `migrations/`, then `setup_checkpointer` and the
A9.3 checkpoint grants; prints applied and skipped versions; exit 1 on checksum mismatch or
connection failure (no URL in the message). `relay db provision-local`: A9.3.

Offline commands (`synth`, `train`, `eval`, `refit`) do not use `open_runtime`: they build their
`Allowance` with `offline_allowance` (P29), spawn a valuation-mcp child through `spawn_mcp(...,
child_env("valuation", ...))` when they need specialist prices (P18), and check their own
provider keys; `relay eval` exits 2 on a missing key before building anything (SPEC-06 wins,
CROSS-PLAN P30; P06's own check, not A13.5).

### A13. Composition root (`bootstrap/common.py`) and wiring stubs

#### A13.1 Functions
- `make_clock(policy: PolicySettings) -> Clock` (fixed when `NOW` is set);
  `configure_logging(level: str)` (JSON lines on stderr; ids, counts, codes only);
  `load_registry(policy: PolicySettings) -> tuple[dict[SourceId, SourceConfig], tuple[Category,
  ...]]`.
- `build_chat(settings: ProcessSettings, policy: PolicySettings | None = None) -> ChatModel`
  (CROSS-PLAN P26; module-level seam, patchable by tests and used by live checks; `policy=None`
  → `load_settings(PolicySettings)`, so `build_chat(settings)` works as P26 writes it): `MODEL_PROVIDER=fake` →
  `FakeChat(mode="heuristic", seed=policy.seed, prices=policy.model_prices)`; `litellm` with a
  `SlackSettings` (decider processes, which never call a model) → a closed chat whose every call
  raises `ModelUnavailable("decider_no_models")`; `litellm` otherwise →
  `LiteLLMChatModel(models={"small": policy.small_model, "frontier": policy.frontier_model},
  api_keys=<from settings>, prices=policy.model_prices, timeout_s=policy.model_timeout_s,
  max_attempts=policy.model_max_attempts, seed=policy.seed)`. Returns the raw port; metering is
  applied by `open_runtime`.
- `open_runtime(*, settings: WorkerSettings | SlackSettings, mode: Literal["demo", "worker",
  "decider"], postgres: bool, now: Clock | None = None, policy: PolicySettings | None = None) ->
  AbstractAsyncContextManager[Runtime]` (`policy=None` → `load_settings(PolicySettings)`; unit
  tests pass the `policy` fixture): loads the registry, calls `build_chat` through the module
  global, first removes `LANGSMITH_TRACING`, `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING_V2` and
  `LANGCHAIN_TRACING` from `os.environ` (ambient values must not enable tracing; P05's
  `configure_tracing` sets them only for `TRACING=langsmith`; plan review SEC 00-03 #8), builds
  shared ports, opens pools when `postgres` (A13.2 keys), calls every
  `wire_*.provide` in the A13.2 order, applies metering, builds `GraphDeps`/`GraphPolicies`,
  compiles the graph; `DecisionConfigError` → `to_dict()` as one JSON line on stderr and exit 1
  from the caller; A13.5 refusals.
- `worker_runtime(settings: WorkerSettings, *, now: Clock | None = None, policy: PolicySettings |
  None = None)` = `open_runtime(settings=settings, mode="worker", postgres=True, now=now,
  policy=policy)` (PLAN-SPEC-05 CR-10 and OQ 10: it loads the policy itself when not given).
- `child_env(...)` (A13.3); `spawn_mcp(kind: McpKind, env: Mapping[str, str], stack:
  AsyncExitStack, *, run_root: Path | None = None) -> McpClient`; `spawn_cli_child(argv: Sequence[str], env:
  Mapping[str, str], cwd: Path) -> asyncio.subprocess.Process` (same env discipline).
- Metering wrappers (A13.4); `fake_graph_deps(**overrides)`, `fake_graph_policies(**overrides)`.

#### A13.2 Types and wiring order
`McpKind = Literal["feeds", "valuation", "ops"]`; `ChildKind = McpKind | Literal["expire"]`.
`Runtime`: `settings`, `policy: PolicySettings`, `now: Clock`, `graph`, `checkpointer`, `deps:
GraphDeps`, `policies: GraphPolicies`, `sources`, `ops_state`, `alerts`, `telemetry`, `wirings`
(all six results), `run_config(run_id) -> RunnableConfig`.
`WireContext` (frozen dataclass): `mode`, `settings: WorkerSettings | SlackSettings`, `policy:
PolicySettings` (CROSS-PLAN P16: every non-secret value a wire module reads), `now: Clock`,
`seed: int`, `sources`, `categories`, `chat: ChatModel` (shared, metered), `offers: OfferStore`
(shared), `backing: InMemoryBacking | None` (fake mode), `stack: AsyncExitStack`, `pools:
Mapping[str, AsyncConnectionPool] | None` (None without Postgres; keys: `"app"` = the pool on
the process's own role URL, `relay_app` for worker and demo, `relay_decider` for decider
processes; `"checkpoint"` = the saver's pool; `"decider"` only in `demo --postgres`, P24;
CROSS-PLAN P17), `spawn: Callable[[McpKind, Mapping[str, str]], Awaitable[McpClient]]` (the
mapping is `child_env`'s `extra`; the spawner closes over `settings` and
`policy`, calls `load_child_secrets(kind)` at spawn time (never a whole `ChildSecrets`, R4),
builds the env with `child_env(kind, ..., secrets=<that object>)` and calls `spawn_mcp`; P17).
`DecisionPath` is the A7 alias `relay_sourcing.ports.DecisionPath` (not defined in `bootstrap`).

| Order | Call | Returns (fields) | P00 stub returns |
|---|---|---|---|
| 1 | `wire_scout.provide(ctx)` | `ScoutWiring(scout: ScoutDeps, dedup: DedupDeps, normalise: NormaliseDeps, scout_policy: ScoutPolicy, normalise_policy: NormalisePolicy)` | `FakeFeedsClient` + shared chat/offers; policies from `ctx.policy` |
| 2 | `wire_valuation.provide(ctx)` | `ValuationWiring(value: ValueDeps, value_policy: ValuePolicy, sold_history: SoldHistoryStore)` | in-memory fakes; `ValuePolicy` from `ctx.policy` |
| 3 | `wire_decision.provide(ctx)` | `DecisionPolicies(margin_risk, critic, rank)` (may raise `DecisionConfigError`) | `demo_policies(...)` with the `ctx.policy` values |
| 4 | `wire_approval.provide(ctx)` | `ApprovalWiring(approval: ApprovalDeps, decisions: DecisionStore, thread_lock: Callable[[str], AbstractAsyncContextManager[None]], decision_path: Callable[[Runtime], DecisionPath])` (`ports.DecisionPath`) | `SpyOpsClient`, `InMemoryDecisionStore`, an `asyncio.Lock` per thread, a minimal path: `via=demo` rule (both providers fake and buyer `system:demo`, any action, else `demo_not_allowed`) → `record_decision` → first → resume `Command(resume={iid: offer_id})` under the lock → `DecisionOutcome` |
| 5 | `wire_ops.provide(ctx, *, decisions: DecisionStore)` | `OpsWiring(guard: GuardDeps, guard_policy: GuardPolicy, trigger_policy: TriggerPolicy, ops_state: OpsState, alerts: Alerts, telemetry: Telemetry)` | in-memory fakes; policies from `ctx.policy` (`retry_exempt` default) |
| 6 | `wire_learn.provide(ctx)` | `LearnWiring(learn: LearnDeps)` | `InMemoryLearningStore` |

`common` composes `MarginRiskDeps(offers=ctx.offers, decisions=<ApprovalWiring.decisions>)`,
`CriticDeps(chat=ctx.chat)`, `RankDeps(offers=ctx.offers)`; the same `DecisionStore` instance goes
to `ApprovalDeps`, `MarginRiskDeps` and `GuardDeps` (X5). Every wire module builds its policies
from `ctx.policy` in every mode, so a decider process builds the same graph as the worker
(PLAN-SPEC-01 CR-14, PLAN-SPEC-03 F2, PLAN-SPEC-05 OQ 7 resolved by P16).

#### A13.3 Child processes and env allow-lists (ADR-010, SEC-SECRET, CROSS-PLAN P8, P17, P18)
`child_env(kind: ChildKind, extra: Mapping[str, str] = {}, *, settings: ProcessSettings, policy:
PolicySettings, secrets: ChildSecrets | None = None, base_env: Mapping[str, str] | None = None)
-> dict[str, str]` (`child_env(name, extra, ...)` as P17 writes it; `secrets=None` →
`load_child_secrets(kind)` (R4); a `secrets` object with a non-`None` field outside
`CHILD_SECRET_FIELDS[kind]` raises `ValueError` naming the field; `base_env=None` → `os.environ`; `settings` and `policy` are always
passed by the caller, which already holds them).
- Values come from the parent's `policy`, `settings` and `secrets`, never from `base_env`
  (P17); `base_env` supplies only `PATH`, `LANG`, `LC_ALL`, `TZ`, `PYTHONPATH`.
- Every `*_FILE` / `*_DIR` value is made absolute against the parent's cwd (P17).
- A `None` value omits the key (the child's default applies); serialisation per the T9 gotcha.
- `extra` keys outside the kind's list raise `ValueError`; `extra` overrides a listed value.
- Baseline for every kind: `PATH`, `LANG`, `LC_ALL`, `TZ`, `PYTHONPATH`, `RELAY_NOW`,
  `RELAY_SEED`, `RELAY_LOG_LEVEL` (plus whatever the MCP stdio client merges by default: `HOME`,
  `LOGNAME`, `SHELL`, `TERM`, `USER`).

| Kind | Additional keys (source) |
|---|---|
| feeds | `RELAY_SOURCES_FILE`, `RELAY_CATEGORIES_FILE`, `RELAY_FIXTURES_DIR`, `RELAY_FIXTURE_SNAPSHOT`, `RELAY_FETCH_MAX_BYTES`, `RELAY_FETCH_TIMEOUT_S`, `RELAY_PAGE_CHAR_CAP`, `RELAY_MAX_ITEMS_PER_RUN`, `RELAY_MAX_FETCHES_PER_RUN` (all policy) — nothing else |
| valuation | `RELAY_DATABASE_URL` (= `secrets.valuation_database_url`), `RELAY_OPENAI_API_KEY` (settings, when the class has it), `RELAY_FACTORY_PROXY_KEY`, `RELAY_FACTORY_PROXY_SECRET` (secrets only, P18); policy: `RELAY_MODEL_PROVIDER`, `RELAY_EMBED_MODEL`, `RELAY_EMBED_DIMS`, `RELAY_SPECIALIST_PROVIDER`, `RELAY_FACTORY_GATEWAY_URL`, `RELAY_FACTORY_TIMEOUT_S`, `RELAY_FACTORY_MAX_ATTEMPTS`, `RELAY_COMPARABLES_K_MAX`, `RELAY_EST_MAX_RATIO`, `RELAY_ARTIFACTS_DIR`, `RELAY_CATEGORIES_FILE`, `RELAY_MODEL_PRICES`, `RELAY_MODEL_TIMEOUT_S`, `RELAY_MODEL_MAX_ATTEMPTS` |
| ops | `RELAY_DATABASE_URL` (= `secrets.ops_database_url`), `RELAY_SLACK_BOT_TOKEN` (settings; only when `policy.slack_mode` is socket/http); policy: `RELAY_SLACK_MODE`, `RELAY_MODEL_PROVIDER`, `RELAY_SPECIALIST_PROVIDER` (ops-mcp honours `via=demo` only with fake providers; PLAN-SPEC-04 OQ-A12), `RELAY_SLACK_CHANNEL`, `RELAY_BUYERS_FILE`, `RELAY_CATEGORIES_FILE`, `RELAY_APPROVAL_TTL_H` |
| expire (only when `policy.expire_sweep_enabled`; secrets from `load_child_secrets("expire")`) | `RELAY_DECIDER_DATABASE_URL` (secrets), `RELAY_OPS_DATABASE_URL` (secrets; only for its own ops-mcp child, Q11), `RELAY_SLACK_BOT_TOKEN` (settings; socket/http only), `RELAY_LANGSMITH_API_KEY` (settings; only when `policy.tracing == "langsmith"`); every `PolicySettings` field (secret-free by construction; the expire process builds the decider graph and needs the same policy as its parent) |

The child classes F, V, O hold exactly their kind's `RELAY_*` keys minus the baseline
(`test_s00_ac9_child_class_fields_equal_allow_list`). `spawn_mcp(kind, env, stack, *,
run_root=None)`: stdio child `sys.executable -m relay_sourcing.mcp_servers.<kind>` with exactly
that env and `cwd` = a fresh directory under `run_root` (the runtime passes
`<policy.data_dir>/run`; `None` = the system temp dir), created without `.env`; closed by the
stack.
In demo mode and tests, a wire module may instead run `mcp_servers.<kind>.build_server(deps)`
in-process over an in-memory client session (BLUEPRINT ARCH-06 rev 5, CROSS-PLAN P21); no
socket and no child.

#### A13.4 Metering (PLAN-SPEC-05 CR-6, OQ 8)
`metered_chat(inner: ChatModel, *, ops_state: OpsState, telemetry: Telemetry, now: Clock,
trace_content: bool, new_call_id: Callable[[], str] = <uuid4 hex>) -> ChatModel`;
`metered_embedder`, `metered_specialist`, `metered_comparables`, `metered_classical` take
`(inner, *, ops_state, now, new_call_id=...)` and return the same port. After every call
(refusals and exceptions carrying usage included) each writes `ModelUsageRow(call_id=new_call_id(),
run_id=allowance.run_id, source=parse_run_id(allowance.run_id)[0], node=allowance.node,
attempt=1, model=usage.model, ..., at=now())` through `OpsState.record_model_usage`; when
`trace_content` is true, `metered_chat` also calls `Telemetry.record_content(prompt, response)`.
`open_runtime` applies them in every mode; `fake_graph_deps` does not; offline commands never do
(P29).

#### A13.5 Settings refusal
`open_runtime` in `demo` and `worker` mode refuses (exit 1 from the caller, one line naming the
setting) when `policy.model_provider == "litellm"` without the key the configured small/frontier
models need (by provider prefix, from the process settings), or `policy.specialist_provider ==
"factory"` without `policy.factory_gateway_url` (valuation-mcp checks again at startup,
S02-AC-31). `decider` mode never refuses for model keys (`build_chat` returns the closed chat).
Commands that do not use `open_runtime` check their own keys (A12; `relay eval` exits 2, P30).

#### A13.6 Other stubs
`mcp_servers/feeds.py`, `valuation.py`, `ops.py`: `build_server(deps) -> "MCPServer"` (deps type
defined by the owner; stub raises `NotImplementedError`), `main() -> int` (stub returns 4; reads
its own child settings class, never `PolicySettings`), and `if __name__ == "__main__": raise
SystemExit(main())`. `adapters/mcp_ops.py`: `class McpOpsClient` implementing `OpsClient` over an
`McpClient`; stub methods raise `NotImplementedError("P04")`.

### A14. `domain/text.py` and `domain/ids.py` (PLAN-SPEC-01 CR-8, CROSS-PLAN P14)

| Function | Contract |
|---|---|
| `sanitise(text: str, cap: int) -> tuple[str, bool]` | strip C0 except `\t` `\n` (`\r` → `\n`), DEL, C1 (U+0080..U+009F), every character of Unicode category `Cf` (`unicodedata.category(ch) == "Cf"`; includes U+00AD, U+061C, U+200B..U+200F, U+202A..U+202E, U+2060..U+2064, U+2066..U+2069, U+FEFF, U+FFF9..U+FFFB) and the whole tag block U+E0000..U+E007F (assigned or not); then truncate to `cap` code points; returns `(text, truncated)`. Invisible format characters could otherwise split a restricted term past P03's matcher or hide instructions (plan review SEC 00-03 #1) |
| `encode_untrusted(payload: JsonValue) -> str` | `json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` with `<`, `>`, `&` → `\u003c`, `\u003e`, `\u0026` (six-character JSON escapes, so the block cannot be closed from inside) |
| `quote_untrusted(payload: JsonValue, source: str) -> str` | `<untrusted_content source="{source}">\n{encoded}\n</untrusted_content>`; `source` must match `^[a-z0-9:_.-]{1,64}$` (trusted values only) |
| `context_block(payload: JsonValue) -> str` | `<context>\n{encoded}\n</context>` (trusted context: Relay's own data such as the RAG comparables, A11.1; the critic puts its comparables inside the untrusted block instead, SPEC-03, CROSS-PLAN P25) |
| `build_user_content(*, source: str, untrusted: JsonValue, context: JsonValue \| None = None) -> str` | `quote_untrusted`, then `context_block` when given |
| `split_user_content(content: str) -> tuple[JsonValue, JsonValue \| None]` | parse helper (FakeChat, tests) |
| `escape_mrkdwn(text: str) -> str` | `&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;` |
| `SECRET_PATTERNS`, `mask_secrets(text: str) -> str` | the security-skill SEC-SECRET regexes → `[REDACTED]` (PLAN-SPEC-06 #18, S05-AC-23) |
| `canonical_url(url: str) -> str` | G1-C7: lowercase scheme and host; drop `:443`/`:80` defaults; drop fragment unless `^row=\d{1,9}$`; remove `utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`; sort remaining `(key, value)` pairs, keep blank values; path case and trailing slash unchanged |
| `offer_id(source, url, price: Decimal, quantity: int) -> str` | sha256 hex of `f"{source}\|{canonical_url(url)}\|{price.quantize(Decimal('0.01'))}\|{quantity}"` |
| `item_ref(source, url) -> str` | first 16 hex of sha256(`f"{source}\|{url}"`) |
| `make_run_id(source, at) -> str`, `parse_run_id(run_id) -> tuple[str, datetime]` | D8 format; the source is the text after `run:` up to the second `:` after it |
| `offline_run_id(command: OfflineCommand, at: datetime) -> str` | `make_run_id(f"feed:offline-{command}", at)`, e.g. `run:feed:offline-train:2026-12-17T09:00:00.000000Z`; a valid `RunId` that never reaches a ledger (CROSS-PLAN P29) |
| `embedding_text(title: str, brand: str, category: str, condition: str) -> str` | `" \| ".join((title, brand, category, condition))`; the one embedding text for sold-history rows, query offers and the classical features (PLAN-SPEC-02 PD6; P02's `domain/valuation.py` calls it; CROSS-PLAN P20) |
| `po_id(offer_id) -> str`, `period_label(dt) -> str` | `DPO-` + 12 hex; `YYYY-MM` (UTC) |
| `canonical_json(obj) -> str`, `sha256_hex(text) -> str` | sorted keys, compact separators, `Decimal` as string |

### A15. Tooling configuration (`pyproject.toml`)

- ruff: `target-version = "py313"`, `line-length = 100`, rules `E,F,I,UP,B,SIM,S,ASYNC,RUF`
  (`S101` allowed in tests); ruff format default.
- mypy: `strict = true` for `src`; plugin `pydantic.mypy`; `ignore_missing_imports` for
  `xgboost.*`, `sklearn.*`, `scipy.*`, `pgvector.*`, `feedparser.*`, `defusedxml.*`, `litellm.*`.
- pytest: `testpaths = ["tests"]`; `addopts = "-ra --strict-markers --import-mode=importlib
  --disable-socket --allow-unix-socket -m 'not live'"`; `asyncio_mode = "auto"`;
  `asyncio_default_fixture_loop_scope = "function"`; markers `integration`, `eval`, `live`,
  `whole_tree` (A16; CROSS-PLAN R5); no global `filterwarnings = error`.
- import-linter (`root_package = "relay_sourcing"`, `include_external_packages = true`):
  ARCH-01..ARCH-07 and SEC-Q2 as in the python-architecture skill §5, with `httpx`, `httpx2` and
  `httpcore2` in the forbidden modules of ARCH-01, ARCH-02, ARCH-03 and ARCH-07 (CROSS-PLAN P27;
  the skill text lists the last two for ARCH-01 only). No contract forbids `bootstrap` →
  `mcp_servers` (BLUEPRINT ARCH-06 rev 5 allows `build_server` for in-process demo and test
  sessions, P21; `test_s00_ac1_bootstrap_imports_only_build_server` narrows it). Plus "ADR-009 litellm only
  in adapters.litellm_models" (forbidden `litellm` from `domain`, `ports`, `graph`, `ml`,
  `mcp_servers`, `bootstrap`, `cli`, `adapters.fakes`, `adapters.postgres`;
  `allow_indirect_imports = true`), "SEC-SECRET feeds-mcp holds no DB, keys or ops"
  (`mcp_servers.feeds` forbidden `psycopg`, `psycopg_pool`, `pgvector`, `litellm`, `slack_bolt`,
  `slack_sdk`, `relay_sourcing.adapters.postgres`, `relay_sourcing.adapters.litellm_models`,
  `relay_sourcing.adapters.mcp_ops`, `relay_sourcing.mcp_servers.valuation`,
  `relay_sourcing.mcp_servers.ops`), and "ADR-003 valuation-mcp never reaches ops"
  (`mcp_servers.valuation` forbidden `relay_sourcing.mcp_servers.ops`,
  `relay_sourcing.adapters.mcp_ops`, `slack_bolt`, `slack_sdk`), and "R1 graph.deps and
  graph.state are leaves" (forbidden: `relay_sourcing.graph.deps` and `relay_sourcing.graph.state`
  → `relay_sourcing.graph.nodes`, `relay_sourcing.graph.build`, `relay_sourcing.graph.guard`;
  `relay_sourcing.graph.deps` → `relay_sourcing.graph.state`; `relay_sourcing.graph.nodes` and
  `relay_sourcing.graph.guard` → `relay_sourcing.graph.build`; CROSS-PLAN R1). `ignore_imports`
  needs an ADR.

### A16. `tests/conftest.py` (TEST-01; CROSS-PLAN P12)

- Autouse function fixture, skipped for `live` items: deletes every env var matching `OPENAI_*`,
  `ANTHROPIC_*`, `SLACK_*` (incl. `SLACK_API_URL`), `LANGSMITH_*`, `LANGCHAIN_*`, `OTEL_*`,
  `RELAY_*_API_KEY`, `RELAY_*_TOKEN`, `RELAY_*_SECRET`, `RELAY_*DATABASE_URL`, `RELAY_FACTORY_*`;
  sets `RELAY_MODEL_PROVIDER=fake`, `RELAY_SPECIALIST_PROVIDER=fake`, `RELAY_SLACK_MODE=console`,
  `RELAY_TRACING=off`, `RELAY_TRACE_CONTENT=false`, `RELAY_NOW=2026-12-17T09:00:00.000000Z`,
  `RELAY_SEED=7`, `RELAY_ENV_FILE=""` (no `.env` read by `load_settings`, so mains and
  `policy=None` defaults run hermetically in-process), `LITELLM_LOCAL_MODEL_COST_MAP=True`.
- `pytest_collection_modifyitems`: `integration` items get `enable_socket` and
  `allow_hosts(["127.0.0.1", "::1"])`; `live` items get `enable_socket`.
- Fixtures: `now`, `clock`, `settings_factory(cls, **overrides)` (always `_env_file=None`; works
  for `PolicySettings` and every A3 class), `policy` (= `settings_factory(PolicySettings)`),
  `backing`, `fake_deps` / `fake_policies` (from `bootstrap.common`), `saver` (`InMemorySaver` with
  the A9 serde), `live_worker_settings` (live only: `WorkerSettings(_env_file=".env")`, skip when
  the needed key is absent) and `live_policy` (live only: `PolicySettings(_env_file=".env")`).
- Postgres (integration): admin URL from `RELAY_IT_PG_URL` (read before the scrub; default
  `postgresql://relay@127.0.0.1:55432/relay`, superuser, can `SET ROLE`); a session check fails
  with "run docker compose up -d --wait"; `pg_db_factory` (function-scoped fixture) returns
  `async make(only: Sequence[str] | None = None) -> str`: each call creates a fresh database
  `relay_it_<uuid>`, applies `migrations/` through the A9.1 runner (all files, or exactly the
  listed versions, given as file stems such as `"001_core"`, `"002_valuation"`; a listed
  version without its file fails the test with the missing name), runs `setup_checkpointer`
  (incl. the A9.3 grants) and returns the URL; every database it created is dropped at
  teardown. `pg_db` = one `make()` with **all** migrations; `pg_pool` and `pg_second_pool` (two
  independent pools on `pg_db`); `pg_saver`.
- Scoped per-phase gates (CROSS-PLAN R5): while siblings of the same wave are in flight, a
  phase's integration tests call `pg_db_factory` with `only=["001_core", <own migration>, <those
  of completed earlier waves>]` and never use `pg_db` (it would apply a sibling's half-written
  file); e.g. P02 `["001_core", "002_valuation"]`, P05 `["001_core", "004_ops"]`, P04
  (wave 2) `["001_core", "002_valuation", "004_ops", "003_approval"]` as its tests need.
  `pg_db` is for P00, the post-wave full-tree gate and phases whose wave has no sibling.
- Marker `whole_tree` (registered in A15; CROSS-PLAN R5): tests that scan the whole `src` tree
  or import modules a later phase replaces (node bodies, `wire_*`, `mcp_servers`, `guard`, or
  `bootstrap.common` paths that import them). Exactly: `test_s00_ac1_stub_modules_exist`,
  `test_s00_ac1_grep_recipes_clean`, `test_s00_ac1_third_party_allowlist`,
  `test_s00_ac1_bootstrap_imports_only_build_server`, `test_s00_ac1_lint_imports_passes`,
  `test_s00_ac15_decision_path_is_ports_alias`, `test_s00_ac16_no_instantiation_at_import`,
  every `test_s00_ac2_*` except `test_s00_ac2_routers_are_pure` (they compile the graph or import
  `guard` or a node module), every
  `test_s00_ac3_*`, `test_s00_ac17_build_chat_seam`, `test_s00_ac17_wire_stubs_read_policy_only`,
  and the S00-AC-9 tests that call `open_runtime`. Per-phase gates deselect them with `-m "not
  integration and not eval and not live and not whole_tree"`; the post-wave full-tree gate and
  `make check` run them (the default `addopts` does not exclude them).
- Stub-behaviour tests: every P00 stub module (A8.6, A8.7, A13.6, wire stubs) defines
  `P00_STUB = True`; a foundation test that asserts P00 *stub behaviour* (not a signature or a
  contract), e.g. the single-attempt part of `test_s00_ac2_guard_stub_policy_fields`, skips with
  a reason when the module's `P00_STUB` is absent. The owner deletes the constant when it replaces
  the body, so foundation tests stay green in that owner's gate and in the post-wave gate.

### A17. Compose, Makefile, `.env.example`, README

- `docker-compose.yml`: service `postgres`, image `pgvector/pgvector:1.0.0-pg17@sha256:<digest>`
  (Q3); `ports: ["127.0.0.1:55432:5432"]`; `POSTGRES_USER=relay`, `POSTGRES_DB=relay`,
  `POSTGRES_HOST_AUTH_METHOD=trust` (local only: a password in a committed URL would match the
  SEC-SECRET pattern; `relay db provision-local` creates passwordless LOGIN users per group role
  and refuses non-local hosts; never for deployment; former Q22); healthcheck `pg_isready -U relay -d relay`, interval
  2 s, retries 30; named volume `relay-pg`.
- `Makefile` (BLUEPRINT §10): `check` = `uv sync --locked && uv run ruff check src tests && uv run
  ruff format --check src tests && uv run mypy src && uv run lint-imports && uv run pytest -q -m
  "not integration and not eval and not live"`; `integration` = `docker compose up -d --wait &&
  uv run relay db migrate && uv run pytest -q -m integration`; `e2e` = `docker compose up -d
  --wait && uv run relay db migrate && uv run relay synth && uv run relay train && uv run relay
  demo --approve-all`, then `uv run pytest -q -m integration tests/e2e` only when `tests/e2e/`
  contains tests. It exits 4 until P02 lands; the P00 DoD uses `relay demo --approve-all`
  (former Q21).
- `.env.example`: every A2 variable with its default or empty, in two sections ("Policy
  (PolicySettings, no secrets)" and "Secrets and per-process values", each row commented with its
  classes), no secret values; header: the file is never read by agents and `.env` is never
  committed; `RELAY_DECIDER_DATABASE_URL` is commented "decider processes; `relay demo
  --postgres` (local only)".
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
| CROSS-PLAN-DECISIONS | P1 (A8.2, A8.6 guard stub; no `from_state`), P2 (A4.6, A8.6), P3 (A6, A7, T6), P4 (A6), P5 (A11; Q15), P6 (A7), P7 (A8), P8 (A3, A9, A13.3), P9 (BLUEPRINT rev 5 layout), P10 (A1), P11 (A1), P12 (A16), P13 (A12), P14 (A14), P15 (accepted) |
| CROSS-PLAN round 2 | P16 (`PolicySettings`: A2, A3, A13.1-A13.3, T4, S00-AC-16), P17 (`child_env` values from settings and absolute paths, `spawn(kind, extra)`, pool keys `"app"`/`"checkpoint"`: A13.2, A13.3, S00-AC-9), P18 (factory secrets only in `ValuationSettings`/`ChildSecrets`: A2, A3, A13.3), P19 (signed `ExtractedOffer` price/shipping: A5, S00-AC-12), P20 (payload layouts A11.1, `embedding_text` A14, S00-AC-17), P21 (in-process `build_server`: A13.3, A15, S00-AC-1), P22 (`retry_exempt`, `GUARD_RETRYABLE`, fake transitions: A4.6, A6, A8.6, A11, S00-AC-2/12/17), P23 (`UsageTotals.models`: A4.2, A8.1 reducer, S00-AC-12/21), P24 (`via=demo` any action, demo decider pool: A4.7, A12, A13.2, S00-AC-3, Q28), P25 (`DecisionConfigError.to_dict`, `RiskCheck.observed` 200, critic payload: A4.6, A6, A11.1, A14), P26 (`build_chat`, `offer_titles`, `JoinedRow.margin`: A13.1, A7, A4.9, A11, S00-AC-17), P27 (`httpx2`/`httpcore2` contracts: A15, S00-AC-1), P28 (no effort/thinking kwargs, `RagOutput.price`: T6, A5, S00-AC-12/18), P29 (`offline_run_id`, `offline_allowance`: A4.2, A14, A12, S00-AC-13), P30 (`relay eval` exit 2 is P06's: A12, A13.5) |
| PLAN-SPEC-01 rev 3 | CR-13 (P19), CR-14 (P16), CR-15 (P17), CR-16 (P20, A11.1 keys exactly as P01 sends them), CR-17 (`WireContext.policy`, A13.2; `FETCH_MAX_BYTES`/`FETCH_TIMEOUT_S` are in `PolicySettings`), Q13 (P21); Q5 open (Q27) |
| PLAN-SPEC-02 rev 3 | F1 (P18), F2 (P28 A5), F3 (P28 T6), Q1 (P29), Q2 (P16, P17; A13.5 keeps the worker check and valuation-mcp re-checks), Q3 (P27), Q4 (A11.1 RAG row), Q5 (`embedding_text`, A14), Q6 (`ctx.policy`) |
| PLAN-SPEC-03 | F8 (`WireContext.policy`), F1 (A4.6 note), F2 (P16), F3 (P25), F4 (P25 A6), F5 (P25 A11.1/A14), F6 (P26 `build_chat` + public `LiteLLMChatModel` constructor, T6) |
| PLAN-SPEC-04 | OQ-A1 (Q11), OQ-A9 (`WireContext.policy`), OQ-A10 (`pools["decider"]`, A13.2), OQ-A3 (P22), OQ-A4 (P17 keys `"app"`/`"checkpoint"`, `extra`, absolute paths; `BUYERS_FILE`/`APPROVAL_TTL_H` in `PolicySettings`), OQ-A5 (P24 A4.7), OQ-A6 (P24, Q28), OQ-A7 (A13.3 `child_env("expire")`) |
| PLAN-SPEC-05 | OQ 10 (`WireContext.policy`; `worker_runtime` loads the policy when not given), OQ 1 (A4.8 content rules, A11), OQ 2 (P22 A11), OQ 3 (P22 A6), OQ 4 (P23), OQ 5 (P17), OQ 7 (P16), OQ 8 (A13.4 signatures; `fake_graph_deps` unmetered), OQ 9 (Q11) |
| CROSS-PLAN round 3 and plan reviews | R1 (`graph/deps.py`: Owned paths, T8, A8.2 aliases, A8.6, A15 contract, S00-AC-2/15; ARCH 00-03 #3); R3 (`NodeAttemptsExhausted`: A6, A8.6, T8, S00-AC-2/12; ARCH 04-06 #3); R4 (`load_child_secrets`, `CHILD_SECRET_FIELDS`: A3, A12, A13.2, A13.3, S00-AC-9/16; `EXPIRE_SWEEP_S=0`: A2; Q11 wording; SEC 04-06 #2, #4, #5); R5 (`pg_db_factory(only=...)`, `whole_tree`, `P00_STUB`: A15, A16, DoD, Q30); ARCH 00-03 #9 (`env_file_ignored` to T4); ARCH 04-06 #2 (`ports.DecisionPath`: A7, A13.2, T3); SEC 00-03 #1 (`Cf` and tag stripping: A14, S00-AC-10), #3 (compose digest test), #4 (grant matrix: A9.3, T7), #7 (real loader stub, key leak: T6), #8 (tracing env: A13.1, T9), #10 (pyproject/lock: T1), #11 (escaped form spelled out: S00-AC-10) |
| PLAN-SPEC-06 | #2 (P26 `JoinedRow.margin`), #3 (P26 `offer_titles`), #4 (P16; factory secrets via the valuation child, P18), #5 (P26 `build_chat`; pool keys P17), #11 (P30) |

> Revision 4.1 (orchestrator, 2026-12-18): absorbed PLAN-SPEC-04 OQ-A12 (ops child gets `MODEL_PROVIDER`/`SPECIALIST_PROVIDER`), OQ-A13 (`RESUME_MAX_ATTEMPTS` moved to `PolicySettings`, readable by decider processes); OQ-A14 already satisfied (A9.3 grants `relay_decider` UPDATE on `runs`).
