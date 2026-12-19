# Engineering insights

Dated, append-only learnings per area (newest first under each heading). Format:
`### YYYY-MM-DD: [PATTERN|MISTAKE|DECISION|CONTEXT] one-line summary` plus 1-3 sentences naming
the file, function, command or rule ID. See `.claude/skills/engineering-insights/SKILL.md`.

## foundation

### 2026-12-18: [MISTAKE] URL hostname is not where libpq connects
`urlsplit(url).hostname` was bypassed by `?host=`, `?hostaddr=`, `PGHOSTADDR` and libpq service entries. `bootstrap/common.is_local_database_url` parses with `psycopg.conninfo.conninfo_to_dict` and refuses those (SEC-REVIEW-00 #1).

### 2026-12-18: [CONTEXT] Interrupt behaviour on AsyncPostgresSaver (ADR-014 confirmed)
Resuming one interrupt id leaves siblings pending with unchanged ids; an unknown or consumed id resumes nothing; a failed sibling re-runs alone on `ainvoke(None)`; `learn` runs once after the last branch. Pending siblings re-run `post_approval_card` on every sibling resume, so count new cards, not calls (`test_foundation_capability.py`).

### 2026-12-18: [CONTEXT] Strict msgpack works for pydantic state
`JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=STATE_TYPES)` round-trips the A4 models; an unregistered model loads as a plain dict with a warning; a non-serialisable object raises `TypeError` at dump time (`adapters/postgres/checkpointer.py`).

### 2026-12-18: [PATTERN] Keep API keys out of exception chains
Raise the domain exception after leaving the `except` block; `from None` still leaves `__context__` set. `test_s00_ac18_api_key_never_leaks` asserts both `__cause__` and `__context__` are None (`adapters/litellm_models.py`).

### 2026-12-18: [CONTEXT] `encode_untrusted` sorts JSON keys
FakeChat heuristics read payload strings in the A11.1 order (`item_ref`, `title`, `text`, `page_text`) explicitly, never dict order (`domain/text.py`, `adapters/fakes.py`).

### 2026-12-18: [CONTEXT] Async fixtures and parametrised store tests
pytest-asyncio cannot `getfixturevalue` an async fixture from an async test; parametrised fake-or-Postgres tests use the sync factory fixture `postgres_database` in `tests/conftest.py`. TEST-01 forbids importing psycopg under `tests/unit`.

### 2026-12-18: [CONTEXT] MCP 2.3 stdio client and child env
`Client(StdioServerParameters(command, args, env, cwd))` works; the child also receives the SDK defaults (HOME, LOGNAME, PATH, SHELL, TERM, USER) and on macOS `LC_CTYPE`, `__CF_USER_TEXT_ENCODING`. `merged_child_env` in `bootstrap/common.py` is what S00-AC-9 asserts on.

### 2026-12-18: [CONTEXT] Local tooling quirks
`relay db migrate` needs `RELAY_ADMIN_DATABASE_URL` (the Makefile exports it for local use). The first pull of `pgvector/pgvector:1.0.0-pg17` takes ~10 min; `docker buildx imagetools inspect` hangs here, use the Docker Hub tags API for digests. The `.env*` Bash deny rules also block `cat .env.example`; use the Read tool.

### 2026-12-18: [CONTEXT] Stub-behaviour tests owned by later phases
`whole_tree` tests in `tests/unit/foundation/test_graph_stubs.py` (`test_s00_ac2_*`, e.g. `test_s00_ac2_stub_scout_drops_and_validates`) and `test_s00_ac3_*` exercise P00 stub bodies; the phase replacing a stub (P01, P03, P04, P05) updates or removes the matching test and deletes `P00_STUB`.

## scout

### 2026-12-18: [PATTERN] Sanitise model output at the node boundary
`graph/nodes/scout._build_offer` sanitises the model's title and description, so normalise, stores and cards never see bidi/format characters even when the model emits them (SEC-REVIEW-WAVE1 #1).

### 2026-12-18: [CONTEXT] MCP 2.3 in-memory clients in tests
Do not enter an MCP `Client` in an async pytest fixture: anyio cancel scopes cross tasks at teardown. Use `async with` inside the test (`tests/unit/scout/scout_segment.feeds_session`). `RobotFileParser.can_fetch` returns False until `modified()` is called after `parse()`.

### 2026-12-18: [CONTEXT] httpcore2 DNS pinning keeps SNI
`httpcore2.AsyncConnectionPool(network_backend=PinnedBackend)` connects to the checked IP while TLS SNI stays the hostname (`adapters/fetch.py`).

## valuation

### 2026-12-18: [DECISION] Two-level stacker gate (W1-1)
Overall non-inferiority gate is hard; categories that fail their own check (or are small) fall back to global weights with a reason in `metrics["fallback_reasons"]`; `ml/eval_valuation.evaluate_with_fallbacks` re-evaluates on the pruned weights. Superseded on 2026-12-19 (W4-1): fallbacks are now chosen out of fold on the fit rows, so the holdout numbers are honest.

### 2026-12-18: [CONTEXT] pgvector tie order
float32 distances differ in the last digits for tied rows; `PgvectorComparables` over-fetches and ranks by (4 dp similarity, `sold_id`). `register_vector_async` as a pool `configure` hook needs `conn.commit()`.

### 2026-12-18: [MISTAKE] Child settings must ignore `.env`
`load_settings` passes `_env_file=".env"`; MCP child mains build settings with `_env_file=None` (`mcp_servers/valuation.py`, SEC-REVIEW-WAVE1 #2). `Literal[1536]` settings fail on env strings; use `int` + validator (`config.py`).

## decision

### 2026-12-18: [PATTERN] Restricted-term matching views
`domain/risk.RestrictedMatcher` matches whole words over four views: invisibles (Cf + Default_Ignorable + tag block) removed, invisibles as spaces, NFKD with combining marks stripped, and a Cyrillic/Greek look-alike fold; Pd dashes and U+2212 fold to `-`. Whole-word matching needs every plural/spelling form in `config/risk.yaml` (27 terms); keep `adapters/fakes.DEMO_RESTRICTED_TERMS` equal to it.

## approval

### 2026-12-18: [MISTAKE] Advisory lock from the working pool starves resumes
`pg_thread_lock` held a pool connection while the resumed graph needed more from the same 5-connection pool; >=5 concurrent clicks hit PoolTimeout. It now opens a dedicated connection (closing it releases the lock) behind `wire_approval.bounded_pg_lock` (semaphore max_size-1) (ARCH-REVIEW-SPEC-04 #1).

### 2026-12-18: [CONTEXT] Row locks need UPDATE privilege
`SELECT ... FOR UPDATE/FOR SHARE` require UPDATE privilege, which `relay_ops` must not have on `decisions`; `create_draft_po` uses `pg_advisory_xact_lock('po:'||offer_id)` with immutable decisions, PK, `ON CONFLICT` and the composite FK/CHECK. `relay_ops` has only `UPDATE (confirmation_claimed_at)` on `draft_po`.

### 2026-12-18: [CONTEXT] Errored approval tasks after resume
After a branch fails post-resume, the checkpoint keeps the answered interrupt id; "errored and unfinished" is `error is not None and result is None` (`resume.errored_tasks`). Both `Command(resume={old_iid: offer})` and `ainvoke(None)` re-run it; the R2 sweep does so under the thread lock, bounded and kill-gated.

### 2026-12-18: [CONTEXT] Hermetic Bolt
Bolt `AsyncApp` needs an `AsyncWebClient`; a subclass overriding `chat_*`/`views_open` makes handlers hermetic when they use the injected client; a custom `authorize` avoids `auth.test` (`token_verification_enabled` no longer exists in 1.31). Signature verification stays on.

## ops

### 2026-12-18: [MISTAKE] Retries must re-read the spend ledger
A failed attempt's metered spend reaches only `model_usage`, not the checkpoint, so `graph/guard.py` re-reads `ops.usage_totals` and re-gates before every retry (S05-AC-14, ARCH-REVIEW-WAVE1 #1). An invocation that dies before its first checkpoint leaves an empty snapshot; `bootstrap/run.finish_run` classifies it `running`, never `completed`.

### 2026-12-18: [CONTEXT] Tracing hygiene
OTel spans use `record_exception=False, set_status_on_exception=False` (default records exception text). langsmith 0.18: only `utils.get_env_var` is lru-cached (`cache_clear()`); tests pass `auto_batch_tracing=False` to avoid socket warnings.

## learn

### 2026-12-18: [MISTAKE] Refit fallbacks must not depend on the active version
Pruning a category to the global weights because its own weights lose to the *active* version makes the content-derived version id depend on which version is active. Unchanged data then produces a new version on the next run (IDEM-01). Fallbacks come only from `evaluate_with_fallbacks` on the frozen holdout. The comparison with the active version is an overall pass/fail only, and activation also needs the SPEC-02 overall gate (W3-2). Regression test: `test_s06_ac12_prune_is_stable_across_runs`.

### 2026-12-18: [MISTAKE] Spawn MCP children in the runtime task, never lazily in a node
A lazily connected MCP `Client` enters its anyio cancel scope in the graph-node task (or the `ensure_future` task of `schedule --once`). The runtime's `AsyncExitStack` then exits it in another task, and the process exits 1 at teardown even though the run is checkpointed. Spawn the child in `wire_*.provide()`, as `wire_scout`, `wire_valuation` and `wire_approval` do. A test harness workaround (`warm_factory`) hid this. Regression test: `tests/e2e/test_e2e_worker_teardown.py`.

### 2026-12-18: [PATTERN] One store contract for the fake and PG, no `is_pg` guards
`tests/unit/learn/test_store_contract.py` runs unchanged on `InMemoryLearningStore` and `PostgresLearningStore`. Guards that skip PG-only assertions hid four divergences, one of which undercounted INV-AC10 (`confirmation_posted` without approval) in the in-memory `relay eval`. Batch numbers use `max(suffix)+1`, never a count, because a full replacement deletes ids.

### 2026-12-18: [CONTEXT] Eval and e2e sizing
- The no-database `relay eval` pipeline check needs the full 20,000-row generated history. At 600–3,000 rows the fake specialist alone matches the stacker, so the hard "stacker ≥ best single" gate cannot clear (W3-3). That takes about 90 s.
- Fake models cost 0 against `EVAL_MAX_COST_USD`.
- Refit control-flow tests use a derived definition with a loose SPEC-02 tolerance, written to tmp. The frozen `holdout-v1.json` is never edited.

### 2026-12-18: [PATTERN] e2e harness
- Sync tests call the real `main()` functions.
- A session template database (synth + train, about 20 s) is cloned per test.
- `<group>_login` roles exercise the real grants.
- `FakeChat` is injected through `common.build_chat`, with a fresh adversarial instance per run, since it keeps a call counter.
- The span exporter ignores `shutdown`.
- Foreign root stream handlers are detached.
- The stderr content scan splits off only exact console card blocks (72-character rule + fixed title) and still scans the cards for secrets.
- Do not run unit and integration suites at once against the shared compose DB: `test_s04_ac9_click_racing_a_sweep_and_two_sweeps` flakes under that load.

## scout (live)

### 2026-12-18: [MISTAKE] Pace right before the request leaves, not before DNS
`GuardedFetcher.fetch` used to call `RateLimiter.wait` and then resolve DNS. Against the real DealNews feed, a slow first lookup (about 0.13 s) followed by a cached second one put the two requests 1.87 s apart, under `min_interval_s=2`. Hermetic tests can't show this because their resolvers return instantly. Now the address is resolved and checked first, and the limiter waits immediately before `transport.get`. Regression test: `test_s01_ac8_interval_holds_between_request_starts_with_slow_dns`. Found by `tests/live/test_scout_dealnews.py`.

## decision (live)

### 2026-12-18: [MISTAKE] Planted test data must agree with itself for a real model
`planted_items()` wrapped every frozen planted offer in the generic Sony-headphones `NormalisedOffer` and comparable. FakeChat only matches phrases, so it never noticed. The real Sonnet critic correctly flagged `model_mismatch` on a Logitech mouse described as Sony headphones. The builder now derives the brand, summary and comparable from each offer's own title and category. The frozen `planted_offers.json` is unchanged.

### 2026-12-18: [CONTEXT] Live critic results
The live S03-AC-16 check follows the spec's live wording: each planted offer has its planted flag with verbatim evidence, and the control has none. Extra flags are reported as `critic_extra_*`, not gating. Across runs, the extra was `refurb_grade_unclear` on planted offers marked `refurbished` with no stated grade, which is defensible given the frozen fixture.

### 2026-12-18: [MISTAKE] Prompt wording contradicted the lot-price rule
The scout prompt asked for "the unit price as a decimal string copied from a currency amount in the text". For a lot ("10 units for $500 total"), the only amount in the text is the total. GPT (`gpt-5.4-mini`) copied $500 as the unit price with quantity 10, while Claude divided. Grounding accepts either the unit price or unit price × quantity, so it cannot tell the two apart. The prompt now asks for the price of one unit and gives SPEC-01's lot example, and both live injection legs pass. Lesson: a cross-provider live run finds prompt ambiguities that a single provider hides.

### 2026-12-18: [CONTEXT] OpenAI live leg needs prices
`LiteLLMChatModel` fails closed (`model_unpriced`) on a model missing from `model_prices`, and the defaults list only the Anthropic models. To run OpenAI, set `RELAY_MODEL_PRICES` (JSON, which replaces the whole table, so keep the defaults) plus `RELAY_LIVE_OPENAI_SMALL_MODEL` / `RELAY_LIVE_OPENAI_FRONTIER_MODEL`. The live test now reads those two from `.env` as well. Measured cost: Anthropic injection leg about $0.04, OpenAI (`gpt-5.4-mini` + `gpt-5.6`) about $0.08.

### 2026-12-18: [PATTERN] Define every enum label the model may return
The critic prompt named its five flags without defining them. On a real run, Sonnet flagged "lot of 10" listings as `bundle`. Giving each flag a one-line definition, including "a lot of identical units is not a bundle: that is the quantity", removed that false positive and two of the three `refurb_grade_unclear` extras on the planted offers, while every planted flag was still caught. `test_s03_ac16_prompt_defines_every_flag` keeps the prompt and the `CriticFlag` literal in step. `test_s03_ac16_live_lot_is_not_a_bundle` checks the two lot listings of the frozen demo feed.

## valuation (live)

### 2026-12-18: [MISTAKE] The RAG prompt priced a lot as a whole
"Estimate the resale price … of one offer" let Sonnet value "lot of 10" listings as entire lots: $1,500 for an AirPods lot whose comparables sell at about $150 each. The estimate bound (3 × max(offer price, top comparable)) then dropped both demo-feed lots in every real-model run, so they never reached a card. Fakes never showed it. The prompt now asks for one unit and says each comparable is a single-unit sale, which gives $150 and $156 live. `test_s02_ac9_live_rag_prices_one_unit_of_a_lot` compares the two prompts live. This is the same unit-versus-lot confusion as the scout prompt fix, so every prompt that carries a price should state its unit explicitly.

### 2026-12-18: [CONTEXT] `relay demo` never uses the trained stack
`relay demo`, even with `--postgres`, wires P00 fake valuation: in-memory comparables and `v0-equal` weights. Only `relay run` and `relay schedule` (worker mode) use valuation-mcp, pgvector, XGBoost and the active stacker. Real-model worker runs also need `sold_history` embedded with the real embedder (`relay synth` with `RELAY_MODEL_PROVIDER=litellm`), because valuation-mcp's `check_index` refuses a mismatch. `relay train` with real models on the default 300-row sample took about 6 minutes and cost an estimated $1–3. Every category falls back to the global weights at that size.

## ops

### 2026-12-19: [PATTERN] Resetting "seen" must respect approval history
`relay db reset-seen --source <id> [--dry-run]` runs as admin, in one transaction holding `LOCK TABLE offers IN SHARE ROW EXCLUSIVE MODE`. It refuses a source that has a `running` run. It forgets only offers with no row in `opportunities`, `approval_cards`, `decisions`, `draft_po`, `approval_log`, `learn_rows` or `realised_sales`, deleting their `valuations` and `offers` rows. Card, PO and confirmation keys are all `offer_id`, so re-surfacing an offer that already reached a buyer would collide with its own audit trail. Drop records stay, because they are unique per run and never block a new run. A run that crashes and is left `running` blocks the reset until it is resumed or marked failed.

### 2026-12-19: [PATTERN] Choose fallbacks out of fold, and let the holdout only judge
`evaluate_with_fallbacks(fit_rows, holdout_rows, fit, definition)` decides per-category fallbacks with `out_of_fold_report` on the stacker's own fit rows: 5 folds dealt by `item_id`, and each fold blended with weights fitted on the other folds. Picking on the holdout made the holdout's per-category numbers optimistic, because failing categories were removed by the same data that then reported them. Picking in-sample on the fit rows would be optimistic too. With the change, the 20,000-row pipeline check's overall stacker MAE went from 26.00 to 26.40, still well inside the hard gate. Some kept categories now honestly show FAIL on the holdout. In small refit rigs the overall holdout gate can no longer be passed by pruning on that holdout, so tests that need a `gate_failed` fallback must build it into the fit data, for example realised prices alternating between two estimators.

### 2026-12-19: [PATTERN] Separator-insensitive term matching beats listing variants
The restricted-term matcher splits each normalised term on runs of spaces and hyphens and joins the words with `[\s-]+`, so every multi-word term covers both spellings without separate list entries. The report names the first equivalent term in config order (`e-cigarette` before `e cigarette`).
