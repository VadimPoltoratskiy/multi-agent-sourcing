# PLAN-SPEC-02: Valuation ensemble (specialist, RAG comparables, classical, stacker)
Spec: specs/SPEC-02-valuation.md
Phases: P02
Execution mode: multi
Depends-on phases: P00

## Goal

Value every new normalised offer with the factory-gateway (or fake) specialist, a frontier-model
estimate over 5 comparables from Relay's own synthetic sold history, and an XGBoost classical
pricer, blended by a per-category non-negative stacker that is fitted on a frozen time split,
versioned and activated atomically, with spread and confidence as uncertainty (AC-6,
S02-AC-1..32). All model and gateway output is validated and bounded; outages fail the node
resumably; synthesis, training, fitting and evaluation are deterministic and hermetic with fakes.

## Phase P02: Valuation (wave 1)

Owned paths (BLUEPRINT §2, expanded):
- `migrations/002_valuation.sql`
- `eval/valuation/**` (this plan creates `eval/valuation/holdout-v1.json`)
- `src/relay_sourcing/domain/valuation.py`
- `src/relay_sourcing/graph/nodes/value.py` (replaces the P00 stub body; signature kept)
- `src/relay_sourcing/adapters/factory_specialist.py`
- `src/relay_sourcing/adapters/pgvector_comparables.py`
- `src/relay_sourcing/adapters/xgb_pricer.py`
- `src/relay_sourcing/adapters/mcp_valuation.py`
- `src/relay_sourcing/adapters/postgres/valuation.py`
- `src/relay_sourcing/adapters/postgres/sold_history.py`
- `src/relay_sourcing/mcp_servers/valuation.py` (replaces the P00 stub body)
- `src/relay_sourcing/ml/synth_sold_history.py`, `ml/train_xgb.py`, `ml/fit_stacker.py`,
  `ml/metrics.py`, `ml/eval_valuation.py`
- `src/relay_sourcing/bootstrap/wire_valuation.py` (replaces the P00 stub body),
  `bootstrap/synth.py`, `bootstrap/train.py`
