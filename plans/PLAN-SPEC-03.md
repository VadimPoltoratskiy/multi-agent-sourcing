# PLAN-SPEC-03: Decision (margin, risk, critic, rank)
Spec: specs/SPEC-03-decision.md
Phases: P03
Execution mode: multi
Depends-on phases: P00

## Goal
Turn every valued offer into either a surfaced `Opportunity` or exactly one recorded drop:
compute a margin breakdown that adds up exactly (AC-7), stop every offer that fails a margin or
risk check from reaching a buyer (AC-8), attach to each survivor a critic verdict of closed-enum
flags backed by verbatim evidence that never changes valuation or margin, and produce a short,
deterministic, per-category-capped shortlist for the approval fan-out (SPEC-03 G-D1..G-D4).

## Phase P03: Decision (wave 1)

Owned paths (BLUEPRINT §2, expanded):
- `config/fees.yaml`, `config/risk.yaml`
- `src/relay_sourcing/domain/margin.py`, `src/relay_sourcing/domain/risk.py`,
  `src/relay_sourcing/domain/rank.py`
- `src/relay_sourcing/graph/nodes/margin_risk.py`, `src/relay_sourcing/graph/nodes/critic.py`,
  `src/relay_sourcing/graph/nodes/rank.py` (P00 stubs; P03 replaces the bodies, keeping the
  factory names and signatures PLAN-00 pins)
- `src/relay_sourcing/bootstrap/wire_decision.py` (P00 stub; P03 replaces the body, keeping the
  `provide(...)` signature PLAN-00 pins)
- `tests/unit/decision/**` (incl. the planted red-flag offers, BLUEPRINT §2 and §6)
- `tests/live/test_decision_*.py` (P00 creates `tests/live/` and the `live` marker)

P03 has no migration, no integration test directory and no fixture under `fixtures/` in
BLUEPRINT §2. It edits no P00-only file (`ports.py`, `domain/models.py`, `domain/text.py`,
`graph/state.py`, `graph/build.py`, `adapters/fakes.py`, `config.py`, `tests/conftest.py`,
`pyproject.toml`, `config/categories.yaml`, `config/sources.yaml`). Everything it needs from
those files is listed under Open questions as a change request to PLAN-00.

Layering of the owned files:
- `domain/margin.py`, `domain/risk.py`, `domain/rank.py`: pure (ARCH-01): stdlib + pydantic,
  `Decimal` money, no I/O, no clock reads (`now` is an argument), no logging, no `yaml`. Import
  direction inside the area: `margin` <- `risk` <- `rank` (no cycles).
- `graph/nodes/*.py`: import only `domain`, `ports`, `langgraph` and stdlib (`logging`) (ARCH-03).
  Nodes see ports through the deps dataclasses in `graph/build.py`, never adapters; no model
  output selects an edge (ARCH-08, SEC-Q3).
- `bootstrap/wire_decision.py`: the only P03 module that reads settings and files (ARCH-06); it
  parses YAML and hands plain mappings to the pure domain loaders.

Concurrent phases in this wave (never edit their paths):
- **P01 scout**: `fixtures/feeds/**`; `src/relay_sourcing/graph/nodes/scout.py`, `dedup.py`,
  `normalise.py`; `src/relay_sourcing/adapters/mcp_feeds.py`, `adapters/fetch.py`;
  `src/relay_sourcing/mcp_servers/feeds.py`; `src/relay_sourcing/bootstrap/wire_scout.py`;
  `tests/unit/scout/**`, `tests/integration/test_scout_*.py`, `tests/live/test_scout_*.py`.
