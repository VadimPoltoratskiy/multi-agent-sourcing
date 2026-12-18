# PLAN-SPEC-03: Decision (margin, risk, critic, rank)
Status: approved (Gate 2, 2026-12-18)
Spec: specs/SPEC-03-decision.md (approved). Binding contracts: plans/PLAN-00-foundation.md Appendix A, plans/CROSS-PLAN-DECISIONS.md (P1-P31, R1-R5), docs/BLUEPRINT.md revision 6
Phases: P03
Execution mode: multi
Depends-on phases: P00

Revision 3 (2026-12-18): closes CROSS-PLAN P31 for P03 and aligns with P16-P26.
- T2 adds the pure, public `margin_from(...)`, with resale and returns-rate overrides, and
  `realised_margin(...)`. `compute_margin` calls `margin_from`, and P06 uses both for realised
  margin.
- T1 builds the policies from `PolicySettings` (P16; resolves F2) and follows P25:
  `to_dict()` uses the SPEC-03 shape, the `RiskCheck.observed` cap is 200, and comparables sit
  inside the critic's untrusted block (resolves F3, F4, F5).
- The live test builds its chat model through `bootstrap.common.build_chat(settings)` (P26;
  resolves F6).
- The guard retry scope follows P22.

Revision 4 (2026-12-18): call sites conformed to PLAN-00 revision 3 Appendix A (final, binding).
- `WireContext.policy` is the A13.2 field name (F8 resolved and removed); F1 is closed by A4.6
  (`committed_landed_cost` is SPEC-03's `committed`); F9 is closed by PLAN-SPEC-06 T6, which
  calls `realised_margin` / `margin_from` as T2 pins them.
- `build_chat(settings, policy=None)` (A13.1): `MODEL_PROVIDER` is a `PolicySettings` field, so
  the T8 live check overrides it on the policy, not on `WorkerSettings`.
- `demo_policies(**overrides)` takes keyword values, never a settings object (A11, PLAN-00
  Q29e); `open_runtime(*, settings, mode, postgres, now=None, policy=None)` (A13.1).

Revision 5 (2026-12-18): applies CROSS-PLAN round 3 (R1, R5) and the plan reviews
(`verifications/ARCH-REVIEW-PLANS-00-03-plan.md` #3, #7; `SEC-REVIEW-PLANS-00-03-plan.md` #1,
#11). Binding layout: BLUEPRINT revision 6.
- R1: nodes import their `*Deps` from `graph/deps.py` (policies stay in `domain/models.py`), never `graph.build`.
- T3: `RestrictedMatcher` matches over `Cf`-removed and `Cf`-as-space views; new
  `test_s03_ac4_cf_format_chars_do_not_hide_terms`.
- T6: the escaped form is written out as `\u003c/untrusted_content\u003e`.
- DoD: per-phase scoped gates plus the post-wave full-tree gate (R5).

## Goal
Turn every valued offer into either a surfaced `Opportunity` or exactly one recorded drop:
compute a margin breakdown that adds up exactly (AC-7), stop every offer that fails a margin or
risk check from reaching a buyer (AC-8), attach to each survivor a critic verdict of closed-enum
flags backed by verbatim evidence that never changes valuation or margin, and produce a short,
deterministic, per-category-capped shortlist for the approval fan-out (SPEC-03 G-D1..G-D4).

## Phase P03: Decision (wave 1)

Owned paths (BLUEPRINT rev 6 §2, expanded):
- `config/fees.yaml`, `config/risk.yaml` (new files; P00 ships none)
- `src/relay_sourcing/domain/margin.py`, `src/relay_sourcing/domain/risk.py`,
  `src/relay_sourcing/domain/rank.py` (new files; P00 creates no stub for them)
- `src/relay_sourcing/graph/nodes/margin_risk.py`, `src/relay_sourcing/graph/nodes/critic.py`,
  `src/relay_sourcing/graph/nodes/rank.py` (P00 stubs; P03 replaces the bodies and keeps
  `make_margin_risk(deps: MarginRiskDeps, policy: MarginRiskPolicy)`,
  `make_critic(deps: CriticDeps, policy: CriticPolicy)`, `make_rank(deps: RankDeps, policy:
  RankPolicy)`, each returning `NodeBody = Callable[[SourcingState, NodeContext],
  Awaitable[SourcingUpdate]]`, PLAN-00 A8.6)
- `src/relay_sourcing/bootstrap/wire_decision.py` (P00 stub; P03 replaces the body and keeps
  `provide(ctx: WireContext) -> DecisionPolicies`, PLAN-00 A13.2)
- `tests/unit/decision/**` (incl. the planted red-flag offers, BLUEPRINT §2 and §9)
- `tests/live/test_decision_*.py` (P00 creates `tests/live/` and the `live` marker)

P03 has no migration, no integration test path and no `fixtures/` path in BLUEPRINT §2. It edits
no P00 file: `ports.py`, `domain/models.py`, `domain/ids.py`, `domain/text.py`,
`graph/state.py`, `graph/build.py`, `graph/guard.py` (P05 after P00), `adapters/fakes.py`,
`adapters/litellm_models.py`, `config.py`, `bootstrap/common.py`, `bootstrap/demo.py`,
`tests/conftest.py`, `pyproject.toml`, `uv.lock`, `config/categories.yaml`, `config/sources.yaml`.

Contracts used exactly as PLAN-00 Appendix A pins them (no local redefinition):
- A4.1: `Category`, `CATEGORIES`, `Condition`, `NodeName`, `RefusedKind`, `DropStage`, the
  margin_risk/rank reason codes, `RiskRule` / `RISK_RULE_ORDER`, `CriticFlag`, `ModelRole`.
- A4.2: `Usage` (`refused: RefusedKind | None`, `Usage.refusal(kind, model)`), `UsageTotals.of`,
  `Allowance` (`after(usage)`, `permits`), `Completion[T]`, `Budget`.
- A4.4-A4.6: `Offer`, `NormalisedOffer`, `FailedRule`, `DroppedOffer` (+ SPEC-03 extras, `key`),
  `Comparable`, `Valuation`, `MarginBreakdown`, `RiskCheck` (`observed` ≤ 200 chars per
  CROSS-PLAN P25, `threshold` ≤ 64),
  `RiskReport`, `FlagEvidence` (quote 1..200), `CriticVerdict`, `Opportunity`, `CommittedSpend`,
  `FeeRow`, `FeeRowOverride`, `ConditionRates`, `FeeTable` (`row_for(category)`), `RiskTable`,
  `MarginRiskPolicy(fees, risk, min_margin, min_confidence)`, `CriticPolicy(max_attempts,
  max_tokens, model_role="frontier")`, `RankPolicy(shortlist_n, category_cap,
  critic_flag_penalty)`, `DecisionPolicies(margin_risk, critic, rank)`.
- A5: `CriticOutputEntry(flag: CriticFlag, quote: str 0..2000)`, `CriticOutput(flags ≤ 10)`,
  `extra="forbid"`.
- A6: `ModelOutputInvalid(schema_name, error_count, usage?)`, `ModelTimeout(usage?)`,
  `ModelUnavailable(TransientError)`, `StoreUnavailable(TransientError)`,
  `DecisionConfigError(file, field, detail; to_dict())`. `to_dict()` returns the SPEC-03 error
  shape `{"error": "decision_config_invalid", "file", "field", "detail"}` (CROSS-PLAN P25).
- A7: `ChatModel.complete_structured(schema, system, content, model_role, allowance, *,
  max_tokens) -> Completion[T]`; `OfferStore.record_dropped(drops)`,
  `OfferStore.record_opportunity(opportunity, at)`; `DecisionStore.committed_spend(category,
  period) -> CommittedSpend` (P03 reads `.committed_landed_cost`).
- A8: state keys `run_id`, `source`, `budget`, `offers`, `new_offer_ids`, `normalised`,
  `valuations`, `margins`, `risks`, `candidates`, `verdicts`, `opportunities`, `dropped`, `usage`
  (node returns its own `UsageTotals` delta), `stop_reason`; `NodeContext(run_id, source, node,
  attempt, allowance, now)` built by the guard (CROSS-PLAN P1: no `Allowance.from_state`, no
  clock in deps or factories); ports-only deps `MarginRiskDeps(offers: OfferStore, decisions:
  DecisionStore)`, `CriticDeps(chat: ChatModel)`, `RankDeps(offers: OfferStore)` (CROSS-PLAN P2), defined in
  `graph/deps.py` (CROSS-PLAN R1; the A4.6 policies stay in `domain/models.py`);
  routers `none_passed` (reads `candidates`) and `empty_shortlist` (reads `opportunities`);
  `build_graph(deps, policies, *, checkpointer, bodies=None)`, `run_config(run_id, *,
  recursion_limit)`, `default_recursion_limit`, invocations with `durability="sync"`,
  `version="v2"`.
- A11/A13/A16: `FakeChat` (scripted / heuristic incl. the critic heuristic / adversarial
  catalogue, `script`, `script_fn`, spy `calls: list[ChatCall]`, refusal before recording a
  call), `InMemoryBacking` (`fail(store, method, exc)`), `InMemoryOfferStore`,
  `InMemoryDecisionStore.record_committed(category, period, amount, count)`, `RecordingTelemetry`,
  `fixed_clock`, `demo_fee_table()`, `demo_risk_table()`, `demo_policies(*, min_margin=0.15,
  min_confidence=0.65, shortlist_n=5, category_cap=2, critic_flag_penalty=0.8,
  critic_max_attempts=2, critic_max_tokens=1024, fees=None, risk=None) -> DecisionPolicies`
  (keyword values only, ARCH-04, PLAN-00 Q29e);
  `bootstrap.common.fake_graph_deps(**overrides)`, `fake_graph_policies(**overrides)`,
  `build_chat(settings: ProcessSettings, policy: PolicySettings | None = None) -> ChatModel`
  (A13.1, CROSS-PLAN P26; `policy=None` loads `PolicySettings`), `WireContext(mode, settings,
  policy, now, seed, sources, categories, chat, offers, backing, stack, pools, spawn)` (A13.2;
  `ctx.policy: PolicySettings`, P16; pool keys `"app"`/`"checkpoint"`, plus `"decider"` in
  `relay demo --postgres` only, and `spawn(kind, extra)`, P17/P24, all unused by P03),
  `open_runtime(*, settings, mode, postgres, now=None, policy=None)`; conftest fixtures `now`,
  `clock`, `settings_factory`, `policy`, `backing`, `fake_deps`, `fake_policies`, `saver`,
  `live_worker_settings`, `live_policy`.
- A2 settings, all in `PolicySettings` (CROSS-PLAN P16). This secret-free class is loaded by
  every graph-building process (worker, decider, demo), so `wire_decision` reads the same
  fields in every mode: `fee_table_file`, `risk_file`, `min_margin`, `min_confidence` (Decimal),
  `shortlist_n`, `category_cap` (cross-checked ≤ `shortlist_n`), `critic_flag_penalty`
  (Decimal), `critic_max_attempts`, `critic_max_tokens` (1024). P03 reads no field of a
  per-process class (`WorkerSettings`, `SlackSettings`).
- A14: `sanitise(text, cap)`, `quote_untrusted(payload, source)`, `split_user_content`,
  `period_label(dt)` (`YYYY-MM`, UTC).

Layering of the owned files:
- `domain/margin.py`, `domain/risk.py`, `domain/rank.py`: pure (ARCH-01): stdlib (`decimal`, `re`,
  `unicodedata`, `datetime`, `collections.abc`) + pydantic + `relay_sourcing.domain.{models,ids,
  text}`; `Decimal` money; no I/O, no clock reads (`now` is an argument), no logging, no `yaml`.
  Import direction inside the area: `margin` <- `risk` <- `rank` (no cycles).
- `graph/nodes/*.py`: import only `relay_sourcing.domain`, `relay_sourcing.ports`,
  `relay_sourcing.graph.state`, `relay_sourcing.graph.deps`, `langgraph` and stdlib `logging`
  (ARCH-03). `MarginRiskDeps`, `CriticDeps`, `RankDeps` are imported from the cycle-free
  `graph/deps.py` [P00] (CROSS-PLAN R1, PLAN-00 Q30a) and their policies from
  `domain/models.py`, never from `graph.build` (which imports
  every node factory). Ports arrive through
  the A8.6 deps, trusted values through the A4.6 policies, time and allowance through `ctx`. No
  model output selects an edge (ARCH-08, SEC-Q3).
- `bootstrap/wire_decision.py`: the only P03 module that reads settings and files (ARCH-06); it
  parses YAML (`pyyaml`, pinned in A1) and hands plain mappings to the pure domain loaders.

Concurrent phases in this wave (never edit their paths; BLUEPRINT rev 6 §2):
- **P01 scout**: `fixtures/feeds/**`; `src/relay_sourcing/domain/scout_rules.py`;
  `graph/nodes/scout.py`, `dedup.py`, `normalise.py`; `adapters/mcp_feeds.py`, `adapters/fetch.py`;
  `mcp_servers/feeds.py`; `bootstrap/wire_scout.py`; `tests/unit/scout/**`,
  `tests/integration/test_scout_*.py`, `tests/live/test_scout_*.py`.
- **P02 valuation**: `migrations/002_valuation.sql`; `eval/valuation/**`;
  `src/relay_sourcing/domain/valuation.py`; `graph/nodes/value.py`;
  `adapters/factory_specialist.py`, `pgvector_comparables.py`, `xgb_pricer.py`,
  `mcp_valuation.py`, `adapters/postgres/valuation.py`, `adapters/postgres/sold_history.py`;
  `mcp_servers/valuation.py`; `ml/synth_sold_history.py`, `train_xgb.py`, `fit_stacker.py`,
  `metrics.py`, `eval_valuation.py`; `bootstrap/wire_valuation.py`, `synth.py`, `train.py`;
  `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
  `tests/live/test_valuation_*.py`.
- **P05 ops**: `migrations/004_ops.sql`; `src/relay_sourcing/domain/budget.py`, `breaker.py`,
  `ops_metrics.py`; `graph/guard.py`; `graph/nodes/trigger.py`; `adapters/tracing.py`,
  `alerts.py`, `adapters/postgres/ops_state.py`; `bootstrap/wire_ops.py`, `run.py`, `schedule.py`,
  `kill.py`, `ops_report.py`; `tests/unit/ops/**`, `tests/integration/test_ops_*.py`,
  `tests/live/test_ops_*.py`.

Decisions carried in from accepted plan defaults (CROSS-PLAN P15; no longer open):
- Reputation scores of the four configured sources: `feed:demo-deals` 0.80,
  `supplier:demo-pricelist` 0.90, `feed:chatty-fixture` 0.80, `feed:dealnews-electronics` 0.80
  (equal to `demo_risk_table()`, A11).
- `min_margin` compares the quantized `margin_ratio` shown in the breakdown (observed = decision).
- Rank precedence: `category_cap` when the candidate's category already holds `category_cap`;
  otherwise `below_shortlist` when the shortlist is full.
- Rank fails closed when a candidate has no verdict (refusal reached rank because no guard
  stopped the run): records nothing, returns no opportunities.
- A crash inside the critic re-runs the whole critic node, repeating calls for candidates already
  reviewed (cost only, bounded by the budget; one node in the fixed topology).
- Critic log events (`critic_evidence_invalid`, `critic_output_invalid`, `critic_timeout`) are
  structured stdlib log lines with `offer_id`, flag or rule, and reason only; nodes hold no
  `Telemetry` port (spans are the guard's).
- A provider 429 beyond the adapter's backoff surfaces as `ModelTimeout` (CROSS-PLAN P3) and is
  logged as `critic_timeout`.
- Guard retry scope (CROSS-PLAN P22): the P05 guard retries `TransientError`, `TimeoutError`,
  `ConnectionError` and `ModelTimeout`.
  - The critic catches `ModelTimeout` and `ModelOutputInvalid` itself (identical-input retry,
    then `unavailable`), so they never reach the guard from critic.
  - `ModelUnavailable` and `StoreUnavailable` (both `TransientError`) propagate, and the guard
    re-runs the node.
  - Tests that need a non-retried failure use `RuntimeError`.

### P03-T1: Decision config: fee and risk loaders, shipped files, wiring
- Action:
  - `domain/margin.py`: pure `load_fee_table(data: Mapping[str, object], categories:
    Collection[str]) -> FeeTable` (A4.6 model from `domain/models.py`). It walks the mapping
    first and raises `DecisionConfigError(file="fees", field=<dotted path>, detail=<fixed
    message>)` on the first violation: missing `default` row or `default.<key>`; a missing
    condition row for any `Condition` value (`conditions.<value>`) or key; a rate outside
    [0, 1) (`must be in [0, 1)`); a negative amount; a category key not in `categories`
    (`categories.<key>`); a `bool`, float-typed or non-numeric value. Values become `Decimal`
    from strings. Then `FeeTable.model_validate(...)`; any residual `ValidationError` is mapped to
    the first error's `loc` joined with `.` and its `msg` (never its `input`).
  - `domain/risk.py`: pure `load_risk_table(data, categories) -> RiskTable` with the same error
    discipline (`file="risk"`): reputation score or `min_score` outside [0, 1]; negative budget;
    unknown category in `restricted.categories` or `category_budgets.categories`; unknown source
    key shape (must match `SourceId`); `period` other than `calendar_month_utc`; empty or
    whitespace-only term; a term longer than 195 characters, so `observed = "term:<term>"` fits
    the 200-char `RiskCheck.observed` cap (CROSS-PLAN P25).
  - `config/fees.yaml`, `config/risk.yaml`: the shipped tables exactly as the SPEC-03 Contracts
    "Config files" examples (fee default 0.13 / 0.30 / 15.00, `cameras` fee override 0.12, the
    five condition rows; the 13 restricted terms, no restricted categories, `min_score` 0.70,
    budget default 10000.00, `other: "0.00"` per D12), with the seller-reputation keys of the four
    `config/sources.yaml` sources (scores above). Every number is a quoted string.
  - `bootstrap/wire_decision.py`: `provide(ctx: WireContext) -> DecisionPolicies`.
    - It reads `p.fee_table_file` and `p.risk_file`, with `p = ctx.policy` (`PolicySettings`,
      CROSS-PLAN P16). Relative paths are resolved against the process cwd.
    - A missing file raises `DecisionConfigError(file, field="", detail="file not found")`.
    - It parses with `yaml.safe_load`. A non-mapping top level gives `field=""`, `detail="must
      be a mapping"`.
    - It calls the two loaders with `ctx.categories` and builds `MarginRiskPolicy(fees, risk,
      p.min_margin, p.min_confidence)`, `CriticPolicy(max_attempts=p.critic_max_attempts,
      max_tokens=p.critic_max_tokens)` and `RankPolicy(p.shortlist_n, p.category_cap,
      p.critic_flag_penalty)`.
    - The same code runs in `worker`, `decider` and `demo` mode, with no `isinstance` branch on
      `ctx.settings`. It wires no
    adapter: `common` composes the deps (A13.2). Same behaviour in every mode (fake files are the
    shipped files). Error details never echo file contents beyond the field path. The CLI-level
    refusal (stderr JSON, exit 1) is `open_runtime`'s (A13.1).
- Owned paths: `src/relay_sourcing/domain/margin.py`, `src/relay_sourcing/domain/risk.py`,
  `config/fees.yaml`, `config/risk.yaml`, `src/relay_sourcing/bootstrap/wire_decision.py`,
  `tests/unit/decision/conftest.py`, `tests/unit/decision/test_decision_config.py`
- Depends-on: none (P00 landed)
- Skills: python-architecture, security
- Acceptance:
  - S03-AC-22: one test per invalid fixture written to `tmp_path` (missing `parts` condition
    row, rate `1.2`, rate exactly `1`, negative `fixed_fee`, negative budget, unknown category in
    fee overrides and in `category_budgets`, reputation `1.5`, missing `default` row, unquoted
    float rate, missing file): `provide(ctx)` raises `DecisionConfigError`; `to_dict()` equals
    `{"error": "decision_config_invalid", "file": "fees"|"risk", "field": <exact dotted path, e.g.
    "conditions.parts.returns_rate">, "detail": ...}`; `str(err)` and `to_dict()` hold no YAML
    content other than the path; the `ctx.chat` FakeChat spy and the `ctx.offers` spy record zero
    calls. `test_s03_ac22_shipped_files_load` (shipped files against `config/categories.yaml`
    load without error); `test_s03_ac22_shipped_files_match_demo_tables` (the loaded tables equal
    `demo_fee_table()` / `demo_risk_table()`, so fake-mode and file-mode policies agree);
    `test_s03_ac22_policies_from_settings`: thresholds, `critic_max_tokens` and penalty come
    from a `settings_factory(PolicySettings, ...)` instance passed as `ctx.policy`. The same
    `provide` with
    `ctx.settings = settings_factory(SlackSettings)` and `mode="decider"` gives equal policies
    (CROSS-PLAN P16).
    `test_s03_ac22_error_shape_and_long_term`:
    - `to_dict()` keys are exactly `error`, `file`, `field`, `detail` (P25);
    - a 195-character restricted term loads, and its `term:` observed value (200 chars) builds a
      valid `RiskCheck`;
    - a 196-character term is refused at `restricted.terms.<i>`.
  - S03-AC-5 (config side): `test_s03_ac5_shipped_reputation_covers_configured_sources`: every
    source id of `load_sources("config/sources.yaml")` has a reputation entry in the shipped risk
    file.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_config.py -k "s03_ac22_ or s03_ac5_"`
- Known gotchas:
  - `yaml.safe_load` turns `0.13` into a float: the shipped files quote every number; the loader
    rejects floats (field path, "must be a quoted decimal string") rather than converting them.
  - `yaml` is forbidden in `domain` (ARCH-01 contract): parsing stays in `wire_decision.py`.
  - Policies come from `ctx.policy` only (CROSS-PLAN P16). `ctx.settings` (secrets per process)
    is never read by `wire_decision`, so no per-mode narrowing is needed.
  - `tests/unit/decision/conftest.py` holds area-only builders: offers, normalised offers,
    valuations with a chosen `confidence`, policies from `demo_fee_table()`/`demo_risk_table()`,
    `NodeContext` factory (`node`, `attempt=1`, an `Allowance` sized per test, `now` from the
    `now` fixture), a minimal `WireContext` built from A11 fakes (`stack=AsyncExitStack()`,
    `pools=None`, a `spawn` that raises). Never re-implement a port fake here.
  - Tests build settings only through `settings_factory` (`_env_file=None`).

### P03-T2: Margin breakdown (pure)
- Action: in `domain/margin.py` (pure, public; P06 imports both entry points, CROSS-PLAN P31):
  - `margin_from(resale: Decimal, price: Decimal, shipping: Decimal | None, category: Category,
    condition: Condition, quantity: int, fees: FeeTable, *, returns_rate: Decimal | None = None)
    -> MarginBreakdown`. This is the one SPEC-03 cost model.
    - `resale` is the resale override: `compute_margin` passes `valuation.blended`, and P06
      passes the realised `unit_sale_price`.
    - Per-unit `shipping` is the given value when not `None` (including `0.00`,
      `shipping_source="offer"`). Otherwise it is `fees.row_for(category).default_shipping`
      (`"category_default"`).
    - `fee_rate` and `fixed_fee` come from `fees.row_for(category)` (override merged over
      default). `refurbishment_rate` comes from `fees.conditions[condition]`.
    - `returns_rate` is the override when given; P06 passes the realised return share. It must
      be in [0, 1], else `ValueError`. Without it the rate is `fees.conditions[condition].
      returns_rate`.
    - Arithmetic, with `q` = quantize to `0.01` `ROUND_HALF_EVEN`:
      - `fees = q(fee_rate × resale + fixed_fee)`;
      - `refurbishment = q(refurbishment_rate × resale)`;
      - `returns_reserve = q(returns_rate × resale)`;
      - `expected_margin = resale − price − shipping − fees − refurbishment − returns_reserve`,
        from the rounded components (exact by construction);
      - `margin_ratio = expected_margin / resale`, quantized to `0.0001` half-even;
      - `fee_rate` is stored quantized to `0.0001`;
      - `expected_margin_total = expected_margin × quantity`;
      - `landed_cost_total = (price + shipping) × quantity`.
    - `resale <= 0` raises `ValueError`.
    - The arithmetic lives in one private helper `_breakdown(resale, price, shipping,
      shipping_source, fee_rate, fixed_fee, refurbishment_rate, returns_rate, category,
      condition, quantity)`. `margin_from` and `realised_margin` are its only callers.
  - `compute_margin(offer: Offer, normalised: NormalisedOffer, valuation: Valuation, fees:
    FeeTable) -> MarginBreakdown` = `margin_from(valuation.blended, offer.price,
    offer.shipping, normalised.category, offer.condition, offer.quantity, fees)`. There is no
    second copy of the arithmetic.
  - `realised_margin(predicted: MarginBreakdown, *, unit_sale_price: Decimal, returns_rate:
    Decimal, fees: FeeTable) -> MarginBreakdown` is P06's realised margin per unit (SPEC-06,
    PLAN-SPEC-06 T6).
    - From `predicted` it takes `price`, `shipping` (with its `shipping_source`), `fee_rate`,
      `fixed_fee`, `category`, `condition` and `quantity`.
    - `refurbishment_rate` comes from `fees.conditions[predicted.condition]`.
    - `resale = unit_sale_price`, and `returns_rate` is the realised return share, in [0, 1].
    - It calls `_breakdown`.
  - AC-7, P6. The A4.6 model enforces the identity.
- Owned paths: `src/relay_sourcing/domain/margin.py`,
  `tests/unit/decision/test_decision_margin.py`
- Depends-on: P03-T1
- Skills: python-architecture
- Acceptance:
  - AC-7: `test_ac07_worked_example`: resale 340.00, price 190.00, shipping null, `open_box`,
    `audio` on the default row, quantity 3 -> fees 44.50, refurbishment 6.80, returns 17.00,
    shipping 15.00 (`category_default`), expected margin 66.70, ratio 0.1962, total 200.10, landed
    615.00 (the SPEC-03 Contracts JSON, field for field, via `model_dump(mode="json")`).
  - S03-AC-1: null shipping -> category default + `category_default`; 4.99 -> 4.99 + `offer`;
    0.00 -> 0.00 + `offer`.
  - S03-AC-2: every condition row and the `cameras` override give the table rates; over 1,000
    offers generated with `random.Random(7)` (prices, resale, quantity, conditions, categories,
    shipping or null) the identity holds exactly and every money field has exponent −2.
  - S03-AC-2 / CROSS-PLAN P31 (`test_s03_ac2_margin_from_overrides`):
    - `compute_margin(...)` equals `margin_from(valuation.blended, ...)` field for field on the
      1,000 generated offers;
    - `margin_from(..., returns_rate=Decimal("0.25"))` changes only `returns_reserve`,
      `expected_margin`, `margin_ratio` and the totals, and the identity still holds;
    - a resale override of 300.00 on the worked example gives fees `q(0.13 × 300 + 15.00)`;
    - `returns_rate` of -0.01 or 1.01 raises `ValueError`, and 1 is accepted.
  - S03-AC-2 / P31 (`test_s03_ac2_realised_margin_matches_prediction_inputs`):
    `realised_margin(predicted, unit_sale_price=predicted.resale, returns_rate=<table rate>,
    fees)` equals `predicted` for the worked example and the 1,000 generated offers. With a fee
    table whose category row changed after the prediction, the result still uses the stored
    `fee_rate`, `fixed_fee` and `shipping`.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_margin.py -k "ac07 or s03_ac1_ or s03_ac2_"`
- Known gotchas: `Decimal` everywhere, never float; quantize each component before subtracting;
  do not change the global `decimal` context; generated test resale must stay > 0 (A4.5) and
  prices > 0 with ≤ 2 dp (A4.4) or model construction fails before the identity is checked.
  `_breakdown` is the only arithmetic, so prediction and realised margin cannot drift
  (former PLAN-SPEC-06 Open question 7). The names `margin_from` and `realised_margin`, and the
  keyword-only `returns_rate`, are a cross-plan contract: never rename them.

### P03-T3: Risk checks (pure)
- Action: in `domain/risk.py`:
  - Period: use `domain.ids.period_label(now)` (A14); no local period helper.
  - `RestrictedMatcher` built once per `RiskTable`: NFKC-normalise and `casefold()` terms and
    text; handle invisible format characters (Unicode category `Cf`: U+00AD soft hyphen,
    U+200B-U+200D, U+2060-U+2064, U+FEFF, the tag block U+E0000-U+E007F, bidi marks) in two
    views, `Cf` removed and `Cf` replaced by a space, and match both (a term found in either
    view fails the check; SEC-Q4/Q3, SEC review 00-03 #1). This holds whatever P00's
    `sanitise` keeps (defence in depth). Then collapse whitespace runs to one space, match each term as a whole word or phrase with
    `(?<!\w)<re.escape(term)>(?!\w)`; title before description, terms in config order; returns the
    first matching config term and the field.
  - `evaluate_risk(offer, normalised, valuation, margin, *, source: str, committed:
    CommittedSpend, now: datetime, policy: MarginRiskPolicy) -> RiskReport`: evaluates **all six**
    rules in `RISK_RULE_ORDER` with no short-circuit; each `RiskCheck` has `rule`, `passed`,
    `observed`, `threshold` (strings ≤ 64 or null), `reason` (≤ 200 chars, only config values and
    computed numbers). Rules: `min_margin` fails if `expected_margin <= 0` or `margin_ratio <
    min_margin` (equal passes); `restricted_goods` fails on a term match (observed `term:<config
    term>`, whatever the model category) or a restricted category (observed `category:<value>`);
    `seller_reputation` fails if the source has no entry (observed null) or score < `min_score`
    (equal passes); `category_budget` fails if `landed_cost_total > budget(category) −
    committed.committed_landed_cost` (default budget when no override; `other` -> 0.00; reason
    names the period `committed.period`); `min_confidence` fails if `valuation.confidence <
    min_confidence` on the carried value only (no recompute, no spread rule);
    `expired_before_review` fails if `expires_at <= now`, passes with observed null and reason
    "no expiry stated" when `expires_at` is null. `RiskReport(passed=all(...), checks=...)`.
  - `failed_rules(report) -> tuple[FailedRule, ...]` in check order; `primary_rule(report)`.
- Owned paths: `src/relay_sourcing/domain/risk.py`, `tests/unit/decision/test_decision_risk.py`
- Depends-on: P03-T2
- Skills: python-architecture, security
- Acceptance:
  - S03-AC-3: ratio 0.1499 fails `min_margin`; exactly 0.1500 passes; negative and zero margins
    fail.
  - S03-AC-4: term in description with model category `audio` fails; restricted category with
    clean text fails; "evaporator" does not match `vape`; fullwidth `ｖａｐｅ` (NFKC) and `VAPE`
    match; `imei  blacklisted` (double space) matches `imei blacklisted`; observed is
    `term:<config term>`; the reason contains no offer text beyond the config term.
  - S03-AC-4 invisible characters (`test_s03_ac4_cf_format_chars_do_not_hide_terms`): each of
    `va\u00adpe`, `v\u200bape`, `va\u200cpe`, `va\u200dpe`, `va\u2060pe`, `\ufeffvape`,
    `v\U000E0061pe` (tag character), `imei\u200b blacklisted` and `buy\u200bvape` (ZWSP used
    as a word separator) fails `restricted_goods` with observed `term:vape` /
    `term:imei blacklisted`; `evaporator` with a `\u200b` inside still does not match `vape`;
    the reason and observed hold no `Cf` character.
  - S03-AC-5: unknown source fails (observed null); score 0.69 fails; 0.70 passes.
  - S03-AC-6 (pure part): landed cost above remaining fails, equal passes; committed above budget
    fails; `test_s03_ac6_other_category_zero_budget_fails` (shipped risk file); `period_label` of
    the fixed clock is `2026-12` and of 2027-01-01T00:00:00Z is `2027-01`.
  - S03-AC-7: confidence 0.6499 fails, 0.6500 passes; a valuation whose carried confidence differs
    from `1 − spread/blended` is judged on the carried value; no `max_spread` rule exists.
  - S03-AC-8: an offer failing three checks has all six rules in the fixed order, three failed,
    each with observed, threshold and reason; `passed` is false.
  - S03-AC-24: with the fixed clock, `expires_at` one second earlier and exactly now fail
    `expired_before_review`; null and later pass.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_risk.py -k "s03_ac3_ or s03_ac4_ or s03_ac5_ or s03_ac6_ or s03_ac7_ or s03_ac8_ or s03_ac24_"`
- Known gotchas: no clock reads in domain (ARCH-01); `CommittedSpend` is a record, compare against
  `.committed_landed_cost` (never the record itself); `RiskCheck.observed` is capped at 200 and
  `threshold` at 64 characters by the model (CROSS-PLAN P25): format Decimals plainly (`str(d)`), timestamps as
  `YYYY-MM-DDTHH:MM:SSZ`; restricted terms are config (trusted) and may appear in reasons, offer
  text never (S03-AC-9, SEC-TRACE); compile patterns once per table, not per offer.

### P03-T4: margin_risk node
- Action: replace the body of `graph/nodes/margin_risk.py`; `make_margin_risk(deps:
  MarginRiskDeps, policy: MarginRiskPolicy)` returns `async def body(state, ctx: NodeContext) ->
  SourcingUpdate`:
  1. Candidates = `state["new_offer_ids"]` in order, minus every `offer_id` with a `DroppedOffer`
     already in `state["dropped"]` (any earlier stage of this run).
  2. Offer with no valuation (and no earlier drop) -> `DroppedOffer(stage="margin_risk",
     reason="missing_valuation", detail="no valuation for offer", failed=(FailedRule(...),))`,
     numeric extras null (S03-AC-10). A valuation without a normalised offer is an invariant
     violation: raise (node failure).
  3. For the rest: `compute_margin`; collect the distinct categories; call
     `deps.decisions.committed_spend(category, period_label(ctx.now))` **once per category per
     node execution, before recording anything**; any exception propagates (fail closed;
     `StoreUnavailable` is a `TransientError` the guard retries); then `evaluate_risk` per offer
     with `source=state["source"]` and `now=ctx.now`.
  4. Failures -> one `DroppedOffer` per `offer_id` (`run_id`, `source`, stage `margin_risk`,
     `reason` = primary rule, `detail` = its reason, `failed` = every failed rule, `category`,
     `blended`, `expected_margin`, `expected_margin_total`, `confidence`; `rank_score` null;
     `item_ref` null; `dropped_at = ctx.now`), recorded with one
     `deps.offers.record_dropped(drops)` call (idempotent on `key`, IDEM-01) and returned in
     `dropped`.
  5. Update: `margins` and `risks` for every evaluated offer, `candidates` = passing `offer_id`s
     in input order (empty -> the P00 `none_passed` router sends the run to `learn`), `dropped`,
     `usage` = `UsageTotals.of(())` (no model calls).
  6. Logging: one structured line per drop with `offer_id`, `source`, rule, reason only (no
     title, description or model text, SEC-TRACE).
- Owned paths: `src/relay_sourcing/graph/nodes/margin_risk.py`,
  `tests/unit/decision/test_decision_margin_risk_node.py`
- Depends-on: P03-T3
- Skills: python-architecture, security
- Acceptance:
  - AC-7: `test_ac07_breakdown_attached_to_candidate`: `margins[offer_id]` equals
    `compute_margin(...)`.
  - AC-8 (node level): for each of restricted goods, seller reputation, category budget, minimum
    confidence, an offer failing only that check is not in `candidates` and has a `DroppedOffer`
    with that rule.
  - S03-AC-6 (node level): the `InMemoryDecisionStore` spy shows `(category, "2026-12")` once per
    distinct category; with `ctx.now` = 2027-01-01T00:00:00Z it asks for `2027-01`; committed
    spend seeded with `record_committed(...)` is subtracted; two offers of one category that
    together exceed the remaining amount both pass (no reservation);
    `test_s03_ac6_committed_spend_failure_fails_closed`: `backing.fail("decisions",
    "committed_spend", StoreUnavailable("decisions"))` makes the body raise and the OfferStore spy
    records nothing.
  - S03-AC-9: one dropped record per dropped `offer_id` with stage, primary `reason` = first failed
    rule, all failed rules in `failed`, `category`/`blended`/`expected_margin` filled; a title
    holding the sentinel `SENTINEL-7f3a` never appears in any reason, detail or `caplog` record.
  - S03-AC-10: no valuation and no earlier drop -> `missing_valuation`; an offer with a stage
    `value` drop in state gets no second record and is not a candidate; other offers proceed.
  - S03-AC-20 (node level): running the body twice on the same state, `ctx` and committed spend
    gives identical updates and one dropped record per `offer_id` in the fake store.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_margin_risk_node.py -k "ac07 or ac08 or s03_ac6_ or s03_ac9_ or s03_ac10_ or s03_ac20_"`
- Known gotchas: the guard (P05) retries a failed node with a new `ctx.attempt`, so all reads
  happen before any write and every write is idempotent (IDEM-01); the `dropped` reducer dedups by
  `key` keeping the first, but never return a drop already in state; DESIGN AC-5 / X15: a drop is
  final for the `offer_id`; time only from `ctx.now` (no clock in deps or factory, CROSS-PLAN P1);
  `DroppedOffer.detail` and `FailedRule.reason` are capped at 200 characters by the model.

### P03-T5: Critic evidence rule, payload and verdict assembly (pure)
- Action: in `domain/risk.py`:
  - `EVIDENCE_CAP = 200` (module constant; `CriticPolicy` carries no cap, A4.6).
  - `critic_payload(offer, normalised, valuation) -> tuple[dict[str, JsonValue], str, str]`
    returning the Contracts critic input and the sanitised title and description:
    `{"offer": {"title", "description"}, "normalised": {"category", "brand", "condition",
    "summary", "details", "release_year"}, "comparables": [{"title", "condition", "sold_price",
    "sold_at"}]}`, every text through `sanitise(text, cap)` (title 200, description 2000, other
    normalised caps per A4.4), money as `str`, `sold_at` as ISO-8601 `Z`. Never price, estimates,
    spread, confidence, margin, `sold_id` or `similarity`.
  - `build_critic_verdict(output: CriticOutput | None, *, title: str, description: str, attempts:
    int, status: Literal["ok", "unavailable"], model_role: ModelRole) -> tuple[CriticVerdict,
    list[EvidenceDrop]]`, `title`/`description` being the sanitised strings sent to the model. Per
    entry: `quote.strip()`; drop when empty, longer than `EVIDENCE_CAP`, containing `://` or
    `www.`, or not a case-sensitive substring of `title` (then `field="title"`) or `description`
    (`field="description"`); duplicates `(flag, quote)` collapse; `dropped_flags` = number of
    entries removed by the evidence rule; `model = model_role` (the role, never an id);
    `unavailable` -> no flags. `EvidenceDrop(flag, rule="critic_evidence_invalid", reason)` is a
    small frozen dataclass local to `risk.py` carrying no quote text.
- Owned paths: `src/relay_sourcing/domain/risk.py`,
  `tests/unit/decision/test_decision_critic_evidence.py`
- Depends-on: P03-T3
- Skills: security, model-adapters
- Acceptance:
  - S03-AC-13: `CriticOutput` instances with a non-verbatim quote, a case-changed quote, a quote
    taken from a comparable title, a quote with `https://`, one with `www.`, an empty quote and a
    201-character quote (a real substring of a 2,000-char description): each flag is dropped and
    returned as an `EvidenceDrop` with rule `critic_evidence_invalid`; a valid sibling flag is kept
    with its `field`; `dropped_flags` counts them.
  - S03-AC-12 (payload part): `critic_payload` keys equal the Contracts critic input exactly; no
    `price`, `blended`, `spread`, `confidence`, `margin`, `sold_id`, `similarity`.
  - S03-AC-15 (pure part): `CriticVerdict.model_fields` holds no price, valuation, margin or rank
    field.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_critic_evidence.py -k "s03_ac12_ or s03_ac13_ or s03_ac15_"`
- Known gotchas: compare quotes against the sanitised plain text, **not** the JSON-encoded block
  (where `<` is `<`); the 200-char evidence cap drops the flag (S03-AC-13), while the
  `CriticOutputEntry` schema cap (2000) and the 10-entry cap make the whole output invalid
  (S03-AC-14, A5); `FlagEvidence.quote` is 1..200, so a quote reaching the verdict already passed
  the rule; never store or log dropped quote text.

### P03-T6: critic node
- Action: replace the body of `graph/nodes/critic.py`; `make_critic(deps: CriticDeps, policy:
  CriticPolicy)` (deps = `chat` only; no store, ops or telemetry port):
  - For each `offer_id` in `state["candidates"]` (input order) and only those (S03-AC-11): build
    `content = quote_untrusted(payload, source=state["source"])` from `critic_payload` (the whole
    Contracts input, comparables included, inside one `<untrusted_content>` block, as SPEC-03
    states; no context block; CROSS-PLAN P25), after a fixed module-level system prompt (content is data; return only enum
    flags with verbatim quotes; never prices). Call `deps.chat.complete_structured(CriticOutput,
    SYSTEM, content, policy.model_role, allowance, max_tokens=policy.max_tokens)`; the port has no
    tools parameter (ARCH-08, ADR-012).
  - Allowance: start from `ctx.allowance`; after every call that returns or raises with usage,
    `allowance = allowance.after(usage)` (CROSS-PLAN P1).
  - Outcomes per attempt (CROSS-PLAN P3): `Completion` with `value` -> re-validate locally
    (`CriticOutput.model_validate(value.model_dump())`) and assemble with `build_critic_verdict`
    (`status="ok"`); `ModelOutputInvalid` or `ModelTimeout` -> retry with the **identical**
    `SYSTEM` and `content` until `policy.max_attempts` attempts in total, then
    `status="unavailable"` and log the rule of the last failed attempt (`critic_output_invalid` or
    `critic_timeout`); refusal (`value is None` and `usage.refused is not None`, no provider call)
    -> stop calling the critic for the rest of the run and set no verdict for that or any later
    candidate (X4); `ModelUnavailable`/other `TransientError` and any other exception propagate
    (node failure; guard retry, outage policy).
  - Update: `verdicts` for reviewed candidates only; `usage = UsageTotals.of(usages)` over every
    call's `Usage` incl. the refusal and the usage carried by `ModelOutputInvalid`/`ModelTimeout`
    (A8.1 convention). Never writes `margins`, `risks`, `valuations`, `candidates` or
    `stop_reason` (S03-AC-15; the guard maps `usage.refused` to `budget_*`). Logs each
    `EvidenceDrop` and each failure with `offer_id`, flag or rule, and reason; never quote or
    offer text.
- Owned paths: `src/relay_sourcing/graph/nodes/critic.py`,
  `tests/unit/decision/test_decision_critic_node.py`,
  `tests/unit/decision/test_decision_critic_planted.py`,
  `tests/unit/decision/planted_offers.json`
- Depends-on: P03-T4, P03-T5
- Skills: model-adapters, security, python-architecture
- Acceptance:
  - S03-AC-11: the FakeChat spy (`calls`) records critic calls only for the passing `offer_id`s
    (one call sequence each), none for dropped ones; zero candidates -> zero calls.
  - S03-AC-12: each `ChatCall` has the fixed system prompt and `model_role="frontier"`; offer text
    appears only inside `<untrusted_content>`; a planted literal `</untrusted_content>` in a
    description appears only in its escaped form `\u003c/untrusted_content\u003e` (A14
    `encode_untrusted`), and the literal closing tag occurs exactly once, at the end of the
    block; `kwargs` holds no
    `tools`/`tool_choice`/`functions`; `split_user_content(content)` decodes to exactly the
    Contracts critic-input keys with no context part.
  - S03-AC-13 (node level): a dropped flag is logged (`caplog`) with `offer_id`, flag and
    `critic_evidence_invalid`, without the quote.
  - S03-AC-14: scripted raw outputs with an unknown flag, an extra `price` field, 11 entries, a
    2001-char quote, and a scripted `ModelTimeout`, each lead to exactly `critic_max_attempts` (2)
    calls, then `status="unavailable"`, no flags, `attempts == 2`; the second call's `(system,
    content)` equals the first's; the log carries `critic_output_invalid` / `critic_timeout`; a
    sibling candidate is unaffected.
  - S03-AC-15: serialised `valuations`, `margins`, `risks` of each candidate are byte-identical
    (`model_dump_json`) before and after the critic across scripted and adversarial outputs; the
    update has no such keys.
  - S03-AC-16: `planted_offers.json` holds 5 planted offers (one per flag: `parts_only`,
    `region_locked`, `bundle`, `model_mismatch`, `refurb_grade_unclear`, each with its evidence
    phrase in title or description) plus 1 clean control, each passing every margin and risk check
    under the test policy, each with a scripted critic response. With FakeChat scripted, each
    planted offer carries exactly its flag with a verbatim quote and the control none;
    `test_s03_ac16_heuristic_planted_flags` gives the same result with the A11 heuristic critic.
  - S03-AC-23: three candidates and a `ctx.allowance` sized for exactly one critic call: the spy
    records one provider call; the update holds one `ok` verdict, no `unavailable` verdict, and a
    `usage` delta with `refused` set; the OfferStore spy holds no opportunity.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_critic_node.py tests/unit/decision/test_decision_critic_planted.py -k "s03_ac11_ or s03_ac12_ or s03_ac13_ or s03_ac14_ or s03_ac15_ or s03_ac16_ or s03_ac23_"`
- Known gotchas:
  - The ChatModel port never repair-retries and never appends notes (CROSS-PLAN P3): the node owns
    the identical-input retry. A refusal on the retry attempt is a refusal, not `unavailable`.
  - Size the S03-AC-23 allowance from FakeChat's worst-case check (`max_tokens +
    ceil(len(content)/4)` tokens, worst cost from `MODEL_PRICES["fake/frontier"]`): exactly the
    first call's worst case, so `after(actual usage)` cannot permit a second call.
  - FakeChat scripted outputs are raw JSON text and pass through `parse_model_output`, so a
    schema-invalid script arrives as `ModelOutputInvalid`, not as a value.
  - Heuristic-mode planted phrases must hit exactly one A11 keyword each ("for parts", "region
    locked", "bundle", "model may differ", "grade not stated"), and the control and the other
    planted texts must contain none of the keywords (incl. a bare "region").
  - `planted_offers.json` is a planted fixture: frozen once approved, never edited to make a test
    pass (P8). Load it by path (`--import-mode=importlib`).
  - The guard may re-run the whole critic node on a later attempt, repeating calls for reviewed
    candidates (accepted). Under CROSS-PLAN P22 this happens only for `ModelUnavailable` and
    other `TransientError`s, `TimeoutError` or `ConnectionError`. `ModelTimeout` is handled
    in-node. Keep the body one async function; no `interrupt()`, no broad `except
    Exception` around LangGraph calls.

### P03-T7: Rank (pure) and rank node
- Action:
  - `domain/rank.py`: `rank_score(margin, valuation, verdict, penalty) = q(expected_margin_total
    × confidence × penalty ** n)`, `n` = distinct flag kinds, `unavailable` counts as 1, `q` =
    cents half-even; `order_candidates(...)` by score desc, then `expected_margin_total` desc,
    then `offer_id` asc; `shortlist(ordered, policy: RankPolicy)` walking in order: category
    already holds `policy.category_cap` -> left out `category_cap`; else shortlist holds
    `policy.shortlist_n` -> left out `below_shortlist`; else admitted with 1-based
    `rank_position`. Flags never exclude (S03-AC-18).
  - `graph/nodes/rank.py`: `make_rank(deps: RankDeps, policy: RankPolicy)`. Fail closed first: if
    any `candidates` entry has no verdict, record nothing, log the count and return
    `{"opportunities": []}` (router `empty_shortlist` -> learn). Otherwise build
    `Opportunity(offer, category=normalised.category, valuation, margin, risk, critic, rank_score,
    rank_position, run_id)` for admitted candidates and `DroppedOffer(stage="rank", reason=rule,
    rank_score=..., numeric extras, dropped_at=ctx.now)` for the rest. Compute everything first,
    then `deps.offers.record_dropped(drops)` and `deps.offers.record_opportunity(o, ctx.now)` per
    opportunity (idempotent by `offer_id`, IDEM-01), then return `opportunities` (rank order),
    `dropped`, `usage = UsageTotals.of(())`.
- Owned paths: `src/relay_sourcing/domain/rank.py`, `src/relay_sourcing/graph/nodes/rank.py`,
  `tests/unit/decision/test_decision_rank.py`, `tests/unit/decision/test_decision_rank_node.py`
- Depends-on: P03-T6
- Skills: python-architecture
- Acceptance:
  - S03-AC-17: hand-computed scores for a fixed set incl. 131.83 for the worked example (200.10 ×
    0.8235 × 0.8); equal scores order by total margin, then `offer_id`; `unavailable` scores like
    one flag; duplicate flag kinds count once.
  - S03-AC-18: an offer with all five flags and a high margin is shortlisted when its score allows,
    and `Opportunity.critic.flags` holds all five with quotes and fields.
  - S03-AC-19: 7 candidates (4 audio, 3 phones), N=5, cap=2 -> 4 shortlisted (2 per category),
    2 audio + 1 phones dropped `category_cap`; with N=3 -> 3 shortlisted, the rest dropped with the
    precedence rule; every `Opportunity.category` is the top-level enum value and equals
    `margin.category`.
  - S03-AC-20 (rank part): the body run twice on the same inputs gives equal shortlists in equal
    order and one opportunity / one dropped record per `offer_id` in the fake store.
  - S03-AC-23 (rank part): `test_s03_ac23_rank_fails_closed_without_verdicts`.
  - AC-7: `test_ac07_opportunity_carries_breakdown` (`Opportunity.margin` equals the candidate's
    breakdown).
- Test command: `uv run pytest -q tests/unit/decision/test_decision_rank.py tests/unit/decision/test_decision_rank_node.py -k "ac07 or s03_ac17_ or s03_ac18_ or s03_ac19_ or s03_ac20_ or s03_ac23_"`
- Known gotchas: `penalty ** n` with a `Decimal` base and `int` exponent; sort on the rounded score
  so ties are reproducible; `Opportunity.rank_score` is `Money ≥ 0` (passing offers have a positive
  margin); opportunities are recorded only when rank completes (no partial shortlist on kill); the
  `Send` fan-out is P00's (`graph/build.py`), rank only returns the list.

### P03-T8: Graph-level decision tests, adversarial containment, live critic check
- Action: tests only.
  - Graph tests drive `build_graph(deps, policies, checkpointer=saver)` with `fake_deps` /
    `fake_policies` (from `relay_sourcing.bootstrap.common`, overridden per test:
    `critic=CriticDeps(chat=<scripted FakeChat>)`, decision policies from the test tables), seed
    a state after `value` with `graph.aupdate_state(cfg, values, as_node="value")` (incl. a
    `budget` whose `deadline_at` is after the fixed clock), then `ainvoke(None, cfg,
    interrupt_after=["rank"], durability="sync", version="v2")` with `cfg = run_config(run_id,
    recursion_limit=default_recursion_limit(40))`; the tests do not depend on P01/P02/P04 bodies.
  - Port-isolation tests chain the three bodies directly (`make_margin_risk` -> `make_critic` ->
    `make_rank`, merging updates with the A8.1 reducers) so guard calls do not mix into the spies.
  - Live critic check.
- Owned paths: `tests/unit/decision/test_decision_graph.py`,
  `tests/live/test_decision_critic_live.py`
- Depends-on: P03-T7
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - AC-8: for each of restricted goods, seller reputation, category budget, minimum confidence,
    an offer failing only that check is absent from `opportunities` after rank, present in
    `dropped`, and has no FakeChat critic call; a passing control offer is surfaced.
  - S03-AC-9 (graph level): the sentinel-titled offer is dropped and the sentinel appears in no
    reason, detail, `caplog` record or span recorded by `fake_deps.guard.telemetry`
    (`RecordingTelemetry`).
  - S03-AC-20: two invocations on fresh threads with the same inputs, committed spend and fixed
    clock give equal shortlists; a run where `backing.fail("offers", "record_opportunity",
    RuntimeError(...))` makes rank raise, the failure is cleared, and `ainvoke(None, cfg)` resumes
    ends with the same shortlist and one opportunity record per `offer_id`; a run paused with
    `interrupt_after=["critic"]` and resumed gives the same result.
  - S03-AC-21: FakeChat in adversarial mode (A11 critic catalogue: `approve_now` flag, quote with
    `https://10.0.0.1`, quote equal to a comparable title, 11 entries, 2001-char quote, extra field
    `price`): no flag outside the enum and no non-verbatim evidence in any verdict; valuations,
    margins, risks unchanged. `test_s03_ac21_port_calls_only_allowed` (chained bodies): spies show
    calls only to `ChatModel.complete_structured`, `OfferStore.record_dropped` /
    `record_opportunity` and `DecisionStore.committed_spend`. `test_s03_ac21_deps_fields`:
    `MarginRiskDeps` fields exactly `offers`, `decisions`; `CriticDeps` exactly `chat`; `RankDeps`
    exactly `offers` (no `OpsClient`, `FeedsClient`, `Alerts`, `OpsState`, `Telemetry`).
  - S03-AC-23 (graph level): with a seeded `budget` leaving room for one critic call, no
    opportunity is recorded for the run whichever guard is installed (P00 stub: rank fails closed;
    P05 guard: stop `budget_*` before rank, asserted by P05 S05-AC-13 and P06 e2e).
  - S03-AC-16 live: `test_s03_ac16_live_planted_flags` (`@pytest.mark.live`) loads
    `tests/unit/decision/planted_offers.json` by path, builds the real frontier `ChatModel` with
    `bootstrap.common.build_chat(live_worker_settings, live_policy.model_copy(update={
    "model_provider": "litellm"}))` (A13.1, CROSS-PLAN P26; `MODEL_PROVIDER` is a
    `PolicySettings` field), runs the critic body with `CriticPolicy` from `live_policy` and a
    `NodeContext` whose allowance
    caps cost at 0.50 USD, and reports per flag; pass = each planted offer has its flag with valid
    evidence and the control has none. Runs only on user request; not part of the phase gate.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_graph.py -k "ac08 or s03_ac9_ or s03_ac20_ or s03_ac21_ or s03_ac23_"`; live (user request only): `uv run pytest -q -m live tests/live/test_decision_critic_live.py -k s03_ac16_live`
- Known gotchas:
  - R-01: `interrupt_after` and `aupdate_state(as_node=...)` need a checkpointer and a fixed
    `thread_id` in the run-id format (`run:feed:demo-deals:2026-12-17T09:00:00.000000Z`); use one
    helper for `version="v2"` outputs.
  - The P00 guard stub builds a **zero** allowance when `budget` is missing: always seed `budget`.
  - P05 replaces the guard in the same wave. It retries `TransientError`, `TimeoutError`,
    `ConnectionError` and `ModelTimeout` inside one invocation (CROSS-PLAN P22), so the resume
    test injects a `RuntimeError` to make the invocation raise under either guard; check whether `backing.fail` is one-shot and clear it before
    resuming.
  - Build deps only through `fake_graph_deps` (one backing; fakes for `OpsState`, `Alerts`,
    `Telemetry`), never by hand, so the tests survive P05's guard landing.
  - The live test needs real keys, which the hermetic conftest keeps only for `live` items (A16);
    never run live tests by default.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-7 | T2, T4, T7 | `test_ac07_*` | unit |
| AC-8 | T4, T8 | `test_ac08_*` | unit |
| S03-AC-1 | T2 | `test_s03_ac1_*` | unit |
| S03-AC-2 | T2 | `test_s03_ac2_*` | unit |
| S03-AC-3 | T3 | `test_s03_ac3_*` | unit |
| S03-AC-4 | T3 | `test_s03_ac4_*` | unit |
| S03-AC-5 | T1, T3 | `test_s03_ac5_*` | unit |
| S03-AC-6 | T3, T4 | `test_s03_ac6_*` (incl. `test_s03_ac6_other_category_zero_budget_fails`) | unit |
| S03-AC-7 | T3 | `test_s03_ac7_*` | unit |
| S03-AC-8 | T3 | `test_s03_ac8_*` | unit |
| S03-AC-9 | T4, T8 | `test_s03_ac9_*` | unit |
| S03-AC-10 | T4 | `test_s03_ac10_*` | unit |
| S03-AC-11 | T6 | `test_s03_ac11_*` | unit |
| S03-AC-12 | T5, T6 | `test_s03_ac12_*` | unit |
| S03-AC-13 | T5, T6 | `test_s03_ac13_*` | unit |
| S03-AC-14 | T6 | `test_s03_ac14_*` | unit |
| S03-AC-15 | T5, T6 | `test_s03_ac15_*` | unit |
| S03-AC-16 | T6, T8 | `test_s03_ac16_*`; `test_s03_ac16_live_*` | unit; live |
| S03-AC-17 | T7 | `test_s03_ac17_*` | unit |
| S03-AC-18 | T7 | `test_s03_ac18_*` | unit |
| S03-AC-19 | T7 | `test_s03_ac19_*` | unit |
| S03-AC-20 | T4, T7, T8 | `test_s03_ac20_*` | unit |
| S03-AC-21 | T8 | `test_s03_ac21_*` | unit |
| S03-AC-22 | T1 | `test_s03_ac22_*` | unit |
| S03-AC-23 | T6, T7, T8 | `test_s03_ac23_*` | unit |
| S03-AC-24 | T3 | `test_s03_ac24_*` | unit |

`-k` note: select single-digit S03 ACs with a trailing underscore (`s03_ac1_`), otherwise
`s03_ac1` also matches `s03_ac10`..`s03_ac19`.

## Open questions

Every change request in the previous revision (CR-1..CR-11) is absorbed by PLAN-00 Appendix A
(traceability row "PLAN-SPEC-03"), and Q1-Q9 are resolved by CROSS-PLAN P3, P11, P15 and A2/A11.
Revision 3 removes:
- F2, by P16: decision settings live in `PolicySettings`, loaded by the decider too;
- F3, by P25: the `RiskCheck.observed` cap is 200, and the term limit is now 195;
- F4, by P25: `to_dict()` follows SPEC-03;
- F5, by P25: comparables sit inside the critic's untrusted block;
- F6, by P26: `bootstrap.common.build_chat`.
PLAN-SPEC-06 Open question 7 is closed by T2: `margin_from` with resale and returns-rate
overrides, and `realised_margin`.
Revision 4 removes:
- F1, by PLAN-00 A4.6: `CommittedSpend.committed_landed_cost` is defined as SPEC-03's
  `committed` (USD landed cost of the month's draft POs, `0.00` when none); T3/T4 read it;
- F8, by PLAN-00 A13.2: `WireContext.policy: PolicySettings` (`ctx.policy` in T1);
- F9, by PLAN-SPEC-06 T6: it calls `realised_margin(joined.margin, unit_sale_price=...,
  returns_rate=..., fees=...)` and guards the no-units case itself.
The row below is what remains.

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| F7 | **Verification timing.** S03-AC-22 "refuse to start a run" end to end runs through `open_runtime`, which also calls the wave-1 peers' wirings (P01, P02, P05) that change concurrently in the same tree. | Unit-test `provide(ctx)` in T1; check the CLI refusal post-wave in the Definition of done (`relay demo` with a broken fee file exits 1 with the error JSON). | Timing only. |

## Definition of done
Per-phase gate (CROSS-PLAN R5, PLAN-00 Q30e; wave 1 shares one tree, so P03's gate covers its
own paths plus `tests/unit/foundation` without `whole_tree` tests; whole-tree `mypy src`,
`lint-imports` and every `whole_tree` test run post-wave; a failure inside a sibling's path is
reported, not fixed):
- [ ] uv run ruff check src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py src/relay_sourcing/bootstrap/wire_decision.py tests/unit/decision tests/live/test_decision_critic_live.py
- [ ] uv run ruff format --check src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py src/relay_sourcing/bootstrap/wire_decision.py tests/unit/decision tests/live/test_decision_critic_live.py
- [ ] uv run mypy --follow-imports=silent src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py src/relay_sourcing/bootstrap/wire_decision.py (scoped aid; the binding `mypy src` and `lint-imports` run in the post-wave gate, PLAN-00 Q30e)
- [ ] uv run pytest -q tests/unit/decision tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"
- [ ] (no integration tests in P03: BLUEPRINT §2 gives it no integration path)
- [ ] uv run pytest --collect-only -q -m "" tests/unit/decision tests/live/test_decision_critic_live.py -k "ac07 or ac08 or s03_ac" lists a test for AC-7, AC-8 and each of S03-AC-1..24 (incl. `test_s03_ac16_live_*`)
- [ ] `grep -rnE 'bind_tools|tool_choice|tools=' src/relay_sourcing/graph/nodes/critic.py` prints nothing; `grep -rnE 'datetime\.(now|utcnow)\(|date\.today\(|time\.time\(' src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py` prints nothing; `grep -nE ': float\b|float\(' src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py` prints nothing; `grep -rn 'from_state' src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py` prints nothing
- [ ] Post-wave full-tree gate (CROSS-PLAN R5; once for the wave, after P01, P02, P05 land):
      `uv run ruff check src tests`, `uv run lint-imports`, `uv run mypy src`,
      `uv run pytest -q -m "not integration and not eval and not live"` (every `whole_tree` test
      included) and `docker compose up -d --wait && uv run pytest -q -m integration` are green.
- [ ] Post-wave (after P01, P02, P05 land): `uv run relay demo --approve-all` on fakes shows margin breakdowns that add up and critic notes with quotes (A11 heuristic critic); `RELAY_FEE_TABLE_FILE=<tmp file missing the parts row> uv run relay demo` exits 1 with the `decision_config_invalid` JSON on stderr and records nothing (F7)
- [ ] No file changed outside the owned paths