- `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
  `tests/live/test_valuation_*.py`

Not owned (read or call only): every P00 file (`ports.py`, `domain/models.py`, `domain/text.py`,
`domain/ids.py`, `config.py`, `graph/state.py`, `graph/build.py`, `adapters/fakes.py`,
`adapters/litellm_models.py`, `adapters/postgres/pool.py|migrate.py|offers.py`,
`bootstrap/common.py`, `bootstrap/demo.py`, `cli.py`, `config/categories.yaml`,
`tests/conftest.py`, `pyproject.toml`). Anything P02 needs from them is a change request in Open
questions (CR-n).

Concurrent phases in this wave (disjoint; never edit their paths):
- **P01 scout**: `fixtures/feeds/**`; `src/relay_sourcing/graph/nodes/scout.py`, `dedup.py`,
  `normalise.py`; `adapters/mcp_feeds.py`, `adapters/fetch.py`; `mcp_servers/feeds.py`;
  `bootstrap/wire_scout.py`; `tests/unit/scout/**`, `tests/integration/test_scout_*.py`,
  `tests/live/test_scout_*.py`.
- **P03 decision**: `config/fees.yaml`, `config/risk.yaml`; `domain/margin.py`, `domain/risk.py`,
  `domain/rank.py`; `graph/nodes/margin_risk.py`, `critic.py`, `rank.py`;
  `bootstrap/wire_decision.py`; `tests/unit/decision/**`, `tests/live/test_decision_*.py`.
- **P05 ops**: `migrations/004_ops.sql`; `domain/budget.py`, `domain/breaker.py`;
  `graph/guard.py`, `graph/nodes/trigger.py`; `adapters/tracing.py`, `adapters/alerts.py`,
  `adapters/postgres/ops_state.py`; `bootstrap/wire_ops.py`, `run.py`, `schedule.py`, `kill.py`,
  `ops_report.py`; `tests/unit/ops/**`, `tests/integration/test_ops_*.py`,
  `tests/live/test_ops_*.py`.

Assumed from PLAN-00 (BLUEPRINT §4/§4.1 names; exact signatures per PLAN-00): ports
`ChatModel`, `Embedder`, `PriceSpecialist`, `Comparables`, `ClassicalPricer`, `StackerStore`,
`SoldHistoryStore`, `ValuationStore`, `OfferStore`; models `NormalisedOffer` (incl.
`release_year`), `Offer`, `Comparable`, `Valuation` (incl. `confidence`, `rag_cited_ids`),
`StackerWeights`, `Usage` (incl. `refused`), `Allowance`, `Completion[T]`, `DroppedOffer`;
`domain/text.py` sanitise / cap / `<untrusted_content>` encoder; fakes `FakeChat` (scripted,
heuristic, adversarial, spy), `HashingEmbedder`, `FakeSpecialist`, in-memory stores, fixed-table
classical fake; the P00 Postgres fixture applying all present migrations; `InMemorySaver`.
Gaps are CR-1..CR-14 below.

Layering of P02 code (rule IDs):
- `domain/valuation.py` (ARCH-01): pure, stdlib + pydantic; Decimal money; no clock, no I/O.
- `graph/nodes/value.py` (ARCH-03, ARCH-08, SEC-Q2, SEC-Q3, SEC-Q4): ports + domain only; no
  `OpsClient`, no `FeedsClient`; no model output selects an edge.
- `ml/*` (ARCH-07): domain, ports, numpy, scipy, sklearn, xgboost; data through ports; returns
  model bytes instead of writing files.
- `adapters/*` (ARCH-04): no `graph`, `ml`, `config`, `bootstrap`, `mcp_servers` imports.
- `mcp_servers/valuation.py` (ARCH-05): `build_server(deps)`; `main()` reads
  `ValuationSettings` (`env_file=None`); imports domain, ports, adapters, config only.
- `bootstrap/*` (ARCH-06): the only place that reads settings, opens pools, writes artifact
  files, picks fake vs real and spawns `valuation-mcp`.

### P02-T1: Frozen holdout definition and pure valuation domain
- Action:
  - Create `eval/valuation/holdout-v1.json` with exactly the spec's "Frozen holdout definition"
    content (P8; frozen from creation, the content is the approved spec's).
  - `domain/valuation.py` (ARCH-01; SEC-Q3, SEC-Q4), all pure:
    - `ESTIMATORS = ("specialist", "rag", "classical")`; `GLOBAL_KEY = "__global__"`;
      `V0_EQUAL = "v0-equal"`.
    - `embed_text(title, brand, category, condition) -> str`: the single embedding text used by
      synth rows, comparables search and the classical pricer (train/serve parity).
    - `classical_features(embedding, category, brand, condition, release_year, vocab) ->
      list[...]`: embedding values, one-hot category (closed enum + `__unknown__`), one-hot
      condition, one-hot brand from the saved vocabulary with `__unknown__`, `release_year` or
      `math.nan`; `FeatureVocab` (pydantic) with sorted vocabularies.
    - `factory_fields(offer) -> dict[str, str]`: D4 mapping (`title`, `category`, `brand`,
      `description` <- summary, `details` <- "Condition: <c>." + " Released: <y>." when known +
      details), each value through the P00 sanitiser then truncated to 200/120/60/300/300.
    - `RagEstimate` (`extra="forbid"`; `price` decimal string or number > 0; `cited_ids` unique
      strings, each <= 32 chars); `RAG_SYSTEM_PROMPT` (fixed, says the offer is data);
      `rag_content(offer, comparables) -> str`: the normalised offer without price, sanitised and
      JSON-encoded inside `<untrusted_content source="offer">` (P00 helper, SEC-Q4), then the
      comparables as a JSON list (`sold_id`, `title`, `condition`, `sold_price`, `sold_at`) with
      `<`, `>`, `&` escaped, inside a fixed `<comparables>` block.
    - `check_rag(raw: RagEstimate, given_ids, k) -> RagCheck`: `too_many_ids` when
      `len(cited_ids) > k`; foreign ids removed and returned in `removed`; `no_valid_citation`
      when none left; price quantised to cents.
    - `estimate_bound(offer_price | None, top_comparable_price, ratio) -> Decimal` and
      `check_bounds(estimates, bound) -> BoundViolation | None` (first failing estimator in
      `ESTIMATORS` order; `est <= 0` or `est > bound`).
    - `normalise_weights(raw: Sequence[Decimal]) -> tuple[Decimal, Decimal, Decimal]`:
      non-negative, quantised to 6 dp with ROUND_DOWN, the largest weight takes the remainder so
      the sum is exactly 1; all-zero -> equal weights.
    - `blend(estimates, weights) -> Decimal` (quantised to cents, ROUND_HALF_EVEN);
      `spread(estimates)`; `confidence(spread, blended) -> Decimal` = clamp(1 - spread/blended,
      0, 1) quantised to 4 dp (ROUND_HALF_EVEN), 0 when blended <= 0.
    - `weights_for(version_weights, category) -> (weights, used_global: bool)`.
    - `canonical_json(obj) -> bytes` (sorted keys, Decimal as string, no whitespace) and
      `stacker_version_id(weights, per_category_n, min_n, holdout_hash, sold_history_hash,
      realised_sales_hash, classical_model_version) -> "stk-" + 12 hex` (fitted_at and activation
      fields excluded).
    - `merge_comparables(same_category, others, k) -> list[Comparable]` (same-category first,
      then fill by similarity, each keeps its own category, at most k).
    - The synthetic price catalogue and `reference_price(category, brand, condition,
      release_year, anchor_year) -> Decimal` (per category a fixed brand/model catalogue with
      base prices, condition multipliers new 1.00, open_box 0.85, refurbished 0.75, used 0.60,
      parts 0.25, age depreciation; unknown brand -> category median). It lives here, not in
      `ml/`, because `ml/synth_sold_history.py`, `mcp_servers/valuation.py` (fake specialist,
      which may not import `ml`, ARCH-05) and `bootstrap/wire_valuation.py` all use it.
    - Drop reason constants for stage `value`: `no_comparables`, `rag_invalid`,
      `rag_no_valid_citation`, `estimate_out_of_bounds`, `specialist_rejected`.
  - `tests/unit/valuation/conftest.py`: shared fixtures (fixed clock, sample `NormalisedOffer` /
    `Offer`, comparables builder, a 600-row definition derived from the frozen one with
    `size=600`, `resamples=999`).
- Owned paths: `eval/valuation/holdout-v1.json`, `src/relay_sourcing/domain/valuation.py`,
  `tests/unit/valuation/conftest.py`, `tests/unit/valuation/test_domain_valuation.py`
- Depends-on: none (P00 complete)
- Skills: python-architecture, valuation-ml, model-adapters, security
- Acceptance:
  - S02-AC-8: `check_rag` removes foreign ids and returns them in `removed`; the kept set is a
    subset of the given ids (`test_s02_ac8_foreign_ids_removed`).
  - S02-AC-9: extra field, missing price, non-numeric price and more ids than k fail
    `RagEstimate` / `check_rag` validation; only-foreign ids yield `no_valid_citation`
    (`test_s02_ac9_schema_rejects_*`).
  - S02-AC-10: estimate 0, -1, bound + 0.01 violate; exactly at the bound passes; the violation
    names the estimator and the bound; bound uses max(offer price, top comparable) x ratio
    (`test_s02_ac10_*`).
  - S02-AC-11: category weights used when present, `__global__` otherwise; property test over
    `random.Random(7)` estimates and weights: min <= blended <= max; weights non-negative, sum 1
    (`test_s02_ac11_*`).
  - S02-AC-12: spread 13.50 with blended 406.13 gives confidence `0.9668`; result in [0, 1],
    4 decimals; for fixed blended, larger spread never gives higher confidence
    (`test_s02_ac12_*`).
  - S02-AC-14 (id part): identical inputs give the same id; changing any hashed input changes
    it; `fitted_at` does not (`test_s02_ac14_version_id_content_derived`).
  - S02-AC-25 (mapping part): exactly five keys; caps applied after sanitising; controls and
    bidi overrides removed; condition and release year prefixed; no price key
    (`test_s02_ac25_field_mapping_caps`).
  - S02-AC-4 (merge part): `merge_comparables` keeps same-category first and fills to k with
    other categories carrying their own category (`test_s02_ac4_merge_fill`).
- Test command: `uv run pytest -q tests/unit/valuation/test_domain_valuation.py -k "s02_ac8_ or s02_ac9_ or s02_ac10_ or s02_ac11_ or s02_ac12_ or s02_ac14_ or s02_ac25_ or s02_ac4_"`
- Known gotchas:
  - Money is Decimal; the BLUEPRINT review grep `': float\b|float\('` over `domain/` must print
    nothing: annotate vectors as `list[float]` via a type alias, never `float(...)` casts or
    `x: float` annotations; build features from the given floats and ints.
  - Rounding a convex blend of cent-valued estimates to cents stays within [min, max]; keep the
    weights exactly summing to 1 in Decimal or this breaks.
  - The holdout file is frozen data (P8): never edit it to pass a gate; a change needs user
    approval and changes every stamped hash.
  - `embed_text` deliberately uses only fields that sold-history rows also have (no summary or
    details), see Open question OQ-6.

### P02-T2: Migration 002 and the Postgres stores
- Action:
  - `migrations/002_valuation.sql` (ADR-008, ADR-013, SEC-SQL, IDEM-01):
    - `sold_history` (`sold_id text PK` matching `^sh-[0-9]{7}$`, category, brand, model, title,
      condition, `release_year int NULL`, `sold_price numeric(12,2) CHECK > 0`,
      `sold_at timestamptz`, `embedding vector(1536) NOT NULL`, `embed_model text`,
      `synth_seed int`); HNSW index `vector_cosine_ops`; B-tree `(category, sold_at)`.
    - `stacker_versions` (`stacker_version text PK`, `status text CHECK IN
      ('fitted','active','rejected','superseded')`, `fitted_at`, `data_window jsonb`,
      `rows jsonb`, `min_n int`, `fallback_categories jsonb`, `weights jsonb`, `weights_hash`,
      `holdout_definition_hash`, `sold_history_hash`, `realised_sales_hash`,
      `classical_model_version`, `gate jsonb`, `metrics jsonb`, `activated_at`, `activated_by`,
      `activation_reason`); partial unique index `ON stacker_versions ((true)) WHERE status =
      'active'` (exactly one active, enforced structurally); seed row `v0-equal`, status
      `active`, `__global__` weights `0.333334/0.333333/0.333333` per `normalise_weights`, null
      hashes and metrics.
    - `valuations` (`offer_id text PK REFERENCES offers(offer_id)`, `run_id`, `specialist`,
      `rag`, `classical`, `blended`, `spread` numeric(12,2), `confidence numeric(5,4)`,
      `comparables jsonb`, `rag_cited_ids jsonb`, `stacker_version text NOT NULL REFERENCES
      stacker_versions`, `valued_at timestamptz`), CHECK constraints for the Valuation
      invariants (estimates > 0, spread >= 0, confidence in [0,1], min <= blended <= max).
    - Grants per CR-8: group roles created idempotently if absent (`DO $$ ... IF NOT EXISTS
      (SELECT 1 FROM pg_roles ...) THEN CREATE ROLE ... NOLOGIN`); `relay_valuation`: `SELECT`
      on `sold_history` and `stacker_versions` only; `relay_app`: `SELECT, INSERT, UPDATE` on
      `valuations`, `SELECT` on `stacker_versions`; the train/admin role per CR-5 writes
      `sold_history` and `stacker_versions`.
  - `adapters/postgres/sold_history.py` (`SoldHistoryStore`, SEC-SQL): bulk `write(rows)` with
    `executemany` + `ON CONFLICT (sold_id) DO NOTHING`, `replace(rows)` (one transaction:
    `DELETE` then insert), `read(...)` by sale-date window ordered by `sold_at, sold_id`,
    `meta()` (row count, distinct seeds, distinct embed models, vector width via
    `vector_dims`), per CR-3.
  - `adapters/postgres/valuation.py`: `PostgresValuationStore.record_valuation` (`INSERT ... ON
    CONFLICT (offer_id) DO UPDATE` replacing every column, S02-AC-16) and
    `PostgresStackerStore`: `current(category)` (one statement reads the active row and returns
    its id with the category or global weights), `save(version, status)` (`ON CONFLICT
    (stacker_version) DO NOTHING`, returns whether inserted), `list_versions()` (all rows incl.
    `v0-equal`, ordered by `fitted_at NULLS FIRST, stacker_version`), `activate(version, actor,
    reason, now)` in one transaction: `SELECT ... FOR UPDATE` of the target (unknown -> raise
    the CR-2 error, no change), `UPDATE` the current active to `superseded`, set the target
    `active` with `activated_at/by/reason`; serialised with `pg_advisory_xact_lock` on a fixed
    key so concurrent activations cannot both pass the unique index check.
- Owned paths: `migrations/002_valuation.sql`,
  `src/relay_sourcing/adapters/postgres/sold_history.py`,
  `src/relay_sourcing/adapters/postgres/valuation.py`,
  `tests/integration/test_valuation_stores.py`, `tests/integration/test_valuation_roles.py`
- Depends-on: P02-T1
- Skills: valuation-ml, python-architecture, security
- Acceptance:
  - S02-AC-14 (integration): saving the same fit twice leaves one row; an earlier version stays
    retrievable after a new save (`test_s02_ac14_pg_save_idempotent_versions_kept`).
  - S02-AC-15 (integration): a `valuations` row cannot reference an unknown `stacker_version`
    (FK); a recorded valuation reads back with its version, incl. `v0-equal`
    (`test_s02_ac15_pg_row_has_version`).
  - S02-AC-16 (integration): recording the same `offer_id` twice with different values leaves
    one row equal to the second (`test_s02_ac16_pg_upsert_replaces`).
  - S02-AC-30 (integration): activate sets exactly one `active`, previous `superseded`,
    actor/reason/time stamped; unknown id -> error and unchanged rows; `list_versions` includes
    `v0-equal`; 10 concurrent `activate` calls on two versions leave exactly one active row
    (`test_s02_ac30_pg_*`).
  - S02-AC-20 (integration): under `SET ROLE relay_valuation`, `INSERT`/`UPDATE`/`DELETE` on
    `sold_history`, `stacker_versions` and `valuations` fail; `SELECT` on `sold_history`
    succeeds (`test_s02_ac20_valuation_role_read_only`).
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py -k "s02_ac14_ or s02_ac15_ or s02_ac16_ or s02_ac20_ or s02_ac30_"`
- Known gotchas:
  - Migration runner (P00) applies files in a transaction with a checksum: once applied, 002 is
    immutable; no `CREATE INDEX CONCURRENTLY`; no bound parameters in the file.
  - pgvector 1.0 turns HNSW iterative scans on by default; keep the plain filtered query and
    test thin categories (T4). Zero vectors are not indexed for cosine.
  - The FK to `offers` needs 001 first: numbers sort, so 002 always follows 001.
  - `ON CONFLICT DO NOTHING RETURNING` returns no row on conflict: treat `None` as "already
    stored", not an error (R-05 gotcha 14).
  - Two pools in the worker (app vs checkpointer, P00); the stores use the app pool only.

### P02-T3: Holdout definition loader, synthetic sold history, `relay synth`
- Action:
  - `ml/eval_valuation.py` (definition part, ARCH-07): `HoldoutDefinition` (pydantic, strict,
    extra forbidden, mirrors the frozen JSON); `load_definition(raw: bytes, categories) ->
    (HoldoutDefinition, sha256)` that refuses: invalid JSON or schema, split dates not strictly
    increasing, categories with duplicates or not equal (as a set) to the closed enum without
    `other`; `slice_of(sold_at, split) -> "train" | "validation" | "holdout" | None` (None for
    `sold_at >= holdout_before`).
  - `ml/synth_sold_history.py` (ADR-007, BLUEPRINT §9 determinism): `random.Random(seed)` only;
    draws category, brand, model, condition and `release_year` (10% null) from the
    `domain.valuation` catalogue, price = `reference_price(...)` with monthly drift, log-normal
    noise and `outlier_share` outliers; `sold_at` spread over `months` ending at `anchor_date`
    (UTC, whole seconds); `sold_id` `sh-%07d` by generation order; prices Decimal cents.
    `generate(definition, size=None) -> list[SoldRow]`
    without embeddings; `content_hash(rows)` = sha256 over canonical JSON lines of all row fields
    except `embedding` and `embed_model` (OQ-12).
  - `bootstrap/synth.py` `main(argv) -> int` (BLUEPRINT §2.1, `relay synth [--replace]`): reads
    settings (CR-5), loads the definition (exit 1 if invalid), generates rows, embeds
    `embed_text(...)` in batches through the `Embedder` port with an `Allowance` capped at
    `TRAIN_MAX_COST_USD` (exit 1 on refusal), records `embed_model` from the embedder's
    `Usage.model` (the fake reports its own id, OQ-13), checks `meta()`: a different seed in a
    non-empty table -> exit 1 unless `--replace`; writes via `SoldHistoryStore.write` (or
    `replace`); prints the summary line and the per-category lines of the spec; exit 2 on usage
    error. A testable core `run_synth(store, embedder, definition, replace, out) -> int` takes
    injected ports.
- Owned paths: `src/relay_sourcing/ml/eval_valuation.py`,
  `src/relay_sourcing/ml/synth_sold_history.py`, `src/relay_sourcing/bootstrap/synth.py`,
  `tests/unit/valuation/test_holdout_definition.py`, `tests/unit/valuation/test_synth.py`,
  `tests/integration/test_valuation_synth.py`
- Depends-on: P02-T1, P02-T2
- Skills: valuation-ml, python-architecture
- Acceptance:
  - S02-AC-1: two `generate` calls with seed 7 and size 600 give byte-identical canonical rows
    and the same hash; seed 8 gives a different hash; all 14 categories present, no `other`;
    `run_synth` twice with the same seed into the in-memory store leaves one copy of each
    `sold_id`; a different seed without `--replace` exits 1 (`test_s02_ac1_*`); integration:
    `relay synth --replace` twice prints the same sha256 and 14 category lines
    (`test_s02_ac1_pg_synth_twice_same_hash`).
  - S02-AC-2 (slice part): rows are assigned only by `sold_at` against the split dates,
    boundaries exclusive as written (`< train_before` is train) (`test_s02_ac2_slice_by_date`).
  - S02-AC-3 (definition part): missing file, invalid JSON, unknown key, non-increasing split
    dates and a category list differing from the enum without `other` are refused; the hash is
    sha256 of the file bytes (`test_s02_ac3_definition_refused_*`,
    `test_s02_ac3_definition_hash`).
- Test command: `uv run pytest -q tests/unit/valuation/test_holdout_definition.py tests/unit/valuation/test_synth.py -k "s02_ac1_ or s02_ac2_ or s02_ac3_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_synth.py -k s02_ac1_`
- Known gotchas:
  - Same seed must give byte-identical rows: use only `random.Random(seed)` methods
    (`random()`, `randrange`, `gauss`), never numpy unseeded, never `set` iteration order, never
    `hash()`; iterate categories in definition order.
  - The content hash excludes embeddings so it is stable under a real embedder; the stacker
    version stamps this hash as `sold_history_hash`.
  - 20,000 rows x 1536 dims: embed and write in batches (e.g. 500); with `MODEL_PROVIDER=litellm`
    embedding costs money, so it is capped and only run on user request.
  - `relay synth` never prints row text or prices beyond the counts in the spec format.

### P02-T4: Comparables search (pgvector and in-memory)
- Action: `adapters/pgvector_comparables.py` implementing the `Comparables` port (ADR-008,
  SEC-SQL):
  - `PgvectorComparables(pool, embedder, embed_model, dims)`: embeds `embed_text(offer)` once
    (allowance passed through; refusal returns no rows and `Usage.refused`); validates width ==
    `dims` and all values finite before any SQL, else raises the CR-1 refusal error (S02-AC-6);
    query 1: `WHERE category = %s AND sold_at < %s AND sold_id <> ALL(%s) ORDER BY embedding
    <=> %s LIMIT %s`; if fewer than k, query 2 with `category <> %s` and `LIMIT k - n`; offers in
    `other` run only the unfiltered query; similarity = `1 - distance`; merges with
    `merge_comparables`; every value is a parameter.
  - `check_index(meta, embed_model, dims)`: raises when the recorded embed model or width differs
    from settings (used at `valuation-mcp` startup, T9).
  - `InMemoryComparables(rows, embedder, embed_model, dims)`: same semantics with a numpy
    matrix of the row embeddings (L2-normalised, cosine via dot product, ties broken by
    `sold_id`), used by `relay demo` without Postgres, by training in unit tests and as the
    reference side of the contract test.
- Owned paths: `src/relay_sourcing/adapters/pgvector_comparables.py`,
  `tests/unit/valuation/test_comparables.py`,
  `tests/integration/test_valuation_comparables.py`
- Depends-on: P02-T1, P02-T2, P02-T3
- Skills: valuation-ml, model-adapters, security
- Acceptance:
  - S02-AC-4: on the 600-row set, `k=5` returns 5 rows ordered by similarity, same category
    first, all `sold_at < sold_before`; a category with 2 eligible rows returns 2 own + 3 filled
    rows each carrying its own category; `other` searches all categories
    (`test_s02_ac4_*`); integration on pgvector: thin category still returns k rows in cosine
    order, and the statement text contains no vector or category literal (parameters only)
    (`test_s02_ac4_pg_*`).
  - S02-AC-5: with `sold_before = row.sold_at` and `exclude_ids=[row.sold_id]`, no result has
    `sold_at >= row.sold_at` or the row's id, for every validation row of the 600-row set
    (`test_s02_ac5_no_self_no_later`).
  - S02-AC-6: an embedder returning 1535 dims or a NaN, or settings naming another embed model
    or width than the index meta, is refused with no rows returned (`test_s02_ac6_*`;
    integration `test_s02_ac6_pg_mismatch_refused`).
- Test command: `uv run pytest -q tests/unit/valuation/test_comparables.py -k "s02_ac4_ or s02_ac5_ or s02_ac6_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_comparables.py -k "s02_ac4_ or s02_ac6_"`
- Known gotchas:
  - pgvector needs type registration per connection (`register_vector_async`) or explicit
    `%s::vector` casts; R-05 marks the async pool `configure` combination UNVERIFIED (CR-9).
  - HNSW applies `WHERE` after the index scan; pgvector 1.0 iterative scans are on by default;
    the thin-category test is mandatory (R-05 §1).
  - Never interpolate the vector, category or k into SQL text (SEC-SQL).
  - `exclude_ids` holds at most 1 id (spec tool contract) and is only used by training.

### P02-T5: Classical pricer (XGBoost) training and serving
- Action:
  - `ml/train_xgb.py` (ARCH-07): `train_classical(train_rows, vocab_source, seed) ->
    ClassicalModel(bytes_ubj, metadata, version)`: builds a `FeatureVocab` from train rows only,
    features via `classical_features`, target `log1p(price)`; `XGBRegressor(tree_method="hist",
    n_estimators=300, max_depth=6, learning_rate=0.05, subsample=0.8, colsample_bytree=0.5,
    random_state=seed, n_jobs=1, early_stopping_rounds=30)` with `eval_set` = the latest 10% of
    the **train** slice by `sold_at` (never validation rows); one-hot features, no pandas
    (OQ-5); `bytes_ubj` from `save_raw("ubj")`; metadata (feature names, vocabularies, xgboost
    version, seed, training-row hash, ubj sha256); `version = "xgb-" + sha256(ubj bytes +
    canonical metadata)[:8]`. Also `predict_rows(model, rows) -> list[Decimal]` from stored
    embeddings (expm1, cents, ROUND_HALF_EVEN).
  - `adapters/xgb_pricer.py` (`ClassicalPricer` port): `XgbPricer.load(artifact_dir, version)`
    reads `<dir>/classical/<version>.ubj` and `<version>.json` from the local trusted dir only,
    verifies the ubj sha256 against the sidecar, never unpickles; `price(offer, allowance)`
    embeds `embed_text(offer)` via the `Embedder` port (cached by text sha256 within the process,
    a cache hit reports zero usage, OQ-11), builds features with the saved vocab and predicts;
    `version` property. `save_artifact(dir, model)` writes both files atomically (used by
    bootstrap).
- Owned paths: `src/relay_sourcing/ml/train_xgb.py`, `src/relay_sourcing/adapters/xgb_pricer.py`,
  `tests/unit/valuation/test_classical.py`
- Depends-on: P02-T1, P02-T3, P02-T4
- Skills: valuation-ml, python-architecture
- Acceptance:
  - S02-AC-2 (classical part): training input contains only train-slice ids (spy on the row
    list; early-stopping rows are a subset of train) (`test_s02_ac2_classical_train_only`).
  - S02-AC-24 (classical part): two trainings on the 600-row set with seed 7 give identical ubj
    bytes, version and predictions; save/load through `XgbPricer` gives predictions equal to
    `predict_rows` for the same rows (`test_s02_ac24_classical_deterministic`,
    `test_s02_ac24_train_serve_parity`).
  - An unseen brand or category maps to `__unknown__` without raising
    (`test_s02_ac24_unknown_category_bucket`).
- Test command: `uv run pytest -q tests/unit/valuation/test_classical.py -k "s02_ac2_ or s02_ac24_"`
- Known gotchas:
  - XGBoost raises on categories unseen in training when using native categoricals (R-05
    gotcha 7); one-hot with an `__unknown__` column avoids it.
  - Determinism is verified only for fixed `n_jobs` on CPU `hist` (R-05 §3): keep `n_jobs=1`.
  - Never pickle or joblib; load only from the artifact dir; check the sha256 sidecar.
  - `ml/` must not write files (ARCH-07): it returns bytes; `bootstrap/train.py` persists them.
  - mypy strict: xgboost/sklearn/scipy lack stubs; needs the P00 mypy overrides (CR-11).

### P02-T6: Factory-gateway specialist adapter
- Action: `adapters/factory_specialist.py` implementing `PriceSpecialist` (ADR-015, SEC-Q3,
  SEC-SECRET, SEC-TRACE):
  - Constructor: `gateway_url`, `proxy_key: SecretStr`, `proxy_secret: SecretStr`, `timeout_s`,
    `max_attempts`, `backoff_s=(2.0, 4.0)`, injectable HTTP transport and `sleep`; async HTTP
    client per CR-10 with `follow_redirects=False`, `trust_env=False`, explicit timeouts.
  - `price(offer, allowance)`: body `{"domain_id": "pricing", "fields": factory_fields(offer)}`
    only; headers `Modal-Key` / `Modal-Secret` (`get_secret_value()` at send time only); one
    attempt = POST plus manual redirects (same origin = scheme, host, port after default-port
    normalisation; 307/308 re-POST, 301/302/303 -> GET; max 3 hops; any cross-origin
    `Location` -> unavailable `cross_origin_redirect` without sending a request); response body
    read with a 64 KiB cap; whole attempt bounded by `asyncio.timeout(timeout_s)`.
  - Classification of each attempt:
    - 200 + strict `GatewayResponse` (`extra="forbid"`, all 13 documented fields required,
      `domain_id == "pricing"`, `contract_version == 1`, `reason_code` in the factory's closed
      vocabulary, OQ-9) with `result_kind == "adapter"` and `value` an int/float (not bool, not
      string) that is whole and in [1, 99999] -> estimate `Decimal(value).quantize("0.01")`.
    - 413 with error body code `body_too_large`, or 422 with code `invalid_request` /
      `unknown_field` (error body `{"error": {"code", "keys"}}` parsed strictly) -> rejected
      (no retry) with that code.
    - 200 with `result_kind` in (`fallback`, `needs_review`) and `diverted_by` in the factory
      validator reasons (`parse_error`, `out_of_bounds`, `not_in_label_set`, `schema_invalid`,
      `too_long`, `truncated`, `missing_citation`, `bad_citation`, `pii_echo`,
      `template_echo`, `low_confidence`) -> rejected (no retry), detail = that reason (D20).
    - Anything else (other non-adapter result incl. engine and divert reasons, 401/403/404/
      429/5xx, a 422 without a parseable code, schema failure, non-whole or out-of-range value,
      timeout, connection error, cross-origin redirect, hop limit) -> unavailable with the
      gateway `reason_code` or `transport`.
  - Retries: unavailable attempts retried up to `max_attempts` in total with `sleep(2)`, then
    `sleep(4)`; then raise the CR-1 unavailable error with the last reason; rejected raises the
    CR-1 rejected error immediately. The fallback `value` is never returned.
  - Usage: zero tokens and cost, `model = "factory/<served_name>"` (D4); logs carry `offer_id`,
    attempt, `result_kind`, `reason_code`, `flagged`, HTTP status only; never headers, body,
    fields or exception text with URLs containing credentials.
- Owned paths: `src/relay_sourcing/adapters/factory_specialist.py`,
  `tests/unit/valuation/test_factory_specialist.py`
- Depends-on: P02-T1
- Skills: model-adapters, security
- Acceptance (all with a scripted in-process HTTP transport, no sockets):
  - S02-AC-25: one request to `<url>/v1/predict`; body keys exactly `domain_id`, `fields`;
    `fields` keys exactly the five, within caps, sanitised; `Modal-Key` / `Modal-Secret` present;
    no `model`, `temperature`, `max_tokens`, price or comparable key at any depth
    (`test_s02_ac25_*`).
  - S02-AC-26: adapter 412.0 -> `"412.00"`; each of fallback (engine reason), needs_review
    (terminal reason), 129.5, 0, 100000, `"412"`, `true`, missing field, unknown field, wrong
    `domain_id`, `contract_version` 2, unknown `reason_code`, 500, 404, 429, timeout ->
    unavailable; 413 and 422 are rejected, not unavailable (`test_s02_ac26_*`).
  - S02-AC-27: fallback then adapter -> estimate on attempt 2 after `sleep(2)`; always fallback
    -> exactly `FACTORY_MAX_ATTEMPTS` (3) requests, sleeps `[2, 4]`, unavailable with the last
    `reason_code`; never the fallback value (`test_s02_ac27_*`).
  - S02-AC-29: 303 to another origin -> no request reaches that origin, call unavailable;
    same-origin 307 followed with the headers; captured logs (all loggers at DEBUG, incl. the
    HTTP library), the raised error's `str`/`repr` and its fields contain neither the key nor
    the secret (`test_s02_ac29_*`).
  - S02-AC-32 (adapter part): 422 `invalid_request`, 422 `unknown_field`, 413 `body_too_large`
    and a validator divert (`fallback`, `diverted_by=out_of_bounds`) each raise rejected after
    exactly one request, with the code as detail (`test_s02_ac32_adapter_*`).
  - S02-AC-7 (adapter part): the factory adapter is the only component that sends HTTP
    (`test_s02_ac7_factory_adapter_posts_gateway`).
- Test command: `uv run pytest -q tests/unit/valuation/test_factory_specialist.py -k "s02_ac25_ or s02_ac26_ or s02_ac27_ or s02_ac29_ or s02_ac32_ or s02_ac7_"`
- Known gotchas:
  - Modal returns 303s for long requests; following them across origins would leak the proxy
    headers (factory insight, ADR-015). Never set `follow_redirects=True`.
  - The gateway error body is `{"error": {"code": str, "keys": [str]}}`; only key names, never
    values (factory `api/schemas.py`).
  - JSON `412.0` parses as float: whole-dollar check is `value == int(value)` on a non-bool
    number; reject strings even if numeric.
  - The fake clock / injected `sleep` keeps the 2 s + 4 s backoff out of unit test time.
  - Cold starts last 138-403 s: three attempts (~66 s worst case) will usually fail on a cold
    gateway; that is the designed outage path (node fails, SPEC-05 resumes later).
  - SecretStr: never format settings objects into messages; tests assert the literal secret
    string is absent from `caplog.text`.

### P02-T7: Stacker fit and versioning
- Action: `ml/fit_stacker.py` (ADR-004, R-05 §4):
  `fit_stacker(validation_estimates, min_n) -> StackerFit`: per category and global
  `LinearRegression(positive=True, fit_intercept=False)` on the three estimates (price space),
  weights through `normalise_weights` (all-zero -> 1/3 each); categories with fewer than `min_n`
  rows use the global weights, are omitted from per-category `weights` and listed in
  `fallback_categories` with their n; returns weights, per-category n, `min_n`.
  `build_version(fit, holdout_hash, sold_history_hash, classical_version, metrics, gate, now,
  data_window) -> stacker version record` (CR-2 model) with `stacker_version_id`, status
  `fitted`, `realised` 0, `realised_sales_hash` null.
- Owned paths: `src/relay_sourcing/ml/fit_stacker.py`, `tests/unit/valuation/test_stacker.py`
- Depends-on: P02-T1, P02-T2
- Skills: valuation-ml
- Acceptance:
  - S02-AC-13: weights non-negative and summing to 1; a category with n < `min_n` uses global
    and is listed in `fallback_categories`; constructed inputs where NNLS returns all zeros give
    1/3 each; no intercept (`test_s02_ac13_*`).
  - S02-AC-14 (unit, against the P00 in-memory `StackerStore` per CR-4): saved version has
    status `fitted`, content-derived id and every listed field; an identical fit saves no new
    row; earlier versions stay listed (`test_s02_ac14_*`).
  - S02-AC-30 (unit contract on the in-memory store, CR-4): activate -> exactly one active,
    previous superseded, actor/reason/injected time stamped; unknown id -> error, no change;
    `list_versions` includes `v0-equal` (`test_s02_ac30_*`).
  - S02-AC-2 (fit part): the fit receives only validation-slice rows
    (`test_s02_ac2_stacker_validation_only`).
- Test command: `uv run pytest -q tests/unit/valuation/test_stacker.py -k "s02_ac13_ or s02_ac14_ or s02_ac30_ or s02_ac2_"`
- Known gotchas:
  - sklearn's `positive=True` constrains coefficients, not the intercept; with
    `fit_intercept=False` there is none (R-05 gotcha 8). Raw NNLS weights need not sum to 1.
  - Convert estimates to float for sklearn inside `ml/`, back to Decimal only via
    `normalise_weights`; weights are stored as decimal strings.
  - On the 600-row set every category is below `STACKER_MIN_N=50`, so unit tests exercise the
    global fallback; add a constructed dataset for the per-category path.

### P02-T8: Valuation metrics and the evaluation loop
- Action:
  - `ml/metrics.py` (frozen metric definitions once approved, P8): `mae_ci(abs_errors, method,
    fallback, level, resamples, seed)` with `scipy.stats.bootstrap` (BCa, seeded generator,
    percentile fallback on degenerate or NaN interval, point estimate when all equal);
    `paired_gate(stack_err, best_err, tolerance_ratio, ...)`: bootstrap of per-item
    `|e_stack| - |e_best|`, passed iff CI upper <= `tolerance_ratio` x best MAE;
    `spearman(spread, abs_err)` (null when constant); `decile_table(spread, abs_err)` with numpy
    quantile edges (duplicate edges dropped, no pandas).
  - `ml/eval_valuation.py` (evaluation part): `estimate_rows(rows, ports, k, est_max_ratio,
    rag_max_tokens, allowance, sample)` -> per row the three estimates using comparables with
    `sold_before=row.sold_at`, `exclude_ids=[row.sold_id]` (S02-AC-5), the same RAG prompt,
    validation, one retry and bounds as the node (shared `domain/valuation.py` helpers; bound
    from the top comparable only, OQ-7), rows with an invalid or out-of-bounds estimate
    excluded and counted; `evaluate(holdout_estimates, weights, definition) -> ValuationReport`
    with per category and overall n, MAE + CI for specialist, RAG, classical and stacker, best
    single model per category, paired gate (n >= `min_n` gated, smaller flagged), calibration
    (Spearman, deciles), excluded counts, definition hash; `render_report(report) -> str` for
    `relay train`.
- Owned paths: `src/relay_sourcing/ml/metrics.py`, `src/relay_sourcing/ml/eval_valuation.py`,
  `tests/unit/valuation/test_metrics.py`
- Depends-on: P02-T1, P02-T3, P02-T4, P02-T7
- Skills: valuation-ml
- Acceptance:
  - S02-AC-21: report on the 600-row set (999 resamples) has, per category and overall and per
    model, n, MAE and a 95% CI with lo <= MAE <= hi; categories below `min_n` flagged; a
    constant error vector gives an interval equal to the point estimate
    (`test_s02_ac21_report_shape`, `test_s02_ac21_degenerate_percentile`).
  - S02-AC-22: constructed error vectors: stacker clearly better -> passed; clearly worse ->
    failed; within tolerance -> passed; n < 30 -> reported, flagged, not gated; best single
    chosen per category on the holdout (`test_s02_ac22_*`).
  - S02-AC-23: Spearman and decile table present; equal across two runs; monotone synthetic
    data gives rho > 0 and top-decile MAE > bottom-decile MAE (`test_s02_ac23_*`).
  - S02-AC-5 (loop part): every comparables call made by `estimate_rows` carries
    `sold_before == row.sold_at` and `exclude_ids == [row.sold_id]` (spy)
    (`test_s02_ac5_estimate_rows_cutoff`).
- Test command: `uv run pytest -q tests/unit/valuation/test_metrics.py -k "s02_ac21_ or s02_ac22_ or s02_ac23_ or s02_ac5_"`
- Known gotchas:
  - SciPy >= 1.15 takes `rng=` (SPEC-007) for `bootstrap`; `random_state` is deprecated: use
    `rng=np.random.default_rng(seed)` and check the signature on the pinned scipy.
  - BCa emits `DegenerateDataWarning` and NaN intervals on constant samples; catch the warning
    locally (P00 may run with warnings as errors) and fall back.
  - Metric definitions and the holdout are frozen (P8): never tune them, the resample count or
    the tolerance to pass a gate.
  - Spread calibration uses absolute spread vs absolute error as the spec states; do not switch
    to relative measures silently.

### P02-T9: `valuation-mcp` server and its client adapter
- Action:
  - `adapters/mcp_valuation.py` (ARCH-04): the tool I/O pydantic models (shared with the server:
    `ComparablesArgs`, `PriceArgs`, `ComparablesResult`, `PriceResult`, `ClassicalResult`,
    `ToolError` with codes `invalid_input`, `rejected`, `unavailable`, `model_unavailable`,
    `budget_refused`); `McpValuation(client_factory)` implementing `Comparables`,
    `PriceSpecialist` and `ClassicalPricer` over one MCP `Client` (stdio child in production,
    in-memory `Client(server)` in tests): validates `structured_content` with the result models
    (k bound, prices > 0), maps `rejected` -> CR-1 rejected error, `budget_refused` -> refused
    `Usage`, every other error, transport failure or malformed result -> CR-1 unavailable error
    (component named).
  - `mcp_servers/valuation.py` (ARCH-05, DESIGN §3.3, ADR-010): `build_server(deps:
    ValuationServerDeps) -> MCPServer` with exactly `price_specialist`, `comparables`,
    `price_classical`, each `ToolAnnotations(read_only_hint=True, open_world_hint=False)`;
    handlers re-validate every argument inside the handler (offer as strict `NormalisedOffer`,
    extra refused; `k` int 1..`COMPARABLES_K_MAX`, not bool; `sold_before` tz-aware ISO 8601;
    `exclude_ids` <= 1 id matching `^sh-[0-9]{7}$`; `allowance` per OQ-1); errors returned as
    `is_error` results with the spec's error shape and fixed messages; a catch-all maps any
    exception to `unavailable` without its text. No writes anywhere (read-only role).
  - `main()`: builds `ValuationSettings(_env_file=None)` and the `ValuationServerDeps` itself
    (ARCH-06: nothing imports `bootstrap`; ARCH-05: no `ml`): `FakeSpecialist` with
    `domain.valuation.reference_price` (CR-4) or `FactorySpecialist` per `SPECIALIST_PROVIDER`;
    `PgvectorComparables`; `XgbPricer`; LiteLLM or hashing embedder per `MODEL_PROVIDER`.
    Startup checks in order: S02-AC-31
    (factory provider with a missing `FACTORY_GATEWAY_URL` / `FACTORY_PROXY_KEY` /
    `FACTORY_PROXY_SECRET` -> stderr message naming the setting, exit 1, no value), then
    `check_index` against `SoldHistoryStore.meta()` (S02-AC-6), then classical artifact for the
    active version's `classical_model_version` (v0-equal -> `artifacts/classical/latest.json`
    pointer, OQ-8; missing or sha mismatch -> exit 1 with a hint to run `relay train`); logs
    to stderr only; serves stdio.
- Owned paths: `src/relay_sourcing/adapters/mcp_valuation.py`,
  `src/relay_sourcing/mcp_servers/valuation.py`, `tests/unit/valuation/test_valuation_mcp.py`
- Depends-on: P02-T4, P02-T5, P02-T6
- Skills: mcp-builder, security, python-architecture, model-adapters
- Acceptance (in-memory MCP `Client` against `build_server(fake deps)`, no sockets):
  - S02-AC-20: `list_tools` returns exactly the three names with read-only annotations; k 0,
    k 11, k `true`, naive `sold_before`, two `exclude_ids`, extra offer field, category not in
    the enum each give `invalid_input` with `field`; a dependency raising an exception with a
    planted path, SQL and secret string gives `unavailable` whose payload contains none of them
    and no traceback (`test_s02_ac20_*`).
  - S02-AC-31: for each of the three factory settings unset, startup refuses, the message names
    it and contains no setting value (`test_s02_ac31_*`).
  - S02-AC-6 (startup): meta with another embed model or width -> startup refused
    (`test_s02_ac6_server_start_refused`).
  - S02-AC-7: with fake deps no HTTP transport is constructed; the client adapter returns the
    fake specialist price (`test_s02_ac7_fake_no_network`).
  - S02-AC-18 (adapter part): a `budget_refused` tool error becomes `Usage.refused` with no
    price (`test_s02_ac18_budget_refused_mapped`).
  - S02-AC-28 (adapter part): `unavailable` and `model_unavailable` errors and a closed client
    raise the unavailable error (`test_s02_ac28_errors_mapped`).
  - S02-AC-32 (adapter part): `rejected` with `reason_code=unknown_field` raises the rejected
    error carrying the code (`test_s02_ac32_rejected_mapped`).
- Test command: `uv run pytest -q tests/unit/valuation/test_valuation_mcp.py -k "s02_ac20_ or s02_ac31_ or s02_ac6_ or s02_ac7_ or s02_ac18_ or s02_ac28_ or s02_ac32_"`
- Known gotchas:
  - `mcp>=2.3,<3`: `MCPServer`, `Client(server)`; the SDK no longer pre-validates arguments
    (R-02 §2): validate in the handler. Unexpected exceptions become a sanitised `-32603`;
    return structured `is_error` results for expected errors; catch both on the client.
  - stdout is the protocol channel: never `print()` in the server; log to stderr.
  - The stdio child gets only its env allow-list (CR-7); `cwd` without `.env`; `env_file=None`.
  - Annotations are hints, not access control; the trust boundary is the read-only DB role and
    the fact that no model gets these tools (ADR-012).
  - The SEC-Q2 import-linter contract names `mcp_servers.valuation`: never import
    `adapters.mcp_ops` or `mcp_servers.ops`.

### P02-T10: Value node
- Action: `graph/nodes/value.py` (ARCH-03, ARCH-08, SEC-Q2, SEC-Q3, SEC-Q4, IDEM-01): the node
  factory takes `ValueDeps` (CR-6) and returns the async node. For the run's `new_offer_ids` that
  have a `NormalisedOffer`, in order, one offer at a time:
  1. Re-validate the normalised offer; allowance = remaining run allowance minus usage so far
     (CR-12).
  2. `comparables.search(offer, k, allowance, sold_before=now())`; empty -> drop
     `no_comparables` (no further calls).
  3. `specialist.price(...)`; rejected error -> drop `specialist_rejected` with the gateway
     code as detail.
  4. `classical.price(...)`.
  5. RAG: `chat.complete_structured(RagEstimate, RAG_SYSTEM_PROMPT, rag_content(...),
     model_role="frontier", allowance)` with `RAG_MAX_TOKENS`; local re-validation and
     `check_rag`; removed ids logged with `offer_id` and count; on failure exactly one retry with
     the original inputs; still failing -> drop `rag_invalid` or `rag_no_valid_citation` (reason
     of the last attempt, OQ-10).
  6. `check_bounds` with `estimate_bound(offer.price, top comparable)`; violation -> drop
     `estimate_out_of_bounds`, detail names estimator and bound.
  7. `stackers.current(category)` -> weights and version; `blend`, `spread`, `confidence`;
     `Valuation` stamped with that version.
  - Any `Usage.refused` -> stop all further model calls, keep completed valuations, leave the
    rest unvalued and undropped, report the refused usage (S02-AC-18).
  - Unavailable error from any port or store -> re-raise (node fails, no drop for unvalued
    offers, S02-AC-28).
  - After the loop: `valuations.record_valuation` (upsert) for each valuation and
    `offers.record_dropped` for each drop, then return `{valuations, dropped, usage}` (field
    names per PLAN-00). Logs: ids, codes, counts, estimator, bound, `stacker_version`; never
    offer text or comparable prices (SEC-TRACE).
- Owned paths: `src/relay_sourcing/graph/nodes/value.py`,
  `tests/unit/valuation/test_value_node.py`
- Depends-on: P02-T1, P02-T4, P02-T7, P02-T9
- Skills: python-architecture, model-adapters, security, valuation-ml
- Acceptance (P00 fakes, in-memory stores, `InMemoryComparables`, `InMemorySaver` for the graph
  re-run case):
  - AC-6: three offers -> three `Valuation`s with all three estimates, blended equal to
    `blend(...)` with the active weights, spread, confidence, 1..k comparables, non-empty cited
    ids, `stacker_version`; spies show exactly one specialist, one classical, one comparables and
    one chat call per offer; an empty input makes no call and returns an empty update
    (`test_ac06_*`).
  - S02-AC-8: scripted RAG citing one foreign id -> stored `rag_cited_ids` subset of the given
    ids, one log record with `offer_id` (`test_s02_ac8_node_*`).
  - S02-AC-9: extra field / missing price / too many ids twice -> exactly two chat calls, drop
    `rag_invalid`; only-foreign ids twice -> `rag_no_valid_citation`; invalid then valid -> valued
    (`test_s02_ac9_node_*`).
  - S02-AC-10: specialist above the bound and classical at 0 each drop the offer with
    `estimate_out_of_bounds` naming the estimator and the bound (`test_s02_ac10_node_*`).
  - S02-AC-11: a category with own weights uses them; a category without uses `__global__`; the
    valuation records the same version id (`test_s02_ac11_node_*`).
  - S02-AC-15: state valuations and the `ValuationStore` spy rows carry the version returned by
    `current`, incl. `v0-equal`; an activation between two offers gives each offer the version
    it actually used (`test_s02_ac15_*`).
  - S02-AC-16: running the node twice for the same offers (second run with a different scripted
    RAG price) leaves one stored valuation per `offer_id`, equal to the second run's state
    (`test_s02_ac16_*`).
  - S02-AC-17: one offer with no comparables among three -> one drop at stage `value` with code,
    two valuations (`test_s02_ac17_*`).
  - S02-AC-18: an allowance that covers two offers -> two valuations, the refused usage in the
    update, no further spy calls, the third offer neither valued nor dropped
    (`test_s02_ac18_*`).
  - S02-AC-19: `FakeChat` adversarial mode over the fixture offers -> every valuation in state
    and store passes the `Valuation` invariants, cited ids within the given set, estimates
    within bounds; no extra fields persisted (`test_s02_ac19_*`).
  - S02-AC-28: specialist, RAG, embedder (comparables), classical and `ValuationStore` raising
    the unavailable error each make the node raise with no `value` drop recorded; re-running
    after recovery values every offer once (`test_s02_ac28_*`).
  - S02-AC-32: specialist rejected (422 `invalid_request`, 422 `unknown_field`, 413, validator
    divert) for one of three offers -> one call for that offer, one drop
    `specialist_rejected` with the code as detail, two valuations, node succeeds
    (`test_s02_ac32_*`).
- Test command: `uv run pytest -q tests/unit/valuation/test_value_node.py -k "ac06 or s02_ac8_ or s02_ac9_ or s02_ac10_ or s02_ac11_ or s02_ac15_ or s02_ac16_ or s02_ac17_ or s02_ac18_ or s02_ac19_ or s02_ac28_ or s02_ac32_"`
- Known gotchas:
  - The node imports only `domain`, `ports`, `langgraph` (ARCH-03); the deps dataclass has no
    `OpsClient` or `FeedsClient` field (SEC-Q2 deps test is P00's; keep it green).
  - A node that raises applies no state update in LangGraph, so persisting at the end plus
    upserts keeps rows equal to state on re-run (S02-AC-16); drops use the `(run_id, stage,
    offer_id)` idempotency key of `OfferStore.record_dropped`.
  - Allowance refusal is not an outage and not a drop (X4, X15): the guard (P05) turns
    `Usage.refused` into `budget_*`.
  - Never paste the invalid model output into the retry (SEC-Q3); never put the offer price in
    the RAG prompt (spec #18).
  - Sequential offers keep usage accounting exact; a cold gateway costs ~66 s on the first
    offer, within `NODE_TIMEOUT_S` 120.

### P02-T11: `relay train` and full evaluation runs
- Action: `bootstrap/train.py` `main(argv) -> int` (`relay train [--sample N]`) with a testable
  core `run_train(deps, definition_bytes, categories, sample, out, actor, now) -> int`:
  1. `load_definition` (refused -> exit 1, message names the problem); hash printed.
  2. Read sold history; empty -> exit 1 with "run relay synth".
  3. Slice by date; train classical on train rows (T5); persist the artifact via
     `xgb_pricer.save_artifact` and update `artifacts/classical/latest.json`.
  4. `estimate_rows` on validation and holdout rows (T8) with ports: specialist (fake or factory
     per settings), comparables (pgvector in-process, or in-memory in tests), the new classical
     model, chat (fake or LiteLLM); with `MODEL_PROVIDER=litellm` or `SPECIALIST_PROVIDER=
     factory`, a `random.Random(seed)` sample of `TRAIN_SAMPLE` rows per slice (`--sample`
     overrides); an allowance capped at `TRAIN_MAX_COST_USD` (refusal -> exit 1, nothing
     stored, OQ-14); header notes that gateway spend is outside Relay budgets when factory.
  5. `fit_stacker` on validation estimates; `evaluate` on holdout with the candidate weights.
  6. `build_version` + `StackerStore.save(status="fitted")`; gate passed ->
     `activate(version, actor="os:<user>", reason="relay train: gate passed")`, print
     `stacker_version <id> active`, exit 0; failed -> store `rejected`, print `gate failed:
     <categories>; active version unchanged (<id>)`, exit 1. Prints the per-category table and
     calibration summary first. Exit 2 on usage error.
  - Eval-marked full runs on the 20,000-row frozen definition with fakes in
    `tests/unit/valuation/test_eval_full.py` (`pytestmark = pytest.mark.eval`, OQ-3).
- Owned paths: `src/relay_sourcing/bootstrap/train.py`, `tests/unit/valuation/test_train_cli.py`,
  `tests/unit/valuation/test_eval_full.py`
- Depends-on: P02-T3, P02-T4, P02-T5, P02-T6, P02-T7, P02-T8
- Skills: valuation-ml, python-architecture, security
- Acceptance:
  - S02-AC-2: across one `run_train` on the 600-row set, classical training ids, stacker fit ids
    and holdout evaluation ids are disjoint and match their slices
    (`test_s02_ac2_train_pipeline_slices_disjoint`).
  - S02-AC-3: missing / invalid definition or category mismatch -> exit 1 and nothing stored;
    the stored version and the report carry the definition sha256 (`test_s02_ac3_train_*`).
  - S02-AC-14: identical second run stores no new row and prints the same id; a run on
    different data adds a version and both are listed (`test_s02_ac14_train_*`).
  - S02-AC-22 (CLI part): a gate-failing run (constructed estimates) stores `rejected`, keeps
    the previous active version and exits 1; passing exits 0 and activates
    (`test_s02_ac22_train_exit_codes`).
  - S02-AC-24: two full pipeline runs (synth -> train -> fit -> eval) on the 600-row set with
    seed 7 give identical classical predictions, weights, version id and metrics
    (`test_s02_ac24_pipeline_deterministic`).
  - S02-AC-21/22/23 (eval): on the 20,000-row frozen definition with fakes, the report has every
    category, MAE and 95% CI per model, calibration, and the stacker gate passes overall and in
    every category with n >= 30 (`test_s02_ac21_full_report`, `test_s02_ac22_full_gate_passes`,
    `test_s02_ac23_full_calibration`, marker `eval`).
- Test command: `uv run pytest -q tests/unit/valuation/test_train_cli.py -k "s02_ac2_ or s02_ac3_ or s02_ac14_ or s02_ac22_ or s02_ac24_"` and `uv run pytest -q -m eval tests/unit/valuation/test_eval_full.py -k "s02_ac21_ or s02_ac22_ or s02_ac23_"`
- Known gotchas:
  - Never change the holdout, metric definitions, resamples or tolerance to make the eval pass
    (P8). If the full gate fails with fakes, report it as a finding (it may need a fake error
    profile change in P00, CR-4) instead of tuning.
  - Determinism: fixed `n_jobs=1`, seeded sample, seeded bootstrap, Decimal arithmetic,
    sorted iteration; the version id excludes `fitted_at`.
  - Classical early stopping uses only train rows; the stacker never sees train or holdout rows.
  - The full eval run trains XGBoost on ~14,000 rows x ~1,700 features single-threaded:
    minutes, which is why it is `eval`-marked.
  - The actor string is `os:` + `getpass.getuser()`; never log settings or DB URLs.

### P02-T12: Valuation wiring, demo path and live test
- Action: `bootstrap/wire_valuation.py` `provide(...)` (P00 stub signature kept, CR-6/CR-7)
  (ARCH-06, SEC-SECRET):
  - Without Postgres (`relay demo` default, unit tests): in-memory 600-row history generated with
    `RELAY_SEED` and embedded by the `HashingEmbedder`, `InMemoryComparables`, `FakeSpecialist`
    with `reference_price` and a seeded per-category bias (CR-4), the P00 fixed-table classical
    fake, the P00 in-memory `StackerStore` (`v0-equal`) and `ValuationStore`, and `FakeChat`
    with the RAG heuristic handler `rag_heuristic(system, content)` defined here (median of the
    given comparables' sold prices with a condition adjustment, citing every given id; spec
    #29, CR-4).
  - With Postgres: spawns `valuation-mcp` through the P00 child spawner with
    `VALUATION_CHILD_ENV` = `RELAY_DATABASE_URL` (valuation role), `RELAY_MODEL_PROVIDER`,
    `RELAY_EMBED_MODEL`, `RELAY_EMBED_DIMS`, `RELAY_OPENAI_API_KEY`, `RELAY_SPECIALIST_PROVIDER`,
    `RELAY_FACTORY_GATEWAY_URL`, `RELAY_FACTORY_PROXY_KEY`, `RELAY_FACTORY_PROXY_SECRET`,
    `RELAY_FACTORY_TIMEOUT_S`, `RELAY_FACTORY_MAX_ATTEMPTS`, `RELAY_COMPARABLES_K_MAX`,
    `RELAY_ARTIFACTS_DIR`, `RELAY_SEED`, `RELAY_NOW`, `LITELLM_LOCAL_MODEL_COST_MAP` (no
    Anthropic key, no Slack tokens, no LangSmith key); `McpValuation` for the three ports;
    `PostgresStackerStore` and `PostgresValuationStore` on the worker app pool; the worker
    `ChatModel` for RAG.
  - `tests/live/test_valuation_factory.py` (`@pytest.mark.live`, skipped unless the factory
    settings are present): one fixture offer through `FactorySpecialist` against the real
    gateway; asserts an `adapter` estimate ending `.00` or the unavailable error, never a
    fallback value.
- Owned paths: `src/relay_sourcing/bootstrap/wire_valuation.py`,
  `tests/unit/valuation/test_wire_valuation.py`, `tests/live/test_valuation_factory.py`
- Depends-on: P02-T9, P02-T10, P02-T11
- Skills: python-architecture, security, model-adapters, mcp-builder
- Acceptance:
  - AC-6 (demo path): `provide` without Postgres plus the value node values the P00 demo offers
    with `v0-equal`, three estimates each (`test_ac06_wired_demo_values`).
  - S02-AC-7: default settings build `FakeSpecialist` and no HTTP client (a guard transport
    raising on use is never constructed); `SPECIALIST_PROVIDER=factory` builds
    `FactorySpecialist` with the configured URL; the child env allow-list contains no
    `ANTHROPIC`, `SLACK` or `LANGSMITH` key (`test_s02_ac7_*`); live:
    `test_s02_ac7_live_factory_one_offer`.
- Test command: `uv run pytest -q tests/unit/valuation/test_wire_valuation.py -k "ac06 or s02_ac7_"`; live only on user request: `uv run pytest -q -m live tests/live/test_valuation_factory.py -k s02_ac7_live`
- Known gotchas:
  - Settings are instantiated inside functions, never at import; tests build them with
    `_env_file=None`; secrets stay `SecretStr` until the HTTP send.
  - The factory proxy key and secret go only to the `valuation-mcp` child env (and to
    `relay train` per CR-5); never to feeds-mcp, ops-mcp or the worker's own settings.
  - The live test never runs in the default suite (`-m 'not live'` in addopts) and never in
    `make check`.

## AC coverage

| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-6 | P02-T10, P02-T12 | `test_ac06_*` | unit |
| S02-AC-1 | P02-T3 | `test_s02_ac1_*`, `test_s02_ac1_pg_*` | unit, integration |
| S02-AC-2 | P02-T3, P02-T5, P02-T7, P02-T11 | `test_s02_ac2_*` | unit |
| S02-AC-3 | P02-T3, P02-T11 | `test_s02_ac3_*` | unit |
| S02-AC-4 | P02-T1, P02-T4 | `test_s02_ac4_*`, `test_s02_ac4_pg_*` | unit, integration |
| S02-AC-5 | P02-T4, P02-T8 | `test_s02_ac5_*` | unit |
| S02-AC-6 | P02-T4, P02-T9 | `test_s02_ac6_*`, `test_s02_ac6_pg_*` | unit, integration |
| S02-AC-7 | P02-T6, P02-T9, P02-T12 | `test_s02_ac7_*`, `test_s02_ac7_live_*` | unit, live |
| S02-AC-8 | P02-T1, P02-T10 | `test_s02_ac8_*` | unit |
| S02-AC-9 | P02-T1, P02-T10 | `test_s02_ac9_*` | unit |
| S02-AC-10 | P02-T1, P02-T10 | `test_s02_ac10_*` | unit |
| S02-AC-11 | P02-T1, P02-T10 | `test_s02_ac11_*` | unit |
| S02-AC-12 | P02-T1 | `test_s02_ac12_*` | unit |
| S02-AC-13 | P02-T7 | `test_s02_ac13_*` | unit |
| S02-AC-14 | P02-T1, P02-T2, P02-T7, P02-T11 | `test_s02_ac14_*`, `test_s02_ac14_pg_*` | unit, integration |
| S02-AC-15 | P02-T2, P02-T10 | `test_s02_ac15_*`, `test_s02_ac15_pg_*` | unit, integration |
| S02-AC-16 | P02-T2, P02-T10 | `test_s02_ac16_*`, `test_s02_ac16_pg_*` | unit, integration |
| S02-AC-17 | P02-T10 | `test_s02_ac17_*` | unit |
| S02-AC-18 | P02-T9, P02-T10 | `test_s02_ac18_*` | unit |
| S02-AC-19 | P02-T10 | `test_s02_ac19_*` | unit |
| S02-AC-20 | P02-T2, P02-T9 | `test_s02_ac20_*` | unit, integration |
| S02-AC-21 | P02-T8, P02-T11 | `test_s02_ac21_*` | unit, eval |
| S02-AC-22 | P02-T8, P02-T11 | `test_s02_ac22_*` | unit, eval |
| S02-AC-23 | P02-T8, P02-T11 | `test_s02_ac23_*` | unit, eval |
| S02-AC-24 | P02-T5, P02-T11 | `test_s02_ac24_*` | unit |
| S02-AC-25 | P02-T1, P02-T6 | `test_s02_ac25_*` | unit |
| S02-AC-26 | P02-T6 | `test_s02_ac26_*` | unit |
| S02-AC-27 | P02-T6 | `test_s02_ac27_*` | unit |
| S02-AC-28 | P02-T9, P02-T10 | `test_s02_ac28_*` | unit |
| S02-AC-29 | P02-T6 | `test_s02_ac29_*` | unit |
| S02-AC-30 | P02-T2, P02-T7 | `test_s02_ac30_*`, `test_s02_ac30_pg_*` | unit, integration |
| S02-AC-31 | P02-T9 | `test_s02_ac31_*` | unit |
| S02-AC-32 | P02-T6, P02-T9, P02-T10 | `test_s02_ac32_*` | unit |

Note: `-k` selections use a trailing underscore (`s02_ac1_`) so `s02_ac1` never matches
`s02_ac10..19`.

## Open questions

Change requests to PLAN-00 are CR-n; other planning decisions and spec gaps are OQ-n.

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| CR-1 | Port error and refusal contract for the valuation ports: how `PriceSpecialist`, `ClassicalPricer`, `Comparables` signal outage, input rejection, embedding refusal and allowance refusal. | P00 defines in `domain/models.py`: `EstimatorUnavailable(component, reason_code)`, `SpecialistRejected(reason_code)`, `EmbeddingMismatch(detail)` (subclass of unavailable), and every model-backed result carries `usage` with `refused` set and a `None` value on an allowance refusal (same convention as `Completion[T]`). Fakes can be scripted to raise each. | S02-AC-6, -18, -26..28, -32; T6, T9, T10. |
| CR-2 | Stacker contracts: `StackerWeights` alone cannot carry the `stacker_versions` row. | P00 adds `StackerVersion` (all spec row fields; status enum `fitted|active|rejected|superseded`) and `UnknownStackerVersion`; `StackerStore.current(category) -> StackerWeights(stacker_version, specialist, rag, classical, used_global)`; `save(version: StackerVersion) -> bool` (inserted), `list_versions() -> list[StackerVersion]`, `activate(version, actor, reason, now)` raising `UnknownStackerVersion` (or `now` injected at construction). | S02-AC-11, -14, -15, -30; SPEC-06 refit uses the same. |
| CR-3 | `SoldHistoryStore` needs more than `write(rows)` / `read(split)`. | P00 adds `SoldHistoryRow` (spec row incl. embedding) and methods `write(rows) -> int`, `replace(rows) -> int`, `read(sold_from: datetime | None, sold_before: datetime | None) -> list[SoldHistoryRow]`, `meta() -> SoldHistoryMeta(count, seeds, embed_models, dims)`; the in-memory fake implements all. | S02-AC-1, -2, -6; T2, T3, T11. |
| CR-4 | Fakes needed for P02 semantics: (a) `FakeChat` per-(model_role, schema) handler registration so P02 registers the RAG heuristic (spec #29); (b) adversarial mode for the RAG schema including foreign `cited_ids`, a price above any bound, 0.01, extra fields and oversize ids; (c) `FakeSpecialist` accepting an injectable `price_fn` and seed (P02 passes `reference_price` x seeded category bias); (d) the in-memory `StackerStore` seeded with `v0-equal` active and implementing S02-AC-14/-30 semantics (content-id idempotent save, atomic activate, unknown -> error); (e) spies on every fake. | As listed; if (c) is refused, the fake specialist stays category/brand/condition-only and the hermetic gate relies on RAG and classical. | S02-AC-14, -19, -21..23, -30, AC-6; T7, T10, T11, T12. |
| CR-5 | Settings: X20 values exist (`STACKER_MIN_N`, `COMPARABLES_K`, `COMPARABLES_K_MAX`, `RAG_MAX_TOKENS`, `TRAIN_SAMPLE`, `TRAIN_MAX_COST_USD`, `FACTORY_TIMEOUT_S`, `FACTORY_MAX_ATTEMPTS`), but P02 also needs `RELAY_HOLDOUT_FILE` (default `eval/valuation/holdout-v1.json`), `RELAY_ARTIFACTS_DIR` (default `artifacts`), an embedding entry in the cost price table, and a settings class for `relay synth` / `relay train` (not in BLUEPRINT §8). | Add the two settings; add `TrainSettings` (bootstrap synth/train): `DATABASE_URL` of an owner/train role that writes `sold_history` and `stacker_versions`, model keys, and the factory key/secret only when `SPECIALIST_PROVIDER=factory` (needed for D4 sampled specialist estimates); BLUEPRINT §8 gains this row. | T3, T11, T12; SEC-SECRET. |
| CR-6 | `ValueDeps` in `graph/build.py`. | Fields: `comparables: Comparables`, `specialist: PriceSpecialist`, `classical: ClassicalPricer`, `chat: ChatModel`, `stackers: StackerStore`, `valuations: ValuationStore`, `offers: OfferStore` (for `record_dropped`, as normalise does), `now`, `k`, `est_max_ratio`, `rag_max_tokens`; no `OpsClient`, `FeedsClient`, `Alerts`. `wire_valuation.provide(...)` returns these ports with the P00 stub signature. | T10, T12; SEC-Q2. |
| CR-7 | MCP child spawning in `bootstrap/common.py` must accept a per-server module path and env allow-list from the wiring module. | `spawn_mcp(module, env_keys, cwd)` (or equivalent) used by `wire_valuation`; `cwd` without `.env`. | T9, T12; ADR-010, SEC-SECRET. |
| CR-8 | DB role provisioning: BLUEPRINT puts "DB roles" in 003 (P04, wave 2), but 002 must grant `relay_valuation` read-only and `relay_app` valuation writes, and migrations may apply out of order. | Each migration creates the NOLOGIN group roles it grants to, idempotently; P00 (compose init / `relay db migrate`) owns LOGIN users and passwords (never in SQL files). | T2; S02-AC-20; §8 roles. |
| CR-9 | pgvector type registration on pool connections. | P00's `adapters/postgres/pool.py` accepts a `configure` hook (`register_vector_async`); fallback: P02 adapters cast `%s::vector` and parse `embedding::text`. | T2, T4. |
| CR-10 | Async HTTP client for the factory adapter: `mcp` 2.x moved to `httpx2` (R-02); P01's fetcher needs the same choice. | PLAN-00 pins one client library with an in-process mock transport (`MockTransport` or equivalent) for hermetic tests; P02 uses it with `follow_redirects=False`, `trust_env=False`. | T6. |
| CR-11 | Dependencies and type checking: `numpy`, `scipy`, `scikit-learn`, `xgboost`, `pgvector` pinned; mypy overrides for untyped `xgboost`, `sklearn`, `scipy`, `pgvector`; `filterwarnings` policy compatible with catching `DegenerateDataWarning`. | Add to `pyproject.toml` (P00). No pandas needed (OQ-5). | T4, T5, T7, T8. |
| CR-12 | Allowance inside a node: how the value node derives the remaining run allowance and reduces it per call (P05's `domain/budget.py` is concurrent in wave 1). | P00 provides `Allowance.from_state(budget, usage)` (or equivalent) and `Allowance.after(usage) -> Allowance` in `domain/models.py`. | S02-AC-18; T10, T8. |
| CR-13 | State update shape for the value node: `valuations` reducer and the usage convention. | `valuations: dict[offer_id, Valuation]` merged by key (overwrite); `dropped` additive; usage per the PLAN-00 convention. | T10; S02-AC-16. |
| CR-14 | `DroppedOffer.reason` for stage `value`: if PLAN-00 types reasons as a closed enum, it must include `no_comparables`, `rag_invalid`, `rag_no_valid_citation`, `estimate_out_of_bounds`, `specialist_rejected`. | Add them; `detail` holds the gateway code, or estimator and bound. | S02-AC-9, -10, -17, -32. |
| OQ-1 | The spec lists a `budget_refused` tool error, but the tool argument examples carry no allowance, so `valuation-mcp` cannot refuse on the run budget. | Each tool takes a required `allowance` object (`tokens`, `cost_usd`) from the client adapter; the server's embedder checks it and returns `budget_refused`. | S02-AC-18, -20; T9. |
| OQ-2 | The spec's error-shape text lists only the three gateway HTTP codes as `rejected` `reason_code`s, while S02-AC-32 and D20 also make validator diverts `rejected`. | `rejected.reason_code` / drop detail = the validator reason (`diverted_by`) for diverts. | S02-AC-32; T6, T9. |
| OQ-3 | BLUEPRINT gives `tests/eval/**` to P06, but SPEC-02 needs `eval`-marked full runs for S02-AC-21..23. | P02's eval tests live in `tests/unit/valuation/test_eval_full.py` with `pytestmark = pytest.mark.eval`; excluded from the default run by marker. | T11; DoD commands. |
| OQ-4 | `relay train` and `relay synth` need Postgres in production; unit tests use injected in-memory ports through `run_train` / `run_synth`. | As planned; an integration test runs `relay synth` against docker Postgres. | T3, T11. |
| OQ-5 | Skill and R-05 recommend `enable_categorical=True` with pandas DataFrames. | One-hot categoricals with an `__unknown__` bucket from saved vocabularies, numpy input, no pandas (avoids a dependency and the unseen-category error). Recorded deviation from the skill text. | T5. |
| OQ-6 | DESIGN §3.2 says "description embedding", but sold-history rows have no description. | Embed `title | brand | category | condition` for rows, live offers and the classical pricer (train/serve parity). | T1, T4, T5. |
| OQ-7 | Training and holdout rows have no offer price for the S02-AC-10 bound. | Bound = `EST_MAX_RATIO` x top comparable price; rows with an invalid or out-of-bounds estimate are excluded from fit and evaluation and their counts reported. | T8, T11; S02-AC-21. |
| OQ-8 | Which classical artifact `valuation-mcp` loads while `v0-equal` (null `classical_model_version`) is active. | `artifacts/classical/latest.json` written by the last `relay train`; none -> refuse to start with the `relay train` hint. | T9, T11; edge cases. |
| OQ-9 | Unknown `reason_code` from the gateway (outside the factory's closed vocabulary as of the pinned contract). | Treated as a response schema failure -> unavailable (outage, retried), never as a rejection. | S02-AC-26; T6. |
| OQ-10 | When the two RAG attempts fail differently (schema, then citation), which drop reason applies. | The reason of the last attempt. | S02-AC-9; T10. |
| OQ-11 | Spec tool examples show embedding usage on `price_classical`, but also say "each offer is embedded once per value-node call". | Embeddings cached by text sha256 inside the `valuation-mcp` process; a cache hit reports zero usage. | S02-AC-18; T5, T9. |
| OQ-12 | "Byte-identical rows" with a real embedder. | `sold_history_hash` covers every row field except `embedding` and `embed_model`; byte identity of embeddings is asserted only with the hashing embedder. | S02-AC-1, -24; T3. |
| OQ-13 | Which `embed_model` to record when the hashing fake embeds the history. | The fake's own id from `Usage.model` (e.g. `fake/hashing-1536`), so switching to a real embedder against a fake-embedded index trips S02-AC-6. | S02-AC-6; T3, T9. |
| OQ-14 | Exit code and storage when `relay train` hits `TRAIN_MAX_COST_USD`. | Exit 1, no version stored, message names the cap. | T11. |
| OQ-15 | Redirect handling details for the gateway (hop limit, method change). | Max 3 hops; 307/308 re-POST, 301/302/303 -> GET; cross origin -> unavailable without a request. | S02-AC-29; T6. |
| OQ-16 | `invalid_input` from `valuation-mcp` for an offer the node already validated. | Treated as unavailable (node fails, resumable), since it signals a contract bug, not offer content. | S02-AC-28; T9, T10. |
| OQ-17 | BLUEPRINT §2 lists `domain/valuation.py` as feature builder, blend, spread, confidence and bounds; this plan also puts the RAG schema/prompt helpers, the gateway field mapping, the version-id hash and the synthetic price catalogue (`reference_price`) there, because `ml/`, `graph/`, `adapters/` and `mcp_servers/` all need them and only `domain` is importable by all four. | Accept as a scope note (same owner, same layer rules); no BLUEPRINT change needed unless the architecture reviewer objects. | T1, T3, T6, T9, T10. |

## Definition of done
- [ ] `uv run ruff check src/relay_sourcing/domain/valuation.py src/relay_sourcing/graph/nodes/value.py src/relay_sourcing/adapters/factory_specialist.py src/relay_sourcing/adapters/pgvector_comparables.py src/relay_sourcing/adapters/xgb_pricer.py src/relay_sourcing/adapters/mcp_valuation.py src/relay_sourcing/adapters/postgres/valuation.py src/relay_sourcing/adapters/postgres/sold_history.py src/relay_sourcing/mcp_servers/valuation.py src/relay_sourcing/ml/synth_sold_history.py src/relay_sourcing/ml/train_xgb.py src/relay_sourcing/ml/fit_stacker.py src/relay_sourcing/ml/metrics.py src/relay_sourcing/ml/eval_valuation.py src/relay_sourcing/bootstrap/wire_valuation.py src/relay_sourcing/bootstrap/synth.py src/relay_sourcing/bootstrap/train.py tests/unit/valuation tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py tests/integration/test_valuation_synth.py tests/integration/test_valuation_comparables.py tests/live/test_valuation_factory.py`
- [ ] `uv run ruff format --check` on the same paths
- [ ] `uv run lint-imports`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval and not live"`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py tests/integration/test_valuation_synth.py tests/integration/test_valuation_comparables.py`
- [ ] `uv run pytest -q -m eval tests/unit/valuation/test_eval_full.py`
- [ ] `uv run pytest --collect-only -q -m "live or not live" tests/unit/valuation tests/integration tests/live -k "ac06 or s02_ac"` lists at least one test for AC-6 and each of S02-AC-1..32
- [ ] The python-architecture §7 greps print nothing for P02 paths (clock reads, `hash(`, floats in `domain`, f-string SQL, `tools=`), and a SEC-SECRET pattern scan over P02 paths finds nothing
- [ ] No file changed outside the P02 owned paths