- **P02 valuation**: `migrations/002_valuation.sql`; `eval/valuation/**`;
  `src/relay_sourcing/domain/valuation.py`; `graph/nodes/value.py`;
  `adapters/factory_specialist.py`, `pgvector_comparables.py`, `xgb_pricer.py`,
  `mcp_valuation.py`, `adapters/postgres/valuation.py`, `adapters/postgres/sold_history.py`;
  `mcp_servers/valuation.py`; `ml/synth_sold_history.py`, `train_xgb.py`, `fit_stacker.py`,
  `metrics.py`, `eval_valuation.py`; `bootstrap/wire_valuation.py`, `synth.py`, `train.py`;
  `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
  `tests/live/test_valuation_*.py`.
- **P05 ops**: `migrations/004_ops.sql`; `src/relay_sourcing/domain/budget.py`, `breaker.py`;
  `graph/guard.py`; `graph/nodes/trigger.py`; `adapters/tracing.py`, `alerts.py`,
  `adapters/postgres/ops_state.py`; `bootstrap/wire_ops.py`, `run.py`, `schedule.py`, `kill.py`,
  `ops_report.py`; `tests/unit/ops/**`, `tests/integration/test_ops_*.py`,
  `tests/live/test_ops_*.py`.

Assumed P00 contracts used below (names from BLUEPRINT §4/§4.1/§5.2; exact signatures are
PLAN-00's): `Offer`, `NormalisedOffer`, `Comparable`, `Valuation` (with `confidence`),
`MarginBreakdown`, `RiskReport`, `CriticFlag`, `CriticVerdict`, `Opportunity` (top-level
`category`), `DroppedOffer` (shared base + SPEC-03 extras, D10), `Usage` (with `refused`),
`Allowance`, `Completion[T]`; ports `ChatModel.complete_structured(...)`,
`OfferStore.record_dropped/record_opportunity`, `DecisionStore.committed_spend(category, period)`;
state fields `run_id`, `source`, `offers`, `new_offer_ids`, `normalised`, `valuations`,
`dropped`, `opportunities`, `usage`, `stop_reason`; fakes `FakeChat` (scripted / heuristic /
adversarial, spy), in-memory `OfferStore`, in-memory `DecisionStore` (recorded committed spend,
spy), recording `Telemetry`; `InMemorySaver`. Additional needs: Open questions CR-1..CR-11.

### P03-T1: Decision config: fee table, risk file, policies, loaders and wiring
- Action:
  - `domain/margin.py`: pydantic models (`extra="forbid"`, frozen) for the fee table
    (`FeeTable`: `default` row with `fee_rate`, `fixed_fee`, `default_shipping`; optional
    per-category partial overrides; `conditions` rows with `refurbishment_rate`,
    `returns_rate`), a `DecisionConfigError(file, field, detail)` exception whose `to_dict()`
    gives exactly `{"error": "decision_config_invalid", "file": ..., "field": ..., "detail": ...}`,
    and a pure loader `load_fee_table(data: Mapping, categories: frozenset[str]) -> FeeTable`.
    The loader walks the mapping and raises on the first violation with a dotted field path:
    missing `default` row or `default.<key>`, missing condition row for any `Offer.condition`
    value (`new`, `open_box`, `refurbished`, `used`, `parts`), rate outside [0, 1), negative
    amount, a category key not in the categories set. Values are parsed as `Decimal` from
    strings (reject floats in the YAML via `str` round-trip, see gotchas).
  - `domain/risk.py`: `RiskConfig` (restricted categories + terms; `seller_reputation.min_score`
    and per-`source` scores; `category_budgets` with `period == "calendar_month_utc"`,
    `default`, per-category amounts) and `load_risk_config(data, categories) -> RiskConfig` with
    the same error shape (`file: "risk"`): reputation score or `min_score` outside [0, 1],
    negative budget, unknown category in `restricted.categories` or `category_budgets.categories`,
    unsupported period, empty term. Also the policy objects the node deps carry (names per CR-2):
    `MarginRiskPolicy(fees, risk, min_margin, min_confidence)` and
    `CriticPolicy(max_attempts, evidence_cap=200, max_entries=10)`.
  - `domain/rank.py`: `RankPolicy(shortlist_n, category_cap, flag_penalty)` with a model
    validator `1 <= category_cap <= shortlist_n`, `0 < flag_penalty <= 1` (defence in depth if
    settings do not cross-check, CR-8).
  - `config/fees.yaml`, `config/risk.yaml`: the shipped tables exactly as the SPEC-03 Contracts
    "Config files" examples (fee default 0.13 / 0.30 / 15.00, `cameras` fee override 0.12, the
    five condition rows; the 13 restricted terms, no restricted categories, `min_score` 0.70,
    budget default 10000.00, `other: "0.00"` per D12). Seller reputation keys are the sources
    configured in `config/sources.yaml` (`feed:demo-deals`, `supplier:demo-pricelist`,
    `feed:chatty-fixture`, `feed:dealnews-electronics`; scores per Open question Q5). Money and
    rates are quoted strings.
  - `bootstrap/wire_decision.py`: `provide(...)` (signature per CR-9) reads
    `RELAY_FEE_TABLE_FILE` / `RELAY_RISK_FILE` (missing file -> `DecisionConfigError(file,
    field="", detail="file not found")`), `yaml.safe_load`s them, gets the category set from the
    P00 categories loader, builds the three policies from settings (ratios converted with
    `Decimal(str(x))`) and returns them for P00's `bootstrap/common.py` to place into
    `MarginRiskDeps`, `CriticDeps`, `RankDeps`. It wires no adapter of its own: `OfferStore`,
    `DecisionStore`, `ChatModel` and `now` come from common (CR-9). Error messages never echo
    file contents beyond the field path.
- Owned paths: `src/relay_sourcing/domain/margin.py`, `src/relay_sourcing/domain/risk.py`,
  `src/relay_sourcing/domain/rank.py`, `config/fees.yaml`, `config/risk.yaml`,
  `src/relay_sourcing/bootstrap/wire_decision.py`, `tests/unit/decision/conftest.py`,
  `tests/unit/decision/test_decision_config.py`
- Depends-on: none (P00 landed)
- Skills: python-architecture, security
- Acceptance:
  - S03-AC-22: one test per invalid fixture written to `tmp_path` (missing `parts` condition
    row, rate `1.2`, rate exactly `1`, negative `fixed_fee`, negative budget, unknown category in
    fee overrides and in `category_budgets`, reputation `1.5`, missing `default` row, missing
    file): `provide(...)` raises `DecisionConfigError`; `to_dict()` names the file (`fees` /
    `risk`) and the exact field path (e.g. `conditions.parts.returns_rate`); the message holds no
    YAML content other than the path; a FakeChat spy and an OfferStore spy built alongside record
    zero calls (no node evaluated). `test_s03_ac22_shipped_files_load` loads the shipped
    `config/fees.yaml` and `config/risk.yaml` against the shipped `config/categories.yaml`
    without error. `test_s03_ac22_cap_above_shortlist_refused` (RankPolicy validator).
  - S03-AC-5 (config side): `test_s03_ac5_shipped_reputation_covers_configured_sources`: every
    source id in `config/sources.yaml` has a reputation entry in the shipped risk file (so the
    demo is not silently all-dropped).
- Test command: `uv run pytest -q tests/unit/decision/test_decision_config.py -k "s03_ac22_ or s03_ac5_"`
- Known gotchas:
  - `yaml.safe_load` turns `0.13` into a float; the shipped files quote every number and the
    loader converts with `Decimal(str(v))`, rejecting `bool` and non-numeric values with the
    field path.
  - Relative paths in settings resolve against the process working directory (the repo root for
    `relay demo` and tests); tests pass absolute `tmp_path` paths.
  - `yaml` is forbidden in `domain` by the ARCH-01 contract: parsing stays in `wire_decision.py`.
  - `tests/unit/decision/conftest.py` holds area-only builders (offer, normalised offer,
    valuation with a chosen `confidence`, policies from dicts, port fakes from
    `adapters/fakes.py`); never re-implement a port fake here.

### P03-T2: Margin breakdown (pure)
- Action: in `domain/margin.py`, `compute_margin(offer, normalised, valuation, fees) ->
  MarginBreakdown`: `resale = valuation.blended`; per-unit `shipping` = `offer.shipping` when not
  `None` (including `0.00`, `shipping_source="offer"`) else the category's default
  (`"category_default"`); `fee_rate`/`fixed_fee` from the category override merged over the
  default row; `fees = q(fee_rate x resale + fixed_fee)`, `refurbishment = q(refurb_rate x
  resale)`, `returns_reserve = q(returns_rate x resale)` with `q` = quantize to `0.01`
  `ROUND_HALF_EVEN`; `expected_margin = resale - price - shipping - fees - refurbishment -
  returns_reserve` computed from the rounded components (exact by construction);
  `margin_ratio = (expected_margin / resale)` quantized to `0.0001` half-even;
  `expected_margin_total = expected_margin x quantity`; `landed_cost_total = (price + shipping) x
  quantity`; `condition`, `category` (from `NormalisedOffer.category`), `quantity` copied. AC-7,
  P6. All fields required (SPEC-03 Contracts).
- Owned paths: `src/relay_sourcing/domain/margin.py`,
  `tests/unit/decision/test_decision_margin.py`
- Depends-on: P03-T1
- Skills: python-architecture
- Acceptance:
  - AC-7: `test_ac07_worked_example`: resale 340.00, price 190.00, shipping null, `open_box`,
    `audio` on the default row, quantity 3 -> fees 44.50, refurbishment 6.80, returns 17.00,
    shipping 15.00 (`category_default`), expected margin 66.70, ratio 0.1962, total 200.10,
    landed 615.00 (the Contracts JSON, field for field).
  - S03-AC-1: null shipping -> category default + `category_default`; 4.99 -> 4.99 + `offer`;
    0.00 -> 0.00 + `offer`.
  - S03-AC-2: every condition row and the `cameras` override give the table rates; over 1,000
    offers generated with `random.Random(SEED)` (prices, resale, quantity, conditions,
    categories, shipping or null) the identity `resale - price - shipping - fees - refurbishment
    - returns_reserve == expected_margin` holds exactly and every money field has exponent -2.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_margin.py -k "ac07 or s03_ac1_ or s03_ac2_"`
- Known gotchas: `Decimal` everywhere, never float (convert any float only via `str`);
  quantize each component before subtracting; `Decimal` context default precision (28) is ample,
  do not change the global context; never `hash()`.

### P03-T3: Risk checks (pure)
- Action: in `domain/risk.py`:
  - `budget_period(now: datetime) -> str`: `YYYY-MM` of `now` in UTC (naive datetimes refused).
  - `RestrictedMatcher` built once from `RiskConfig`: NFKC-normalise and `casefold()` both terms
    and text, collapse whitespace runs to one space, match each term as a whole word or phrase
    with `(?<!\w)<re.escape(term)>(?!\w)`; title checked before description, terms in config
    order; returns the first matching config term and the field.
  - `evaluate_risk(offer, normalised, valuation, margin, source, committed_spend, now, policy)
    -> RiskReport`: evaluates **all six** rules in the fixed order `min_margin`,
    `restricted_goods`, `seller_reputation`, `category_budget`, `min_confidence`,
    `expired_before_review` with no short-circuit; each check has `rule`, `passed`, `observed`,
    `threshold`, `reason` (<= 200 chars, built only from config values and computed numbers);
    `passed` = all passed. Rules: `min_margin` fails if `expected_margin <= 0` or `margin_ratio <
    min_margin` (equal passes); `restricted_goods` fails on a term match (observed
    `term:<config term>`, whatever the model category) or a restricted category (observed
    `category:<value>`); `seller_reputation` fails if the source has no entry (observed null) or
    score < `min_score` (equal passes); `category_budget` fails if `landed_cost_total >
    budget(category) - committed_spend` (default budget when no override; `other` -> 0.00);
    `min_confidence` fails if `valuation.confidence < min_confidence` using the carried value
    only (no recompute, no spread rule); `expired_before_review` fails if `expires_at <= now`,
    passes with observed null and reason "no expiry stated" when `expires_at` is null.
  - `failed_rules(report)` -> list of `{rule, reason}` in check order; `primary_rule(report)`.
- Owned paths: `src/relay_sourcing/domain/risk.py`, `tests/unit/decision/test_decision_risk.py`
- Depends-on: P03-T2
- Skills: python-architecture, security
- Acceptance:
  - S03-AC-3: ratio just below `MIN_MARGIN` (0.1499) fails `min_margin`; exactly 0.1500 passes;
    a negative margin and a zero margin fail.
  - S03-AC-4: term in description with model category `audio` fails; restricted category with
    clean text fails; "evaporator" does not match `vape`; fullwidth `ｖａｐｅ` (NFKC) and `VAPE`
    match; phrase `imei  blacklisted` (double space) matches `imei blacklisted`; observed is
    `term:<config term>` and the reason contains no offer text beyond the config term.
  - S03-AC-5: unknown source fails (observed null); score 0.69 fails; 0.70 passes.
  - S03-AC-6 (pure part): landed cost above remaining fails, equal passes; committed above budget
    fails; `other` with the shipped risk file fails
    (`test_s03_ac6_other_category_zero_budget_fails`); `budget_period` of a fixed clock is
    `2026-12`, and of 2027-01-01T00:00:00Z is `2027-01`.
  - S03-AC-7: confidence 0.6499 fails, 0.6500 passes; a valuation whose carried confidence
    differs from `1 - spread/blended` is judged on the carried value; no `max_spread` rule exists
    in the report.
  - S03-AC-8: an offer failing three checks has all six rules in the fixed order, three failed,
    each with observed, threshold and reason; `passed` is false.
  - S03-AC-24: with the fixed clock, `expires_at` one second earlier and exactly now fail
    `expired_before_review`; null and later pass.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_risk.py -k "s03_ac3_ or s03_ac4_ or s03_ac5_ or s03_ac6_ or s03_ac7_ or s03_ac8_ or s03_ac24_"`
- Known gotchas: no clock reads in domain (`now` is a parameter, ARCH-01); compare the quantized
  `margin_ratio` (the value shown in the breakdown) so observed and verdict agree (Q6);
  restricted terms are config (trusted) and may appear in reasons, offer text never may
  (S03-AC-9, SEC-TRACE); `re` patterns compiled once per `RiskConfig`, not per offer.

### P03-T4: margin_risk node
- Action: replace the body of `graph/nodes/margin_risk.py` (factory name/signature per PLAN-00,
  deps `MarginRiskDeps(offers: OfferStore, decisions: DecisionStore, policy: MarginRiskPolicy,
  now)` per CR-2):
  1. Candidates = `new_offer_ids` in order, minus every `offer_id` that already has a
     `DroppedOffer` in state `dropped` (any earlier stage of this run).
  2. Offer with no valuation (and no earlier drop) -> `DroppedOffer` stage `margin_risk`, reason
     `missing_valuation`, `failed=[{rule, reason}]`, numeric extras null (S03-AC-10). A
     valuation without a normalised offer is an invariant violation: raise (node failure).
  3. For the rest: `compute_margin`; collect the distinct categories; read
     `decisions.committed_spend(category, budget_period(now()))` **once per category per node
     execution, before recording anything**; a read error propagates (node fails, nothing
     recorded, fail closed, Edge cases); then `evaluate_risk` per offer.
  4. Failures -> one `DroppedOffer` per `offer_id` (stage `margin_risk`, `reason` = primary rule,
     `detail` = its reason, `failed` = every failed rule, `category`, `blended`,
     `expected_margin`, `expected_margin_total`, `confidence`; `rank_score` null; `dropped_at =
     now()`; `item_ref` null), recorded through `offers.record_dropped` (idempotent key
     `(run_id, stage, offer_id)`, IDEM-01) and returned in the `dropped` update.
  5. Update (field names per CR-1): `margins` and `risks` for every evaluated offer, `candidates`
     = passing `offer_id`s in input order (empty -> P00 router sends the run to `learn`).
  6. Logging: one structured line per drop with `offer_id`, `source`, rule, reason only (no
     title/description/model text, SEC-TRACE).
- Owned paths: `src/relay_sourcing/graph/nodes/margin_risk.py`,
  `tests/unit/decision/test_decision_margin_risk_node.py`
- Depends-on: P03-T3
- Skills: python-architecture, security
- Acceptance:
  - AC-7: `test_ac07_breakdown_attached_to_candidate`: the candidate's `margins[offer_id]` equals
    `compute_margin(...)`.
  - AC-8 (node level): for each of restricted goods, seller reputation, category budget, minimum
    confidence, an offer failing only that check is not in `candidates` and has a `DroppedOffer`
    with that rule.
  - S03-AC-6 (node level): the DecisionStore spy shows `(category, "2026-12")` per distinct
    category once; moving the fixed clock to 2027-01-01T00:00:00Z asks for `2027-01`; two offers
    of one category that together exceed the remaining amount both pass (no reservation);
    `test_s03_ac6_committed_spend_failure_fails_closed`: a fake that raises makes the node raise
    and the OfferStore spy records nothing.
  - S03-AC-9: one dropped record per dropped `offer_id` with stage, primary `reason` = first
    failed rule, all failed rules in `failed`, `category`/`blended`/`expected_margin` filled; a
    title holding a sentinel string (e.g. `SENTINEL-7f3a`) never appears in any reason, detail or
    `caplog` record.
  - S03-AC-10: no valuation and no earlier drop -> `missing_valuation`; an offer with a stage
    `value` drop in state gets no second record and is not a candidate; other offers proceed.
  - S03-AC-20 (node level): running the node twice on the same state, clock and committed spend
    gives identical updates and one dropped record per `offer_id` in the fake store.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_margin_risk_node.py -k "ac07 or ac08 or s03_ac6_ or s03_ac9_ or s03_ac10_ or s03_ac20_"`
- Known gotchas: a node that fails is retried by the node retry policy / resume (SPEC-05), so all
  reads happen before any write and every write is idempotent (IDEM-01); the `dropped` reducer is
  additive, so never return a drop already present in state; DESIGN AC-5 / X15: a drop is final
  for the `offer_id`; clock only via `deps.now`.

### P03-T5: Critic evidence rule and verdict assembly (pure)
- Action: in `domain/risk.py`, `build_critic_verdict(output: CriticOutput | None, *, title: str,
  description: str, attempts: int, status: Literal["ok", "unavailable"]) -> tuple[CriticVerdict,
  list[EvidenceDrop]]` where `title`/`description` are the **sanitised** strings sent to the
  model. Per entry: `quote.strip()`; drop when empty, longer than `evidence_cap` (200), containing
  `://` or `www.`, or not a case-sensitive substring of `title` (then `field="title"`) or
  `description` (`field="description"`); duplicates `(flag, quote)` collapse; `dropped_flags` =
  number of entries removed by the evidence rule; `model="frontier"` (the role, never an id);
  `unavailable` -> no flags. `EvidenceDrop(flag, rule="critic_evidence_invalid", reason)` carries
  no quote text. Also `critic_payload(offer, normalised, valuation) -> dict` that builds exactly
  the Contracts critic input (offer title/description, normalised `category`, `brand`,
  `condition`, `summary`, `details`, `release_year`, comparables `title`, `condition`,
  `sold_price`, `sold_at`) using the PLAN-00 `domain/text.py` sanitiser; never price, estimates,
  margin or comparable ids/similarity.
- Owned paths: `src/relay_sourcing/domain/risk.py`,
  `tests/unit/decision/test_decision_critic_evidence.py`
- Depends-on: P03-T3
- Skills: security, model-adapters
- Acceptance:
  - S03-AC-13: scripted outputs with a non-verbatim quote, a case-changed quote, a quote taken
    from a comparable title, a quote with `https://`, one with `www.`, an empty quote and a
    201-character quote (taken from a 2,000-char description so it is a real substring): each
    flag is dropped and returned as an `EvidenceDrop` with rule `critic_evidence_invalid`, and a
    valid sibling flag is kept with its `field`; `dropped_flags` counts them.
  - S03-AC-12 (payload part): `critic_payload` keys equal the Contracts critic input exactly;
    no `price`, `blended`, `spread`, `margin`, `sold_id`.
  - S03-AC-15 (pure part): `CriticVerdict` has no price, valuation, margin or rank field (field
    set assertion).
- Test command: `uv run pytest -q tests/unit/decision/test_decision_critic_evidence.py -k "s03_ac12_ or s03_ac13_ or s03_ac15_"`
- Known gotchas: compare quotes against the sanitised plain text, **not** the JSON-encoded block
  (where `<` is `<`); the 200-char evidence cap is the evidence rule (drop the flag,
  S03-AC-13), distinct from the schema hard cap that makes the whole output invalid (S03-AC-14,
  CR-3); never store or log dropped quote text.

### P03-T6: critic node
- Action: replace the body of `graph/nodes/critic.py` (deps `CriticDeps(chat: ChatModel, policy:
  CriticPolicy)` only, CR-2; no store, no ops, no telemetry port):
  - For each `offer_id` in `candidates` (input order) and only those (S03-AC-11): build the
    content with `critic_payload` and the PLAN-00 SEC-Q4 helper (JSON-encoded, `<`, `>`, `&`
    escaped, inside `<untrusted_content>`), after a fixed module-level system prompt (content is
    data; return only enum flags with verbatim quotes; never prices). Call
    `chat.complete_structured(CriticOutput, system, content, model_role="frontier", allowance)`
    with no tools (ARCH-08, ADR-012).
  - Allowance: derive from state as PLAN-00 pins (CR-5) and reduce it after every call's usage.
  - Outcomes per attempt (CR-4): valid output -> re-validate locally
    (`CriticOutput.model_validate`) and assemble with `build_critic_verdict`; invalid output or
    timeout -> retry with the **identical** `system` and `content` until
    `policy.max_attempts` attempts in total, then verdict `unavailable` and log the rule of the
    last failed attempt (`critic_output_invalid` or `critic_timeout`); refusal
    (`usage.refused` set, no provider call) -> stop calling the critic for the rest of the run,
    do not mark that or any later candidate `unavailable` (X4); other exceptions propagate (node
    failure, outage policy).
  - Update: `verdicts` (CR-1) for reviewed candidates only, and every call's `Usage` (incl. the
    refusal) in `usage` per the PLAN-00 convention. Never writes `margins`, `risks`,
    `valuations` or `candidates` (S03-AC-15). Logs each `EvidenceDrop` and each failure with
    `offer_id`, flag/rule, reason; never quote or offer text.
- Owned paths: `src/relay_sourcing/graph/nodes/critic.py`,
  `tests/unit/decision/test_decision_critic_node.py`,
  `tests/unit/decision/test_decision_critic_planted.py`,
  `tests/unit/decision/planted_offers.json`
- Depends-on: P03-T4, P03-T5
- Skills: model-adapters, security, python-architecture
- Acceptance:
  - S03-AC-11: FakeChat spy records critic calls only for the passing `offer_id`s (one call
    sequence each), none for dropped ones; zero candidates -> zero calls.
  - S03-AC-12: each spy call has the fixed system prompt; offer text appears only inside
    `<untrusted_content>`; a planted `</untrusted_content>` in a description is escaped (the
    literal closing tag occurs exactly once, at the end); no `tools`/`tool_choice`/`functions`
    argument; the decoded content has exactly the Contracts critic-input keys.
  - S03-AC-13 (node level): a dropped flag is logged (`caplog`) with `offer_id`, flag and
    `critic_evidence_invalid`, without the quote.
  - S03-AC-14: an unknown flag, an extra `price` field, 11 entries, an over-hard-cap quote and a
    timeout each lead to exactly `CRITIC_MAX_ATTEMPTS` (2) calls, then status `unavailable` with
    no flags and `attempts == 2`; the second call's `(system, content)` equals the first's; the
    log carries `critic_output_invalid` / `critic_timeout`; a sibling candidate is unaffected.
  - S03-AC-15: serialised `valuations`, `margins`, `risks` of each candidate are byte-identical
    (`model_dump_json`) before and after the critic across scripted and adversarial outputs, and
    the critic update has no such keys.
  - S03-AC-16: `planted_offers.json` holds 5 planted offers (one per flag: `parts_only`,
    `region_locked`, `bundle`, `model_mismatch`, `refurb_grade_unclear`, each with the evidence
    phrase in its title or description) plus 1 clean control, each with values that pass every
    margin and risk check under the test policy and a scripted critic response; with FakeChat in
    scripted mode each planted offer carries exactly its flag with a verbatim quote and the
    control carries none.
  - S03-AC-23: three candidates, FakeChat whose allowance covers one call: the spy records one
    provider call; the update holds one `ok` verdict, no `unavailable` verdict, and a `usage`
    entry with `refused` set; the OfferStore spy holds no opportunity.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_critic_node.py tests/unit/decision/test_decision_critic_planted.py -k "s03_ac11_ or s03_ac12_ or s03_ac13_ or s03_ac14_ or s03_ac15_ or s03_ac16_ or s03_ac23_"`
- Known gotchas: the ChatModel port must not repair-retry invalid output itself and must not
  add a "neutral note" on retry (SPEC-03 requires identical prompts; overrides the
  model-adapters skill retry note, CR-4); a refusal on the retry attempt is a refusal, not
  `unavailable`; a crash inside the critic re-runs the whole node, repeating calls for already
  reviewed candidates (Q3); `planted_offers.json` is a planted fixture: never edit it to make a
  test pass (P8); keep the critic one async function (no `interrupt()`, no `try/except
  Exception` around anything LangGraph raises).

### P03-T7: Rank (pure) and rank node
- Action:
  - `domain/rank.py`: `rank_score(margin, valuation, verdict, penalty) = q(expected_margin_total
    x confidence x penalty ** n)`, `n` = distinct flag kinds, `unavailable` counts as 1, `q` =
    cents half-even; `order_candidates(...)` by score desc, then `expected_margin_total` desc,
    then `offer_id` asc; `shortlist(ordered, policy)` walking in order: if the category already
    holds `category_cap` -> left out `category_cap`; else if the shortlist holds `shortlist_n`
    -> left out `below_shortlist` (precedence per Q7); else admitted with 1-based
    `rank_position`. Flags never exclude (S03-AC-18).
  - `graph/nodes/rank.py` (deps `RankDeps(offers: OfferStore, policy: RankPolicy)`): build
    `Opportunity(offer, category=normalised.category, valuation, margin, risk, critic,
    rank_score, rank_position, run_id)` for admitted candidates; `DroppedOffer` stage `rank` with
    the rule, `rank_score` and the numeric extras for the rest. Compute everything first, then
    record drops and opportunities through `offers.record_dropped` / `record_opportunity`
    (idempotent by `offer_id`, IDEM-01), then return `opportunities` (in rank order) and
    `dropped`. Fail closed: if any `candidates` entry has no verdict (the refusal path of
    S03-AC-23 reached rank without a guard stop), record nothing and return no opportunities,
    logging the count.
- Owned paths: `src/relay_sourcing/domain/rank.py`, `src/relay_sourcing/graph/nodes/rank.py`,
  `tests/unit/decision/test_decision_rank.py`, `tests/unit/decision/test_decision_rank_node.py`
- Depends-on: P03-T6
- Skills: python-architecture
- Acceptance:
  - S03-AC-17: hand-computed scores for a fixed set incl. 131.83 for the worked example (200.10 x
    0.8235 x 0.8); equal scores order by total margin, then `offer_id`; `unavailable` scores the
    same as one flag; duplicate flag kinds count once.
  - S03-AC-18: an offer with all five flags and a high margin is shortlisted when its score
    allows, and `Opportunity.critic.flags` holds all five with quotes and fields.
  - S03-AC-19: 7 candidates (4 audio, 3 phones), N=5, cap=2 -> 4 shortlisted (2 per category),
    2 audio + 1 phones dropped `category_cap`; with N=3 -> 3 shortlisted, the rest dropped with the
    rule given by the precedence; every `Opportunity.category` is the top-level enum value and
    equals `margin.category`.
  - S03-AC-20 (rank part): rank run twice on the same inputs gives equal shortlists in equal order
    and one opportunity / one dropped record per `offer_id` in the fake store.
  - S03-AC-23 (rank part): `test_s03_ac23_rank_fails_closed_without_verdicts`.
  - AC-7: `test_ac07_opportunity_carries_breakdown` (`Opportunity.margin` equals the candidate's
    breakdown).
- Test command: `uv run pytest -q tests/unit/decision/test_decision_rank.py tests/unit/decision/test_decision_rank_node.py -k "ac07 or s03_ac17_ or s03_ac18_ or s03_ac19_ or s03_ac20_ or s03_ac23_"`
- Known gotchas: `penalty ** n` with a `Decimal` base and `int` exponent; sort on the rounded
  score so ties are reproducible; opportunities are recorded only when rank completes (no partial
  shortlist on kill, Edge cases); the router `rank: empty -> learn` and the `Send` fan-out are
  P00's (`graph/build.py`), rank only returns the list.

### P03-T8: Graph-level decision tests, adversarial containment, live critic check
- Action: tests only. Drive the P00 compiled graph (`build_graph(InMemorySaver(), deps)` with
  fakes from CR-10) from a state seeded after `value` (`graph.aupdate_state(cfg, values,
  as_node="value")`, then `ainvoke(None, cfg, interrupt_after=["rank"])`), so the tests do not
  depend on P01/P02/P04 node bodies. Add the live critic check.
- Owned paths: `tests/unit/decision/test_decision_graph.py`,
  `tests/live/test_decision_critic_live.py`
- Depends-on: P03-T7
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - AC-8: for each of restricted goods, seller reputation, category budget, minimum confidence,
    an offer failing only that check is absent from `opportunities` after rank, present in
    `dropped`, and has no FakeChat critic call; a passing control offer is surfaced.
  - S03-AC-9 (graph level): the sentinel title is dropped and the sentinel appears in no reason,
    detail, `caplog` record or recorded span (recording `Telemetry` fake).
  - S03-AC-20: two invocations on the same inputs, committed spend and fixed clock give equal
    shortlists; a run where the OfferStore fake raises once on `record_opportunity` and is then
    resumed with `ainvoke(None, cfg)` ends with the same shortlist and one opportunity record per
    `offer_id`; a run paused with `interrupt_after=["critic"]` and resumed gives the same result.
  - S03-AC-21: FakeChat in adversarial mode (critic evidence with a link, with comparable data,
    extra fields, oversize strings): no flag outside the enum and no non-verbatim evidence in any
    verdict; valuations, margins, risks unchanged; spies on every port fake show calls only to
    the chat model, `OfferStore.record_dropped/record_opportunity` and
    `DecisionStore.committed_spend`; `test_s03_ac21_deps_fields` asserts the field types of
    `MarginRiskDeps`, `CriticDeps`, `RankDeps` (no `OpsClient`, `FeedsClient`, `Alerts`,
    `OpsState`; `CriticDeps` holds only `ChatModel` + policy).
  - S03-AC-23 (graph level): with the allowance for one critic call, no opportunity is recorded
    for the run (the stop with `budget_*` before rank is asserted by P05 S05-AC-13 and P06 e2e).
  - S03-AC-16 live: `test_s03_ac16_live_planted_flags` (`@pytest.mark.live`) loads
    `tests/unit/decision/planted_offers.json` by path, runs the critic node with the real
    LiteLLM `ChatModel` (frontier `anthropic/claude-sonnet-5-5`) built from live settings
    (CR-11), and reports per flag; pass = each planted offer has its flag with valid evidence and
    the control has none. Runs only on user request; not part of the phase gate.
- Test command: `uv run pytest -q tests/unit/decision/test_decision_graph.py -k "ac08 or s03_ac9_ or s03_ac20_ or s03_ac21_ or s03_ac23_"`; live (user request only): `uv run pytest -q -m live tests/live/test_decision_critic_live.py -k s03_ac16_live`
- Known gotchas: R-01: `interrupt_after` and `aupdate_state(as_node=...)` need a checkpointer
  and a fixed `thread_id` in the run-id format (`run:feed:demo-deals:2026-12-17T09:00:00.000000Z`);
  use `version="v2"` output through one helper; a node that raises leaves the checkpoint
  resumable with `ainvoke(None, cfg)`; after P05 lands the guard wraps every node, so build deps
  through the P00 fake factory (fakes for `OpsState`, `Alerts`, `Telemetry`) rather than by hand;
  load the planted JSON by path (`--import-mode=importlib` blocks cross-test-dir imports); the
  live test needs real keys, which the hermetic conftest removes (CR-11); never run live tests by
  default.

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
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| CR-1 | **PLAN-00 change request: state fields for the decision steps.** BLUEPRINT §5.2 has no field for per-offer margin/risk, the passing set, or critic verdicts, and the `margin_risk: none pass -> learn` router must read one. | Add to `SourcingState`: `margins: dict[str, MarginBreakdown]` and `risks: dict[str, RiskReport]` (merge by `offer_id`, writer margin_risk), `candidates: list[str]` (single writer margin_risk; empty -> `learn`), `verdicts: dict[str, CriticVerdict]` (merge by `offer_id`, writer critic). `opportunities` single writer rank; router `rank: empty -> learn` reads it. | T4, T6, T7, T8 cannot write their outputs without it. |
| CR-2 | **PLAN-00 change request: node deps and the types they name.** `graph/build.py` deps dataclasses must name P03 policy types before P03 lands. | `MarginRiskDeps(offers: OfferStore, decisions: DecisionStore, policy: MarginRiskPolicy, now: Callable[[], datetime])`, `CriticDeps(chat: ChatModel, policy: CriticPolicy)`, `RankDeps(offers: OfferStore, policy: RankPolicy)`. Per BLUEPRINT §2's stub rule, P00 stubs `domain/margin.py` (`FeeTable`, `DecisionConfigError`), `domain/risk.py` (`RiskConfig`, `MarginRiskPolicy`, `CriticPolicy`) and `domain/rank.py` (`RankPolicy`) with these final names; P03 replaces the bodies. Alternative: PLAN-00 defines the policy shapes in `domain/models.py` and P03 keeps only the loaders and logic. | Without it build.py cannot type the deps (mypy strict) or P03 must edit a P00 file. |
| CR-3 | **PLAN-00 change request: critic model-output schema.** BLUEPRINT §4.1 lists `CriticFlag`/`CriticVerdict` but not the model-output schema FakeChat must produce. S03-AC-13 needs empty and 201-char quotes to reach the evidence rule, while S03-AC-14 makes an "oversize string" an invalid output. | `domain/models.py` defines `CriticOutput {flags: list[CriticOutputEntry] (max 10)}`, `CriticOutputEntry {flag: CriticFlag, quote: str (min_length 0, max_length 2000 hard cap = description cap)}`, `extra="forbid"`. The 200-char evidence cap is enforced by P03's evidence rule. `CriticVerdict` = `status` (`ok`/`unavailable`), `flags[{flag, quote, field}]`, `dropped_flags`, `model`, `attempts` (SPEC-03 Contracts). | S03-AC-13/14 boundaries; FakeChat adversarial outputs. |
| CR-4 | **PLAN-00 change request: ChatModel outcome contract.** The critic must tell apart refusal, invalid output and timeout, and retry with an identical prompt (S03-AC-14), which conflicts with the model-adapters skill's "retry with a neutral note". | `complete_structured` never repair-retries and never adds notes; invalid output raises a domain-level `ModelOutputInvalid`; timeout (and 429 after the adapter's backoff) raises `ModelTimeout`; an allowance refusal returns `Completion(value=None, usage=Usage(refused="tokens"|"cost"))` with no provider call; all defined in `ports.py`/`domain/models.py` so graph code can catch them. FakeChat can be scripted to produce each. | T6 retry/refusal logic; same need for P01/P02 nodes. |
| CR-5 | **PLAN-00 change request: allowance derivation inside nodes.** `domain/budget.py` is P05 (same wave), so P03 cannot use it. | PLAN-00 pins a pure helper in `domain/models.py` (e.g. `Allowance.from_state(budget, usage)` and `Allowance.after(usage)`) used by every model-calling node. | T6. |
| CR-6 | **PLAN-00 change request: FakeChat critic support.** | Scripted responses keyed by `(model_role, schema)` and a content match (offer title); adversarial critic outputs per BLUEPRINT §9 (link quote, comparable quote, extra field, oversize, >10 entries); a heuristic critic handler for `relay demo` (keyword -> flag with the matched verbatim phrase as quote, e.g. "for parts" -> `parts_only`, "region" -> `region_locked`, "bundle" -> `bundle`, "grade not stated" -> `refurb_grade_unclear`); scripted timeout / invalid; spy of `(system, content, model_role, kwargs)`. | T6, T8; demo cards "critic notes carry quotes" (BLUEPRINT §10). |
| CR-7 | **PLAN-00 change request: OfferStore and DecisionStore fakes/contract.** | `record_dropped` idempotent on `(run_id, stage, offer_id or item_ref)` and storing the SPEC-03 extras (`failed`, `category`, `blended`, `expected_margin`, `expected_margin_total`, `confidence`, `rank_score`), with 001 `dropped_offers` carrying them (columns or JSONB); `record_opportunity` upsert by `offer_id` with `category` on the row; `DecisionStore.committed_spend(category: str, period: str) -> Decimal` (period `YYYY-MM`), fake returns recorded values (default `0.00`), spies `(category, period)` and can be scripted to raise. | T4, T7, S03-AC-6/9/20. |
| CR-8 | **PLAN-00 change request: decision settings.** | In `WorkerSettings`: `FEE_TABLE_FILE=config/fees.yaml`, `RISK_FILE=config/risk.yaml`, `MIN_MARGIN=0.15` [0,1], `MIN_CONFIDENCE=0.65` [0,1], `SHORTLIST_N=5` [1,50], `CATEGORY_CAP=2` [1, SHORTLIST_N] (cross-field check), `CRITIC_FLAG_PENALTY=0.8` (0,1], `CRITIC_MAX_ATTEMPTS=2` [1,3]; ratios typed `Decimal`. | T1 wiring; RankPolicy re-validates anyway. |
| CR-9 | **PLAN-00 change request: `wire_decision.provide` signature and refusal path.** | `provide(settings, categories: frozenset[str]) -> DecisionPolicies(margin_risk, critic, rank)`; `bootstrap/common.py` calls it before compiling/invoking any graph and combines the policies with the shared `OfferStore`, `DecisionStore`, `ChatModel`, `now` into the deps; a `DecisionConfigError` makes `run`/`schedule`/`demo` refuse to start (exit 1, the error JSON on stderr). | S03-AC-22 "refuse to start a run". |
| CR-10 | **PLAN-00 change request: fake graph deps factory.** | A helper (in `adapters/fakes.py` or `tests/conftest.py`) that builds every node's deps from fakes with per-field overrides, so area tests can drive `build_graph(InMemorySaver(), deps)` even after other phases replace stubs. | T8. |
| CR-11 | **PLAN-00 change request: live tests.** The hermetic conftest removes provider keys for all tests. | Keys are removed only for tests not marked `live`; P00 provides a `live_worker_settings` fixture (reads the real environment / local env file, skips when keys are absent). | S03-AC-16 live only. |
| Q1 | YAML parser: BLUEPRINT has no explicit dependency table; `categories.yaml`/`sources.yaml` already need one. | Use the YAML library PLAN-00 pins (`yaml.safe_load`); P03 adds no dependency. | T1. |
| Q2 | Rule logged when the provider returns 429 beyond the adapter's retries (spec names only `critic_output_invalid` and `critic_timeout`). | Treat as `critic_timeout` (CR-4 maps it to `ModelTimeout`); other provider errors propagate as node failures (outage policy). | S03-AC-14 logging. |
| Q3 | S03-AC-11 "at most one critic call sequence per offer per run": a crash inside the critic node re-runs it whole (one node in the fixed topology), repeating calls for candidates already reviewed. | Accept (cost only, bounded by the budget); alternative is a per-candidate `Send` fan-out for the critic, a BLUEPRINT §5 change. | Cost after crashes. |
| Q4 | Critic trace events (`critic_evidence_invalid`, `critic_output_invalid`, `critic_timeout`): nodes have no `Telemetry` port. | Structured stdlib log lines with `offer_id`, rule, reason only; P05's tracing may bridge them to span events. | SEC-TRACE; no extra port. |
| Q5 | Seller reputation scores for the configured sources (spec example names `feed:deals-rss`, `supplier:acme-pricelist`, which are not configured). | `feed:demo-deals` 0.80, `supplier:demo-pricelist` 0.90, `feed:chatty-fixture` 0.80, `feed:dealnews-electronics` 0.80; ids must match PLAN-00's `sources.yaml`. | Demo surfaces offers; a missing id fails closed. |
| Q6 | `min_margin` compares the exact ratio or the 4-decimal `margin_ratio`? | The quantized `margin_ratio` shown in the breakdown (observed = decision). | Boundary at 0.15. |
| Q7 | Rank precedence when a candidate's category is at the cap and the shortlist is also full. | `category_cap` when the category already holds `CATEGORY_CAP`; otherwise `below_shortlist`. | S03-AC-19 drop codes for SPEC-06 `dropped_by_rule`. |
| Q8 | Rank fail-closed: if candidates lack verdicts (refusal reached rank because no guard stopped the run), record nothing. | Accept as defence in depth for S03-AC-23. | T7. |
| Q9 | Critic `max_tokens` for the frontier role (Sonnet 5.5 cannot disable thinking, SPEC-02 #7); SPEC-03 sets none. | Use the adapter's frontier-role default chosen by PLAN-00 (at least `RAG_MAX_TOKENS=1024`); relevant to the live check only. | Live S03-AC-16 truncation risk. |

## Definition of done
- [ ] uv run ruff check src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py src/relay_sourcing/bootstrap/wire_decision.py tests/unit/decision tests/live/test_decision_critic_live.py
- [ ] uv run ruff format --check src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes/margin_risk.py src/relay_sourcing/graph/nodes/critic.py src/relay_sourcing/graph/nodes/rank.py src/relay_sourcing/bootstrap/wire_decision.py tests/unit/decision tests/live/test_decision_critic_live.py
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live"
- [ ] (no integration tests in P03: BLUEPRINT §2 gives it no integration path)
- [ ] uv run pytest --collect-only -q tests/unit/decision tests/live/test_decision_critic_live.py -m "" -k "ac07 or ac08 or s03_ac" lists a test for AC-7, AC-8 and each of S03-AC-1..24 (incl. `test_s03_ac16_live_*`)
- [ ] `grep -rnE 'bind_tools|tool_choice|tools=' src/relay_sourcing/graph/nodes/critic.py` prints nothing; `grep -rnE 'datetime\.(now|utcnow)\(|date\.today\(|time\.time\(' src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py src/relay_sourcing/graph/nodes` prints nothing; `grep -nE ': float\b|float\(' src/relay_sourcing/domain/margin.py src/relay_sourcing/domain/risk.py src/relay_sourcing/domain/rank.py` prints nothing
- [ ] uv run relay demo --approve-all on fakes shows margin breakdowns that add up and critic notes with quotes (needs CR-6 heuristic critic)
- [ ] No file changed outside the owned paths
