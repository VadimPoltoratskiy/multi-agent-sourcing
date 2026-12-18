# PLAN-SPEC-02: Valuation ensemble (specialist, RAG comparables, classical, stacker)
Status: approved (Gate 2, 2026-12-18)
Spec: specs/SPEC-02-valuation.md
Binding inputs: docs/BLUEPRINT.md revision 6; plans/PLAN-00-foundation.md Appendix A (A1..A17);
plans/CROSS-PLAN-DECISIONS.md P1..P31. Where Appendix A and SPEC-02 disagree, the spec wins and
the conflict is listed as a finding (F-n) under Open questions.

Revision 3 (2026-12-18): closes CROSS-PLAN P31 for P02 and aligns with P16-P30.
- Public names now match what PLAN-SPEC-06 imports (PD19, rewritten):
  - `domain/valuation.stacker_version_id`;
  - `ml/fit_stacker.fit_stacker`, `build_version` with realised-sales inputs, `EstimateRow`;
  - `ml/metrics.mae_ci`, `paired_gate`, `spearman`, `decile_table`;
  - `ml/eval_valuation.estimate_rows` (returns its summed usage) and `evaluate`;
  - `ml/synth_sold_history.draw_price(..., definition)`, a per-item draw.
- The 002 `relay_learn` grants get a role test.
- Settings: non-secret values come from `PolicySettings` (P16). Pools use the keys `"app"` /
  `"checkpoint"`, and spawning uses `spawn(name, extra)` (P17). Factory secrets live only in
  the valuation-mcp child (P18).
- Other decisions applied: P22 (guard retries), P27 (import contracts), P28 (RAG price and
  effort), P29 (offline run ids). They resolve former F1, F2, F3, Q1, Q2, Q3, Q4 and Q5.

Revision 4 (2026-12-18): call sites conformed to PLAN-00 revision 3 Appendix A (final, binding).
- `WireContext.policy` is the A13.2 field name (Q6 resolved and removed). Q7 is closed by
  PLAN-SPEC-06 T3, which binds `draw_price` with the holdout definition.
- `mcp_servers/valuation.py` reads only `ValuationSettings`, which carries its allow-listed
  non-secret values; MCP children never load `PolicySettings` (A3, A13.6, PLAN-00 Q29c).
- `child_env(kind, extra, *, settings, policy, secrets=None, base_env=None)` and
  `spawn_mcp(kind, env, stack, *, run_root=None)` (A13.1, A13.3) at the `relay train` call site;
  offline allowances use `offline_allowance(command, at, *, max_tokens, max_cost_usd)` (A4.2,
  P29); `open_runtime(*, settings, mode, postgres, now=None, policy=None)` in T12 tests.
Phases: P02
Execution mode: multi
Depends-on phases: P00

Revision 5 (2026-12-18): applies CROSS-PLAN round 3 (R1, R5) and the plan reviews
(`verifications/ARCH-REVIEW-PLANS-00-03-plan.md` #1-#8; `SEC-REVIEW-PLANS-00-03-plan.md` #5, #6).
Binding layout: BLUEPRINT revision 6.
- T7 (CRITICAL): `build_version` builds `rows` exactly per A4.5 (`validation_slice`,
  `realised`, `per_category`); train/holdout counts move to `metrics["row_counts"]`; new
  `test_s02_ac14_build_version_rows_shape`.
- T5: `adapters/xgb_pricer.save_artifact` takes primitives (`version`, `ubj`, `metadata`), so
  adapters never import `ml` (ARCH-04).
- T1: `classical_features` returns `None` for a missing year (no `math.nan` in domain); new
  `test_s02_ac9_rag_content_untrusted_block`; test builders move to the plain module
  `tests/unit/valuation/valuation_data.py`, which integration files load by path.
- T6/T9: the gateway URL must be `https` without userinfo (adapter `ValueError`, valuation-mcp
  refuses to start); new `http://` cases under S02-AC-31.
- T10: `ValueDeps` comes from `graph/deps.py` (R1); `ValuePolicy` stays in `domain/models.py`.
- T12: `test_ac06_wired_demo_values` calls `provide` + `make_value` directly; the
  `open_runtime` demo check is post-wave.
- T2-T4 and DoD: integration databases from `pg_db_factory(only=["001_core",
  "002_valuation"])`; per-phase scoped gates and the post-wave full-tree gate (R5).

## Goal

Value every new normalised offer with the factory-gateway (or fake) specialist, a frontier-model
estimate over 5 comparables from Relay's own synthetic sold history, and an XGBoost classical
pricer, blended by a per-category non-negative stacker that is fitted on a frozen time split,
versioned and activated atomically, with spread and confidence as uncertainty (AC-6,
S02-AC-1..32). All model and gateway output is validated and bounded; outages fail the node
resumably; synthesis, training, fitting and evaluation are deterministic and hermetic with fakes.

## Phase P02: Valuation (wave 1)

Owned paths (BLUEPRINT §2 rev 6, expanded):
- `migrations/002_valuation.sql`
- `eval/valuation/**` (this plan creates `eval/valuation/holdout-v1.json`)
- `src/relay_sourcing/domain/valuation.py`
- `src/relay_sourcing/graph/nodes/value.py` (replaces the P00 stub body; `make_value` signature
  kept)
- `src/relay_sourcing/adapters/factory_specialist.py`
- `src/relay_sourcing/adapters/pgvector_comparables.py`
- `src/relay_sourcing/adapters/xgb_pricer.py`
- `src/relay_sourcing/adapters/mcp_valuation.py`
- `src/relay_sourcing/adapters/postgres/valuation.py`
- `src/relay_sourcing/adapters/postgres/sold_history.py`
- `src/relay_sourcing/mcp_servers/valuation.py` (replaces the P00 stub body)
- `src/relay_sourcing/ml/synth_sold_history.py`, `ml/train_xgb.py`, `ml/fit_stacker.py`,
  `ml/metrics.py`, `ml/eval_valuation.py`
- `src/relay_sourcing/bootstrap/wire_valuation.py` (replaces the P00 stub body; `provide(ctx)`
  signature kept), `bootstrap/synth.py`, `bootstrap/train.py`
- `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
  `tests/live/test_valuation_*.py`

Not owned (read or call only): every P00 file, in particular `ports.py`, `domain/models.py`,
`domain/text.py`, `domain/ids.py`, `config.py`, `graph/state.py`, `graph/build.py`,
`adapters/fakes.py`, `adapters/litellm_models.py`, `adapters/postgres/pool.py|migrate.py|
checkpointer.py|offers.py`, `bootstrap/common.py`, `bootstrap/demo.py`, `cli.py`,
`config/categories.yaml`, `tests/conftest.py`, `pyproject.toml`. A gap there is a change request
(Open questions), never a local edit.

Concurrent phases in this wave (disjoint; never edit their paths):
- **P01 scout**: `fixtures/feeds/**`; `src/relay_sourcing/domain/scout_rules.py`;
  `graph/nodes/scout.py`, `dedup.py`, `normalise.py`; `adapters/mcp_feeds.py`,
  `adapters/fetch.py`; `mcp_servers/feeds.py`; `bootstrap/wire_scout.py`; `tests/unit/scout/**`,
  `tests/integration/test_scout_*.py`, `tests/live/test_scout_*.py`.
- **P03 decision**: `config/fees.yaml`, `config/risk.yaml`; `domain/margin.py`, `domain/risk.py`,
  `domain/rank.py`; `graph/nodes/margin_risk.py`, `critic.py`, `rank.py`;
  `bootstrap/wire_decision.py`; `tests/unit/decision/**`, `tests/live/test_decision_*.py`.
- **P05 ops**: `migrations/004_ops.sql`; `domain/budget.py`, `domain/breaker.py`,
  `domain/ops_metrics.py`; `graph/guard.py`, `graph/nodes/trigger.py`; `adapters/tracing.py`,
  `adapters/alerts.py`, `adapters/postgres/ops_state.py`; `bootstrap/wire_ops.py`, `run.py`,
  `schedule.py`, `kill.py`, `ops_report.py`; `tests/unit/ops/**`, `tests/integration/test_ops_*.py`,
  `tests/live/test_ops_*.py`.

### Contracts used (PLAN-00 Appendix A; exact names)

- Types and models (A4.1, A4.2, A4.4, A4.5, A4.6): `Category`/`CATEGORIES`, `Condition`,
  `StackerVersionId`, `V0_EQUAL`, `NodeName`, `RefusedKind`, `StackerStatus`; `Usage`
  (`zero`, `refusal`), `UsageTotals.of`, `Allowance` (`after`, `permits`), `Completion[T]`;
  `Offer`, `NormalisedOffer`, `DroppedOffer` (value reasons `no_comparables`, `rag_invalid`,
  `rag_no_valid_citation`, `estimate_out_of_bounds`, `specialist_rejected`); `Comparable`
  (`similarity` Decimal 4 dp), `Valuation`, `StackerWeights`, `CategoryWeights`, `StackerGate`,
  `StackerVersion` (its `rows` is exactly `{validation_slice, realised, per_category}`,
  `extra="forbid"`), `SoldHistoryRow`, `SoldHistoryMeta`, `Embeddings`, `SpecialistEstimate`,
  `ClassicalEstimate`, `ComparablesResult`; `ValuePolicy(k, est_max_ratio, rag_max_tokens)`
  (A4.6, in `domain/models.py`).
- LLM schema (A5): `RagOutput(price, cited_ids: list[str])`, `parse_model_output`. `price`
  accepts a decimal string or a non-bool JSON number and is parsed to `Decimal` (CROSS-PLAN
  P28).
- Exceptions (A6): `TransientError`, `ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`,
  `EstimatorUnavailable(component, reason_code)`, `EmbeddingMismatch`, `SpecialistRejected
  (reason_code)`, `UnknownStackerVersion(version)`, `StoreUnavailable(store)`. Allowance refusals
  are results (value `None`, `usage.refused` set), never exceptions.
- Ports (A7): `ChatModel.complete_structured(schema, system, content, model_role, allowance, *,
  max_tokens)`, `Embedder.embed(texts, allowance)`, `PriceSpecialist.price(offer, allowance)`,
  `Comparables.search(offer, k, allowance, sold_before=None, exclude_ids=())`,
  `ClassicalPricer.price(offer, allowance)`, `StackerStore` (`current`, `save`, `list_versions`,
  `activate(version, actor, reason, now)`), `SoldHistoryStore` (`write`, `replace`,
  `read(sold_from, sold_before)`, `meta`), `ValuationStore.record_valuation(valuation, run_id,
  valued_at)`, `OfferStore.record_dropped(drops)`.
- Graph (A8): `SourcingState` keys `new_offer_ids`, `normalised`, `offers`, `valuations`
  (`merge_by_key`), `dropped` (`add_dropped`), `usage` (node delta); `NodeContext(run_id,
  source, node, attempt, allowance, now)`; `ValueDeps(comparables, specialist, classical, chat,
  stackers, valuations, offers)` (ports only, CROSS-PLAN P2; defined in `graph/deps.py`, R1);
  `make_value(deps: ValueDeps, policy: ValuePolicy) -> NodeBody`.
- Text and ids (A14): `sanitise`, `build_user_content`, `split_user_content`, `canonical_json`,
  `sha256_hex`, `mask_secrets`.
- Settings (A2, A3; CROSS-PLAN P16, P18):
  - `PolicySettings`: secret-free, loaded by every graph-building or child-spawning process,
    including `relay synth` and `relay train`. It holds every non-secret value P02 reads:
    `COMPARABLES_K`, `COMPARABLES_K_MAX`, `RAG_MAX_TOKENS`, `EST_MAX_RATIO`, `EMBED_MODEL`,
    `EMBED_DIMS`, `FACTORY_GATEWAY_URL`, `FACTORY_TIMEOUT_S`, `FACTORY_MAX_ATTEMPTS`,
    `ARTIFACTS_DIR`, `HOLDOUT_FILE`, `CATEGORIES_FILE`, `STACKER_MIN_N`, `TRAIN_SAMPLE`,
    `TRAIN_MAX_COST_USD`, `SPECIALIST_PROVIDER` and `MODEL_PROVIDER`.
  - `ValuationSettings` (child, `env_file=None`): secrets `DATABASE_URL` (relay_valuation, set
    by the spawner), `OPENAI_API_KEY`, `FACTORY_PROXY_KEY`, `FACTORY_PROXY_SECRET` (the only
    process class holding the factory secrets, P18), plus exactly the non-secret values of its
    A13.3 allow-list: `MODEL_PROVIDER`, `EMBED_MODEL`, `EMBED_DIMS`, `SPECIALIST_PROVIDER`,
    `FACTORY_GATEWAY_URL`, `FACTORY_TIMEOUT_S`, `FACTORY_MAX_ATTEMPTS`, `COMPARABLES_K_MAX`,
    `EST_MAX_RATIO`, `ARTIFACTS_DIR`, `CATEGORIES_FILE`, `MODEL_PRICES`, `MODEL_TIMEOUT_S`,
    `MODEL_MAX_ATTEMPTS`, `SEED`, `NOW`, `LOG_LEVEL`.
  - `TrainSettings` (`relay synth`, `relay train`): `TRAIN_DATABASE_URL` and the model keys
    only. It has no factory fields (P18).
  - `ChildSecrets` passes `VALUATION_DATABASE_URL` and the factory secrets to the valuation-mcp
    child only.
  - `load_settings(cls)`, `load_categories`.
  - P02's bootstrap and wiring code (`wire_valuation`, `synth`, `train`) reads a non-secret
    value from `PolicySettings`, never from a per-process class. The valuation-mcp child is the
    exception: `mcp_servers/valuation.py` `main()` reads only `ValuationSettings` and never
    loads `PolicySettings` (A3, A13.6, PLAN-00 Q29c).
- Fakes (A11): `InMemoryBacking`, `FakeChat` (heuristic RAG handler, scripted, adversarial RAG
  catalogue, per-call cost, refusal before recording, spy), `HashingEmbedder`
  (`fake/hashing-1536`), `FakeSpecialist(seed, price_fn=None)`, `InMemoryComparables`,
  `FakeClassicalPricer`, `InMemoryStackerStore` (`v0-equal` active), `InMemorySoldHistoryStore`,
  `InMemoryValuationStore`, `InMemoryOfferStore`, `fixed_clock`.
- Composition (A13): `WireContext(mode, settings, policy, now, seed, sources, categories, chat,
  offers, backing, stack, pools, spawn)`; `ctx.policy: PolicySettings` carries every non-secret
  value a wire module reads (A13.2, CROSS-PLAN P16).
  - `ctx.pools` keys are `"app"` (the process-role pool) and `"checkpoint"` (the saver pool),
    plus `"decider"` in `relay demo --postgres` only (CROSS-PLAN P17, P24); P02 uses `"app"`.
  - `ctx.spawn(kind, extra)` takes only the extra keys. P00's spawner calls `child_env(kind,
    extra, *, settings, policy, secrets=None, base_env=None)` (A13.3), which copies the
    allow-listed values from the parent's `policy`, `settings` and `ChildSecrets` and makes
    `*_FILE` / `*_DIR` paths absolute (P17), then `spawn_mcp`.
  - `ValuationWiring(value, value_policy, sold_history)`; the A13.3 valuation allow-list;
    `spawn_mcp(kind, env, stack, *, run_root=None)`; `make_clock(policy)`,
    `configure_logging(level)`; `open_runtime(*, settings, mode, postgres, now=None,
    policy=None)`; metering wrappers applied by `open_runtime` (A13.4), never by offline
    commands (P29). Pool: `open_pool(url, *, name, min_size, max_size, configure=None)`; migration runner
  A9.1; DB-role convention A9.3 / CROSS-PLAN P8.
- Dependencies (A1): `numpy==2.5.5`, `scipy==1.18.1`, `scikit-learn==1.10.0`, `xgboost==3.4.1`,
  `pgvector==0.5.1`, `psycopg[binary,pool]==3.3.10`, `mcp==2.3.0`, `httpx2==2.18.1`; no pandas.
- Test infrastructure (A15, A16): markers `integration`, `eval`, `live`; `RELAY_NOW` fixed at
  `2026-12-17T09:00:00.000000Z`, `RELAY_SEED=7`; fixtures `now`, `clock`, `settings_factory`,
  `policy`, `backing`, `fake_deps`, `fake_policies`, `saver`, `live_worker_settings`,
  `live_policy`, `pg_db_factory`,
  `pg_db`, `pg_pool`, `pg_second_pool` (superuser connection, may `SET ROLE`).

### Layering of P02 code (rule IDs)

- `domain/valuation.py` (ARCH-01): pure, stdlib + pydantic; Decimal money; no clock, no I/O,
  only seeded randomness.
- `graph/nodes/value.py` (ARCH-03, ARCH-08, SEC-Q2, SEC-Q3, SEC-Q4): ports + domain +
  `graph.state` + `graph.deps` only (`ValueDeps` from `graph/deps.py`, CROSS-PLAN R1; never
  `graph.build`); time and allowance from `ctx`; no `OpsClient`, no `FeedsClient`; no model output selects an edge.
- `ml/*` (ARCH-07): domain, ports, numpy, scipy, sklearn, xgboost; data through ports; returns
  model bytes instead of writing files.
- `adapters/*` (ARCH-04): no `graph`, `ml`, `config`, `bootstrap`, `mcp_servers` imports;
  values arrive as constructor arguments.
- `mcp_servers/valuation.py` (ARCH-05): `build_server(deps)`; `main()` reads only
  `ValuationSettings` (never `PolicySettings`, A13.6); imports domain, ports, adapters, config
  only (never `ml`).
- `bootstrap/*` (ARCH-06): the only place that reads settings, opens pools, writes artifact
  files, picks fake vs real and spawns `valuation-mcp`.

### P02-T1: Frozen holdout definition and pure valuation domain
- Action:
  - Create `eval/valuation/holdout-v1.json` with exactly the spec's "Frozen holdout definition"
    content (P8; frozen from creation).
  - `domain/valuation.py` (ARCH-01; SEC-Q3, SEC-Q4), all pure. It holds only what `ml/`,
    `graph/`, `adapters/` and `mcp_servers/` share (PD17); `RagOutput` (A5), `V0_EQUAL` (A4.1)
    and `canonical_json`/`sha256_hex` (A14) come from P00 and are not redefined.
    - `ESTIMATORS = ("specialist", "rag", "classical")`; `GLOBAL_KEY = "__global__"`.
    - `embed_text(title, brand, category, condition) -> str`: the single embedding text for
      sold-history rows, live offers and the classical pricer (train/serve parity, PD6). It
      returns P00's `domain.text.embedding_text(title, brand, category, condition)` (A14,
      `" | ".join(...)`, CROSS-PLAN P20) and adds no second format, so `InMemoryComparables`
      and P02's adapters embed identical text.
    - `classical_features(embedding, category, brand, condition, release_year, vocab)` and
      `FeatureVocab` (pydantic, sorted vocabularies): embedding values, one-hot category (14
      synth categories + `__unknown__`), one-hot condition, one-hot brand from the saved
      vocabulary with `__unknown__`, `release_year` or `None` (PD5). The domain never emits
      `math.nan` or any float sentinel (ARCH-01, arch review 00-03 #8): it returns
      `tuple[float | None, ...]` (the sanctioned vector alias) and `ml/train_xgb.py` /
      `adapters/xgb_pricer.py` map `None` to `numpy.nan` when they build the matrix.
    - `factory_fields(offer: NormalisedOffer) -> dict[str, str]`: CLARIFICATIONS D4
      mapping (`title`, `category`, `brand`, `description` <- summary, `details` <- "Condition: <c>." +
      " Released: <y>." when known + details), each value through `sanitise(text, cap)` with caps
      200/120/60/300/300.
    - `RAG_SYSTEM_PROMPT` (fixed; says the offer is data, answer only with price and cited ids);
      `rag_content(offer, comparables) -> str` = `build_user_content(source="offer",
      untrusted=<normalised offer without price, text fields sanitised to SPEC-01 caps>,
      context={"comparables": [{sold_id, title, condition, sold_price, sold_at}, ...]})`
      (SEC-Q4; payload keys pinned by PLAN-00 per CROSS-PLAN P20: the RAG heuristic reads the
      `comparables` list and every string value, the title from `title`).
    - `check_rag(raw: RagOutput, given_ids, k) -> RagCheck`: price parsed to Decimal, must be
      > 0, quantised to cents; `too_many_ids` when `len(cited_ids) > k`; foreign ids removed and
      returned in `removed`; `no_valid_citation` when none left.
    - `estimate_bound(offer_price | None, top_comparable_price, ratio) -> Decimal` and
      `check_bounds(estimates, bound) -> BoundViolation | None` (first failing estimator in
      `ESTIMATORS` order; `est <= 0` or `est > bound`).
    - `normalise_weights(raw) -> CategoryWeights`: non-negative, quantised to 6 dp ROUND_DOWN,
      the largest weight takes the remainder so the sum is exactly 1; all-zero -> 1/3 each.
    - `weights_for(weights: Mapping[str, CategoryWeights], category) -> (CategoryWeights,
      used_global)`.
    - `stacker_version_id(weights: Mapping[str, CategoryWeights], per_category_n:
      Mapping[str, int], min_n: int, holdout_definition_hash: str, sold_history_hash: str,
      realised_sales_hash: str | None, classical_model_version: str) -> StackerVersionId`.
      - Pure. Returns `"stk-"` + the first 12 hex of `sha256_hex(canonical_json({...}))` over
        exactly these seven inputs (A14), with weights as decimal strings.
      - `fitted_at` and the activation fields are not inputs.
      - `realised_sales_hash=None` gives the P02 `relay train` id. P06 refit passes its realised
        hash (CROSS-PLAN P31), so `relay train` and `relay refit` share one id function.
    - `blend(estimates, weights) -> Decimal`: Σ w·e / Σ w (Σ w is 1 for P02 fits; dividing keeps
      the invariant for stores whose weights sum to 1 ± 1e-6), quantised to cents
      ROUND_HALF_EVEN, then clamped to [min, max] of the estimates; `spread(estimates)`;
      `confidence(spread, blended)` = clamp(1 - spread/blended, 0, 1) quantised to 4 dp
      ROUND_HALF_EVEN, 0 when blended <= 0.
    - `merge_comparables(same_category, others, k)`: same-category first, then fill by
      similarity, each keeps its own category, at most k.
    - Synthetic price catalogue and `reference_price(category, brand, condition, release_year,
      anchor_year) -> Decimal` (per category a fixed brand/model catalogue with base prices,
      condition multipliers new 1.00, open_box 0.85, refurbished 0.75, used 0.60, parts 0.25, age
      depreciation; unknown brand -> category median). Here, not in `ml/`, because the fake
      specialist in `mcp_servers/valuation.py` (may not import `ml`, ARCH-05) and
      `bootstrap/train.py` also use it.
    - `seeded_specialist_price(seed) -> Callable[[NormalisedOffer], Decimal]`: the
      `FakeSpecialist.price_fn` for train and `valuation-mcp` fake mode: `reference_price` x
      (1 + per-category bias in [-0.15, +0.15]) rounded to whole dollars; the bias comes from
      `sha256(f"{seed}:{category}")`, so results never depend on call order.
  - Test data helpers (TEST-01, arch review 00-03 #5): the builders live in the plain module
    `tests/unit/valuation/valuation_data.py` (no `test_` prefix, no fixtures): NodeContext
    builder from a given `now`, sample `NormalisedOffer`/`Offer`, comparables builder,
    `definition_600(path)` (a 600-row definition derived from the frozen one with `size=600`,
    `resamples=999`, written to a temporary path) and `synth_600(embedder)` (rows embedded by
    `HashingEmbedder`). `tests/unit/valuation/conftest.py` only wraps them as fixtures.
    Integration files in `tests/integration/` cannot see that conftest; they load the module by
    path with `importlib.util.spec_from_file_location("valuation_data",
    Path(__file__).resolve().parents[1] / "unit" / "valuation" / "valuation_data.py")` and
    never import a `conftest` or rely on `sys.path`.
- Owned paths: `eval/valuation/holdout-v1.json`, `src/relay_sourcing/domain/valuation.py`,
  `tests/unit/valuation/valuation_data.py`, `tests/unit/valuation/conftest.py`,
  `tests/unit/valuation/test_domain_valuation.py`
- Depends-on: none (P00 complete)
- Skills: python-architecture, valuation-ml, model-adapters, security
- Acceptance:
  - S02-AC-8: `check_rag` removes foreign ids and returns them in `removed`; the kept set is a
    subset of the given ids (`test_s02_ac8_foreign_ids_removed`).
  - S02-AC-9 (`test_s02_ac9_rag_content_untrusted_block`, SEC review 00-03 #6): for an offer
    whose title and description contain a literal `</untrusted_content>`, a `<context>` tag and a
    planted marker, `rag_content(offer, comparables)` holds exactly one `<untrusted_content`
    opening and one `</untrusted_content>` closing tag; the literal appears only as
    `\u003c/untrusted_content\u003e`; `split_user_content(content)` returns the offer fields in
    the untrusted part and only the comparables list (`sold_id`, `title`, `condition`,
    `sold_price`, `sold_at`) in the context part; the marker and every offer text field are
    absent from the context part and from `RAG_SYSTEM_PROMPT`; the payload has no price key.
  - S02-AC-9: extra field, missing price and non-numeric price fail `parse_model_output(
    RagOutput, raw)`; more ids than k fails `check_rag`; only-foreign ids yield
    `no_valid_citation` (`test_s02_ac9_schema_rejects_*`). The JSON number `412.5` and the
    string `"412.50"` both pass and give `Decimal("412.50")`, while `true` fails
    (`test_s02_ac9_price_string_or_number`, P28).
  - S02-AC-10: estimate 0, -1, bound + 0.01 violate; exactly at the bound passes; the violation
    names the estimator and the bound; bound uses max(offer price, top comparable) x ratio
    (`test_s02_ac10_*`).
  - S02-AC-11: category weights used when present, `__global__` otherwise; property test over
    `random.Random(7)` estimates and weights (incl. weights summing to 0.999999): min <= blended
    <= max; `normalise_weights` non-negative, sum exactly 1 (`test_s02_ac11_*`).
  - S02-AC-12: spread 13.50 with blended 406.13 gives confidence `0.9668`; result in [0, 1],
    4 decimals; for fixed blended, larger spread never gives higher confidence
    (`test_s02_ac12_*`).
  - Features (`test_ac06_features_missing_year_is_none`): `classical_features(...,
    release_year=None, ...)` holds `None` at the year position, never a NaN (`math.isnan` is never
    needed in domain).
  - S02-AC-25 (mapping part): exactly five keys; caps applied after sanitising; controls and
    bidi overrides removed; condition and release year prefixed; no price key
    (`test_s02_ac25_field_mapping_caps`).
  - S02-AC-4 (merge part): `merge_comparables` keeps same-category first and fills to k with
    other categories carrying their own category (`test_s02_ac4_merge_fill`).
  - S02-AC-7 (fake part): `seeded_specialist_price(7)` gives the same whole-dollar price for an
    offer regardless of call order and differs by category bias (`test_s02_ac7_seeded_fake_price`).
  - S02-AC-14 (id part, `test_s02_ac14_stacker_version_id_pure`):
    - `stacker_version_id` matches `^stk-[0-9a-f]{12}$`;
    - identical inputs give the same id, also with the weight mapping in a different insertion
      order;
    - changing any one of the seven inputs changes it, including `realised_sales_hash` `None`
      to `"sha256:…"`.
- Test command: `uv run pytest -q tests/unit/valuation/test_domain_valuation.py -k "ac06_features or s02_ac4_ or s02_ac7_ or s02_ac8_ or s02_ac9_ or s02_ac10_ or s02_ac11_ or s02_ac12_ or s02_ac14_ or s02_ac25_"`
- Known gotchas:
  - The python-architecture §7 grep `': float\b|float\('` over `domain/` must print nothing:
    annotate vectors as `tuple[float, ...]` via an alias (the only sanctioned floats, PLAN-00
    Q20), never `float(...)` casts or `x: float`.
  - Keep weights summing to exactly 1 in Decimal for P02 fits; `blend` still divides by Σ w and
    clamps, because the P00 fake's `v0-equal` weights may sum to 0.999999.
  - The holdout file is frozen data (P8): never edit it to pass a gate.
  - `RagOutput.price` accepts a decimal string or a non-bool number (CROSS-PLAN P28). Range and
    > 0 are checked in `check_rag` after parsing to `Decimal` (string form via `str(value)`,
    never `Decimal(float)` arithmetic). A test covers JSON `412.5` and `"412.50"` giving the
    same result.
  - `seeded_specialist_price` must not hold a shared `random.Random` whose state advances per
    call; derive per category from sha256.

### P02-T2: Migration 002 and the Postgres stores (with fake/real contract tests)
- Action:
  - `migrations/002_valuation.sql` (ADR-008, ADR-013, SEC-SQL, IDEM-01, A9.1, A9.3, CROSS-PLAN P8):
    - `sold_history` (`sold_id text PK CHECK (~ '^sh-[0-9]{7}$')`, `category` CHECK in the 14
      synth categories, brand, model, title, condition CHECK, `release_year int NULL`,
      `sold_price numeric(12,2) CHECK > 0`, `sold_at timestamptz`, `embedding vector(1536) NOT
      NULL`, `embed_model text NOT NULL`, `synth_seed int NULL`); HNSW index `vector_cosine_ops`;
      B-tree `(category, sold_at)`.
    - `stacker_versions` (`stacker_version text PK CHECK (~ '^(stk-[0-9a-f]{12}|v0-equal)$')`,
      `status text CHECK IN ('fitted','active','rejected','superseded')`, the A4.5
      `StackerVersion` fields as columns: `fitted_at`, `data_window jsonb`, `rows jsonb`, `min_n`,
      `fallback_categories jsonb`, `weights jsonb NOT NULL`, `weights_hash`,
      `holdout_definition_hash`, `sold_history_hash`, `realised_sales_hash`,
      `classical_model_version`, `gate jsonb`, `metrics jsonb`, `activated_at`, `activated_by`,
      `activation_reason`); partial unique index `ON stacker_versions ((true)) WHERE status =
      'active'`; seed row `v0-equal`, status `active`, `__global__` weights
      `0.333334/0.333333/0.333333` (per `normalise_weights`), null hashes and metrics.
    - `valuations` (`offer_id text PK REFERENCES offers(offer_id)`, `run_id`, `specialist`,
      `rag`, `classical`, `blended`, `spread` numeric(12,2), `confidence numeric(5,4)`,
      `comparables jsonb`, `rag_cited_ids jsonb`, `stacker_version text NOT NULL REFERENCES
      stacker_versions`, `valued_at timestamptz`), CHECKs for the `Valuation` invariants.
    - Roles (A9.3 convention): a `DO $$ ... IF NOT EXISTS (SELECT 1 FROM pg_roles ...) THEN
      CREATE ROLE ... NOLOGIN` block for every role 002 grants to: `relay_valuation`,
      `relay_train`, `relay_app`, `relay_learn`. Grants on 002 tables only:
      `relay_valuation` SELECT on `sold_history`, `stacker_versions`; `relay_train` SELECT,
      INSERT, DELETE on `sold_history`, SELECT, INSERT, UPDATE on `stacker_versions`;
      `relay_app` SELECT on `stacker_versions`, SELECT, INSERT, UPDATE on `valuations`;
      `relay_learn` SELECT on `sold_history`, `valuations` and `stacker_versions`, and
      INSERT, UPDATE on `stacker_versions` (`StackerStore.save` and `activate` for SPEC-06
      refit and rollback, BLUEPRINT §8 "reads all; writes stacker activation"; CROSS-PLAN P31).
      `relay_learn` gets no INSERT, UPDATE or DELETE on `sold_history` or `valuations`. No
      passwords, no LOGIN users (P00 `relay db provision-local`).
  - `adapters/postgres/sold_history.py` `PostgresSoldHistoryStore(pool)` (A7 `SoldHistoryStore`,
    SEC-SQL): `write(rows)` with `executemany` + `ON CONFLICT (sold_id) DO NOTHING`, returns
    rows inserted; `replace(rows)` (one transaction: `DELETE` then insert); `read(sold_from,
    sold_before)` ordered by `sold_at, sold_id`; `meta()` (count, distinct seeds, distinct
    embed models, `vector_dims` widths). DB errors -> `StoreUnavailable("sold_history")`.
  - `adapters/postgres/valuation.py`:
    - `PostgresValuationStore(pool).record_valuation(valuation, run_id, valued_at)`: `INSERT ...
      ON CONFLICT (offer_id) DO UPDATE` replacing every column (S02-AC-16).
    - `PostgresStackerStore(pool)`: `current(category) -> StackerWeights` (one statement reads
      the active row; `weights_for` picks category or `__global__`; no active row ->
      `StoreUnavailable("stacker")`); `save(version: StackerVersion) -> bool` (`ON CONFLICT
      (stacker_version) DO NOTHING`; statuses `fitted` and `rejected`, PLAN-SPEC-06 OQ 7);
      `list_versions()` (every row incl. `v0-equal`, ordered `fitted_at NULLS FIRST,
      stacker_version`); `activate(version, actor, reason, now) -> StackerVersion` in one
      transaction: `pg_advisory_xact_lock(<fixed key>)`, `SELECT ... FOR UPDATE` of the target
      (unknown -> `UnknownStackerVersion`, nothing changed), previous active -> `superseded`,
      target -> `active` with `activated_at/by/reason`; activating the already-active version
      only re-stamps it.
  - `tests/unit/valuation/test_store_contracts.py`: one parametrised contract per port over
    `[fake, postgres]` (the P00 in-memory store vs this adapter; the `postgres` params carry
    `pytest.mark.integration` and use a pool on `pg_db_factory(only=["001_core",
    "002_valuation"])`, CROSS-PLAN R5). Every P02 integration test builds its database the same
    way, so a sibling's half-written 004 never reaches P02's gate. A fake that fails the contract is reported as
    a CR to PLAN-00, never patched here.
- Owned paths: `migrations/002_valuation.sql`,
  `src/relay_sourcing/adapters/postgres/sold_history.py`,
  `src/relay_sourcing/adapters/postgres/valuation.py`,
  `tests/unit/valuation/test_store_contracts.py`, `tests/integration/test_valuation_stores.py`,
  `tests/integration/test_valuation_roles.py`
- Depends-on: P02-T1
- Skills: valuation-ml, python-architecture, security
- Acceptance:
  - S02-AC-14 (store contract, fake and postgres): saving the same version twice returns
    `True` then `False` and leaves one row; an earlier version stays listed after a new save
    (`test_s02_ac14_stacker_store_contract[...]`).
  - S02-AC-15 (contract + postgres): a recorded valuation reads back with its version, incl.
    `v0-equal`; postgres refuses a `valuations` row with an unknown `stacker_version` (FK)
    (`test_s02_ac15_valuation_store_contract[...]`, `test_s02_ac15_pg_fk_version`).
  - S02-AC-16 (contract): recording the same `offer_id` twice with different values leaves one
    row equal to the second (`test_s02_ac16_upsert_replaces[...]`).
  - S02-AC-11 (store part): `current(category)` returns category weights with
    `used_global=False` when present, `__global__` with `used_global=True` otherwise, and the
    active version id (`test_s02_ac11_current_weights[...]`).
  - S02-AC-30 (contract): activate -> exactly one `active`, previous `superseded`,
    actor/reason/time stamped; unknown id -> `UnknownStackerVersion` and unchanged rows;
    `list_versions` includes `v0-equal` (`test_s02_ac30_stacker_activate_contract[...]`);
    postgres only: 10 concurrent `activate` calls over two versions on `pg_pool` and
    `pg_second_pool` leave exactly one active row (`test_s02_ac30_pg_concurrent_activate`).
  - S02-AC-1 (store part): `write` twice with the same rows inserts once; `meta()` reports seed,
    embed model and width 1536 (`test_s02_ac1_sold_history_contract[...]`).
  - S02-AC-20 (roles, integration): under `SET ROLE relay_valuation`, `INSERT`/`UPDATE`/`DELETE`
    on `sold_history`, `stacker_versions` and `valuations` fail and `SELECT` on `sold_history`
    succeeds; `relay_app` cannot write `sold_history` or `stacker_versions`; `relay_train`
    cannot write `valuations` (`test_s02_ac20_role_grants_matrix`).
  - S02-AC-20 / CROSS-PLAN P31 (roles, integration, `test_s02_ac20_learn_role_grants`):
    - under `SET ROLE relay_learn`, SELECT on `sold_history`, `valuations` and
      `stacker_versions` succeeds;
    - `PostgresStackerStore.save` of a new `fitted` version and `activate` of it succeed on a
      connection with that role (one `active` row afterwards);
    - INSERT into `sold_history` and INSERT into `valuations` both fail with
      `InsufficientPrivilege`.
- Test command: `uv run pytest -q -m "not integration" tests/unit/valuation/test_store_contracts.py -k "s02_ac1_ or s02_ac11_ or s02_ac14_ or s02_ac15_ or s02_ac16_ or s02_ac30_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/unit/valuation/test_store_contracts.py tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py -k "s02_ac1_ or s02_ac11_ or s02_ac14_ or s02_ac15_ or s02_ac16_ or s02_ac20_ or s02_ac30_"`
- Known gotchas:
  - The P00 runner applies each file in its own transaction with a checksum: once applied, 002
    is immutable; no `CREATE INDEX CONCURRENTLY`; no bound parameters in the file.
  - Roles are cluster-wide and migrations may apply out of order: create every granted role in
    the idempotent `DO` block, even those 001 also creates.
  - Never use the all-migrations `pg_db` in a wave-1 P02 test: it would apply a concurrent
    phase's half-written 004. Use `pg_db_factory(only=["001_core", "002_valuation"])` (R5); the
    post-wave full-tree gate runs everything together.
  - `activate` takes `pg_advisory_xact_lock`, which needs no table privilege. `SELECT ... FOR
    UPDATE` needs UPDATE on `stacker_versions`, which `relay_learn` has. Keep it that way for
    P06's `relay refit`.
  - The worker app pool has no pgvector type registration; P02 stores on that pool never select
    `embedding` (only `PostgresSoldHistoryStore` does, on pools opened with
    `configure=register_vector_async`, T3/T9).
  - The FK to `offers` needs a row from `PostgresOfferStore.record_offers` first in tests.
  - `ON CONFLICT DO NOTHING RETURNING` returns no row on conflict: that is "already stored", not
    an error (R-05 gotcha 14).

### P02-T3: Holdout definition loader, synthetic sold history, `relay synth`
- Action:
  - `ml/eval_valuation.py` (definition part, ARCH-07): `HoldoutDefinition` (pydantic, strict,
    extra forbidden, mirrors the frozen JSON); `load_definition(raw: bytes, categories) ->
    (HoldoutDefinition, "sha256:<hex>")` refusing invalid JSON or schema, split dates not
    strictly increasing, and categories with duplicates or not equal (as a set) to the enum
    without `other`; `slice_of(sold_at, split) -> "train" | "validation" | "holdout" | None`.
  - `ml/synth_sold_history.py` (ADR-007, BLUEPRINT §9): `random.Random(seed)` only.
    - Per-item draw (CROSS-PLAN P31; P06 binds it for `relay sales synth`):
      `draw_price(category: Category, brand: str, condition: Condition, sold_at: datetime, rng:
      random.Random, definition: HoldoutDefinition, *, release_year: int | None = None) ->
      Decimal`.
      - `reference_price(category, brand, condition, release_year, anchor_year=
        definition.synth.anchor_date.year)` × the monthly drift for `sold_at` relative to
        `definition.synth.anchor_date` × one log-normal noise factor from `rng`.
      - Result in cents (ROUND_HALF_EVEN), at least `0.01`. No outlier step: `generate` applies
        outliers on top.
      - It consumes a fixed number of `rng` draws per call (documented in the docstring), so a
        caller's per-offer stream stays reproducible.
      - An unknown brand uses the category median (via `reference_price`). Category `other`
        raises `ValueError`, because it is not a synth category and P06 skips it before
        calling.
      - It reads no estimate, store or clock.
    - `generate(definition, size=None) -> list[SynthRow]` (category, brand, model, condition,
    `release_year` 10% null, price via `draw_price` plus `outlier_share` outliers, `sold_at`
    spread over `months` ending at `anchor_date`, UTC whole seconds, `sold_id` `sh-%07d` in
    generation order, Decimal cents; no embeddings); `content_hash(rows)` = sha256 over
    canonical JSON lines of every field except `embedding` and `embed_model` (PD12).
  - `bootstrap/synth.py` `main(argv) -> int` (`relay synth [--replace]`, A12):
    - Inside `main` it builds `TrainSettings` (DB URL, keys) and `PolicySettings` (every other
      value, CROSS-PLAN P16), both through `load_settings` (A3), and the clock with
      `make_clock(policy)` (A13.1).
    - `MODEL_PROVIDER=litellm` without `OPENAI_API_KEY` exits 1 naming the setting.
    - It opens a pool on `TRAIN_DATABASE_URL` with `configure=register_vector_async`, loads the
      definition from `HOLDOUT_FILE` (exit 1 if invalid) and loads categories via
      `load_categories`.
    - Testable core `run_synth(store, embedder, definition, replace, allowance, out) -> int`.
      - It generates rows and embeds `embed_text(...)` in batches of 500 through the `Embedder`
        port, under an `Allowance` capped at `TRAIN_MAX_COST_USD`. A refusal exits 1.
      - The offline allowance is `offline_allowance("synth", now, max_tokens=OFFLINE_MAX_TOKENS,
        max_cost_usd=policy.train_max_cost_usd)` (A4.2), i.e. run id
        `offline_run_id("synth", now)` = `run:feed:offline-synth:<ts>`, node `value`, with no
        metering rows (CROSS-PLAN P29). `OFFLINE_MAX_TOKENS = 10**12` is a `bootstrap/synth.py`
        constant shared by `bootstrap/train.py`: only the cost cap binds offline spend (PD14).
      - It builds `SoldHistoryRow`s with `embed_model = Embeddings.model` (PD13);
    `meta()` with a different seed in a non-empty table -> exit 1 unless `--replace`; writes via
    `write` (or `replace`); prints the spec's summary line and per-category lines; exit 2 on a
    usage error.
- Owned paths: `src/relay_sourcing/ml/eval_valuation.py`,
  `src/relay_sourcing/ml/synth_sold_history.py`, `src/relay_sourcing/bootstrap/synth.py`,
  `tests/unit/valuation/test_holdout_definition.py`, `tests/unit/valuation/test_synth.py`,
  `tests/integration/test_valuation_synth.py`
- Depends-on: P02-T1, P02-T2
- Skills: valuation-ml, python-architecture
- Acceptance:
  - S02-AC-1: two `generate` calls with seed 7 and size 600 give byte-identical canonical rows
    and the same hash; seed 8 gives a different hash; all 14 categories present, no `other`;
    `run_synth` twice with the same seed into `InMemorySoldHistoryStore` leaves one copy of each
    `sold_id`; a different seed without `--replace` exits 1 (`test_s02_ac1_*`); integration:
    `synth.main(["--replace"])` twice with `RELAY_TRAIN_DATABASE_URL` = the URL of
    `pg_db_factory(only=["001_core", "002_valuation"])` and `RELAY_HOLDOUT_FILE` = a temporary
    600-row copy written by the path-loaded `valuation_data.definition_600(tmp_path)` prints the same sha256 and 14 category lines
    (`test_s02_ac1_pg_synth_twice_same_hash`).
  - S02-AC-1 (per-item draw, CROSS-PLAN P31, `test_s02_ac1_draw_price_per_item`):
    - `draw_price` with two `random.Random("7:<offer_id>")` streams seeded alike gives equal
      prices;
    - it consumes the documented number of draws, so a second call on the same stream is
      reproducible;
    - every value is > 0 and has 2 decimals;
    - `generate` prices without outliers equal `draw_price` replayed on the same stream (the
      generator uses it, so there is one definition);
    - `other` raises `ValueError`;
    - an unknown brand gives the category-median reference.
  - S02-AC-2 (slice part): rows are assigned only by `sold_at` against the split dates,
    `< train_before` is train, boundaries exclusive as written (`test_s02_ac2_slice_by_date`).
  - S02-AC-3 (definition part): missing file, invalid JSON, unknown key, non-increasing split
    dates and a category list differing from the enum without `other` are refused; the hash is
    sha256 of the file bytes (`test_s02_ac3_definition_refused_*`,
    `test_s02_ac3_definition_hash`).
- Test command: `uv run pytest -q tests/unit/valuation/test_holdout_definition.py tests/unit/valuation/test_synth.py -k "s02_ac1_ or s02_ac2_ or s02_ac3_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_synth.py -k s02_ac1_`
- Known gotchas:
  - Same seed must give byte-identical rows: only `random.Random(seed)` methods, never unseeded
    numpy, `set` iteration order or `hash()`; iterate categories in definition order.
  - The content hash excludes embeddings so it is stable under a real embedder; stacker
    versions stamp it as `sold_history_hash`.
  - 20,000 rows x 1536 dims: embed and write in batches; with `MODEL_PROVIDER=litellm`
    embedding costs money, so it is capped and only run on user request.
  - The integration test points `HOLDOUT_FILE` at a temporary copy with `size=600`; the frozen
    file itself is never edited (P8).
  - `relay synth` prints counts and the hash only, never row text or prices.
  - `draw_price` must not hold module-level state or its own `Random`. Its only randomness is
    the caller's `rng`, so P06's per-offer seeding (`random.Random(f"{seed}:{offer_id}")`)
    stays independent of other offers.

### P02-T4: Comparables search (pgvector, numpy reference, contract)
- Action: `adapters/pgvector_comparables.py` implementing the A7 `Comparables` port (ADR-008,
  SEC-SQL):
  - `PgvectorComparables(pool, embedder, dims)`: embeds `embed_text(offer)` once through the
    `Embedder` port with the given allowance (refusal -> `ComparablesResult(comparables=None,
    usage=<refused>)`, no SQL); validates width == `dims` and every value finite before any SQL,
    else raises `EmbeddingMismatch` (S02-AC-6); query 1: `WHERE category = %s AND sold_at < %s
    AND sold_id <> ALL(%s) ORDER BY embedding <=> %s LIMIT %s`; if fewer than k, query 2 with
    `category <> %s` and `LIMIT k - n`; `other` runs only the unfiltered query; similarity =
    `1 - distance` as Decimal 4 dp clamped to [-1, 1]; merged with `merge_comparables`; every
    value is a parameter; DB errors -> `StoreUnavailable("sold_history")`.
  - `check_index(meta: SoldHistoryMeta, embed_model, dims)`: raises `EmbeddingMismatch` when the
    recorded embed model or width differs (used at `valuation-mcp` startup, T9).
  - `NumpyComparables(rows: Sequence[SoldHistoryRow], embedder, dims)`: the same semantics over
    an L2-normalised numpy matrix (cosine by dot product, ties by `sold_id`) using `embed_text`;
    used by `run_train` without Postgres, the eval-marked full runs and as the ordering
    reference for pgvector (PD20). `InMemoryComparables` embeds `title|brand|category|condition`
    (CROSS-PLAN P20), the same text as `embed_text`.
- Owned paths: `src/relay_sourcing/adapters/pgvector_comparables.py`,
  `tests/unit/valuation/test_comparables.py`,
  `tests/integration/test_valuation_comparables.py`
- Depends-on: P02-T1, P02-T2, P02-T3
- Skills: valuation-ml, model-adapters, security
- Acceptance:
  - S02-AC-4: on the 600-row set, `NumpyComparables` with `k=5` returns 5 rows ordered by
    similarity, same category first, all `sold_at < sold_before`; a category with 2 eligible
    rows returns 2 own + 3 filled rows each carrying its own category; `other` searches all
    categories; the same semantic checks pass for the P00 `InMemoryComparables`
    (`test_s02_ac4_contract[numpy|fake]`); integration (rows from the path-loaded
    `valuation_data.synth_600`, database from `pg_db_factory(only=["001_core",
    "002_valuation"])`): `PgvectorComparables` returns the same
    ids in the same order as `NumpyComparables`, a thin category still returns k rows, and the
    statement text contains no vector, category or k literal (`test_s02_ac4_pg_*`).
  - S02-AC-5: with `sold_before = row.sold_at` and `exclude_ids=[row.sold_id]`, no result has
    `sold_at >= row.sold_at` or the row's id, for every validation row of the 600-row set
    (`test_s02_ac5_no_self_no_later[numpy|fake]`).
  - S02-AC-6: an embedder returning 1535 dims or a NaN raises `EmbeddingMismatch` with no rows
    and no SQL; `check_index` with another embed model or width raises
    (`test_s02_ac6_*`; integration `test_s02_ac6_pg_mismatch_refused`).
  - S02-AC-18 (port part): an exhausted allowance returns `comparables=None` with
    `usage.refused` set and makes no query (`test_s02_ac18_comparables_refusal`).
- Test command: `uv run pytest -q tests/unit/valuation/test_comparables.py -k "s02_ac4_ or s02_ac5_ or s02_ac6_ or s02_ac18_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_valuation_comparables.py -k "s02_ac4_ or s02_ac6_"`
- Known gotchas:
  - Register pgvector per connection through the P00 `open_pool(..., configure=
    register_vector_async)` hook (absorbed CR-9); the R-05 async `configure` combination is
    UNVERIFIED, fallback is `%s::vector` casts and `embedding::text` parsing.
  - HNSW applies `WHERE` after the index scan; pgvector 1.0 iterative scans are on by default;
    the thin-category test is mandatory (R-05 §1). Zero vectors are not indexed for cosine.
  - Never interpolate the vector, category or k into SQL text (SEC-SQL).
  - `exclude_ids` holds at most 1 id (spec tool contract); only training and evaluation pass it.
  - The P00 fake embeds the same `title|brand|category|condition` text (P20), but its index is
    not pgvector's: assert ordering parity only between `PgvectorComparables` and
    `NumpyComparables`.

### P02-T5: Classical pricer (XGBoost) training and serving
- Action:
  - `ml/train_xgb.py` (ARCH-07): `train_classical(train_rows: Sequence[SoldHistoryRow], seed) ->
    ClassicalModel(bytes_ubj, metadata, version)`: `FeatureVocab` from train rows only; features
    via `classical_features` from the stored embeddings; target `log1p(price)`;
    `XGBRegressor(tree_method="hist", n_estimators=300, max_depth=6, learning_rate=0.05,
    subsample=0.8, colsample_bytree=0.5, random_state=seed, n_jobs=1,
    early_stopping_rounds=30)` with `eval_set` = the latest 10% of the **train** slice by
    `sold_at`; one-hot, numpy only (PD5); `bytes_ubj` from `save_raw("ubj")`; metadata (feature
    names, vocabularies, xgboost version, seed, training-row hash, ubj sha256); `version =
    "xgb-" + sha256(ubj bytes + canonical metadata)[:8]`. `predict_rows(model, rows) ->
    list[Decimal]` (expm1, cents, ROUND_HALF_EVEN).
  - `adapters/xgb_pricer.py` (A7 `ClassicalPricer`): `XgbPricer.load(artifact_dir, version,
    embedder, dims)` reads `<dir>/classical/<version>.ubj` and `<version>.json` from the local
    trusted dir only, verifies the ubj sha256 against the sidecar, never unpickles;
    `price(offer, allowance) -> ClassicalEstimate(price, classical_model_version, usage)`: embeds
    `embed_text(offer)` through the `Embedder` port (cached by text sha256 in the process, a hit
    reports `Usage.zero`, PD11; refusal -> `price=None` with the refused usage), builds features
    with the saved vocab and predicts (mapping a `None` feature to `numpy.nan`).
    `save_artifact(dir: Path, *, version: str, ubj: bytes, metadata: Mapping[str, JsonValue])`
    takes primitives only, never `ml.ClassicalModel` (ARCH-04: adapters never import `ml`; arch
    review 00-03 #2); it writes both files atomically (temp file + rename) and is called by
    bootstrap only, which unpacks `model.bytes_ubj`, `model.metadata`, `model.version`.
- Owned paths: `src/relay_sourcing/ml/train_xgb.py`, `src/relay_sourcing/adapters/xgb_pricer.py`,
  `tests/unit/valuation/test_classical.py`
- Depends-on: P02-T1, P02-T3, P02-T4
- Skills: valuation-ml, python-architecture
- Acceptance:
  - S02-AC-2 (classical part): training input contains only train-slice ids (spy on the row
    list; early-stopping rows are a subset of train) (`test_s02_ac2_classical_train_only`).
  - S02-AC-24 (classical part): two trainings on the 600-row set with seed 7 give identical ubj
    bytes, version and predictions; `save_artifact` + `XgbPricer.load` gives predictions equal to
    `predict_rows` for the same rows (`test_s02_ac24_classical_deterministic`,
    `test_s02_ac24_train_serve_parity`); an unseen brand or category maps to `__unknown__`
    without raising (`test_s02_ac24_unknown_category_bucket`); a tampered ubj is refused
    (`test_s02_ac24_sha_mismatch_refused`).
- Test command: `uv run pytest -q tests/unit/valuation/test_classical.py -k "s02_ac2_ or s02_ac24_"`
- Known gotchas:
  - Native XGBoost categoricals raise on unseen categories (R-05 gotcha 7); one-hot with an
    `__unknown__` column avoids it and avoids pandas (forbidden by A1).
  - Determinism is verified only for fixed `n_jobs` on CPU `hist` (R-05 §3): keep `n_jobs=1`.
  - Never pickle or joblib; load only from the artifact dir; check the sha256 sidecar.
  - `ml/` must not write files (ARCH-07): it returns bytes; `bootstrap/train.py` persists them.
  - `adapters/xgb_pricer.py` imports `domain`, `ports`, stdlib, numpy and xgboost only; the
    import-linter ARCH-04 contract fails if it names `ClassicalModel` (keep the train/serve
    parity test in `tests/`, which may import both).
  - xgboost and sklearn are untyped: `ignore_missing_imports` comes from A15; keep the wrapper
    functions typed so `mypy --strict` stays meaningful.

### P02-T6: Factory-gateway specialist adapter
- Action: `adapters/factory_specialist.py` `FactorySpecialist` implementing A7 `PriceSpecialist`
  (ADR-015, SEC-Q3, SEC-SECRET, SEC-TRACE):
  - Constructor (values, never settings, ARCH-04): `gateway_url: str`, `proxy_key: SecretStr`,
    `proxy_secret: SecretStr`, `timeout_s`, `max_attempts`, `backoff_s=(2.0, 4.0)`, injectable
    `httpx2` transport and `sleep`; one `httpx2.AsyncClient(follow_redirects=False,
    trust_env=False, timeout=httpx2.Timeout(timeout_s))` (A1, CROSS-PLAN P10).
  - Gateway URL check (SEC-SECRET, SEC review 00-03 #5): the constructor parses `gateway_url`
    strictly and raises `ValueError("RELAY_FACTORY_GATEWAY_URL must be an https URL without
    userinfo")` (never echoing the value) unless the scheme is `https`, the host is non-empty,
    there is no userinfo (`user@`, `user:pw@`), no query or fragment, and no whitespace or control
    character. An `http://` gateway would carry `Modal-Key` / `Modal-Secret` in clear, so it is
    refused before any client exists. Tests use `https://gateway.factory.test`.
  - `price(offer, allowance) -> SpecialistEstimate`: body `{"domain_id": "pricing", "fields":
    factory_fields(offer)}` only; headers `Modal-Key` / `Modal-Secret`
    (`get_secret_value()` at send time only); one attempt = POST plus manual redirects (same
    origin = scheme, host, port after default-port normalisation; 307/308 re-POST, 301/302/303
    -> GET; max 3 hops; a cross-origin `Location` -> unavailable `cross_origin_redirect`
    without sending a request, PD15); body read with a 64 KiB cap; the attempt bounded by
    `asyncio.timeout(timeout_s)`.
  - Classification of each attempt:
    - 200 + strict `GatewayResponse` (`extra="forbid"`, all 13 documented fields required,
      `domain_id == "pricing"`, `contract_version == 1`, `reason_code` in the factory's closed
      vocabulary, PD9) with `result_kind == "adapter"` and `value` an int/float (not bool, not
      string) that is whole and in [1, 99999] -> estimate `Decimal(value).quantize("0.01")`.
    - 413 with error code `body_too_large`, or 422 with `invalid_request` / `unknown_field`
      (error body `{"error": {"code", "keys"}}` parsed strictly) -> rejected, no retry.
    - 200 with `result_kind` in (`fallback`, `needs_review`) and `diverted_by` in the factory
      validator reasons (`parse_error`, `out_of_bounds`, `not_in_label_set`, `schema_invalid`,
      `too_long`, `truncated`, `missing_citation`, `bad_citation`, `pii_echo`, `template_echo`,
      `low_confidence`) -> rejected, no retry, reason = that `diverted_by` (A6,
      CLARIFICATIONS D20).
    - Anything else (other non-adapter results incl. engine reasons, 401/403/404/429/5xx, a 422
      without a parseable code, schema failure, non-whole or out-of-range value, timeout,
      connection error, cross-origin redirect, hop limit) -> unavailable with the gateway
      `reason_code` or `transport`.
  - Retries: unavailable attempts are retried up to `max_attempts` in total with `sleep(2)`, then
    `sleep(4)`; then raise `EstimatorUnavailable(component="specialist", reason_code=<last>)`;
    rejected raises `SpecialistRejected(reason_code)` immediately. The fallback `value` is never
    returned.
  - Usage: `Usage.zero("factory/<served_name>")` (CLARIFICATIONS D4); logs carry `offer_id`,
    attempt, `result_kind`, `reason_code`, `flagged`, HTTP status only; never headers, body,
    fields, URLs or exception text.
- Owned paths: `src/relay_sourcing/adapters/factory_specialist.py`,
  `tests/unit/valuation/test_factory_specialist.py`
- Depends-on: P02-T1
- Skills: model-adapters, security
- Acceptance (in-process `httpx2` mock transport, no sockets):
  - S02-AC-25: one request to `<url>/v1/predict`; body keys exactly `domain_id`, `fields`;
    `fields` keys exactly the five, within caps, sanitised; `Modal-Key` / `Modal-Secret` present;
    no `model`, `temperature`, `max_tokens`, price or comparable key at any depth
    (`test_s02_ac25_*`).
  - S02-AC-26: adapter 412.0 -> `"412.00"`; each of fallback (engine reason), needs_review
    (engine reason), 129.5, 0, 100000, `"412"`, `true`, missing field, unknown field, wrong
    `domain_id`, `contract_version` 2, unknown `reason_code`, 500, 404, 429, timeout ->
    `EstimatorUnavailable`; 413 and 422 raise `SpecialistRejected`, not unavailable
    (`test_s02_ac26_*`).
  - S02-AC-27: fallback then adapter -> estimate on attempt 2 after `sleep(2)`; always fallback
    -> exactly 3 requests (`max_attempts=3`), sleeps `[2, 4]`, unavailable with the last
    `reason_code`; never the fallback value (`test_s02_ac27_*`).
  - S02-AC-29: 303 to another origin -> no request reaches that origin, unavailable; same-origin
    307 followed with the headers; captured logs (all loggers at DEBUG, incl. `httpx2` and
    `httpcore2`), the raised error's `str`/`repr` and attributes contain neither the key nor the
    secret (`test_s02_ac29_*`).
  - S02-AC-32 (adapter part): 422 `invalid_request`, 422 `unknown_field`, 413 `body_too_large`
    and a validator divert (`fallback`, `diverted_by=out_of_bounds`) each raise
    `SpecialistRejected` after exactly one request, with the code as `reason_code`
    (`test_s02_ac32_adapter_*`).
  - S02-AC-7 (adapter part): an AST scan of the P02 source paths finds `httpx2` imported only in
    `adapters/factory_specialist.py` (`test_s02_ac7_only_factory_adapter_sends_http`).
  - S02-AC-31 (adapter part, `test_s02_ac31_gateway_url_must_be_https`): `http://gw.test`,
    `https://user:pw@gw.test`, `https://gw.test?x=1`, `ftp://gw.test` and `https:///v1` each
    raise `ValueError` naming `RELAY_FACTORY_GATEWAY_URL`; the message contains neither the URL
    nor the key or secret; the mock transport records zero requests; `https://gw.test` and
    `https://gw.test/base/` are accepted.
- Test command: `uv run pytest -q tests/unit/valuation/test_factory_specialist.py -k "s02_ac7_ or s02_ac25_ or s02_ac26_ or s02_ac27_ or s02_ac29_ or s02_ac31_ or s02_ac32_"`
- Known gotchas:
  - Modal returns 303s for long requests; following them across origins would leak the proxy
    headers (ADR-015). Never `follow_redirects=True`.
  - `httpx2` is pinned at 2.18.1 (A1). R-02 verifies `AsyncClient` and `Timeout`; the mock
    transport class name is UNVERIFIED: check `httpx2.MockTransport` on the pinned version,
    else subclass `httpx2.AsyncBaseTransport` in the test. Always pass an explicit timeout
    (httpx2 defaults to 5 s).
  - The gateway error body is `{"error": {"code": str, "keys": [str]}}`; only key names, never
    values.
  - JSON `412.0` parses as float: whole-dollar check is `value == int(value)` on a non-bool
    number; reject strings even if numeric.
  - Cold starts last 138-403 s: three attempts (~66 s worst case) usually fail on a cold
    gateway; that is the designed outage path (node fails, SPEC-05 resumes later).
  - SecretStr: never format settings or the adapter into messages; tests assert the literal
    secret is absent from `caplog.text`.

### P02-T7: Stacker fit, content-derived version id, version record
- Action: `ml/fit_stacker.py` (ADR-004, R-05 §4; public names are the ones PLAN-SPEC-06 imports,
  PD19, CROSS-PLAN P31):
  - `EstimateRow`, a frozen dataclass, is the one row type shared by `ml/eval_valuation.py`,
    `relay train` and P06 refit/eval:
    `EstimateRow(item_id: str, category: Category, specialist: Decimal, rag: Decimal,
    classical: Decimal, actual: Decimal, sold_at: datetime)`.
    - `item_id` is the `sold_id` for history rows; P06 passes the `offer_id` for realised rows.
    - All money is `Decimal`; `sold_at` is UTC-aware.
  - `fit_stacker(rows: Sequence[EstimateRow], min_n: int) -> StackerFit`:
    - one `LinearRegression(positive=True, fit_intercept=False)` per category and one global,
      on the three estimates (price space);
    - weights go through `normalise_weights` (all-zero gives 1/3 each);
    - categories with fewer than `min_n` rows use the global weights, are omitted from the
      per-category `weights` and are listed in `fallback_categories`.
    - It returns `StackerFit(weights: dict[str, CategoryWeights], per_category_n: dict[str,
      int], min_n: int, fallback_categories: tuple[Category, ...])`, a frozen dataclass whose
      `weights` include `__global__`.
  - The version id is `domain/valuation.stacker_version_id(...)` (T1). This module defines no
    second id function.
  - `build_version(fit: StackerFit, *, holdout_definition_hash: str, sold_history_hash: str,
    classical_model_version: str, metrics: Mapping[str, Any], gate: StackerGate, now: datetime,
    data_window: Mapping[str, str], status: StackerStatus, row_counts: Mapping[str, int],
    realised_rows: int = 0, realised_sales_hash: str | None = None) -> StackerVersion`
    (CROSS-PLAN P31: realised-sales inputs).
    - `stacker_version = stacker_version_id(fit.weights, fit.per_category_n, fit.min_n,
      holdout_definition_hash, sold_history_hash, realised_sales_hash,
      classical_model_version)`.
    - `weights_hash = "sha256:" + sha256_hex(canonical_json(weights))`.
    - `rows` follows A4.5 exactly (`extra="forbid"`; arch review 00-03 #1, CRITICAL):
      `rows` is the A4.5 value with `validation_slice=row_counts["validation"]`,
      `realised=realised_rows`, `per_category=dict(fit.per_category_n)`. No other key goes into `rows`: the train and
      holdout counts go into `metrics["row_counts"] = {"train": ..., "validation": ...,
      "holdout": ...}` (merged into the caller's `metrics`, never overwriting a caller key).
    - `realised_sales_hash` is stored as given.
    - `fitted_at = now`, and `fallback_categories` comes from `fit`.
    - It raises `ValueError` when `realised_rows > 0` and `realised_sales_hash is None`, or the
      reverse.
    - `relay train` calls it with the defaults (`realised = 0`, hash `None`). P06's `relay
      refit` passes both.
- Owned paths: `src/relay_sourcing/ml/fit_stacker.py`, `tests/unit/valuation/test_stacker.py`
- Depends-on: P02-T1
- Skills: valuation-ml
- Acceptance:
  - S02-AC-13: weights non-negative and summing to 1; a category with n < `min_n` uses global
    and is listed in `fallback_categories`; constructed inputs where NNLS returns all zeros give
    1/3 each; no intercept (`test_s02_ac13_*`).
  - S02-AC-14 (id and record): identical inputs give the same id; changing any hashed input
    changes it; `fitted_at` does not; the built `StackerVersion` validates, has status `fitted`
    and every listed field; saving it twice into `InMemoryStackerStore` adds one row
    (`test_s02_ac14_version_id_content_derived`, `test_s02_ac14_build_version_fields`).
  - S02-AC-14 rows shape (`test_s02_ac14_build_version_rows_shape`): the returned
    `StackerVersion` validates against A4.5; `set(version.model_dump(mode="json")["rows"]) ==
    {"validation_slice", "realised", "per_category"}`; `validation_slice ==
    row_counts["validation"]`; `per_category == fit.per_category_n`; `metrics["row_counts"]` holds the train,
    validation and holdout counts; `StackerVersion.model_validate(version.model_dump(mode=
    "json"))` round-trips (the shape P02-T2's `rows jsonb` column and P06 read back).
  - S02-AC-14 / CROSS-PLAN P31 (`test_s02_ac14_build_version_realised_inputs`):
    - `build_version(..., realised_rows=12, realised_sales_hash="sha256:ab…")` gives
      `rows.realised == 12`, the stored `realised_sales_hash`, and an id equal to
      `stacker_version_id(...)` over the same seven inputs;
    - that id differs from the defaults' id;
    - the defaults give `rows.realised == 0`, hash `None`;
    - a mismatched pair (rows without hash, or hash without rows) raises `ValueError`.
  - S02-AC-2 (fit part): `fit_stacker` receives only validation-slice rows when driven by
    `run_train` inputs (`test_s02_ac2_stacker_validation_only`).
  - S02-AC-24 (fit part): two `fit_stacker` calls on the same rows give equal weights and id
    (`test_s02_ac24_fit_deterministic`).
- Test command: `uv run pytest -q tests/unit/valuation/test_stacker.py -k "s02_ac2_ or s02_ac13_ or s02_ac14_ or s02_ac24_"`
- Known gotchas:
  - sklearn's `positive=True` constrains coefficients, not the intercept; with
    `fit_intercept=False` there is none (R-05 gotcha 8). Raw NNLS weights need not sum to 1.
  - Convert estimates to float for sklearn inside `ml/` only; back to Decimal via
    `normalise_weights`; weights are stored as decimal strings.
  - On the 600-row set every category is below `STACKER_MIN_N=50`, so add a constructed dataset
    for the per-category path.

### P02-T8: Valuation metrics and the evaluation loop
- Action:
  - `ml/metrics.py` (frozen definitions once approved, P8). Public names are the ones
    PLAN-SPEC-06 imports (PD19, CROSS-PLAN P31):
    - `BootstrapSpec` (pydantic, frozen, `extra="forbid"`): `method`, `fallback`, `level`,
      `resamples`, `seed`, `min_n`. This is exactly the holdout definition's
      `metrics.mae_ci` block, and `HoldoutDefinition` uses this model for it.
    - `mae_ci(values: Sequence[Decimal], spec: BootstrapSpec) -> MeanCi`.
      - `MeanCi(n, mean: Decimal, lo: Decimal | None, hi: Decimal | None, method_used:
        Literal["BCa", "percentile", "point"])`.
      - The mean of `values` with a `scipy.stats.bootstrap` CI: BCa, `rng=np.random.
        default_rng(spec.seed)`, percentile fallback on a degenerate or NaN interval, and the
        point estimate when all values are equal.
      - Callers pass absolute errors for MAE. Signed values are allowed: P06's margin error
        uses the same function.
      - Empty input gives `n=0`, `mean=0`, `lo=hi=None`.
    - `paired_gate(candidate_abs_errors: Sequence[Decimal], best_abs_errors: Sequence[Decimal],
      *, tolerance_ratio: Decimal, spec: BootstrapSpec) -> PairedGate`.
      - The two sequences are aligned per item; a length mismatch raises `ValueError`.
      - It computes `d_i = cand_i − best_i`, a bootstrap CI of `mean(d)` per `spec`, `threshold
        = tolerance_ratio × mean(best)`, and `passed = hi <= threshold`.
      - `PairedGate(n, best_mae, mean_diff, lo, hi, threshold, passed)`.
      - SPEC-02 uses it for stacker vs best single model. P06 refit uses it for candidate vs
        active, where active plays "best".
    - `spearman(x: Sequence[Decimal], y: Sequence[Decimal]) -> Decimal | None`: rho to 4 dp
      (ROUND_HALF_EVEN); `None` when either side is constant or n < 2.
    - `decile_table(spread: Sequence[Decimal], abs_errors: Sequence[Decimal]) ->
      list[DecileRow]`.
      - `DecileRow(decile, n, spread_lo, spread_hi, mae)`.
      - Bin edges are numpy quantiles of `spread`; duplicate edges are dropped, so there may
        be fewer than 10 rows.
    - `calibration(spread, abs_errors) -> Calibration(spearman, deciles)` only composes the
      two functions above.
  - `ml/eval_valuation.py` (evaluation part):
    - `EstimatorPorts(comparables, specialist, classical, chat)`.
    - `estimate_rows(rows: Sequence[SoldHistoryRow], ports: EstimatorPorts, allowance:
      Allowance, *, k: int, est_max_ratio: Decimal, rag_max_tokens: int, sample: int | None =
      None, seed: int) -> EstimateRowsResult`.
      - Result (frozen): `rows: list[EstimateRow]` (T7), `excluded: dict[str, int]` (by
        reason), `usage: UsageTotals`, `refused: bool`.
      - `usage` is the sum (`UsageTotals.of`) of the `Usage` of every port call made: refused,
        failed-with-usage (`ModelOutputInvalid` carries usage) and successful. P06's eval
        budget reads it (CROSS-PLAN P31).
      - Per row: comparables with `sold_before=row.sold_at` and `exclude_ids=[row.sold_id]`
        (S02-AC-5), the node's RAG prompt, `check_rag`, one retry, and bounds. The helpers are
        the shared `domain/valuation.py` ones; the bound comes from the top comparable only
        (PD7).
      - Rows with an invalid or out-of-bounds estimate, no comparables, or a
        `SpecialistRejected` are excluded and counted by reason.
      - `allowance` is chained with `Allowance.after(usage)` after every call. A refusal stops
        further calls and sets `refused`.
      - `sample` takes a seeded `random.Random(seed)` sample of row ids, in sorted id order.
    - `evaluate(rows: Sequence[EstimateRow], weights: Mapping[str, CategoryWeights],
      definition: HoldoutDefinition) -> ValuationReport`.
      - `min_n`, `tolerance_ratio` and the bootstrap settings come from `definition.metrics`;
        there are no extra parameters, so P06 reproduces the SPEC-02 figures exactly.
      - The report holds, per category and overall: n; `MeanCi` (`mae_ci`) for specialist,
        RAG, classical and stacker (stacker = `blend` with `weights_for`); the best single model
        per category; and a `PairedGate` (`paired_gate` of stacker vs best) for categories with
        n >= `min_n` and overall. Smaller categories are flagged, not gated.
      - It also holds the calibration (`spearman`, `decile_table` over the stacker's spread and
        absolute error), excluded counts and the definition hash.
    - `render_report(report) -> str`.
- Owned paths: `src/relay_sourcing/ml/metrics.py`, `src/relay_sourcing/ml/eval_valuation.py`,
  `tests/unit/valuation/test_metrics.py`
- Depends-on: P02-T1, P02-T3, P02-T4, P02-T7
- Skills: valuation-ml
- Acceptance:
  - S02-AC-21: `evaluate` on the 600-row set (999 resamples) gives, per category, overall and
    per model, n, MAE and a 95% CI with lo <= MAE <= hi; categories below `min_n` are flagged;
    a constant error vector gives an interval equal to the point estimate; `mae_ci` on signed
    values returns their mean (`test_s02_ac21_report_shape`,
    `test_s02_ac21_degenerate_percentile`, `test_s02_ac21_mae_ci_signed_values`).
  - S02-AC-22: constructed error vectors: stacker clearly better -> passed; clearly worse ->
    failed; within tolerance -> passed; n < 30 -> reported, flagged, not gated; best single
    chosen per category on the holdout (`test_s02_ac22_*`).
  - S02-AC-23: Spearman and decile table present; equal across two runs; monotone synthetic data
    gives rho > 0 and top-decile MAE > bottom-decile MAE (`test_s02_ac23_*`).
  - S02-AC-5 (loop part): every comparables call made by `estimate_rows` carries
    `sold_before == row.sold_at` and `exclude_ids == [row.sold_id]` (spy)
    (`test_s02_ac5_estimate_rows_cutoff`).
  - S02-AC-18 / CROSS-PLAN P31 (`test_s02_ac18_estimate_rows_usage_and_refusal`):
    - with a `FakeChat` `cost_per_call`, `EstimateRowsResult.usage` equals the sum of every spy
      call's usage, including one invalid-then-retried RAG call;
    - an allowance covering 3 rows gives `refused=True`, 3 `EstimateRow`s and no fourth call.
  - S02-AC-22 (gate primitive, `test_s02_ac22_paired_gate_primitive`):
    - `paired_gate` on constructed aligned errors passes when the candidate equals best;
    - it fails when the candidate is 10% worse on every item;
    - `threshold == tolerance_ratio × mean(best)`;
    - a length mismatch raises `ValueError`.
  - S02-AC-23 (primitives, `test_s02_ac23_spearman_decile_primitives`): `spearman` of a
    constant side is `None`; `decile_table` with tied spreads drops duplicate edges;
    `calibration` equals the two called directly.
- Test command: `uv run pytest -q tests/unit/valuation/test_metrics.py -k "s02_ac5_ or s02_ac18_ or s02_ac21_ or s02_ac22_ or s02_ac23_"`
- Known gotchas:
  - SciPy 1.18 takes `rng=` for `bootstrap`; `random_state` is deprecated.
  - BCa emits `DegenerateDataWarning` and NaN intervals on constant samples; catch the warning
    locally (A15 sets no global `filterwarnings = error`, but stay explicit) and fall back.
  - Metric definitions and the holdout are frozen (P8): never tune them, the resample count or
    the tolerance to pass a gate.
  - Spread calibration uses absolute spread vs absolute error as the spec states.
  - `ModelOutputInvalid` carries `usage`: add it to the slice usage before retrying.

### P02-T9: `valuation-mcp` server and its client adapter
- Action:
  - `adapters/mcp_valuation.py` (ARCH-04): tool argument models `ComparablesArgs(offer:
    NormalisedOffer, k, allowance: Allowance, sold_before?, exclude_ids)` and `PriceArgs(offer,
    allowance)` (PD1), `ToolError(code, field, message, reason_code)` with codes
    `invalid_input`, `rejected`, `unavailable`, `model_unavailable`, `budget_refused`; tool
    results are the domain models `ComparablesResult`, `SpecialistEstimate`,
    `ClassicalEstimate` (A4.5). `McpValuation(session)` implements `Comparables`,
    `PriceSpecialist` and `ClassicalPricer` over one MCP client session (stdio child in
    production, in-memory session in tests): validates `structured_content` with the result
    models (k bound, prices > 0); maps `rejected` -> `SpecialistRejected(reason_code)`,
    `budget_refused` (reason `tokens`|`cost`) -> result with value `None` and
    `Usage.refusal(kind, "valuation-mcp/<tool>")`, `invalid_input` (PD16), `unavailable`,
    `model_unavailable`, a transport failure, a closed session or a malformed result ->
    `EstimatorUnavailable(component, reason_code)`.
  - `mcp_servers/valuation.py` (ARCH-05, DESIGN §3.3, ADR-010): `ValuationServerDeps(specialist,
    comparables, classical, k_max, now: Clock)`; `build_server(deps) -> MCPServer` with exactly
    `price_specialist`, `comparables`, `price_classical`, each
    `ToolAnnotations(read_only_hint=True, open_world_hint=False)`; handlers re-validate every
    argument inside the handler (offer as strict `NormalisedOffer`; `k` int 1..`k_max`, not
    bool; `sold_before` tz-aware ISO 8601, default `deps.now()`; `exclude_ids` <= 1 id matching
    `^sh-[0-9]{7}$`; `allowance` as `Allowance`); a refused embedding -> `budget_refused`;
    `SpecialistRejected` -> `rejected`; `EstimatorUnavailable`/`ModelUnavailable`/
    `ModelTimeout`/`StoreUnavailable` -> `unavailable` with a closed reason; a catch-all maps
    any other exception to `unavailable` without its text. No writes anywhere.
  - `startup_checks(settings, meta, versions, artifact_dir) -> None | StartupError` (pure-ish,
    testable) and `main() -> int`: `settings = load_settings(ValuationSettings)` (child class,
    `env_file=None`; every value, secret or not, comes from it, never from `PolicySettings`,
    A13.6, PLAN-00 Q29c); order:
    S02-AC-31 (factory provider with a missing `FACTORY_GATEWAY_URL` / `FACTORY_PROXY_KEY` /
    `FACTORY_PROXY_SECRET` -> stderr message naming the setting, exit 1, no value; a
    `FACTORY_GATEWAY_URL` that is not `https` or carries userinfo -> the same refusal, checked
    before any client or pool exists, SEC review 00-03 #5); pool on
    `DATABASE_URL` (relay_valuation) with `configure=register_vector_async`;
    `check_index(SoldHistoryStore.meta(), expected_model, EMBED_DIMS)` with expected model
    `fake/hashing-1536` when `MODEL_PROVIDER=fake`, else `EMBED_MODEL` (S02-AC-6); classical
    artifact for the active version's `classical_model_version` from
    `PostgresStackerStore.list_versions()` (`v0-equal` -> `artifacts/classical/latest.json`
    pointer, PD8; missing or sha mismatch -> exit 1 with a `relay train` hint). Deps:
    `FakeSpecialist(seed, price_fn=seeded_specialist_price(seed))` or `FactorySpecialist` per
    `SPECIALIST_PROVIDER`; `PgvectorComparables`; `XgbPricer`; `HashingEmbedder` or the P00
    LiteLLM embedder per `MODEL_PROVIDER`. Logs to stderr only (JSON lines, ids and codes);
    serves stdio.
- Owned paths: `src/relay_sourcing/adapters/mcp_valuation.py`,
  `src/relay_sourcing/mcp_servers/valuation.py`, `tests/unit/valuation/test_valuation_mcp.py`
- Depends-on: P02-T4, P02-T5, P02-T6
- Skills: mcp-builder, security, python-architecture, model-adapters
- Acceptance (in-memory MCP client session against `build_server(fake deps)`, no sockets):
  - S02-AC-20: `list_tools` returns exactly the three names with read-only, closed-world
    annotations; k 0, k 11, k `true`, naive `sold_before`, two `exclude_ids`, an extra offer
    field, a category not in the enum and a missing `allowance` each give `invalid_input` with
    `field`; a dependency raising an exception whose text holds a planted path, SQL and secret
    gives `unavailable` whose payload contains none of them and no traceback
    (`test_s02_ac20_*`).
  - S02-AC-31: for each of the three factory settings unset, `startup_checks`/`main` refuses,
    the message names it and contains no setting value (`test_s02_ac31_*`).
  - S02-AC-31 (`test_s02_ac31_http_gateway_refused`): `RELAY_SPECIALIST_PROVIDER=factory` with
    `RELAY_FACTORY_GATEWAY_URL=http://gw.factory.test` (and, separately,
    `https://u:p@gw.factory.test`) exits 1 before opening a pool; stderr names
    `RELAY_FACTORY_GATEWAY_URL` and contains neither the URL nor the key or secret; no `httpx2`
    client is constructed (constructor spy).
  - S02-AC-6 (startup): meta with another embed model or width -> startup refused
    (`test_s02_ac6_server_start_refused`).
  - S02-AC-7: with fake deps no `httpx2` client or transport is constructed (spy on the
    constructor); the client adapter returns the fake specialist price
    (`test_s02_ac7_fake_no_network`).
  - S02-AC-18 (adapter part): a `budget_refused` tool error becomes a result with value `None`
    and `usage.refused` set (`test_s02_ac18_budget_refused_mapped`).
  - S02-AC-28 (adapter part): `unavailable`, `model_unavailable`, `invalid_input` errors and a
    closed session raise `EstimatorUnavailable` naming the component
    (`test_s02_ac28_errors_mapped`).
  - S02-AC-32 (adapter part): `rejected` with `reason_code=unknown_field` raises
    `SpecialistRejected("unknown_field")` (`test_s02_ac32_rejected_mapped`).
- Test command: `uv run pytest -q tests/unit/valuation/test_valuation_mcp.py -k "s02_ac6_ or s02_ac7_ or s02_ac18_ or s02_ac20_ or s02_ac28_ or s02_ac31_ or s02_ac32_"`
- Known gotchas:
  - `mcp==2.3.0`: `MCPServer`; the SDK no longer pre-validates arguments (R-02 §2): validate in
    the handler. Unexpected exceptions become a sanitised `-32603`; return structured
    `is_error` results for expected errors; catch both on the client. The in-memory client and
    stdio client APIs are UNVERIFIED in R-02 (PLAN-00 Q13): reuse whatever P00-T9's spike
    settled on.
  - stdout is the protocol channel: never `print()` in the server; log to stderr.
  - The child gets only the A13.3 valuation allow-list; `cwd` is a run directory without
    `.env`; `child_env` makes `*_FILE` / `*_DIR` paths (`ARTIFACTS_DIR`, `CATEGORIES_FILE`)
    absolute before spawning (CROSS-PLAN P17). The child reads them through
    `ValuationSettings`, the only class that holds the factory secrets (P18).
  - Annotations are hints, not access control; the trust boundary is the read-only DB role and
    the fact that no model gets these tools (ADR-012).
  - The SEC-Q2 and "ADR-003 valuation-mcp never reaches ops" import-linter contracts name
    `mcp_servers.valuation`: never import `adapters.mcp_ops`, `mcp_servers.ops` or Slack.
  - A running child keeps the classical model it loaded at start; `relay run` spawns it per
    process, so a new `relay train` takes effect on the next run.

### P02-T10: Value node
- Action: `graph/nodes/value.py` `make_value(deps: ValueDeps, policy: ValuePolicy) -> NodeBody`
  (ARCH-03, ARCH-08, SEC-Q2, SEC-Q3, SEC-Q4, IDEM-01, CROSS-PLAN P1/P2). The body `(state,
  ctx)` takes `state["new_offer_ids"]` that have an entry in `state["normalised"]`, in order,
  one offer at a time, with `allowance = ctx.allowance` reduced by `allowance.after(usage)`
  after every port call (refused, failed-with-usage and successful calls alike):
  1. Re-validate the `NormalisedOffer`; take `Offer.price` from `state["offers"]`.
  2. `comparables.search(offer, policy.k, allowance, sold_before=ctx.now)`; `comparables is
     None` -> refused; empty -> drop `no_comparables` (no further calls for that offer).
  3. `specialist.price(offer, allowance)`; `price is None` -> refused; `SpecialistRejected`
     -> drop `specialist_rejected` with `reason_code` as detail.
  4. `classical.price(offer, allowance)`; `price is None` -> refused.
  5. RAG: `chat.complete_structured(RagOutput, RAG_SYSTEM_PROMPT, rag_content(offer,
     comparables), "frontier", allowance, max_tokens=policy.rag_max_tokens)`; `value is None`
     -> refused; `ModelOutputInvalid` (usage counted) or a failing `check_rag` -> exactly one
     retry with identical inputs; still failing -> drop `rag_invalid` or
     `rag_no_valid_citation` (reason of the last attempt, PD10); removed ids logged with
     `offer_id` and count.
  6. `check_bounds` with `estimate_bound(offer price, top comparable, policy.est_max_ratio)`;
     violation -> drop `estimate_out_of_bounds`, detail names estimator and bound.
  7. `stackers.current(offer.category)` -> `StackerWeights`; `blend`, `spread`, `confidence`;
     `Valuation` stamped with `weights.stacker_version`.
  - Any refused result -> stop every further port call, keep completed valuations, leave the
    rest unvalued and undropped; the refused usage is in the update; the node does not write
    `stop_reason` (the P05 guard maps `usage.refused` to `budget_*`, S02-AC-18, X4).
  - `EstimatorUnavailable` (incl. `EmbeddingMismatch`), `ModelTimeout`, `ModelUnavailable`,
    `StoreUnavailable` or any other exception -> propagate (node fails, no drop for unvalued
    offers, S02-AC-28).
  - After the loop: `valuations.record_valuation(v, ctx.run_id, ctx.now)` for each valuation,
    then `offers.record_dropped(drops)` (`DroppedOffer(run_id=ctx.run_id, source=ctx.source,
    stage="value", ..., dropped_at=ctx.now)`); return `{"valuations": {offer_id: v},
    "dropped": drops, "usage": UsageTotals.of(usages)}` (A8.1). Logs: ids, codes, counts,
    estimator, bound, `stacker_version`; never offer text or comparable prices (SEC-TRACE).
- Owned paths: `src/relay_sourcing/graph/nodes/value.py`,
  `tests/unit/valuation/test_value_node.py`
- Depends-on: P02-T1
- Skills: python-architecture, model-adapters, security, valuation-ml
- Acceptance (body called directly with a `NodeContext`; P00 fakes on one `InMemoryBacking`;
  `FakeChat` heuristic unless stated):
  - AC-6: three offers -> three `Valuation`s with all three estimates, blended equal to
    `blend(...)` with the active weights, spread, confidence, 1..k comparables, non-empty cited
    ids, `stacker_version`; spies show exactly one specialist, one classical, one comparables and
    one chat call per offer; an empty input makes no call and returns an empty update
    (`test_ac06_*`).
  - S02-AC-8: scripted RAG citing one foreign id -> stored `rag_cited_ids` subset of the given
    ids, one log record with `offer_id` (`test_s02_ac8_node_*`).
  - S02-AC-9: extra field / missing price / too many ids twice -> exactly two chat calls, drop
    `rag_invalid`; only-foreign ids twice -> `rag_no_valid_citation`; invalid then valid ->
    valued (`test_s02_ac9_node_*`). The RAG call's `content` in the FakeChat spy equals
    `rag_content(offer, comparables)`, so T1's `test_s02_ac9_rag_content_untrusted_block`
    covers what the node sends (`test_s02_ac9_node_sends_rag_content`).
  - S02-AC-10: specialist above the bound and classical at 0 each drop the offer with
    `estimate_out_of_bounds` naming the estimator and the bound (`test_s02_ac10_node_*`).
  - S02-AC-11: a category with own weights uses them; one without uses `__global__`; the
    valuation records the same version id (`test_s02_ac11_node_*`).
  - S02-AC-15: state valuations and the `ValuationStore` rows carry the version returned by
    `current`, incl. `v0-equal`; an activation between two offers gives each offer the version
    it actually used (`test_s02_ac15_*`).
  - S02-AC-16: running the body twice for the same offers (second run with a different scripted
    RAG price) leaves one stored valuation per `offer_id`, equal to the second update
    (`test_s02_ac16_*`).
  - S02-AC-17: one offer with no comparables among three -> one drop at stage `value` with its
    code, two valuations (`test_s02_ac17_*`).
  - S02-AC-18: a `FakeChat` per-call cost and an allowance covering two offers -> two
    valuations, `usage.refused` set in the update, no further spy calls, the third offer
    neither valued nor dropped (`test_s02_ac18_*`).
  - S02-AC-19: `FakeChat` adversarial mode (A11 RAG catalogue) over the demo offers -> every
    valuation in state and store passes the `Valuation` invariants, cited ids within the given
    set, estimates within bounds; no extra field persisted (`test_s02_ac19_*`).
  - S02-AC-28: `FakeSpecialist`, `FakeChat` (`ModelUnavailable`, `ModelTimeout`),
    comparables (`EmbeddingMismatch`), classical (`EstimatorUnavailable`) and the backing's
    `ValuationStore` (`fail(...)` -> `StoreUnavailable`; a small raising stub port where a P00
    fake has no failure injection) each make the body raise with no `value`
    drop recorded; a re-run after recovery values every offer once (`test_s02_ac28_*`).
  - S02-AC-32: `FakeSpecialist` scripted `SpecialistRejected` (`invalid_request`,
    `unknown_field`, `body_too_large`, `out_of_bounds`) for one of three offers -> one specialist
    call for it, one drop `specialist_rejected` with the code as detail, two valuations, body
    succeeds (`test_s02_ac32_*`).
- Test command: `uv run pytest -q tests/unit/valuation/test_value_node.py -k "ac06 or s02_ac8_ or s02_ac9_ or s02_ac10_ or s02_ac11_ or s02_ac15_ or s02_ac16_ or s02_ac17_ or s02_ac18_ or s02_ac19_ or s02_ac28_ or s02_ac32_"`
- Known gotchas:
  - Imports only `domain`, `ports`, `graph.state`, `graph.deps`, `langgraph` (ARCH-03);
    `ValueDeps` comes from the cycle-free `relay_sourcing.graph.deps` [P00] (CROSS-PLAN R1,
    PLAN-00 Q30a) and `ValuePolicy` from `relay_sourcing.domain.models`, never from
    `graph.build`. `ValueDeps` is P00's and has no `OpsClient` or
    `FeedsClient` (SEC-Q2 test is P00's; keep it green).
  - A body that raises applies no state update, so persisting at the end plus upserts keeps rows
    equal to state on re-run (S02-AC-16); drops are idempotent on `(run_id, stage, offer_id)`.
  - Allowance refusal is not an outage and not a drop (X4, X15).
  - The P05 guard retries `TransientError` (`EstimatorUnavailable`, `ModelUnavailable`,
    `StoreUnavailable`), `TimeoutError`, `ConnectionError` and `ModelTimeout` (CROSS-PLAN P22).
    The body re-raises them unchanged, and a guard retry re-runs the whole body. That is safe:
    valuations are upserts and drops are idempotent per key. Any other exception fails the run
    for the resume scan. Either way there is no drop (S02-AC-28).
  - Never paste the invalid model output into the retry (SEC-Q3, P3); never put the offer price
    in the RAG prompt.
  - Sequential offers keep usage accounting exact; a cold gateway costs ~66 s on the first offer,
    within `NODE_TIMEOUT_S` 120.
  - The metering wrappers (A13.4) wrap the ports outside the node; the node never writes ledger
    rows.

### P02-T11: `relay train` and full evaluation runs
- Action: `bootstrap/train.py` `main(argv) -> int` (`relay train [--sample N]`, A12) with a
  testable core `run_train(ports, sold_history, stackers, definition_bytes, categories, *,
  settings_values, sample, out, actor, now, write_artifact) -> int`:
  1. `load_definition` (refused -> exit 1, message names the problem); hash printed.
  2. `sold_history.read(None, None)`; empty -> exit 1 with "run relay synth".
  3. Slice by date; `train_classical` on train rows; persist through `save_artifact` and
     update `artifacts/classical/latest.json` (PD8).
  4. `estimate_rows` on validation and holdout rows with `EstimatorPorts`: comparables
     (`PgvectorComparables` on the train pool, `NumpyComparables` in tests), the new classical
     model (`XgbPricer`), chat (`FakeChat` heuristic or the P00 LiteLLM chat model per
     `MODEL_PROVIDER`), specialist: `FakeSpecialist(seed, price_fn=seeded_specialist_price(
     seed))` when `SPECIALIST_PROVIDER=fake`; with `factory`, the `price_specialist` tool of a
     `valuation-mcp` child spawned after step 3 through `bootstrap.common.spawn_mcp("valuation",
     child_env("valuation", {}, settings=train_settings, policy=policy), stack)` (A13.1,
     A13.3; `secrets=None` loads `ChildSecrets`). The child env takes the gateway URL, timeout,
     attempts, artifacts dir and embed model from `policy`, `RELAY_OPENAI_API_KEY` from
     `TrainSettings`, and `RELAY_DATABASE_URL` (= `valuation_database_url`) and the proxy key
     and secret from `ChildSecrets`, with paths made absolute (CROSS-PLAN P17, P18).
     The proxy key never enters this process, and `TrainSettings` has no factory field.
     With `MODEL_PROVIDER=litellm` or `SPECIALIST_PROVIDER=factory`, a seeded sample of
     `TRAIN_SAMPLE` rows per slice (`--sample` overrides); an `Allowance` capped at
     `TRAIN_MAX_COST_USD` (refusal -> exit 1, nothing stored, PD14). The offline allowance
     is `offline_allowance("train", now, max_tokens=OFFLINE_MAX_TOKENS,
     max_cost_usd=policy.train_max_cost_usd)` (A4.2; run id `offline_run_id("train", now)`),
     with no metering rows (CROSS-PLAN P29). The header notes that
     gateway spend is outside Relay budgets when factory.
  5. `fit_stacker` on validation estimates; `evaluate` with the candidate weights.
  6. `build_version` (default realised inputs) + `StackerStore.save`; gate passed -> `activate(id, actor="os:<user>",
     reason="relay train: gate passed", now)` unless already active, print `stacker_version
     <id> active`, exit 0; failed -> status `rejected`, print `gate failed: <categories>;
     active version unchanged (<id>)`, exit 1. An id already stored adds no row (prints the
     same id). The per-category table and calibration summary print first. Exit 2 on usage
     error. `main` builds `TrainSettings` (DB URL, model keys) and `PolicySettings` (every
     other value, CROSS-PLAN P16), both through `load_settings`, and the clock with
     `make_clock(policy)`. It refuses `MODEL_PROVIDER=litellm` without the needed key (exit 1,
     naming the setting) and opens the pool on `TRAIN_DATABASE_URL` with
     `configure=register_vector_async`.
  - Eval-marked full runs on the 20,000-row frozen definition with fakes in
    `tests/unit/valuation/test_eval_full.py` (`pytestmark = pytest.mark.eval`, PD3).
- Owned paths: `src/relay_sourcing/bootstrap/train.py`, `tests/unit/valuation/test_train_cli.py`,
  `tests/unit/valuation/test_eval_full.py`
- Depends-on: P02-T3, P02-T4, P02-T5, P02-T7, P02-T8, P02-T9
- Skills: valuation-ml, python-architecture, security
- Acceptance:
  - S02-AC-2: across one `run_train` on the 600-row set, classical training ids, stacker fit ids
    and holdout evaluation ids are disjoint and match their slices
    (`test_s02_ac2_train_pipeline_slices_disjoint`).
  - S02-AC-3: missing / invalid definition or category mismatch -> exit 1 and nothing stored;
    the stored version and the report carry the definition sha256 (`test_s02_ac3_train_*`).
  - S02-AC-14: an identical second run stores no new row and prints the same id; a run on
    different data adds a version and both are listed (`test_s02_ac14_train_*`).
  - S02-AC-22 (CLI part): a gate-failing run (constructed estimates) stores `rejected`, keeps
    the previous active version and exits 1; passing exits 0 and activates
    (`test_s02_ac22_train_exit_codes`).
  - S02-AC-30 (train part): the activation carries actor `os:<user>`, the reason and the
    injected time (`test_s02_ac30_train_activation_stamped`).
  - S02-AC-7 / CROSS-PLAN P18 (`test_s02_ac7_train_factory_via_valuation_child`):
    - Setup: `SPECIALIST_PROVIDER=factory`, a monkeypatched `bootstrap.common.spawn_mcp` spy
      returning an in-memory `build_server(fake deps)` session, and
      `FACTORY_PROXY_KEY=sk-test-planted` in `ChildSecrets`.
    - `train.main(["--sample", "5"])` spawns kind `"valuation"` once, after the artifact
      write. The spawned env carries the key, while `TrainSettings` has no factory attribute.
    - No `httpx2` client is constructed in the train process (constructor spy).
    - The planted key is absent from captured logs and stdout.
  - S02-AC-24: two full pipeline runs (synth -> train -> fit -> eval) on the 600-row set with
    seed 7 give identical classical predictions, weights, version id and metrics
    (`test_s02_ac24_pipeline_deterministic`).
  - S02-AC-21/22/23 (eval): on the 20,000-row frozen definition with fakes, the report has every
    category, MAE and 95% CI per model, calibration, and the stacker gate passes overall and in
    every category with n >= 30 (`test_s02_ac21_full_report`, `test_s02_ac22_full_gate_passes`,
    `test_s02_ac23_full_calibration`, marker `eval`).
- Test command: `uv run pytest -q tests/unit/valuation/test_train_cli.py -k "s02_ac2_ or s02_ac3_ or s02_ac7_ or s02_ac14_ or s02_ac22_ or s02_ac24_ or s02_ac30_"` and `uv run pytest -q -m eval tests/unit/valuation/test_eval_full.py -k "s02_ac21_ or s02_ac22_ or s02_ac23_"`
- Known gotchas:
  - Never change the holdout, metric definitions, resamples or tolerance to make the eval pass
    (P8). If the full gate fails with fakes, report it as a finding (fake error profiles are
    P00's, A11) instead of tuning.
  - Determinism: `n_jobs=1`, seeded sample, seeded bootstrap, Decimal arithmetic, sorted
    iteration; the version id excludes `fitted_at`.
  - Classical early stopping uses only train rows; the stacker never sees train or holdout rows.
  - The `valuation-mcp` child (factory only) checks the classical artifact of the active version
    at start: spawn it only after step 3 wrote the artifact and `latest.json`.
  - The full eval trains XGBoost on ~14,000 rows x ~1,560 features single-threaded: minutes,
    hence the `eval` marker.
  - The actor is `os:` + `getpass.getuser()`; never log settings or DB URLs.

### P02-T12: Valuation wiring, demo path and live test
- Action: `bootstrap/wire_valuation.py` `provide(ctx: WireContext) -> ValuationWiring(value:
  ValueDeps, value_policy: ValuePolicy, sold_history: SoldHistoryStore)` (A13.2; ARCH-06,
  SEC-SECRET; PD18):
  - `value_policy = ValuePolicy(k=COMPARABLES_K, est_max_ratio=EST_MAX_RATIO,
    rag_max_tokens=RAG_MAX_TOKENS)` from `ctx.policy`, the process's `PolicySettings`
    (CROSS-PLAN P16), in every mode including `decider`. It never reads a `WorkerSettings` or
    `SlackSettings` field. `chat = ctx.chat`, `offers = ctx.offers` (shared, metered by
    `open_runtime`; P02 never wraps metering itself).
  - `mode="demo"` (with or without `--postgres`) and every fake-backed test: P00 fakes on
    `ctx.backing`: `InMemoryComparables`, `FakeSpecialist(ctx.seed)`, `FakeClassicalPricer`,
    `InMemoryStackerStore` (`v0-equal`), `InMemoryValuationStore`, `InMemorySoldHistoryStore`.
  - `mode="worker"`:
    - It spawns `valuation-mcp` via `await ctx.spawn("valuation", {})`. The second argument is
      only the extra keys, and P02 adds none (CROSS-PLAN P17).
    - P00's spawner applies `child_env("valuation", {}, settings=ctx.settings,
      policy=ctx.policy)` (A13.3). That copies the A13.3 allow-listed values from `ctx.policy`
      (embed model and dims, factory URL, timeout and attempts, artifacts dir, categories file,
      made absolute), `RELAY_OPENAI_API_KEY` from the process settings, and
      `RELAY_DATABASE_URL` and the factory secrets from `ChildSecrets` (P18).
    - `McpValuation(session)` serves comparables, specialist and classical.
    - `PostgresStackerStore` and `PostgresValuationStore` run on `ctx.pools["app"]` (P17).
    - `sold_history` = `PostgresSoldHistoryStore` on the same pool. Only roles with SELECT on
      `sold_history` can read it (P06's `relay_learn`); the worker never reads it.
  - `mode="decider"`: the value node never runs there (resumes continue after `value`), so no
    child is spawned; fail-closed ports raise `EstimatorUnavailable(component, "not_wired")` /
    `StoreUnavailable("valuation")` if ever called. `ctx.pools` is not touched.
  - `tests/live/test_valuation_factory.py` (`@pytest.mark.live`, skipped unless the factory
    settings are present in `ValuationSettings(_env_file=".env")`): one fixture offer through
    `FactorySpecialist` against the real gateway; asserts an estimate ending `.00` or
    `EstimatorUnavailable`, never a fallback value.
- Owned paths: `src/relay_sourcing/bootstrap/wire_valuation.py`,
  `tests/unit/valuation/test_wire_valuation.py`, `tests/live/test_valuation_factory.py`
- Depends-on: P02-T9, P02-T10
- Skills: python-architecture, security, model-adapters, mcp-builder
- Acceptance:
  - AC-6 (demo path, `test_ac06_wired_demo_values`; arch review 00-03 #6): the test builds a
    demo-mode `WireContext` itself (`mode="demo"`, `settings=settings_factory(WorkerSettings)`,
    `policy=policy`, a fresh `backing`, `FakeChat` heuristic as `chat`, the backing's
    `InMemoryOfferStore`), calls `wire_valuation.provide(ctx)` directly, then runs
    `make_value(wiring.value, wiring.value_policy)` on the P00 demo offers with a `NodeContext`.
    Every offer is valued with `v0-equal` and three estimates. It never calls `open_runtime`,
    which would run P01/P03/P05 wiring still in flight in wave 1; the `open_runtime(mode="demo")`
    path is a post-wave DoD check.
  - S02-AC-7: demo/fake wiring builds `FakeSpecialist` and constructs no `httpx2` client (spy);
    worker wiring with a spy `ctx.spawn` requests kind `valuation` and adds no keys outside the
    A13.3 list (no `ANTHROPIC`, `SLACK`, `LANGSMITH` key) (`test_s02_ac7_*`); decider wiring
    spawns nothing (`test_s02_ac7_decider_spawns_nothing`).
  - Worker wiring, CROSS-PLAN P16/P17 (`test_s02_ac7_worker_policy_and_pools`):
    - `ctx.spawn` receives `("valuation", {})`;
    - the Postgres stores are built on the object at `ctx.pools["app"]`;
    - a `PolicySettings` with `COMPARABLES_K=3`, `RAG_MAX_TOKENS=700` gives `ValuePolicy(k=3,
      rag_max_tokens=700)` when passed as `ctx.policy`, with `SlackSettings` as `ctx.settings`
      in `decider` mode too.
  - Live: `test_s02_ac7_live_factory_one_offer`.
- Test command: `uv run pytest -q tests/unit/valuation/test_wire_valuation.py -k "ac06 or s02_ac7_"`; live only on user request: `uv run pytest -q -m live tests/live/test_valuation_factory.py -k s02_ac7_live`
- Known gotchas:
  - Settings are instantiated inside a process's `main`, never at import. Tests build
    `WorkerSettings` / `SlackSettings` through `settings_factory` and pass the A16 `policy`
    fixture (`PolicySettings`, `_env_file=None`) as `WireContext.policy`.
  - The factory proxy key and secret reach only the `valuation-mcp` child, from `ChildSecrets`
    through `child_env` (SEC-SECRET, CROSS-PLAN P18); never feeds-mcp, ops-mcp, the worker or
    `relay train`.
  - The live test never runs in the default suite (`-m 'not live'` in addopts) or in
    `make check`; it reads `.env` only at runtime on user request.
  - `open_runtime` calls every wiring in every mode: the decider branch must not spawn or read
    `ChildSecrets`.

## AC coverage

| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-6 | P02-T1, P02-T10, P02-T12 | `test_ac06_*` | unit |
| S02-AC-1 | P02-T2, P02-T3 | `test_s02_ac1_*`, `test_s02_ac1_pg_*` | unit, integration |
| S02-AC-2 | P02-T3, P02-T5, P02-T7, P02-T11 | `test_s02_ac2_*` | unit |
| S02-AC-3 | P02-T3, P02-T11 | `test_s02_ac3_*` | unit |
| S02-AC-4 | P02-T1, P02-T4 | `test_s02_ac4_*`, `test_s02_ac4_pg_*` | unit, integration |
| S02-AC-5 | P02-T4, P02-T8 | `test_s02_ac5_*` | unit |
| S02-AC-6 | P02-T4, P02-T9 | `test_s02_ac6_*`, `test_s02_ac6_pg_*` | unit, integration |
| S02-AC-7 | P02-T1, P02-T6, P02-T9, P02-T12 | `test_s02_ac7_*`, `test_s02_ac7_live_*` | unit, live |
| S02-AC-8 | P02-T1, P02-T10 | `test_s02_ac8_*` | unit |
| S02-AC-9 | P02-T1, P02-T10 | `test_s02_ac9_*` (incl. `test_s02_ac9_rag_content_untrusted_block`) | unit |
| S02-AC-10 | P02-T1, P02-T10 | `test_s02_ac10_*` | unit |
| S02-AC-11 | P02-T1, P02-T2, P02-T10 | `test_s02_ac11_*` | unit, integration |
| S02-AC-12 | P02-T1 | `test_s02_ac12_*` | unit |
| S02-AC-13 | P02-T7 | `test_s02_ac13_*` | unit |
| S02-AC-14 | P02-T1, P02-T2, P02-T7, P02-T11 | `test_s02_ac14_*` (incl. `test_s02_ac14_build_version_rows_shape`) | unit, integration |
| S02-AC-15 | P02-T2, P02-T10 | `test_s02_ac15_*`, `test_s02_ac15_pg_*` | unit, integration |
| S02-AC-16 | P02-T2, P02-T10 | `test_s02_ac16_*` | unit, integration |
| S02-AC-17 | P02-T10 | `test_s02_ac17_*` | unit |
| S02-AC-18 | P02-T4, P02-T9, P02-T10 | `test_s02_ac18_*` | unit |
| S02-AC-19 | P02-T10 | `test_s02_ac19_*` | unit |
| S02-AC-20 | P02-T2, P02-T9 | `test_s02_ac20_*` | unit, integration |
| S02-AC-21 | P02-T8, P02-T11 | `test_s02_ac21_*` | unit, eval |
| S02-AC-22 | P02-T8, P02-T11 | `test_s02_ac22_*` | unit, eval |
| S02-AC-23 | P02-T8, P02-T11 | `test_s02_ac23_*` | unit, eval |
| S02-AC-24 | P02-T5, P02-T7, P02-T11 | `test_s02_ac24_*` | unit |
| S02-AC-25 | P02-T1, P02-T6 | `test_s02_ac25_*` | unit |
| S02-AC-26 | P02-T6 | `test_s02_ac26_*` | unit |
| S02-AC-27 | P02-T6 | `test_s02_ac27_*` | unit |
| S02-AC-28 | P02-T9, P02-T10 | `test_s02_ac28_*` | unit |
| S02-AC-29 | P02-T6 | `test_s02_ac29_*` | unit |
| S02-AC-30 | P02-T2, P02-T11 | `test_s02_ac30_*`, `test_s02_ac30_pg_*` | unit, integration |
| S02-AC-31 | P02-T6, P02-T9 | `test_s02_ac31_*` (incl. `test_s02_ac31_gateway_url_must_be_https`, `test_s02_ac31_http_gateway_refused`) | unit |
| S02-AC-32 | P02-T6, P02-T9, P02-T10 | `test_s02_ac32_*` | unit |

Notes: `-k` selections use a trailing underscore (`s02_ac1_`) so `s02_ac1` never matches
`s02_ac10..19`. Contract tests in `tests/unit/valuation/test_store_contracts.py` carry
`[fake]` (unit) and `[postgres]` (integration) parameters; unit commands on that file add
`-m "not integration"`.

## Planning decisions (accepted by CROSS-PLAN P15; no action needed)

| # | Decision | Where |
|---|---|---|
| PD1 | Every `valuation-mcp` tool takes a required `allowance` (`Allowance`); the server's embedder checks it and returns `budget_refused` with reason `tokens`/`cost` (old OQ-1; the spec examples omit it). | T9 |
| PD3 | P02's eval-marked full runs live in `tests/unit/valuation/test_eval_full.py` (`pytestmark = pytest.mark.eval`); BLUEPRINT gives `tests/eval/**` to P06 (old OQ-3). | T11 |
| PD4 | `run_synth` / `run_train` cores take injected ports; Postgres only in `main` and integration tests (old OQ-4). | T3, T11 |
| PD5 | One-hot categoricals with an `__unknown__` bucket, numpy only, no pandas (old OQ-5; pandas forbidden by A1). | T1, T5 |
| PD6 | Embedding text `title | brand | category | condition` for rows, offers and the classical pricer (old OQ-6). | T1, T4, T5 |
| PD7 | Offline bound = `EST_MAX_RATIO` x top comparable price; excluded rows counted in the report (old OQ-7). | T8, T11 |
| PD8 | `valuation-mcp` with `v0-equal` active loads the artifact named by `artifacts/classical/latest.json`; none -> refuse to start with the `relay train` hint (old OQ-8). | T9, T11 |
| PD9 | Unknown gateway `reason_code` -> schema failure -> unavailable (old OQ-9). | T6 |
| PD10 | Two different RAG failures -> drop reason of the last attempt (old OQ-10). | T10 |
| PD11 | Embeddings cached by text sha256 inside `valuation-mcp`; a hit reports zero usage (old OQ-11). | T5, T9 |
| PD12 | `sold_history_hash` covers every row field except `embedding`, `embed_model` (old OQ-12). | T3 |
| PD13 | `embed_model` recorded from `Embeddings.model` (`fake/hashing-1536` for the fake) (old OQ-13). | T3, T9 |
| PD14 | `relay train` hitting `TRAIN_MAX_COST_USD` exits 1 and stores nothing (old OQ-14). | T11 |
| PD15 | Gateway redirects: max 3 hops; 307/308 re-POST, 301/302/303 -> GET; cross-origin -> unavailable without a request (old OQ-15). | T6 |
| PD16 | `invalid_input` from `valuation-mcp` for an already-validated offer -> `EstimatorUnavailable` (contract bug, not offer content) (old OQ-16). | T9 |
| PD17 | `domain/valuation.py` also holds the RAG prompt helpers, the gateway field mapping, the synthetic price catalogue and the seeded fake-specialist price function, because `ml`, `graph`, `adapters` and `mcp_servers` all need them and only `domain` is importable by all four (old OQ-17). BLUEPRINT §2 rev 5 still lists the narrower description. | T1 |
| PD18 | Wiring modes: `demo` -> P00 fakes; `worker` -> `valuation-mcp` + Postgres stores; `decider` -> fail-closed ports, no child. | T12 |
| PD19 | P02 exports exactly the names PLAN-SPEC-06 imports (CROSS-PLAN P31): `domain/valuation.stacker_version_id`, `normalise_weights`, `reference_price`; `ml/fit_stacker.fit_stacker`, `build_version(..., realised_rows, realised_sales_hash)`, `EstimateRow`, `StackerFit`; `ml/metrics.BootstrapSpec`, `mae_ci`, `paired_gate`, `spearman`, `decile_table`, `calibration`; `ml/eval_valuation.load_definition`, `slice_of`, `estimate_rows -> EstimateRowsResult(rows, excluded, usage, refused)`, `evaluate(rows, weights, definition) -> ValuationReport`; `ml/synth_sold_history.draw_price(category, brand, condition, sold_at, rng, definition, *, release_year=None)`, `generate`, `content_hash`; `StackerStore.save` accepts `fitted` and `rejected`. | T1, T3, T7, T8 |
| PD20 | `NumpyComparables` (P02) is the parity reference and the comparables port for `run_train` without Postgres; P00's `InMemoryComparables` stays the graph/demo fake. | T4, T11 |

Old CR-1..CR-14 are absorbed by PLAN-00 Appendix A (traceability row "PLAN-SPEC-02") and are
removed; old OQ-2 is pinned by A6 (`SpecialistRejected` reason = HTTP code or `diverted_by`).

## Open questions

Resolved in revision 4 and removed from the table:
- Q6, by PLAN-00 A13.2: the field is `WireContext.policy: PolicySettings` (`ctx.policy` in T12).
- Q7, by PLAN-SPEC-06 T3: `bootstrap/sales.py` binds `draw_price(c.category, c.brand,
  c.condition, t, rng, definition)` after `load_definition(HOLDOUT_FILE)`; P02 needs no change.

Resolved in revision 3 and removed from the table:
- F1, by CROSS-PLAN P18: factory secrets live only in `ValuationSettings` and `ChildSecrets`,
  and `relay train` prices through a valuation-mcp child.
- F2 and F3, by P28: `RagOutput.price` accepts a string or a number, and the RAG call never
  enables extended thinking or raised effort. That is P00's adapter; P02 passes no effort
  argument.
- Q1, by P29: `run:feed:offline-<cmd>:<ts>` with node `value`, and no metering.
- Q2, by P16 and P17: `PolicySettings` and `child_env` copy and absolutise the values.
- Q3, by P27: `httpx2` and `httpcore2` are forbidden in `domain`, `ports`, `graph` and `ml`.
- Q4 and Q5, by P20: the FakeChat RAG payload and the `InMemoryComparables` text are pinned.

Former PLAN-SPEC-06 findings 6a-6e are closed here:
- (a) T2 grants plus `test_s02_ac20_learn_role_grants`;
- (b) the T3 per-item `draw_price`;
- (c) T7 `build_version(..., realised_rows, realised_sales_hash)`;
- (d) T7 `EstimateRow` and T8 `EstimateRowsResult.usage`;
- (e) no `Allowance.from_state`, and `ValueDeps` is ports-only (PLAN-00 A8.6, CROSS-PLAN P1,
  P2).

No open questions remain for P02.

## Definition of done
Per-phase gate (CROSS-PLAN R5, PLAN-00 Q30e; wave 1 shares one tree: P02's gate covers its own
paths plus `tests/unit/foundation` without `whole_tree` tests; whole-tree `mypy src`,
`lint-imports` and every `whole_tree` test run post-wave; a failure inside a sibling's path is
reported, not fixed):
- [ ] `uv run ruff check src/relay_sourcing/domain/valuation.py src/relay_sourcing/graph/nodes/value.py src/relay_sourcing/adapters/factory_specialist.py src/relay_sourcing/adapters/pgvector_comparables.py src/relay_sourcing/adapters/xgb_pricer.py src/relay_sourcing/adapters/mcp_valuation.py src/relay_sourcing/adapters/postgres/valuation.py src/relay_sourcing/adapters/postgres/sold_history.py src/relay_sourcing/mcp_servers/valuation.py src/relay_sourcing/ml/synth_sold_history.py src/relay_sourcing/ml/train_xgb.py src/relay_sourcing/ml/fit_stacker.py src/relay_sourcing/ml/metrics.py src/relay_sourcing/ml/eval_valuation.py src/relay_sourcing/bootstrap/wire_valuation.py src/relay_sourcing/bootstrap/synth.py src/relay_sourcing/bootstrap/train.py tests/unit/valuation tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py tests/integration/test_valuation_synth.py tests/integration/test_valuation_comparables.py tests/live/test_valuation_factory.py`
- [ ] `uv run ruff format --check` on the same Python paths
- [ ] `uv run mypy --follow-imports=silent src/relay_sourcing/domain/valuation.py src/relay_sourcing/graph/nodes/value.py src/relay_sourcing/adapters/factory_specialist.py src/relay_sourcing/adapters/pgvector_comparables.py src/relay_sourcing/adapters/xgb_pricer.py src/relay_sourcing/adapters/mcp_valuation.py src/relay_sourcing/adapters/postgres/valuation.py src/relay_sourcing/adapters/postgres/sold_history.py src/relay_sourcing/mcp_servers/valuation.py src/relay_sourcing/ml/synth_sold_history.py src/relay_sourcing/ml/train_xgb.py src/relay_sourcing/ml/fit_stacker.py src/relay_sourcing/ml/metrics.py src/relay_sourcing/ml/eval_valuation.py src/relay_sourcing/bootstrap/wire_valuation.py src/relay_sourcing/bootstrap/synth.py src/relay_sourcing/bootstrap/train.py` (scoped aid; the binding `mypy src` and `lint-imports` run in the post-wave gate, PLAN-00 Q30e)
- [ ] `uv run pytest -q tests/unit/valuation tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/unit/valuation/test_store_contracts.py tests/integration/test_valuation_stores.py tests/integration/test_valuation_roles.py tests/integration/test_valuation_synth.py tests/integration/test_valuation_comparables.py` (every database from `pg_db_factory(only=["001_core", "002_valuation"])`)
- [ ] `uv run pytest -q -m eval tests/unit/valuation/test_eval_full.py`
- [ ] `uv run pytest --collect-only -q -m "live or not live" tests/unit/valuation tests/integration tests/live -k "ac06 or s02_ac"` lists at least one test for AC-6 and each of S02-AC-1..32
- [ ] The python-architecture §7 greps print nothing for P02 paths (clock reads, `hash(`, floats in `domain`, f-string SQL, `tools=`), and a SEC-SECRET pattern scan (`mask_secrets` patterns) over P02 paths finds nothing
- [ ] Post-wave full-tree gate (CROSS-PLAN R5; once for the wave, after P01, P03, P05 land):
      `uv run ruff check src tests`, `uv run lint-imports`, `uv run mypy src`,
      `uv run pytest -q -m "not integration and not eval and not live"` (every `whole_tree` test
      included) and `docker compose up -d --wait && uv run pytest -q -m integration` are green.
- [ ] Post-wave: `open_runtime(settings=settings_factory(WorkerSettings), mode="demo",
      postgres=False, policy=policy)` values the demo offers through this `provide` (moved out
      of T12; run as `uv run pytest -q tests/unit/foundation -k s00_ac3` plus `uv run relay demo
      --approve-all`).
- [ ] Post-wave (after P01, P03, P05 land): `docker compose up -d --wait && uv run relay db migrate && uv run relay synth && uv run relay train` exits 0 with `stacker_version stk-... active`, then `uv run relay demo --approve-all` exits 0
- [ ] No file changed outside the P02 owned paths
