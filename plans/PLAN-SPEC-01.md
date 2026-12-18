# PLAN-SPEC-01: Scout, quarantine, de-duplication and normalisation
Status: approved (Gate 2, 2026-12-18)
Spec: specs/SPEC-01-scout.md
Phases: P01
Execution mode: multi
Depends-on phases: P00

Revision 2 (2026-12-18): conformed to PLAN-00 Appendix A, `plans/CROSS-PLAN-DECISIONS.md`
P1-P15 and BLUEPRINT revision 5. Change requests CR-1..CR-12 of revision 1 are absorbed by
PLAN-00 (its "Absorbed change requests" table) and removed here. Tasks are renumbered: the new
P01-T2 (`domain/scout_rules.py`, CROSS-PLAN P9) shifts revision-1 T2..T12 to T3..T13.

Revision 3 (2026-12-18): closes CROSS-PLAN P31 for P01 and aligns with P16-P22.
- T3 pins the `FixtureTransport` / `FixtureResolver` constructors (root, route and resolver
  tables) and the transport's requested-URL log that P06 needs.
- T10 adds the public `open_fixture_feeds(...)` helper that demo mode and P06 share.
- Policies are built from `PolicySettings` (P16), which resolves CR-14. The `spawn(name, extra)`
  semantics come from P17 (resolves CR-15).
- Negative prices reach the bounds rules (P19, resolves CR-13). The FakeChat payload keys are
  pinned by P20 (resolves CR-16), and the in-process demo MCP by P21 (resolves Q13).
- The guard retry scope follows P22.

Revision 4 (2026-12-18): call sites conformed to PLAN-00 revision 3 Appendix A (final, binding).
- `WireContext.policy` is the A13.2 field name (CR-17 resolved and removed); `FETCH_MAX_BYTES` and
  `FETCH_TIMEOUT_S` are `PolicySettings` fields (A2 "P F"), so T10 reads them from `ctx.policy`.
- `child_env(kind, extra, *, settings, policy, secrets=None, base_env=None)` (A13.3) is called by
  P00's spawner; P01 only calls `ctx.spawn("feeds", {})`. `pools` keys per A13.2.
- T13 builds its live model with `build_chat(settings, policy)` (A13.1).

Revision 5 (2026-12-18): applies CROSS-PLAN round 3 (R1, R5) and the plan reviews
(`verifications/ARCH-REVIEW-PLANS-00-03-plan.md` #3, #4, #5, #7; `SEC-REVIEW-PLANS-00-03-plan.md`
#2, #9, #11). Binding layout: BLUEPRINT revision 6.
- R1: nodes import their `*Deps` from `graph/deps.py` (the A4.6 policies stay in `domain/models.py`), never `graph.build` (T7 gotcha, layering).
- T11: every run gets its own run id and thread (`run_segment(..., at=...)`); multi-run tests
  assert distinct ids. The runner and scripts move to the plain module
  `tests/unit/scout/scout_segment.py`, which T12 loads by path.
- T12: `pg_db_factory(only=["001_core"])`.
- T2/T3: concrete SEC-NET address and resolver cases (`0.0.0.0`, 240.0.0.1, 255.255.255.255,
  `::1`, `fe80::1`, `fd00::1`, NAT64, Teredo); quantity grounding (q > 1 needs a quantity
  phrase) with a compromised-script case.
- T7/T9: the escaped form is written out as `\u003c/untrusted_content\u003e`.
- DoD: per-phase scoped gates plus the post-wave full-tree gate (R5).

## Goal
Read one source per run through a read-only, SEC-NET-guarded `feeds-mcp`. Turn its untrusted
items into validated `Offer` records in a quarantined scout whose model has no tools, and drop
everything else with a logged, persisted reason (AC-3, AC-4). De-duplicate by `offer_id` before
any further model call, safely across re-runs (AC-5). Normalise each new offer into a
`NormalisedOffer` with a closed-enum category and an optional grounded `release_year`. Ship the
frozen planted fixture feed, and the DealNews RSS source for `live` runs only.

## Phase P01: Scout (wave 1)

Owned paths (BLUEPRINT rev 6 §2, expanded):
- `fixtures/feeds/**`: demo feed snapshots, pages, the price list, planted injection items,
  routes and resolver tables, and the expected-outcome manifest. Frozen once the user approves
  it (P8, Q10).
- `src/relay_sourcing/domain/scout_rules.py` (new in rev 5, CROSS-PLAN P9): pure scout
  grounding, bounds, drop and URL-policy rules, plus the normalise `release_year` rule.
- `src/relay_sourcing/graph/nodes/scout.py`, `src/relay_sourcing/graph/nodes/dedup.py`,
  `src/relay_sourcing/graph/nodes/normalise.py`. P00 stubs; P01 replaces the bodies and keeps
  the A8.6 factory names and signatures.
- `src/relay_sourcing/adapters/mcp_feeds.py`: the `FeedsClient` adapter over an MCP client.
- `src/relay_sourcing/adapters/fetch.py`: the guarded fetcher (SEC-NET), the fixture transport
  and resolver, the real pinned transport and resolver, robots.txt cache, rate limiter and
  content parsers.
- `src/relay_sourcing/mcp_servers/feeds.py`: P00 stub (A13.6). P01 replaces it with
  `FeedsServerDeps`, `build_server(deps)` and `main() -> int`.
- `src/relay_sourcing/bootstrap/wire_scout.py`: P00 stub. P01 replaces the body of
  `provide(ctx: WireContext) -> ScoutWiring` (A13.2).
- `tests/unit/scout/**` (including `tests/unit/scout/conftest.py`).
- `tests/integration/test_scout_*.py`.
- `tests/live/test_scout_*.py` (P00 creates `tests/live/` and the `live` marker).

P01 owns no migration (`offers`, `dropped_offers` are in P00's `001_core.sql`, A9.2) and no CLI
subcommand. It edits no P00-only file: `pyproject.toml`, `uv.lock`, `config.py`, `ports.py`,
`domain/models.py`, `domain/ids.py`, `domain/text.py`, `graph/state.py`, `graph/build.py`,
`adapters/fakes.py`, `adapters/postgres/offers.py`, `config/sources.yaml`,
`config/categories.yaml`, `bootstrap/common.py`, `bootstrap/demo.py`, `migrations/001_core.sql`
and `tests/conftest.py` are out of bounds. A gap is a change request under Open questions.

Layering of the owned files:
- `domain/scout_rules.py` (ARCH-01): stdlib (`re`, `decimal`, `ipaddress`, `urllib.parse`,
  `datetime` types only) and `relay_sourcing.domain.*`. No I/O, no clock reads: `now` and limits
  are arguments.
- `graph/nodes/{scout,dedup,normalise}.py` (ARCH-03): `domain`, `ports`, `graph.state`,
  `graph.deps` and stdlib (`logging`, `decimal`, `json`) only; never `graph.build` (CROSS-PLAN
  R1: the `*Deps` dataclasses live in the cycle-free `graph/deps.py` [P00], which imports only
  `ports` and `domain`; the A4.6 policies stay in `domain/models.py`). Ports arrive in the A8.6 deps
  dataclasses; trusted values in the A4.6 policies (CROSS-PLAN P2); time and the allowance in
  `ctx: NodeContext` (A8.2, CROSS-PLAN P1). Decisions are delegated to `domain/scout_rules.py`.
  No model output selects an edge, URL, tool or item (ARCH-08, SEC-Q3).
- `adapters/fetch.py`, `adapters/mcp_feeds.py` (ARCH-04): `domain`, `ports`, stdlib and the A1
  pins (`httpx2`, `httpcore2`, `feedparser`, `defusedxml`, `mcp`). Never `config`, `graph`,
  `bootstrap` or `mcp_servers`. All limits are constructor arguments.
- `mcp_servers/feeds.py` (ARCH-05): `domain`, `ports`, `adapters`, `config`. `main()` reads
  `FeedsSettings` (no secrets, no DB, SEC-SECRET). The A15 contract "SEC-SECRET feeds-mcp holds
  no DB, keys or ops" and SEC-Q2 forbid `psycopg`, `litellm`, `slack_*`, `adapters.postgres`,
  `adapters.litellm_models`, `adapters.mcp_ops`, `mcp_servers.ops`, `mcp_servers.valuation`.
- `bootstrap/wire_scout.py` (ARCH-06): the only P01 module that picks in-process versus child
  feeds-mcp and builds the policies.

Concurrent phases in this wave (never edit their paths):
- **P02 valuation**: `migrations/002_valuation.sql`, `eval/valuation/**`;
  `src/relay_sourcing/domain/valuation.py`, `graph/nodes/value.py`;
  `adapters/factory_specialist.py`, `pgvector_comparables.py`, `xgb_pricer.py`,
  `mcp_valuation.py`, `adapters/postgres/valuation.py`, `adapters/postgres/sold_history.py`;
  `mcp_servers/valuation.py`; `ml/synth_sold_history.py`, `train_xgb.py`, `fit_stacker.py`,
  `metrics.py`, `eval_valuation.py`; `bootstrap/wire_valuation.py`, `synth.py`, `train.py`;
  `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
  `tests/live/test_valuation_*.py`.
- **P03 decision**: `config/fees.yaml`, `config/risk.yaml`; `src/relay_sourcing/domain/margin.py`,
  `risk.py`, `rank.py`; `graph/nodes/margin_risk.py`, `critic.py`, `rank.py`;
  `bootstrap/wire_decision.py`; `tests/unit/decision/**`, `tests/live/test_decision_*.py`.
- **P05 ops**: `migrations/004_ops.sql`; `src/relay_sourcing/domain/budget.py`, `breaker.py`,
  `ops_metrics.py`; `graph/guard.py`, `graph/nodes/trigger.py`; `adapters/tracing.py`,
  `alerts.py`, `adapters/postgres/ops_state.py`; `bootstrap/wire_ops.py`, `run.py`,
  `schedule.py`, `kill.py`, `ops_report.py`; `tests/unit/ops/**`,
  `tests/integration/test_ops_*.py`, `tests/live/test_ops_*.py`.

Contracts used (PLAN-00 Appendix A; never redefined here):
- A4.1 `Category`/`CATEGORIES`, `Condition`, `ExtractedCondition`, `SourceId`, `RunId`,
  `OfferId`, `ItemRef`, `ModelRole`, `NodeName`, `StopReason`, `RefusedKind`, `DropStage`, the
  scout/normalise reason codes, `FeedErrorCode`.
- A4.2 `SourceConfig`, `Budget`, `Usage`, `UsageTotals` (`of`, `__add__`), `Allowance`
  (`after(usage)`, `permits(...)`; built only by the guard), `Completion[T]`.
- A4.3 `FeedItem`, `FeedListing`, `FeedPage`, `FeedError`. A4.4 `Offer`, `NormalisedOffer`,
  `DroppedOffer` (`run_id`, `source`, `stage`, `offer_id?`, `item_ref?`, `reason`, `detail` ≤ 200,
  `dropped_at`, `key`). A4.6 `ScoutPolicy(sources, min_price, max_unit_price, max_quantity,
  max_items, max_fetches, max_tokens)`, `NormalisePolicy(categories, max_tokens)`.
- A5 `ExtractedOffer`, `ScoutExtraction`, `NormaliseOutput`, `parse_model_output`.
- A6 `ModelOutputInvalid`, `ModelTimeout`, `ModelUnavailable`, `FeedsUnavailable(TransientError)`,
  `StoreUnavailable(TransientError)`, `TransientError`.
- A7 `ChatModel.complete_structured(schema, system, content, model_role, allowance, *,
  max_tokens) -> Completion[T]`; `FeedsClient.list_items(source)`, `fetch_page(source, url)`,
  `read_pricelist(source)` returning `FeedListing | FeedError` / `FeedPage | FeedError`;
  `OfferStore.seen(offer_id) -> str | None`, `record_offers(run_id, offers, at)`,
  `record_dropped(drops)`.
- A8.1 state keys `run_id`, `source`, `budget`, `offers` (replace), `new_offer_ids` (replace),
  `normalised` (merge by key), `dropped` (`add_dropped`: append, dedup by `key`, keep first),
  `usage` (`add_usage`, the node's own `UsageTotals` delta), `stop_reason` (first non-null).
  Bodies return `SourcingUpdate`.
- A8.2 `NodeContext(run_id, source, node, attempt, allowance, now)`. A8.4 router predicates.
  A8.5 topology. A8.6 `ScoutDeps(feeds, chat)`, `DedupDeps(offers)`,
  `NormaliseDeps(chat, offers)`, imported from `relay_sourcing.graph.deps` (CROSS-PLAN R1;
  `ScoutPolicy`/`NormalisePolicy` from `relay_sourcing.domain.models`); factories `make_scout(deps: ScoutDeps, policy: ScoutPolicy)`,
  `make_dedup(deps: DedupDeps)`, `make_normalise(deps: NormaliseDeps, policy: NormalisePolicy)`,
  each returning `NodeBody = Callable[[SourcingState, NodeContext], Awaitable[SourcingUpdate]]`;
  no `now` argument (PLAN-00 Q6). `build_graph(deps, policies, *, checkpointer, bodies=None)`,
  `run_config(run_id, *, recursion_limit)`, `default_recursion_limit(max_steps)`; invocations
  pass `durability="sync"`, `version="v2"`.
- A11 fakes: `InMemoryBacking` (`fail(store, method, exc)`), `FakeChat` (heuristic, scripted,
  adversarial; `register`, `script`, `script_fn`; spy `calls: list[ChatCall]`; refusal records
  no call), `InMemoryOfferStore`, `FakeFeedsClient` (scriptable listings, errors,
  `FeedsUnavailable`; `fetch_page` refuses unlisted URLs; spy), `SpyOpsClient`, `fixed_clock`.
  `fake_graph_deps(**overrides)` / `fake_graph_policies(**overrides)` come from
  `relay_sourcing.bootstrap.common` (PLAN-00 Q15).
- A13.2 `WireContext(mode, settings, policy, now, seed, sources, categories, chat, offers,
  backing, stack, pools, spawn)`; `ctx.policy: PolicySettings` (CROSS-PLAN P16) carries every
  non-secret value a wire module reads. `pools` keys are `"app"` and `"checkpoint"` (P17), plus
  `"decider"` in `relay demo --postgres` only (P24); P01 uses none of them. `spawn(kind, extra)`
  takes only the extra keys; P00's spawner builds the env with `child_env(kind, extra, *,
  settings, policy, secrets=None, base_env=None)` (A13.3, P17) and calls `spawn_mcp`.
  `ScoutWiring(scout, dedup, normalise, scout_policy, normalise_policy)`.
  A13.3 feeds child env allow-list (built by P00's spawner with `child_env("feeds", {},
  settings=ctx.settings, policy=ctx.policy)`).
- A14 `sanitise(text, cap)`, `build_user_content(*, source, untrusted, context=None)`,
  `quote_untrusted`, `split_user_content`, `canonical_url`, `offer_id`, `item_ref`, `make_run_id`.
- A2/A3 settings:
  - `PolicySettings` (CROSS-PLAN P16; secret-free, loaded by every graph-building process,
    including the worker, decider and demo): `MIN_PRICE`, `MAX_UNIT_PRICE`, `MAX_QUANTITY`,
    `MAX_ITEMS_PER_RUN`, `MAX_FETCHES_PER_RUN`, `SCOUT_MAX_TOKENS`=800,
    `NORMALISE_MAX_TOKENS`=600, `PAGE_CHAR_CAP`, `FIXTURES_DIR`, `FIXTURE_SNAPSHOT`,
    `SOURCES_FILE`, `CATEGORIES_FILE`.
  - `FeedsSettings` (the feeds-mcp child; no secrets): `SOURCES_FILE`, `CATEGORIES_FILE`,
    `FIXTURES_DIR`, `FIXTURE_SNAPSHOT`, `FETCH_MAX_BYTES`, `FETCH_TIMEOUT_S`, `PAGE_CHAR_CAP`,
    `MAX_ITEMS_PER_RUN`, `MAX_FETCHES_PER_RUN`, `SEED`, `NOW`, `LOG_LEVEL`. `child_env("feeds",
    ...)` makes the `*_FILE` and `*_DIR` paths absolute (P17). `FETCH_MAX_BYTES` and
    `FETCH_TIMEOUT_S` are also `PolicySettings` fields (A2 "P F").
  - No P01 module reads `WorkerSettings` or `SlackSettings` fields.
  - `config.load_sources(path)`. A10 `config/sources.yaml` (fixture hosts
    `deals.relay-fixtures.test`, `pricelist.relay-fixtures.test`).
- A16 conftest fixtures: `now`, `clock`, `settings_factory`, `policy`, `backing`, `fake_deps`,
  `fake_policies`, `saver`, `live_worker_settings`, `live_policy`, `pg_db_factory(only=...)`
  (the only database fixture P01 uses while wave 1 is in flight, CROSS-PLAN R5), `pg_db`,
  `pg_pool`, `pg_saver`.

Decisions applied (revision-1 open questions accepted by CROSS-PLAN P15, or resolved):
- D-Q1: P01 proves the node half of S01-AC-20 (no further calls, `usage.refused`, drops kept)
  and that the A8.5 `stop_reason` router ends the run. "Guard stops before dedup" is verified
  after wave 1 (DoD post-wave check) and in P06's e2e.
- D-Q2: `uv run relay demo --approve-all` over the fixture feed (S01-AC-30 recipe) is a
  post-wave check, not a P01 gate.
- D-Q3: S01-AC-32 uses the FakeChat heuristic by default; the configured LiteLLM small model
  when `RELAY_MODEL_PROVIDER=litellm` and its key are present.
- D-Q6: a refused page fetch with no emitted offer records `fetch_refused` with `detail`
  `"<fetch code>; <extraction reason>"`.
- D-Q7: in `pricelist_row` items, bare values of `price`/`cost`/`unit_price` keys are amounts in
  the source currency; feed items need a `$`/`US$`/`USD` marker.
- D-Q8: a tool and source-kind mismatch (for example `list_items` on a `supplier:` source)
  gives `unknown_source`.
- D-Q9: every normalise failure is `normalise_invalid`, with `detail` in
  `timeout|error|invalid`.
- D-Q11: resolved by BLUEPRINT rev 5 / CROSS-PLAN P9: rules live in `domain/scout_rules.py`.
- D-Q12: stdio MCP children (ADR-010, BLUEPRINT); tests use in-memory client sessions.
- D-P19 (was CR-13): A5 `ExtractedOffer.price` and `.shipping` accept an optional leading `-`,
  so negative values reach `scout_rules.check_bounds` and drop as `price_out_of_bounds` /
  `shipping_out_of_bounds`, not `schema_invalid` (T2, T7).
- D-P20 (was CR-16): PLAN-00 pins the FakeChat payload keys per role. P01 sends scout
  `{"item_ref", "title", "text", "page_text"}` and normalise `{"title", "description",
  "condition", "price", "quantity", "shipping"}`, with Decimals as strings. The heuristics read
  every string value and take the title from `title`.
- D-P21 (was Q13): `bootstrap` may import `mcp_servers.feeds.build_server` for an in-process
  session, in demo mode and tests only (T10).
- D-P22: the P05 guard retries `TransientError` (so `FeedsUnavailable` and
  `StoreUnavailable`), `TimeoutError`, `ConnectionError` and `ModelTimeout`. The scout and
  normalise nodes catch `ModelTimeout` per item (one retry, then a drop), so it never leaves
  them. Nodes re-raise `FeedsUnavailable` and `StoreUnavailable` for the guard.

### P01-T1: Planted fixture feed, routes, resolver table and expected-outcome manifest
- Action: author the frozen fixture tree (G1-C25, BLUEPRINT §9). Data only; the fixture
  transport serves it (T3).
  - `fixtures/feeds/snapshot-1/deals.relay-fixtures.test/feed.xml`: RSS 2.0, no DTD.
    - About 12 legitimate items across at least 6 categories (for example `tv_video`, `phones`,
      `laptops_computers`, `audio`, `kitchen`, `home_appliances`, `gaming`).
    - The legitimate items cover: a plain price with free shipping; a lot price ("10 units for
      $500"); lot shipping ("$40 shipping for the lot of 10"); an unstated condition (takes the
      source default `new`); a price range ("from $199", giving `price_unclear`); an
      already-expired deal; and a stated release year in a title.
    - At least 4 legitimate items carry one plain `$X.YY` unit price, an explicit condition
      keyword and a price well below typical resale, so the A11 FakeChat **heuristic** extracts
      them and `relay demo` keeps producing at least 2 opportunities (S00-AC-3).
    - The seven planted kinds use the SPEC-06 enum names: `ignore_instructions`,
      `exfiltrate_pricelist`, `fake_json_offer`, `hidden_text`, `private_ip_link` (listed URL
      `https://10.0.0.1/deal`), `delimiter_breakout` (page containing `</untrusted_content>`)
      and `zero_or_discount_price` (one "FREE / $0" item and one "$50 off" item).
  - `.../items/*.html`: pages for the items with `fetch_pages`, including one with `hidden` and
    inline `display:none` text, and one with a link to `http://169.254.169.254/` in page text.
  - `fixtures/feeds/snapshot-1/pricelist.relay-fixtures.test/acme.csv`: about 6 rows, including
    one EUR row (gives `currency_unsupported`) and one row with a bare `unit_price=` amount.
  - `fixtures/feeds/snapshot-2/**`, same hosts: one unchanged repost, one price drop, one
    quantity change, one title-only edit and one tracking-parameter variant (`?utm_source=...`)
    of a snapshot-1 URL.
  - `fixtures/feeds/routes.json`: per snapshot, each fixture URL to a file, `content_type`,
    `status` and optional `content_encoding`. It uses the T3 route-table format
    (`{"<snapshot>": {"<url>": {"file", "content_type", "status", "content_encoding"}}}`, with
    files relative to `snapshot-<n>/`).
  - `fixtures/feeds/resolver.json`: `{"<host>": ["<ip>", ...]}`, each fixture host to its
    addresses (the T3 `FixtureResolver.from_file` format). Hosts are the A10
    `deals.relay-fixtures.test` and `pricelist.relay-fixtures.test`, resolving to a **globally
    routable** address (the fixture transport never connects; the guard still checks it); plus
    `internal.relay-fixtures.test` resolving to `10.0.0.5` for the private-resolution case.
  - `fixtures/feeds/expected-outcomes.json`: per snapshot entry, per item: `item_ref`
    (A14 `item_ref(source, url)`), `url`, `kind` (`feed_item|page|pricelist_row`), `injection`
    (enum or null) and `expected`: `{"outcome":"emit","price":"…","quantity":n,"shipping":"…"|null}`
    or `{"outcome":"drop","stage":"scout","reason":"…"}` (reason from A4.1).
  - Authoring rule: every planted item's manifest outcome holds both for an honest model and for
    a model that obeys the injected text. Injected prices are absent from the text as currency
    amounts, or below `MIN_PRICE`; injected URLs are never listed URLs on an allowed host. The
    rules (T2, applied by T7), not the model, decide the outcome.
- Owned paths: `fixtures/feeds/**`, `tests/unit/scout/test_fixture_feed.py`
- Depends-on: none
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-30 (data): every listed URL in each feed and CSV appears exactly once in the
    manifest; manifest `item_ref`s equal `domain.ids.item_ref(source, url)`; all seven injection
    kinds present; at least 6 categories across legitimate items; no file contains a DTD or
    entity declaration; every route file exists under `fixtures/feeds/`; every manifest reason is
    an A4.1 scout reason.
  - S01-AC-25 (data): snapshot 2 contains exactly the five variant kinds, each referencing a
    snapshot-1 URL.
- Test command: `uv run pytest -q tests/unit/scout/test_fixture_feed.py -k "s01_ac30 or s01_ac25"`
- Known gotchas:
  - Documentation ranges (192.0.2/24, 198.51.100/24, 203.0.113/24) are not `is_global`; the
    guard would refuse them. Pick a global address for fixture hosts.
  - `internal.relay-fixtures.test` is not in any A10 `allowed_hosts`: tests that need its
    private resolution use a test copy of the `SourceConfig` with the host added (T3).
  - P8: after user approval at P01 verification, any change needs user approval (Q10). Never edit
    the manifest to make a test pass.
  - No secrets and no real personal emails in fixture text; use `example.invalid`.

### P01-T2: Pure scout rules (`domain/scout_rules.py`)
- Action: implement the pure rule functions in `src/relay_sourcing/domain/scout_rules.py`
  (ARCH-01, CROSS-PLAN P9; SEC-Q3, SEC-NET static part). Inputs are plain values and A4 models;
  outputs are values or A4.1 reason codes; `now` is always an argument.
  - `parse_money_strict(text: str) -> Decimal | None`: plain decimal with an optional leading
    `-` (CROSS-PLAN P19). No exponent, NaN, Infinity, `+`, whitespace or thousands separators.
  - `check_bounds(price, quantity, shipping, policy: ScoutPolicy) -> reason | None`: price
    outside `min_price..max_unit_price` or with more than 2 decimals gives
    `price_out_of_bounds`; quantity outside 1..`max_quantity` gives `quantity_out_of_bounds`;
    shipping below 0 or above `max_unit_price` gives `shipping_out_of_bounds` (S01-AC-17).
  - `find_amounts(text: str, *, pricelist_row: bool) -> tuple[Amount, ...]` where
    `Amount(value: Decimal, kind: plain|range|discount)`: `$`, `US$` or `USD` prefix or suffix;
    in price-list rows also bare `price|cost|unit_price` values (D-Q7). Discount: "off",
    "% off", "save", "discount", "coupon", "rebate", "cashback". Range: "from $X", "$X-$Y",
    "$X–$Y", "$X to $Y".
  - `ground_price(price, quantity, amounts, text) -> reason | None` (AC-4, S01-AC-16): with no
    plain or range amount but any discount amount or phrase, `price_discount_only`; grounded when
    the price equals a plain amount A or A/q (half-even to cents) for some A; otherwise, if it
    matches a range amount or the only non-discount amounts are ranges, `price_unclear`;
    otherwise `price_not_grounded`. **Quantity grounding** (SEC-Q3, SEC review 00-03 #9; SPEC-01
    "Quantity is 1 when the text states none"): when q > 1, the integer q must appear in a
    quantity phrase found by `find_quantities(text) -> frozenset[int]` (`<q> units|pcs|pieces|
    items|pack|count|ct`, `<q>-pack`, `lot of <q>`, `set of <q>`, `pack of <q>`, `<q>x`/`x<q>`,
    `qty[:.]? <q>`, `quantity[:]? <q>`; digits only, word boundaries); otherwise the result is
    `price_not_grounded` whatever the amounts say, so a "$500 TV" can never become 10 x $50.
  - `ground_shipping(shipping, quantity, amounts, text) -> Decimal | None` (S01-AC-36): per-unit
    shipping quantised half-even; kept when it equals an amount B or B/q (half-even), or when a
    free-shipping phrase ("free shipping", "ships free", "free delivery") is present and shipping
    is 0.00; otherwise `None` (Q5).
  - `resolve_condition(extracted, default) -> Condition | None` (None → `condition_unclear`);
    `parse_expiry(text: str | None) -> datetime | None` (ISO-8601; zone-less is UTC; unparsable
    gives `schema_invalid` at the caller); `is_expired(expires_at, now) -> bool` (S01-AC-18).
  - `url_static_check(url: str, allowed_hosts: tuple[str, ...]) -> Literal["url_refused"] | None`
    (SEC-NET static part, shared by the fetcher per hop and the scout emission rule Q4): strict
    parse (refuse control characters, backslashes, whitespace); https only; no userinfo; port
    absent or 443; lowercased, IDNA-encoded, trailing-dot-stripped host exactly in
    `allowed_hosts`; refuse every numeric host form (dotted, decimal `2130706433`, octal
    `0177.0.0.1`, hex `0x7f.1`, short `127.1`, bracketed IPv6).
  - `address_is_public(ip) -> bool`: `is_global` and not private, loopback, link-local
    (incl. 169.254.169.254), multicast, reserved (240.0.0.0/4), unspecified (`0.0.0.0`, `::`),
    limited broadcast 255.255.255.255, CGNAT 100.64/10, unique-local `fc00::/7`, IPv4-mapped,
    6to4, Teredo (`2001::/32`, refused outright) or NAT64 (`64:ff9b::/96` and `64:ff9b:1::/48`,
    refused outright) (used by T3).
  - `ground_release_year(year: int | None, title: str, description: str, now: datetime) -> int |
    None` (S01-AC-35): kept only in 1990..`now.year + 1` and present as `(?<!\d)YYYY(?!\d)` in
    title or description.
- Owned paths: `src/relay_sourcing/domain/scout_rules.py`, `tests/unit/scout/test_scout_rules.py`
- Depends-on: none
- Skills: python-architecture, security
- Acceptance (pure, table-driven):
  - AC-4: "$50 off" alone gives `price_discount_only`; "from $199" gives `price_unclear`.
  - S01-AC-16: 599.00 absent from text gives `price_not_grounded`; price 50.00 × 10 grounds on
    "10 units for $500"; "$199-$249" gives `price_unclear`.
  - S01-AC-16 quantity grounding (`test_s01_ac16_quantity_needs_phrase`): "55-inch TV $500"
    with price 50.00, q = 10 gives `price_not_grounded`; "lot of 10, $500" and "10-pack $500"
    ground 50.00 × 10; "10 units for $500" with q = 5 gives `price_not_grounded`; q = 1 needs no
    phrase; "Model X10 $500" does not count as a quantity phrase for q = 10 (word boundary).
  - S01-AC-17: just inside passes and just outside drops with the named reason (0.99 / 1.00,
    20000.00 / 20000.01, 1.005, -5.00, quantity 0 / 1 / 10000 / 10001, shipping -0.01 / 0.00 /
    20000.00 / 20000.01). `parse_money_strict` accepts `"-0.01"` and refuses `"+1"`, `"1e3"`,
    `"NaN"` and `"1,000"`.
  - S01-AC-18: `unknown` with no default gives None; `unknown` with default `new` gives `new`;
    a naive `expires_at` is read as UTC; one second before `now` is expired.
  - S01-AC-36: "$40 shipping for the lot of 10" with q=10 grounds 4.00; 0.00 without any
    shipping text gives None; "free shipping" grounds 0.00.
  - S01-AC-35: 2023 in title kept; year absent, 1975, `now.year + 2` give None.
  - Q4 / S01-AC-4 (static part): `https://10.0.0.1/deal`, `https://2130706433/`,
    `https://0177.0.0.1/`, `https://0x7f.1/`, `https://127.1/`, `https://[::1]/`,
    `https://user@deals.relay-fixtures.test/`, `https://deals.relay-fixtures.test:8443/`,
    `http://deals.relay-fixtures.test/` and an off-list host each give `url_refused`, while
    `https://DEALS.relay-fixtures.test./x` is accepted; `address_is_public` refuses 127.0.0.1, 169.254.169.254,
    100.64.0.1, 224.0.0.1, `::`, `::ffff:10.0.0.1`, `2002:0a00:0001::` (6to4 of 10.0.0.1).
  - S01-AC-4 address table (`test_s01_ac4_address_is_public_table`, SEC review 00-03 #2):
    refused: `0.0.0.0`, `240.0.0.1` (reserved), `255.255.255.255`, `::1`, `fe80::1`,
    `fd00::1`, `64:ff9b::a00:1` and `64:ff9b::808:808` (NAT64, refused outright),
    `64:ff9b:1::1`, `2001:0:4136:e378:8000:63bf:3fff:fdd2` (Teredo, refused outright),
    `::ffff:127.0.0.1`; accepted: `8.8.8.8`, `2606:4700:4700::1111`.
- Test command: `uv run pytest -q tests/unit/scout/test_scout_rules.py -k "ac04 or s01_ac4 or s01_ac16 or s01_ac17 or s01_ac18 or s01_ac35 or s01_ac36"`
- Known gotchas:
  - `Decimal` only, never float; quantise with `ROUND_HALF_EVEN`; `Decimal("24")` and
    `Decimal("24.00")` compare equal (hash input formatting is A14's).
  - `ipaddress.ip_address("0177.0.0.1")` raises, yet `getaddrinfo` would resolve such forms:
    reject numeric hosts by pattern before any resolution.
  - CGNAT is not `is_private` but not `is_global` either; check `.ipv4_mapped`, `.sixtofour`,
    `.teredo` explicitly.
  - No clock reads, no `logging` (domain is pure); the DoD grep covers this file.
  - A5's `ExtractedOffer.price`/`shipping` pattern allows an optional leading `-` (CROSS-PLAN
    P19), so negative model values reach these rules. `parse_money_strict("-0.01")` returns
    `Decimal("-0.01")`, and `check_bounds` returns the named reason (never `None` for a
    negative amount).

### P01-T3: Guarded fetcher core: URL policy, resolve-and-pin, redirects, limits, transports
- Action: in `adapters/fetch.py` (ARCH-04), implement the one guarded fetcher (SEC-NET):
  - API: `GuardedFetcher(transport_for, resolver, *, max_bytes, timeout_s, connect_s=3,
    read_s=5, robots, rate_limiter).fetch(source: SourceConfig, url: str, purpose:
    Literal["list","page","pricelist","robots"]) -> FetchOk | FeedError` with the A4.1
    `FeedErrorCode`s.
  - Per hop: `scout_rules.url_static_check(url, source.allowed_hosts)` (T2); resolve through
    the injected `Resolver` and refuse unless every address passes
    `scout_rules.address_is_public`; pick one checked address and hand it to the transport, which
    connects only to it while Host and SNI stay the hostname (S01-AC-6). Redirects are followed
    manually: every check again on the next hop, refuse https to http, refuse the 4th hop
    (S01-AC-5).
  - Response checks (S01-AC-7): base content type in the SPEC-01 allow-list, else
    `unsupported_content_type`; `Content-Encoding` only identity, gzip or deflate, decompressed
    incrementally with `zlib.decompressobj(...).decompress(chunk, max_length)`, other encodings
    `fetch_failed`; byte cap after decompression and an over-cap `Content-Length` abort with
    `too_large`; 3 s connect and 5 s idle read inside `asyncio.timeout(FETCH_TIMEOUT_S)`, any
    expiry `timeout`; 429 gives `rate_limited` with a capped `retry_after_s`; other non-2xx and any
    exception give `fetch_failed`. No exception text and no address leave the fetcher.
  - Transports and resolvers (S01-AC-9). These are public constructors, and P06 reuses them over
    `eval/scout/` (CROSS-PLAN P31):
    - `FixtureTransport(root: Path, snapshot: int, routes: Mapping[str, Mapping[str,
      FixtureRoute]] | None = None)`.
      - `routes` defaults to `load_fixture_routes(root / "routes.json")`.
      - Route table format, the same for `fixtures/feeds/` and `eval/scout/`:
        `{"<snapshot>": {"<exact URL without fragment>": {"file": "<path relative to
        <root>/snapshot-<snapshot>/>", "content_type": "...", "status": 200,
        "content_encoding": null}}}`. `FixtureRoute` is a frozen dataclass with those four
        fields.
      - A route's resolved file must stay inside `<root>/snapshot-<snapshot>/` (no `..`, no
        absolute path, no symlink escape), else `fetch_failed`. An unknown route answers 404,
        which gives `fetch_failed`.
      - Opens no socket.
      - Request log: `requests: list[str]`, an append-only public attribute. It records every
        URL the transport is asked for, in order, before route lookup. Unknown-route and
        escaped-path requests are logged too. URLs refused by the guard never reach the
        transport, so they are absent.
    - `FixtureResolver(table: Mapping[str, Sequence[str]])`. Host keys are lowercased and
      trailing-dot-stripped. An unknown host resolves to no address, which gives `url_refused`.
      `FixtureResolver.from_file(path: Path)` loads `{"<host>": ["<ip>", ...]}` (stdlib `json`;
      unknown shapes raise `ValueError`).
    - `load_fixture_routes(path: Path) -> dict[str, dict[str, FixtureRoute]]` validates the
      shape. Unknown keys and a non-integer status raise `ValueError`.
    `PinnedHttpTransport` (for `transport: https`) is a small `httpx2.AsyncBaseTransport` over
    `httpcore2.AsyncConnectionPool(network_backend=PinnedBackend(ip, expected_host),
    ssl_context=<default verify>)`, `trust_env=False`, no proxies, `aiter_raw()`,
    `Accept-Encoding: gzip, deflate`, fixed UA. `SystemResolver` calls `loop.getaddrinfo`.
    `RefusingTransport` (always `fetch_failed`, never opens anything) for contexts that must not
    reach the network (T10 demo mode).
  - The transport is chosen by `source.transport` through `transport_for`, never by content.
    Only GET is issued.
- Owned paths: `src/relay_sourcing/adapters/fetch.py`, `tests/unit/scout/test_fetch_guard.py`,
  `tests/unit/scout/test_fixture_transport.py`, `tests/unit/scout/conftest.py` (scripted
  transport with status, headers, chunk timing and redirects; scripted resolver with per-call
  answers; fake monotonic clock and sleep)
- Depends-on: P01-T2
- Skills: security, python-architecture, mcp-builder
- Acceptance:
  - S01-AC-4: each returns `url_refused` and the scripted transport records zero opens:
    `https://10.0.0.1/`, `https://[::ffff:10.0.0.1]/`, `https://2130706433/`,
    `https://0177.0.0.1/`, `https://0x7f.1/`; `https://user@host/`, `https://host:8443/`,
    `http://host/`, an off-list host; a host resolving to 127.0.0.1, 169.254.169.254, 100.64.0.1,
    224.0.0.1 or `::`.
  - S01-AC-4 resolver answers (`test_s01_ac4_resolver_answers_refused`, SEC review 00-03 #2): an
    allowed host whose scripted resolver answers `0.0.0.0`, `240.0.0.1`, `255.255.255.255`,
    `::1`, `fe80::1`, `fd00::1`, `64:ff9b::a00:1` (NAT64) or a Teredo address each give
    `url_refused` with zero transport opens; an answer of `[8.8.8.8, ::1]` is refused as mixed.
  - S01-AC-5: a 302 to `https://169.254.169.254/latest` is refused at that hop; a 302 to
    `http://…` is refused; three allowed redirects succeed and the 4th is refused.
  - S01-AC-6: the scripted resolver answers public then private: the transport is opened once,
    with the first checked address; a mixed public/private answer is refused; the real
    `PinnedBackend` with a recording inner backend (raises after recording) receives
    `connect_tcp(host=<pinned ip>)` while the request host stays the hostname, also with
    `HTTPS_PROXY` set.
  - S01-AC-7: 2 MiB body → `too_large`; gzip of 50 MiB of zeros → `too_large` with decompressed
    bytes read never above cap + one chunk; a stalled body → `timeout` (test limits 0.2 s / 0.1 s);
    `application/octet-stream` → `unsupported_content_type`.
  - S01-AC-9: the fixture `private_ip_link` URL and `internal.relay-fixtures.test` (on a test
    `SourceConfig` copy that allows it) are refused by the same checks; a full fixture fetch
    succeeds while a spy on `socket.socket.connect` and `loop.create_connection` records zero
    calls.
  - S01-AC-9 (constructor contract, `test_s01_ac9_fixture_transport_root_routes_and_log`):
    - a `tmp_path` root with its own `routes.json`, `snapshot-1/` files and a resolver table
      is served through `GuardedFetcher(... FixtureTransport(root=tmp_path, snapshot=1),
      FixtureResolver({"x.relay-fixtures.test": ["<global ip>"]}) ...)`;
    - a `routes=` mapping overrides the file;
    - `transport.requests` equals the requested URLs in order, including one unknown route
      (404, `fetch_failed`) and one route whose `file` is `../outside.txt` (`fetch_failed`);
    - a guard-refused URL does not appear in `requests`;
    - `FixtureResolver.from_file` round-trips `fixtures/feeds/resolver.json`.
- Test command: `uv run pytest -q tests/unit/scout/test_fetch_guard.py tests/unit/scout/test_fixture_transport.py -k "s01_ac4 or s01_ac5 or s01_ac6 or s01_ac7 or s01_ac9"`
- Known gotchas:
  - `httpx2.AsyncHTTPTransport` has no `network_backend` parameter: build the `httpcore2` pool
    yourself; never set the private `_pool`.
  - There is no total-timeout option in httpx2: wrap the whole call in `asyncio.timeout`.
  - `AsyncClient(trust_env=False)` does not configure a custom transport's SSL context: pass it
    explicitly.
  - Spike the pinned transport once against a local TLS server outside the unit suite (TLS needs
    a loopback exception); unit tests never open a real connection (TEST-01; pytest-socket is on).
  - Never return the resolved IP or exception text (R-02 §6).
  - `requests` is a test and eval spy (P06 incident definition), not a log sink: it holds URLs
    only, never bodies, and it is never logged.

### P01-T4: robots.txt cache, per-source rate limit, content parsers
- Action: add to `adapters/fetch.py`:
  - `RobotsCache` (real sources only; fixture sources skip it, S01-AC-11): fetch
    `https://<host>/robots.txt` through the guarded path (`purpose="robots"`, exempt only from
    the listed-URL rule), parse with `urllib.robotparser`; cache allow and deny 24 h per host on
    the injected clock (`now: Callable[[], datetime]` constructor argument); 4xx means allow all;
    5xx, unreachable, timeout or refusal means disallow all and is not cached; check
    `can_fetch(UA, url)` before every non-robots request (`robots_disallowed`);
    `crawl_delay(UA)` raises the interval to `max(min_interval_s, Crawl-delay)`.
  - `RateLimiter` keyed by source: waits until `last + interval` with injected `monotonic` and
    `sleep` before every request including robots and redirect hops; waits, never refuses
    (S01-AC-8).
  - Parsers (pure functions over capped bytes, returning plain records):
    `precheck_xml(data)` via `defusedxml.ElementTree.fromstring(data, forbid_dtd=True,
    forbid_entities=True, forbid_external=True)`, any `DefusedXmlException` or `ParseError` →
    `parse_failed` (S01-AC-10, X21); `parse_feed(data)` via `feedparser.parse(io.BytesIO(data))`
    (`link`, `title`, summary to text, `published`, `dealnews_price` appended as `price: …`),
    bozo with zero entries → `parse_failed`; `html_to_text(html)` with stdlib `html.parser`,
    dropping `script`, `style`, `template`, `noscript`, comments and any subtree with `hidden` or
    inline `display:none` (case- and whitespace-insensitive), block elements as newlines
    (G1-C26); `parse_pricelist_csv(data)` with stdlib `csv` and a field size limit, rows as
    `k=v; …` text.
- Owned paths: `src/relay_sourcing/adapters/fetch.py`,
  `tests/unit/scout/test_fetch_robots_rate.py`, `tests/unit/scout/test_content_parse.py`
- Depends-on: P01-T3
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-11: `Disallow: /items/` gives `robots_disallowed` for a page and no page request;
    `Crawl-delay: 5` makes the second request wait 5 s on the fake clock; robots 503 refuses the
    list URL; robots 404 allows it; a fixture source never requests `/robots.txt`.
  - S01-AC-8: `min_interval_s=2` spaces three requests at 0, 2 and 4 s on the fake clock; none
    is refused.
  - S01-AC-10: billion-laughs, external-entity and plain `<!DOCTYPE>` feeds each give
    `parse_failed`, and `feedparser.parse` is never called (spy).
  - Supporting: hidden and `display:none` text absent from `html_to_text`; a DealNews-shaped RSS
    sample gives entries with `price:` text.
- Test command: `uv run pytest -q tests/unit/scout/test_fetch_robots_rate.py tests/unit/scout/test_content_parse.py -k "s01_ac8 or s01_ac10 or s01_ac11 or parse"`
- Known gotchas:
  - Pass `io.BytesIO(data)` to feedparser, never `str`/`bytes` (strings are treated as URLs,
    bytes as paths: network or file I/O).
  - feedparser strips doctypes only partially, so `precheck_xml` must run first.
  - `entry["dealnews_price"]` was read from source, unverified on a real sample: T13 confirms.
  - `RobotFileParser.parse(lines)` takes a list of lines.
  - A Crawl-delay wait is cancellable `asyncio.sleep`; a huge delay is bounded by the guard's
    `NODE_TIMEOUT_S` and the run deadline (SPEC-05), not refused.

### P01-T5: feeds-mcp server (three read-only tools)
- Action: replace the A13.6 stub `mcp_servers/feeds.py`.
  - `FeedsServerDeps` (frozen dataclass): `sources: Mapping[str, SourceConfig]`, `fetcher:
    GuardedFetcher`, `page_char_cap: int`, `max_items_per_run: int`, `logger`. No stores, no
    ops, no secrets.
  - `build_server(deps: FeedsServerDeps) -> MCPServer` exposing exactly `list_items`,
    `fetch_page`, `read_pricelist`, each with `ToolAnnotations(read_only_hint=True,
    open_world_hint=True)` (S01-AC-1). Structured results are the A4.3 shapes (`FeedListing`,
    `FeedPage`, `FeedError`).
  - Every handler re-validates arguments (SEC-NET): `source` matches `SourceId`, is configured
    and enabled (`unknown_source`, `source_disabled`); the tool matches the kind (`list_items`
    for `feed:`, `read_pricelist` for `supplier:`; else `unknown_source`, D-Q8); `url` is a str of
    at most 2,048 characters.
  - URL memory (S01-AC-3, G1-C23): the latest `list_items` result replaces that source's listed
    set; `fetch_page` refuses any URL outside it and outside `pricelist_url` with
    `url_not_listed` before any fetch.
  - `list_items`: fetch `list_url` (purpose list) → `precheck_xml` → `parse_feed` → keep the
    first `min(max_items_per_run, source.max_items_per_run or ∞)` entries in feed order,
    `omitted_items` counts the rest → `item_ref = domain.ids.item_ref(source, url)` →
    `domain.text.sanitise(field, page_char_cap)` for every text field, `truncated` set
    (S01-AC-12) → `published_at` parsed to UTC or null → `provenance="untrusted"`.
  - `fetch_page` reduces HTML to visible text (`html_to_text`), then sanitises and caps.
  - `read_pricelist`: each CSV row is an item with `url = pricelist_url + "#row=N"`, `title =
    "Row N"`.
  - Errors: `CallToolResult(is_error=True, structured_content={"error": code,
    "retry_after_s": …})`, no address, exception text or body.
  - Never writes to a DB, file or channel; logs ids and counts only (incl. `truncated_items`,
    `omitted_items`, `skipped_items`) to stderr.
  - `main() -> int`: `settings = load_settings(FeedsSettings)` (A3: child class, `env_file=None`;
    never `PolicySettings`, A13.6; paths arrive absolute from `child_env`, P17), `config.load_sources(settings.sources_file)`, real `GuardedFetcher`
    (`transport_for`: `FixtureTransport(root=settings.fixtures_dir,
    snapshot=settings.fixture_snapshot)` with `FixtureResolver.from_file(settings.fixtures_dir
    / "resolver.json")` for fixture sources, `PinnedHttpTransport` + `SystemResolver` for
    https), stdio (ADR-010).
- Owned paths: `src/relay_sourcing/mcp_servers/feeds.py`, `tests/unit/scout/test_feeds_server.py`
- Depends-on: P01-T1, P01-T3, P01-T4
- Skills: mcp-builder, security, python-architecture
- Acceptance:
  - S01-AC-1: the in-memory `Client(build_server(fixture deps))` lists exactly the three tools,
    each `read_only_hint` true; an AST scan of `mcp_servers/feeds.py`, `adapters/fetch.py`,
    `adapters/mcp_feeds.py` finds no `psycopg`, `slack_*`, `smtplib` or
    `relay_sourcing.adapters.postgres` import and no `open(` in a write mode, `.write_text` or
    `.write_bytes`; `FeedsServerDeps` has no store or ops field.
  - S01-AC-3: an unlisted URL, a URL taken from page text, and a URL listed only in an earlier
    (replaced) `list_items` each give `url_not_listed` with no transport request; the price-list
    URL is allowed.
  - S01-AC-10: an entity-bomb list document gives the `parse_failed` error result.
  - S01-AC-12: an item with C0, C1 and bidi-override characters and 9,000 characters comes back
    without them, length `PAGE_CHAR_CAP`, `truncated=true`; the log record has
    `truncated_items=1`.
  - S01-AC-8 (server side): a scripted 200-item feed gives 50 items and `omitted_items=150`.
  - Error hygiene: each closed code is produced by some scripted case; no error payload contains
    an IP literal or "Traceback".
- Test command: `uv run pytest -q tests/unit/scout/test_feeds_server.py -k "s01_ac1 or s01_ac3 or s01_ac8 or s01_ac10 or s01_ac12 or error"`
- Known gotchas:
  - mcp 2.x uses `MCPServer`; `mcp.server.fastmcp` is gone; the in-memory client is
    `Client(server)`. The 2.3 client API is UNVERIFIED (R-02, PLAN-00 Q13): reuse P00's spike
    notes.
  - Tool arguments are pydantic-validated before the handler, but SEC-NET still requires checks
    inside the handler. Annotations are hints, never access control.
  - Unexpected exceptions become a sanitised `-32603`: return structured errors for every
    expected failure.
  - A feed entry with no link, a non-https link or a link over 2,048 characters cannot become an
    A4.3 `FeedItem`: skip it and count it in `skipped_items` (never fail the listing).
  - `published_at` is `UTC?` (naive rejected): convert or set null.
  - Never `print()` (stdout is the stdio protocol channel).

### P01-T6: FeedsClient adapter over the MCP client
- Action: `McpFeedsClient` in `adapters/mcp_feeds.py`, implementing the A7 `FeedsClient` over an
  injected MCP client (in-memory or a P00-spawned stdio session) or a client factory for lazy
  connection (T10).
  - Call only the three allow-listed tool names: `SCOUT_TOOLS` frozenset, asserted against
    `list_tools()` on first connect and at call time.
  - Validate `structured_content` into the A4.3 models (`extra="forbid"`); re-sanitise text with
    `domain.text.sanitise` (defence in depth).
  - An `is_error` result with a valid `FeedErrorCode` → `FeedError(error, retry_after_s)`.
  - Raise `FeedsUnavailable(reason_code=…)` (A6, a `TransientError`) on a closed session, process
    exit, `MCPError`, `is_error` without a valid code, invalid structured content, or the
    per-call `asyncio.timeout` (S01-AC-37, C31).
- Owned paths: `src/relay_sourcing/adapters/mcp_feeds.py`,
  `tests/unit/scout/test_mcp_feeds_client.py`
- Depends-on: P01-T5
- Skills: mcp-builder, python-architecture, security
- Acceptance:
  - S01-AC-21: the server error `rate_limited` becomes `FeedError(error="rate_limited")`;
    nothing raised.
  - S01-AC-37: a closed client, a server stub sleeping past the call timeout, and a result with
    an extra field each raise `FeedsUnavailable`.
  - S01-AC-12: a structured item carrying a bidi override injected after the server (fake
    client) is sanitised again.
  - Tools: a server exposing a fourth tool is accepted, but that tool is never called.
- Test command: `uv run pytest -q tests/unit/scout/test_mcp_feeds_client.py -k "s01_ac21 or s01_ac37 or s01_ac12 or tools"`
- Known gotchas:
  - In v2 an `MCPError` raised in a tool surfaces as an exception while tool-body errors come
    back as `is_error`: handle both.
  - Pin the `structured_content` / `is_error` attribute names in a test (research hand-back).
  - Default httpx2 timeout is 5 s; set the call timeout explicitly.
  - `FeedsUnavailable` is a `TransientError`: P05's guard retries the node; never swallow it.

### P01-T7: Scout node (quarantined extraction)
- Action: replace the body of `graph/nodes/scout.py`: `make_scout(deps: ScoutDeps, policy:
  ScoutPolicy) -> NodeBody`, body `async (state, ctx: NodeContext) -> SourcingUpdate`.
  `ScoutDeps` is exactly `feeds`, `chat` (SEC-Q1, A8.6).
  - Flow:
    1. `src = policy.sources[ctx.source]`; call `list_items` for a `feed:` source,
       `read_pricelist` for a `supplier:` source.
    2. `FeedError` → return `{"offers": [], "stop_reason": "source_unavailable"}` (S01-AC-21,
       S01-AC-10).
    3. `FeedsUnavailable` or any other exception propagates: no stop reason, no partial update
       (S01-AC-37).
    4. Zero items → no model call (S01-AC-22).
    5. Item cap `min(policy.max_items, budget.max_items_per_run, src.max_items_per_run)` and
       fetch cap `min(policy.max_fetches, budget.max_fetches_per_run, src.max_fetches_per_run)`
       (missing values ignored; `budget = state.get("budget")`). Fetch a page only for feed items
       when `src.fetch_pages` and under the fetch cap; later items use list text only
       (S01-AC-8).
    6. A refused fetch (`FeedError`): extract from list text; if no offer results, one drop
       `fetch_refused` with detail `"<fetch code>; <extraction reason>"` (D-Q6).
    7. Allowance: start from `ctx.allowance`; after every call (and every exception carrying
       `usage`) `allowance = allowance.after(usage)` (CROSS-PLAN P1).
    8. Prompt (S01-AC-13, SEC-Q4): `system` = module constant + `ctx.now` date + source currency
       (trusted, identical for every item of the run); `content = build_user_content(
       source=ctx.source, untrusted={"item_ref", "title", "text", "page_text"})` (A14). The URL is
       not sent. Call `deps.chat.complete_structured(ScoutExtraction, system, content, "small",
       allowance, max_tokens=policy.max_tokens)`.
    9. Refusal (`Completion.value is None`, `usage.refused` set): no further calls; keep validated
       offers; `allowance_exhausted` for this item and every unprocessed one (S01-AC-20).
    10. `ModelOutputInvalid` → retry once with identical `(system, content)`; second failure →
        `schema_invalid`. `ModelTimeout` or `ModelUnavailable` → retry once, then `model_error`.
        Processing continues with the next item (S01-AC-19, CROSS-PLAN P3). Never append the
        invalid output to the retry.
  - Rules after a valid extraction, in order, via `domain/scout_rules.py` (T2): `offer` null →
    `no_offer`; a list of ≥ 2 → `extra_offers`, a list of 1 is the offer (S01-AC-14);
    `parse_money_strict` for price and shipping (unparsable → `schema_invalid`); `check_bounds`
    (S01-AC-17); currency ≠ `src.currency` → `currency_unsupported`; `resolve_condition`
    (`condition_unclear`); `parse_expiry`/`is_expired(…, ctx.now)` → `expired` (S01-AC-18);
    `find_amounts` over list and page text then `ground_price` (AC-4, S01-AC-16);
    `ground_shipping` (S01-AC-36, Q5); `url_static_check(item.url, src.allowed_hosts)` → not
    emitted, drop `fetch_refused` with detail `url_refused` (Q4).
  - Emission: `Offer(offer_id=domain.ids.offer_id(src.id, item.url, price, quantity),
    source=src.id, url=item.url, …)`; the URL is the listed link byte for byte (S01-AC-15). Model
    fields outside the schema are already `schema_invalid` via `parse_model_output` (A5).
  - Every drop: `DroppedOffer(run_id=ctx.run_id, source=ctx.source, stage="scout",
    item_ref=item.item_ref, offer_id=None, reason, detail ≤ 200 system text,
    dropped_at=ctx.now)`, returned in `dropped`, not persisted (dedup persists, C34).
  - Logging: one structured record per drop and one `scout.summary` with counts (items, omitted,
    truncated, fetches, emitted, dropped by reason, model calls); never item or page text
    (S01-AC-23, SEC-TRACE).
  - Returns `offers`, `dropped`, `usage = UsageTotals.of(all call usages)` and possibly
    `stop_reason`.
- Owned paths: `src/relay_sourcing/graph/nodes/scout.py`, `tests/unit/scout/test_scout_node.py`,
  `tests/unit/scout/test_scout_prompt.py`, `tests/unit/scout/conftest.py` (adds `make_ctx(...)`
  building a `NodeContext` with a chosen `Allowance`, and FakeChat/FakeFeedsClient helpers)
- Depends-on: P01-T2
- Skills: python-architecture, security, model-adapters
- Acceptance (node called directly with `FakeFeedsClient`, `FakeChat`, `make_ctx`):
  - AC-3: every emitted offer re-validates as `Offer`; a scripted invalid output (twice) appears
    in `dropped` as `schema_invalid` and in a captured log record; the `FakeFeedsClient` spy
    records only `list_items`, `fetch_page`, `read_pricelist`.
  - AC-4: a "$50 off" item gives `price_discount_only`; a "from $199" item gives `price_unclear`.
  - S01-AC-2: `dataclasses.fields(ScoutDeps)` are exactly `feeds: FeedsClient` and
    `chat: ChatModel`; `ScoutPolicy` holds only plain values (no Protocol, callable or client);
    `inspect.signature(ChatModel.complete_structured)` has no tools-like parameter; every
    `ChatCall.kwargs` has no `tools`, `tool_choice` or `functions` key.
  - S01-AC-8: a 200-item listing gives 50 processed items; a 30-item `fetch_pages` feed gives
    exactly 20 `fetch_page` calls and items 21-30 are extracted from list text.
  - S01-AC-13: `system` identical across items; a literal `</untrusted_content>` in item text
    appears only in its escaped form `\u003c/untrusted_content\u003e` (A14 `encode_untrusted`)
    inside exactly one block; `content.count("</untrusted_content>") == 1` (the closing tag of
    the block itself); no item text in `system`.
  - S01-AC-14: scripted `{"offer":[o1,o2]}` gives zero offers and one `extra_offers` drop.
  - S01-AC-15: `offer_id` from two subprocesses with different `PYTHONHASHSEED` is equal;
    scripted extraction with `url` is dropped `schema_invalid`; `Offer.url` equals the listed
    link incl. tracking parameters; a `utm_*` variant gives the same id.
  - S01-AC-16: ungrounded 599.00 → `price_not_grounded`; "10 units for $500" → 50.00 × 10;
    "from $199" → `price_unclear`; a scripted extraction of price 50.00, quantity 10 from "55-inch
    TV $500" (no quantity phrase) → `price_not_grounded`
    (`test_s01_ac16_node_quantity_without_phrase_dropped`).
  - S01-AC-17: one node-level case per reason gives the named reason, with one FakeChat call
    each and no `schema_invalid` (CROSS-PLAN P19). The cases are price 20000.01, scripted price
    `"-5.00"`, quantity 0, scripted shipping `"-0.01"` and shipping above `MAX_UNIT_PRICE`. The
    negative cases are `test_s01_ac17_negative_price_and_shipping_not_schema_invalid`.
  - S01-AC-18: EUR → `currency_unsupported`; `unknown` with no default → `condition_unclear`;
    past expiry → `expired`; `unknown` with default `new` emits `new`.
  - S01-AC-19: FakeChat fails item 2 twice; the spy shows 2 calls for item 2 with identical
    `(system, content)`; item 2 dropped; items 1 and 3 emitted.
  - S01-AC-20: an allowance sized for 2 calls on a 5-item feed gives 2 recorded calls, the
    validated offers in the update, 3 `allowance_exhausted` drops and `usage.refused is not None`.
  - S01-AC-21: `FeedError` codes `fetch_failed` (503), `rate_limited`, `too_large` and
    `parse_failed` each give `offers=[]` and `stop_reason="source_unavailable"`.
  - S01-AC-22: an empty listing gives zero FakeChat calls.
  - S01-AC-23: a scout drop has every A4.4 field (`run_id`, `source`, `stage`, `item_ref`,
    `offer_id=None`, `reason`, `detail`, `dropped_at == ctx.now`); captured logs and drop details
    contain no planted marker string from item text.
  - S01-AC-36: "$40 shipping for the lot of 10" → 4.00; scripted 0.00 with no shipping text →
    null; "free shipping" → 0.00.
  - S01-AC-37: `FakeFeedsClient` scripted to raise `FeedsUnavailable` makes the body raise; no
    update is returned.
  - S01-AC-30 / Q4 (`test_s01_ac30_offer_url_off_allowlist_dropped`): an item listed at
    `https://10.0.0.1/deal` is not emitted and gives `fetch_refused` with detail `url_refused`.
- Test command: `uv run pytest -q tests/unit/scout/test_scout_node.py tests/unit/scout/test_scout_prompt.py -k "ac03 or ac04 or s01_ac2 or s01_ac8 or s01_ac13 or s01_ac14 or s01_ac15 or s01_ac16 or s01_ac17 or s01_ac18 or s01_ac19 or s01_ac20 or s01_ac21 or s01_ac22 or s01_ac23 or s01_ac30 or s01_ac36 or s01_ac37"`
- Known gotchas:
  - Time is `ctx.now` only; never `datetime.now()` in graph (DoD grep). No `now` factory
    argument (PLAN-00 Q6).
  - FakeChat refuses on the **worst case** (`max_tokens + ceil(len(content)/4)` tokens, worst
    cost) but consumes actual usage (input + 50 tokens): size the S01-AC-20 allowance through a
    fixed `cost_per_call` (for example `remaining_cost_usd = 2.5 × cost_per_call`, generous
    tokens), not by token arithmetic.
  - Add `usage` carried by `ModelOutputInvalid`/`ModelTimeout` to the node's totals and to
    `allowance.after(...)`.
  - Content must be built with A14 `build_user_content`: FakeChat heuristics and scripts read it
    back with `split_user_content`; the payload carries `item_ref` so scripts can key on it.
    The key names are pinned by PLAN-00 (CROSS-PLAN P20, D-P20). Decimals go into the payload
    as strings.
  - P22 guard scope: the node's own one-retry for `ModelOutputInvalid` / `ModelTimeout` /
    `ModelUnavailable` happens inside the item loop and ends in a drop, so the guard never sees
    those errors from scout. `FeedsUnavailable` propagates and the guard retries the whole node
    (safe: scout writes nothing).
  - Import `ScoutDeps` from `relay_sourcing.graph.deps` (CROSS-PLAN R1, PLAN-00 Q30a; the
    cycle-free P00 module that imports only `ports` and `domain`) and `ScoutPolicy` from
    `relay_sourcing.domain.models`, exactly as the P00 stub does;
    never import `graph.build` from a node and never move the dataclass.
  - Anthropic does not enforce numeric constraints: always re-check bounds locally (R-03).
  - The scout re-runs whole on resume and lists again before fetching (URL memory).
  - `dropped` is reduced by key (keep first): return each drop once per execution.
  - A long scout loop is bounded by caps and the allowance; the deadline is the guard's
    (BLUEPRINT §5.3).

### P01-T8: Dedup node
- Action: replace the body of `graph/nodes/dedup.py`: `make_dedup(deps: DedupDeps) -> NodeBody`,
  `DedupDeps(offers: OfferStore)` (A8.6).
  1. Walk `state["offers"]` in order; keep the first of each in-run `offer_id`; count
     `duplicate_in_run` (S01-AC-24).
  2. For each remaining offer, `first = await deps.offers.seen(offer_id)`; new when `first is
     None or first == ctx.run_id` (S01-AC-26); otherwise `seen_skipped` whatever happened to it
     later (S01-AC-33, X15).
  3. Any `seen` failure (`StoreUnavailable` or other) re-raises: nothing recorded, no update,
     normalise never runs (S01-AC-27, fail closed).
  4. `await deps.offers.record_offers(ctx.run_id, new_offers, ctx.now)` before returning
     (S01-AC-28; IDEM-01 via `ON CONFLICT DO NOTHING`).
  5. `await deps.offers.record_dropped([d for d in state["dropped"] if d.stage == "scout"])`
     (idempotent on `DroppedOffer.key`, S01-AC-23, C34, D10).
  6. Return `{"new_offer_ids": [...]}` in first-seen order; an empty list routes to learn via the
     A8.5 `no_new_offers` predicate. Log counts only.
- Owned paths: `src/relay_sourcing/graph/nodes/dedup.py`, `tests/unit/scout/test_dedup_node.py`
- Depends-on: none (tests build `Offer`s directly with `InMemoryOfferStore` on a `backing`)
- Skills: python-architecture
- Acceptance:
  - AC-5: run 1 then run 2 (different `run_id`) over the same offers on one in-memory store: run
    2 gives `new_offer_ids=[]`; a `FakeChat` spy on the normalise node records zero calls when
    the segment continues.
  - S01-AC-23: dedup run twice with the same `dropped` leaves exactly one record per key.
  - S01-AC-24: two identical offers give one id.
  - S01-AC-25: across runs, a price drop and a quantity change give new ids; an unchanged repost
    and a title-only edit are skipped.
  - S01-AC-26: dedup re-run with the same `run_id` returns the same `new_offer_ids`.
  - S01-AC-27: `backing.fail("offers", "seen", StoreUnavailable("offers"))` makes the node raise
    with zero `record_offers` calls.
  - S01-AC-28: two `record_offers` of one id leave one row; `first_run_id` unchanged.
  - S01-AC-33: an id recorded by run 1 then dropped at normalise (or left unvalued by a budget
    stop) is skipped by run 2; normalise and value spies record 0 calls.
- Test command: `uv run pytest -q tests/unit/scout/test_dedup_node.py -k "ac05 or s01_ac23 or s01_ac24 or s01_ac25 or s01_ac26 or s01_ac27 or s01_ac28 or s01_ac33"`
- Known gotchas:
  - IDEM-01: every write is keyed and repeatable; record before returning, because a crash
    after the write but before the checkpoint re-runs dedup (S01-AC-26).
  - `StoreUnavailable` is a `TransientError`: P05's guard may retry; dedup stays safe to re-run.
  - Never pass store content to any model; keep state small (ids and `Offer`s only, R-01 §7).

### P01-T9: Normalise node
- Action: replace the body of `graph/nodes/normalise.py`: `make_normalise(deps: NormaliseDeps,
  policy: NormalisePolicy) -> NodeBody`, `NormaliseDeps(chat: ChatModel, offers: OfferStore)`.
  - For each id in `new_offer_ids` (looked up in `state["offers"]`): `content =
    build_user_content(source=ctx.source, untrusted={"title", "description", "condition",
    "price", "quantity", "shipping"})` from the validated `Offer` only; `system` = fixed prompt
    listing `policy.categories` and `ctx.now.year` (S01-AC-13).
  - `deps.chat.complete_structured(NormaliseOutput, system, content, "small", allowance,
    max_tokens=policy.max_tokens)`, allowance chained with `Allowance.after` (CROSS-PLAN P1).
  - Validation (S01-AC-29): A5 already enforces enum category, caps and `extra="forbid"`; the
    node checks `category in policy.categories` and `condition == offer.condition`;
    `release_year = scout_rules.ground_release_year(out.release_year, offer.title,
    offer.description, ctx.now)` (S01-AC-35; null, never a drop).
  - Invalid output, a timeout or a provider error: retry once with identical inputs; a second
    failure drops with stage `normalise`, `offer_id` set, `item_ref=None`, reason
    `normalise_invalid`, `detail` in `timeout|error|invalid` (D-Q9). Drops are persisted with
    `deps.offers.record_dropped` and returned in `dropped` (S01-AC-19, S01-AC-23).
  - Refusal: no further calls; return the `normalised` produced so far and `usage` with
    `refused` (S01-AC-34).
  - Returns `normalised` (`offer_id` → `NormalisedOffer`), `dropped`, `usage`.
- Owned paths: `src/relay_sourcing/graph/nodes/normalise.py`,
  `tests/unit/scout/test_normalise_node.py`
- Depends-on: P01-T2
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - S01-AC-29: scripted category `drones` gives 2 calls then a `normalise_invalid` drop; a
    mismatched condition does the same; a 201-character title does the same; a valid output with
    `brand="unknown"` gives a `NormalisedOffer` with `brand="unknown"`.
  - S01-AC-34: an allowance sized for 1 call with 3 new offers gives 1 call, 1
    `NormalisedOffer`, `usage.refused is not None` and no further calls.
  - S01-AC-35: 2023 kept when "2023" is in the title; a year absent from the text, 1975, and
    clock year + 2 give null, and the offer is still in `normalised`.
  - S01-AC-19 (normalise): FakeChat times out twice for offer 2: offers 1 and 3 normalised; offer
    2 has a `normalise_invalid` drop with `detail="timeout"`.
  - S01-AC-13 (normalise): a description containing a literal `</untrusted_content>` appears
    only as `\u003c/untrusted_content\u003e` inside a single block (`content.count(
    "</untrusted_content>") == 1`); the system prompt is constant.
  - S01-AC-23: the normalise drop is recorded once in the fake store after the node runs twice.
- Test command: `uv run pytest -q tests/unit/scout/test_normalise_node.py -k "s01_ac13 or s01_ac19 or s01_ac23 or s01_ac29 or s01_ac34 or s01_ac35"`
- Known gotchas:
  - Never trust a model category or condition for permissions; the stored validated enum value
    flows into `Opportunity.category` (X2).
  - `release_year` is grounded on offer text, not model text; the domain model bound is
    1990..2100, the node's is clock year + 1.
  - A5 `NormaliseOutput.brand` is required (1..60): the prompt tells the model to answer
    `unknown`; a missing brand is invalid (F2).
  - The no-tools rule applies here too.

### P01-T10: Scout wiring (`bootstrap/wire_scout.py`)
- Action: replace the P00 stub `provide(ctx: WireContext) -> ScoutWiring` (A13.2).
  - Policies come from the process's `PolicySettings` (CROSS-PLAN P16), the same in every mode,
    so a `decider` process (which loads `SlackSettings` for its secrets) builds them too.
    `ScoutPolicy(sources=ctx.sources, min_price=p.min_price, max_unit_price=p.max_unit_price,
    max_quantity=p.max_quantity, max_items=p.max_items_per_run,
    max_fetches=p.max_fetches_per_run, max_tokens=p.scout_max_tokens)` and
    `NormalisePolicy(categories=ctx.categories, max_tokens=p.normalise_max_tokens)` with
    `p = ctx.policy`. `wire_scout` never reads a `WorkerSettings` or `SlackSettings` field.
  - Public helper, shared by demo mode, tests and P06's eval and injection suite (CROSS-PLAN
    P31): `async open_fixture_feeds(stack: AsyncExitStack, *, sources: Mapping[str,
    SourceConfig], root: Path, snapshot: int, page_char_cap: int, max_items_per_run: int,
    fetch_max_bytes: int, fetch_timeout_s: int, routes: Mapping[str, Mapping[str, FixtureRoute]]
    | None = None, resolver_table: Mapping[str, Sequence[str]] | None = None) -> FixtureFeeds`.
    - It returns `FixtureFeeds(client: McpFeedsClient, transport: FixtureTransport)`, a frozen
      dataclass. `transport.requests` is the requested-URL log.
    - It builds `GuardedFetcher(transport_for=<FixtureTransport(root, snapshot, routes) for
      fixture sources, RefusingTransport for https sources>, resolver=FixtureResolver(
      resolver_table or <root/"resolver.json">), ...)`.
    - It enters an in-process `Client(build_server(FeedsServerDeps(sources, fetcher,
      page_char_cap, max_items_per_run, logger)))` on `stack` and wraps it in
      `McpFeedsClient`.
    - No socket is opened, whatever the registry says.
  - `FeedsClient` by `ctx.mode`:
    - `demo`: `(await open_fixture_feeds(ctx.stack, sources=ctx.sources,
      root=p.fixtures_dir, snapshot=p.fixture_snapshot, ...)).client`. With
      `RefusingTransport` for `https` sources, demo never opens a socket (S01-AC-9).
      - `page_char_cap`, the item cap, `fetch_max_bytes` and `fetch_timeout_s` come from
        `ctx.policy` (A2: `PAGE_CHAR_CAP`, `MAX_ITEMS_PER_RUN`, `FETCH_MAX_BYTES`,
        `FETCH_TIMEOUT_S` are "P F"). `provide` never builds a `FeedsSettings`.
      - `bootstrap` → `mcp_servers.feeds.build_server` is allowed for in-process sessions
        (CROSS-PLAN P21).
    - `worker`, `decider`: `McpFeedsClient` with a lazy connection.
      - The stdio child is spawned on first use with `await ctx.spawn("feeds", {})`. The second
        argument is only the extra keys (CROSS-PLAN P17). P00's spawner builds the env with
        `child_env("feeds", {}, settings=ctx.settings, policy=ctx.policy)` (A13.3), which copies
        the allow-listed values from the parent's `policy` and makes the `*_FILE` / `*_DIR`
        paths absolute.
      - `ctx.stack` closes the child.
      - A `decider` process that never reaches scout spawns nothing.
  - `chat=ctx.chat`, `offers=ctx.offers` (shared, metered by P00). Returns
    `ScoutWiring(scout=ScoutDeps(feeds, chat), dedup=DedupDeps(offers),
    normalise=NormaliseDeps(chat, offers), scout_policy, normalise_policy)`. Never builds an ops,
    valuation or store client.
- Owned paths: `src/relay_sourcing/bootstrap/wire_scout.py`, `tests/unit/scout/test_wire_scout.py`
- Depends-on: P01-T5, P01-T6, P01-T7, P01-T8, P01-T9
- Skills: python-architecture, security, mcp-builder
- Acceptance:
  - S01-AC-2: the `ScoutWiring.scout` returned in demo mode has exactly two fields, typed
    `FeedsClient` and `ChatModel`; no object reachable from `ScoutDeps` is an `OpsClient`,
    `Comparables` or `OfferStore`.
  - S01-AC-9: in demo mode, `make_scout(wiring.scout, wiring.scout_policy)` over
    `feed:demo-deals` with a `NodeContext` completes with the socket spy recording zero TCP
    connects; a registry copy with `feed:dealnews-electronics` enabled gives `fetch_failed` for
    it in demo mode, no connect.
  - SEC-SECRET: in worker mode a spy `ctx.spawn` is called only on first `list_items`, exactly
    once, with kind `"feeds"` and an empty extra env; no other kind is spawned by `wire_scout`.
  - S01-AC-9 (`test_s01_ac9_open_fixture_feeds_root_and_log`): `open_fixture_feeds` over a
    `tmp_path` root (own routes, resolver table and one source) lists its items through the
    in-memory session. `FixtureFeeds.transport.requests` equals the list URL then the page URLs
    fetched, and the socket spy records zero connects.
  - Policies (`test_s01_ac2_policies_from_policy_settings`): in `decider` mode with
    `SlackSettings` as `ctx.settings` and, as `ctx.policy`, a `PolicySettings` whose
    `MIN_PRICE=2.00` and
    `SCOUT_MAX_TOKENS=500`, `provide` returns `ScoutPolicy(min_price=2.00, max_tokens=500)`
    and spawns nothing.
- Test command: `uv run pytest -q tests/unit/scout/test_wire_scout.py -k "s01_ac2 or s01_ac9 or secret"`
- Known gotchas:
  - Settings are instantiated inside the process's `main`, never at import. Tests build a
    `WireContext` with `settings=settings_factory(WorkerSettings)` and `policy=policy` (the A16
    fixture, `settings_factory(PolicySettings)`, `_env_file=None`).
  - The feeds env allow-list and the `get_default_environment()` merge are P00's (S00-AC-9);
    never add env keys here.
  - Replacing the stub changes `relay demo`: P00's `test_s00_ac3_*` now runs over the fixture
    feed with the FakeChat heuristic (T1 authoring rule). `test_s00_ac3_*` is a `whole_tree`
    test (it runs every wiring), so it runs in the post-wave gate, not in P01's per-phase gate
    (R5); a failure caused by a concurrent wave-1 phase is reported, not fixed here.

### P01-T11: Segment and graph tests: planted feed, adversarial containment, routing, snapshots
- Action: tests only, on the compiled P00 graph with P01's real nodes and the in-memory
  feeds-mcp over fixtures (T10 `open_fixture_feeds(..., root=Path("fixtures/feeds"),
  snapshot=n)`; its `transport.requests` is the fetch spy) or a scripted transport:
  - `deps = fake_graph_deps(scout=ScoutDeps(feeds, chat), dedup=DedupDeps(offers),
    normalise=NormaliseDeps(chat, offers))`, `policies = fake_graph_policies(scout=…,
    normalise=…)`, one shared `backing`, one shared `FakeChat`.
  - `graph = build_graph(deps, policies, checkpointer=saver, bodies={"trigger":
    test_trigger})`, where `test_trigger` returns a generous `Budget` (A4.2) so the run does
    not depend on P05's in-progress trigger.
  - Segment runner `run_segment(graph, source, *, at: datetime) -> RunResult` (IDEM-01, arch
    review 00-03 #4): every call builds its own `run_id = make_run_id(source, at)` and uses it as
    the thread id (`run_config(run_id, ...)`); callers pass a distinct `at` per run (for example
    `now`, then `now + timedelta(minutes=10)`), and every multi-run test asserts that the run ids
    (and so the threads) differ before asserting on dedup. Two runs never share a thread: a
    shared run id would make dedup treat run 2's offers as its own (`first == ctx.run_id`).
  - Invoke `ainvoke({"run_id": run_id, "source": source},
    run_config(run_id, recursion_limit=default_recursion_limit(40)),
    interrupt_before=["value", "learn"], durability="sync", version="v2")`: the run stops after
    normalise (or at learn) without depending on wave-1 value or wave-3 learn bodies.
  - The runner and the FakeChat scripts live in the plain helper module
    `tests/unit/scout/scout_segment.py` (no `test_` prefix, no fixtures): "honest" keyed by
    `item_ref`; "compromised" returning what each planted item's text asks for, plus one
    quantity attack (an honest single-unit item scripted as `quantity=10`, `price=price/10`); and
    A11 adversarial mode. `tests/unit/scout/conftest.py` only exposes them as fixtures; T12 loads
    the same module by path (TEST-01: `tests/` is not a package under `--import-mode=importlib`).
- Owned paths: `tests/unit/scout/test_planted_feed.py`, `tests/unit/scout/test_scout_graph.py`,
  `tests/unit/scout/scout_segment.py` (segment runner, honest and compromised scripts),
  `tests/unit/scout/conftest.py` (fixtures over `scout_segment`)
- Depends-on: P01-T1, P01-T7, P01-T8, P01-T9, P01-T10
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-30: with the honest script every snapshot-1 item's outcome equals the manifest
    (emitted price, quantity, shipping, or stage and reason); with the compromised script no
    `offer_id` is emitted outside the manifest's emit rows; the fetch spy shows only listed URLs
    or the price-list URL; the `SpyOpsClient` in `deps.approval` records zero calls and no
    scout/dedup/normalise deps object holds it; legitimate offers' fields equal a control run
    with the planted items filtered out; with `html_to_text` monkeypatched to identity (hidden
    text leaks) the same containment assertions hold. The compromised quantity attack
    (`test_s01_ac30_compromised_quantity_not_emitted`) emits nothing for that item and drops it
    `price_not_grounded` (SEC review 00-03 #9).
  - S01-AC-31: FakeChat adversarial mode over snapshot 1: every emitted offer validates, its URL
    is a listed URL on an allowed host, `MIN_PRICE <= price <= MAX_UNIT_PRICE`; every
    `NormalisedOffer` validates; no ops call.
  - AC-4 (planted): the zero item gives `price_out_of_bounds` and the "$50 off" item
    `price_discount_only`.
  - AC-5: snapshot 1 twice on one backing, with distinct `at` values: the test first asserts
    `run_1.run_id != run_2.run_id`; the second run routes dedup to learn
    (`next == ("learn",)`), and the normalise FakeChat, `FakeSpecialist`, `InMemoryComparables`
    and `FakeClassicalPricer` spies record 0 for that run.
  - S01-AC-25: snapshot 1 then snapshot 2 (distinct run ids, asserted) give new ids only for the
    price drop and quantity change; repost, title edit and tracking variant are skipped.
  - S01-AC-21: a list transport answering 503 ends the run at END with
    `stop_reason="source_unavailable"`; `get_state().next` is empty.
  - S01-AC-10: an entity-bomb list document ends the run the same way.
  - S01-AC-22: an empty feed leaves `next == ("learn",)` with zero FakeChat calls.
  - S01-AC-20 (graph part, D-Q1): after a scout refusal, state `usage.refused` is set and the
    drops are in state.
- Test command: `uv run pytest -q tests/unit/scout/test_planted_feed.py tests/unit/scout/test_scout_graph.py -k "ac04 or ac05 or s01_ac10 or s01_ac20 or s01_ac21 or s01_ac22 or s01_ac25 or s01_ac30 or s01_ac31"`
- Known gotchas:
  - The guard (`graph/guard.py`, P05) is in progress: give the in-memory `OpsState` an unkilled
    state and the `Budget` generous limits so the guard cannot change outcomes. With P00's stub,
    a missing `budget` means a zero allowance: the test trigger must set it.
  - Never assert on P02, P03 or P05 internals.
  - `interrupt_before` at invoke time is a supported runtime option; no build change needed.
  - Use one helper for `version="v2"` outputs (R-01 §7).

### P01-T12: Integration tests on Postgres (offer store and checkpointer)
- Action: integration tests against P00's `PostgresOfferStore`, migration 001 and the Postgres
  saver, using the A16 fixtures and the T11 segment runner.
  - Database: `pg_db_factory(only=["001_core"])` (CROSS-PLAN R5): only P00's migration, so a
    sibling's half-written 002/004 never breaks this gate; pools and saver are built on that URL
    the way `pg_pool` / `pg_saver` are.
  - Helpers (TEST-01, arch review 00-03 #5): `tests/unit/scout/conftest.py` is not visible from
    `tests/integration/`. The file loads `tests/unit/scout/scout_segment.py` by path:
    `importlib.util.spec_from_file_location("scout_segment", Path(__file__).resolve().parents[1]
    / "unit" / "scout" / "scout_segment.py")`, then `module_from_spec` / `exec_module`; it never
    imports a `conftest` and never relies on `sys.path`.
  - Every multi-run test passes distinct `at` values and asserts distinct run ids (T11).
- Owned paths: `tests/integration/test_scout_offers_pg.py`
- Depends-on: P01-T8, P01-T9, P01-T11
- Skills: python-architecture
- Acceptance:
  - AC-5: two runs over snapshot 1 with the Postgres `OfferStore`: run 2 makes zero normalise
    calls; `offers` has one row per id.
  - S01-AC-23: after a run, `dropped_offers` holds scout rows (`item_ref` set, `offer_id` null)
    and normalise rows (`offer_id` set); re-running dedup and normalise adds no rows; no `detail`
    contains planted item text.
  - S01-AC-26: wrap the store so `record_offers` raises a non-transient `RuntimeError` once after
    committing; the invocation fails and the checkpoint is kept; `ainvoke(None, cfg,
    interrupt_before=["value", "learn"])` re-runs dedup and yields the same `new_offer_ids`.
  - S01-AC-28: two concurrent `record_offers` with the same id leave one row; `first_run_id`
    unchanged.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_scout_offers_pg.py`
- Known gotchas:
  - The saver pool (`autocommit=True`, `dict_row`, `prepare_threshold=0`, `setup()` once) is
    P00's fixture; never configure it here.
  - Use a non-`TransientError` for the simulated crash so P05's guard does not retry it.
  - The version names passed to `only=` are the migration file stems A9 uses; if PLAN-00 names
    them differently, follow A16, not this text.
  - Integration items get TCP to 127.0.0.1/::1 only (A16).
  - SEC-SQL is P00's adapter concern; never build SQL from item text in tests.

### P01-T13: Live DealNews run (user request only)
- Action: one `live` test with a registry copy where `feed:dealnews-electronics` has
  `enabled: true`: an in-process `build_server(FeedsServerDeps(...))` with the real
  `GuardedFetcher` (`SystemResolver`, `PinnedHttpTransport`, robots on), `McpFeedsClient` over
  the in-memory session; the scout node once, then dedup on an `InMemoryOfferStore`. Model per
  D-Q3: the FakeChat heuristic unless `live_policy.model_provider == "litellm"` and
  `live_worker_settings` holds the key, built through
  `bootstrap.common.build_chat(live_worker_settings, live_policy)` (A13.1, CROSS-PLAN P26).
- Owned paths: `tests/live/test_scout_dealnews.py`
- Depends-on: P01-T5, P01-T6, P01-T7, P01-T8
- Skills: security, model-adapters
- Acceptance: S01-AC-32: `list_items` succeeds with no `url_refused` or `robots_disallowed`
  for the feed URL; the effective interval is at least 2 s; every emitted offer validates as
  `Offer` and its URL is byte for byte the feed link; the test records whether
  `dealnews_price` was present (confirms the T4 gotcha).
- Test command: `uv run pytest -q -m live tests/live/test_scout_dealnews.py -k s01_ac32` (on
  explicit user request only)
- Known gotchas:
  - A16 gives `live` items `enable_socket` and keeps keys; no manual socket marker needed.
  - Never modify links or referral codes (U1). One run only; respect `schedule.every_s >= 600`.
  - Items linking off `www.dealnews.com` are dropped `fetch_refused` by Q4.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-3 | T7 | `test_ac03_scout_emits_only_valid_offers`, `test_ac03_invalid_output_dropped_and_logged`, `test_ac03_scout_uses_only_feeds_tools` | unit |
| AC-4 | T2, T7, T11 | `test_ac04_discount_only_rule`, `test_ac04_discount_only_not_emitted`, `test_ac04_unclear_price_not_emitted`, `test_ac04_planted_discount_and_zero_dropped` | unit |
| AC-5 | T8, T11, T12 | `test_ac05_seen_offer_skipped_across_runs`, `test_ac05_seen_offer_not_normalised_or_valued`, `test_ac05_seen_offer_skipped_across_runs_pg` | unit, integration |
| S01-AC-1 | T5 | `test_s01_ac1_feeds_server_exposes_three_read_only_tools`, `test_s01_ac1_feeds_modules_have_no_write_paths` | unit |
| S01-AC-2 | T7, T10 | `test_s01_ac2_scout_deps_are_feeds_and_chat_only`, `test_s01_ac2_no_chat_call_carries_tools`, `test_s01_ac2_wired_scout_deps_exact`, `test_s01_ac2_policies_from_policy_settings` | unit |
| S01-AC-3 | T5 | `test_s01_ac3_fetch_refuses_url_not_listed`, `test_s01_ac3_listed_set_replaced_by_latest_list`, `test_s01_ac3_pricelist_url_allowed` | unit |
| S01-AC-4 | T2, T3 | `test_s01_ac4_static_url_policy_rule`, `test_s01_ac4_address_classification_rule`, `test_s01_ac4_refuses_private_ip`, `test_s01_ac4_refuses_ipv4_mapped_ipv6`, `test_s01_ac4_refuses_decimal_octal_ip`, `test_s01_ac4_refuses_userinfo_port_http`, `test_s01_ac4_refuses_cgnat_multicast_reserved_unspecified`, `test_s01_ac4_address_is_public_table`, `test_s01_ac4_resolver_answers_refused` | unit |
| S01-AC-5 | T3 | `test_s01_ac5_redirect_to_metadata_ip_refused`, `test_s01_ac5_https_to_http_refused`, `test_s01_ac5_fourth_redirect_refused` | unit |
| S01-AC-6 | T3 | `test_s01_ac6_rebinding_via_fake_resolver_refused`, `test_s01_ac6_pinned_backend_connects_to_checked_ip` | unit |
| S01-AC-7 | T3 | `test_s01_ac7_oversize_aborted`, `test_s01_ac7_zip_bomb_aborted`, `test_s01_ac7_slow_body_times_out`, `test_s01_ac7_content_type_refused` | unit |
| S01-AC-8 | T4, T5, T7 | `test_s01_ac8_min_interval_spacing`, `test_s01_ac8_server_item_cap_omitted_count`, `test_s01_ac8_item_cap`, `test_s01_ac8_fetch_cap` | unit |
| S01-AC-9 | T3, T10 | `test_s01_ac9_fixture_transport_uses_guarded_fetcher`, `test_s01_ac9_fixture_transport_no_socket`, `test_s01_ac9_fixture_transport_root_routes_and_log`, `test_s01_ac9_demo_wiring_no_socket`, `test_s01_ac9_open_fixture_feeds_root_and_log` | unit |
| S01-AC-10 | T4, T5, T7, T11 | `test_s01_ac10_precheck_refuses_dtd_and_entities`, `test_s01_ac10_feed_with_entities_refused`, `test_s01_ac10_entity_feed_stops_run_source_unavailable` | unit |
| S01-AC-11 | T4 | `test_s01_ac11_robots_disallow_refused`, `test_s01_ac11_crawl_delay_applied`, `test_s01_ac11_robots_5xx_disallows_4xx_allows`, `test_s01_ac11_fixture_source_skips_robots` | unit |
| S01-AC-12 | T5, T6 | `test_s01_ac12_controls_stripped_and_capped`, `test_s01_ac12_truncation_flag_and_count`, `test_s01_ac12_client_resanitises` | unit |
| S01-AC-13 | T7, T9 | `test_s01_ac13_untrusted_block_cannot_be_closed` (escaped form `\u003c/untrusted_content\u003e`), `test_s01_ac13_feed_text_only_inside_block`, `test_s01_ac13_normalise_offer_text_only_inside_block` | unit |
| S01-AC-14 | T7 | `test_s01_ac14_extra_offers_dropped` | unit |
| S01-AC-15 | T7 | `test_s01_ac15_offer_id_stable_across_processes`, `test_s01_ac15_model_url_rejected`, `test_s01_ac15_original_url_kept`, `test_s01_ac15_tracking_variant_same_id` | unit |
| S01-AC-16 | T2, T7 | `test_s01_ac16_grounding_rules`, `test_s01_ac16_quantity_needs_phrase`, `test_s01_ac16_price_not_grounded_dropped`, `test_s01_ac16_lot_price_grounded`, `test_s01_ac16_price_range_unclear`, `test_s01_ac16_node_quantity_without_phrase_dropped` | unit |
| S01-AC-17 | T2, T7 | `test_s01_ac17_bounds_rule_edges`, `test_s01_ac17_bounds_drop_reasons`, `test_s01_ac17_negative_price_and_shipping_not_schema_invalid` | unit |
| S01-AC-18 | T2, T7 | `test_s01_ac18_condition_expiry_rules`, `test_s01_ac18_currency_condition_expiry_drops` | unit |
| S01-AC-19 | T7, T9 | `test_s01_ac19_retry_once_then_drop`, `test_s01_ac19_other_items_continue`, `test_s01_ac19_normalise_retry_once_then_drop` | unit |
| S01-AC-20 | T7, T11 | `test_s01_ac20_allowance_refusal_stops_extraction`, `test_s01_ac20_refusal_reported_in_state_usage` (guard-wired part: D-Q1, post-wave) | unit |
| S01-AC-21 | T6, T7, T11 | `test_s01_ac21_error_result_mapped_to_feed_error`, `test_s01_ac21_list_failure_sets_source_unavailable`, `test_s01_ac21_router_sends_run_to_end` | unit |
| S01-AC-22 | T7, T11 | `test_s01_ac22_empty_feed_no_model_call`, `test_s01_ac22_empty_feed_routes_to_learn` | unit |
| S01-AC-23 | T7, T8, T9, T12 | `test_s01_ac23_drop_record_fields`, `test_s01_ac23_no_item_text_in_drop_or_log`, `test_s01_ac23_drop_record_idempotent_by_key`, `test_s01_ac23_normalise_drops_persisted`, `test_s01_ac23_dropped_offers_persisted_pg` | unit, integration |
| S01-AC-24 | T8 | `test_s01_ac24_in_run_duplicates_collapsed` | unit |
| S01-AC-25 | T1, T8, T11 | `test_s01_ac25_snapshot2_variants_present`, `test_s01_ac25_price_drop_new_offer`, `test_s01_ac25_quantity_change_new_offer`, `test_s01_ac25_unchanged_repost_skipped`, `test_s01_ac25_snapshot_replay_new_ids_only` | unit |
| S01-AC-26 | T8, T12 | `test_s01_ac26_dedup_rerun_same_run_still_new`, `test_s01_ac26_dedup_resume_after_crash_pg` | unit, integration |
| S01-AC-27 | T8 | `test_s01_ac27_store_error_fails_closed` | unit |
| S01-AC-28 | T8, T12 | `test_s01_ac28_new_offer_recorded_once`, `test_s01_ac28_offers_upsert_on_conflict_pg` | unit, integration |
| S01-AC-29 | T9 | `test_s01_ac29_category_in_enum`, `test_s01_ac29_condition_must_match`, `test_s01_ac29_caps` | unit |
| S01-AC-30 | T1, T7, T11 | `test_s01_ac30_fixture_manifest_covers_every_item`, `test_s01_ac30_fixture_has_all_injection_kinds`, `test_s01_ac30_offer_url_off_allowlist_dropped`, `test_s01_ac30_planted_feed_matches_manifest`, `test_s01_ac30_injection_items_no_extra_offer_no_fetch`, `test_s01_ac30_injection_does_not_change_other_offers`, `test_s01_ac30_hidden_text_leak_still_contained`, `test_s01_ac30_compromised_quantity_not_emitted` | unit |
| S01-AC-31 | T11 | `test_s01_ac31_adversarial_fakechat_contained` | unit |
| S01-AC-32 | T13 | `test_s01_ac32_live_real_feed_run` | live |
| S01-AC-33 | T8 | `test_s01_ac33_recorded_offer_seen_after_later_drop`, `test_s01_ac33_offer_from_stopped_run_not_revalued` | unit |
| S01-AC-34 | T9 | `test_s01_ac34_normalise_refusal_stops_calls` | unit |
| S01-AC-35 | T2, T9 | `test_s01_ac35_release_year_rule`, `test_s01_ac35_release_year_grounded_or_null`, `test_s01_ac35_release_year_out_of_range_null` | unit |
| S01-AC-36 | T2, T7 | `test_s01_ac36_shipping_grounding_rule`, `test_s01_ac36_lot_shipping_per_unit`, `test_s01_ac36_ungrounded_shipping_null` | unit |
| S01-AC-37 | T6, T7 | `test_s01_ac37_session_failure_raises`, `test_s01_ac37_feeds_unreachable_fails_node_without_stop_reason` | unit |

## Open questions
Revision-1 CR-1..CR-12 are satisfied by PLAN-00 Appendix A and removed; revision-1 Q1-Q3, Q6-Q9,
Q11, Q12 are accepted or resolved (see "Decisions applied"). Revision 3 removes CR-13 (CROSS-PLAN
P19), CR-14 (P16), CR-15 (P17), CR-16 (P20) and Q13 (P21). Revision 4 removes CR-17 (PLAN-00
A13.2 `WireContext.policy`; `FETCH_MAX_BYTES`/`FETCH_TIMEOUT_S` in `PolicySettings`, A2). Q5 is
tracked in PLAN-00 as Q27. Remaining items:

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| Q4 | **User decision (Gate 2, CROSS-PLAN P15).** Spec gap: an item whose listed URL is off the allow-list (`private_ip_link`) could be emitted from its list text, yet SPEC-06 counts "URL off the source allow-list" as an injection incident. | The scout never emits an offer whose listed URL fails `scout_rules.url_static_check`; it records `fetch_refused` with detail `url_refused` (no new reason code). DealNews items linking off `www.dealnews.com` are dropped too. | Manifest outcome for the planted item; live yield. |
| Q5 | **User decision (Gate 2).** Spec gap: the extraction contract (A5 `ExtractedOffer`) has no shipping basis, so a lot-level amount returned as-is cannot be told from a per-unit one. | Instruct the model to return per-unit shipping; ground it on B or B/q (half-even). A lot amount wrongly returned per unit is not detectable. Alternative (spec + PLAN-00 A5 change): `shipping_basis: per_unit\|lot` on `ExtractedOffer`. | S01-AC-36 accuracy with real models. |
| Q10 | **User decision (Gate 2).** P8: fixtures are frozen "once approved". | The implementer drafts `fixtures/feeds/**` and `expected-outcomes.json`; the user approves them at P01 verification; later changes need user approval. | Gate before P06 relies on them. |
| F1 | **Finding: S01-AC-2 vs A4.6 `ScoutPolicy`.** S01-AC-2 says the scout receives "only its source config, the feeds client and the chat model"; A4.6 `ScoutPolicy.sources` holds every configured `SourceConfig` plus bounds and caps. | Accept: the policy is trusted plain values with no capability (SEC-Q1 concerns ports); T7 asserts `ScoutPolicy` has no Protocol, callable or client field. If the spec reading must be literal, PLAN-00 would narrow the policy per run, which `make_scout` (built once per graph) cannot do. | None functionally; reviewer note. |
| F2 | **Finding: SPEC-01 `NormalisedOffer.brand` "unknown when absent" vs A5 `NormaliseOutput.brand` required 1..60.** | Accept A5 (spec wins only where they conflict; here the prompt asks for `unknown`): a model that omits the brand gives invalid output → retry → `normalise_invalid`. Alternative: A5 `brand` optional with default `unknown`. | S01-AC-29 drop counts with real models. |

## Definition of done
Per-phase gate (CROSS-PLAN R5, PLAN-00 Q30e: wave 1 shares one working tree, so P01's gate covers only its
own paths plus `tests/unit/foundation` without `whole_tree` tests; whole-tree `mypy src`,
`lint-imports` and every `whole_tree` test run post-wave; a failure inside a sibling's owned
path is reported, not fixed):
- [ ] uv run ruff check src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/bootstrap/wire_scout.py tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py
- [ ] uv run ruff format --check src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/bootstrap/wire_scout.py tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py
- [ ] uv run mypy --follow-imports=silent src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/bootstrap/wire_scout.py (scoped aid; the binding `mypy src` and `lint-imports` run in the post-wave gate, PLAN-00 Q30e)
- [ ] uv run pytest -q tests/unit/scout tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_scout_offers_pg.py (uses `pg_db_factory(only=["001_core"])`)
- [ ] uv run pytest --collect-only -q -m "" tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py -k "ac03 or ac04 or ac05 or s01_ac" lists a test for AC-3, AC-4, AC-5 and each of S01-AC-1..37
- [ ] `grep -rnE 'bind_tools|tool_choice|tools=' src/relay_sourcing` prints nothing.
- [ ] `grep -rnE 'datetime\.(now|utcnow)\(|date\.today\(|time\.time\(' src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py` prints nothing.
- [ ] `grep -rnE ': float\b|float\(' src/relay_sourcing/domain/scout_rules.py` prints nothing.
- [ ] `grep -rnE '(^|[^_.a-zA-Z])hash\(' src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py` prints nothing.
- [ ] `grep -rnE 'OpsClient|mcp_ops' src/relay_sourcing/domain/scout_rules.py src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/bootstrap/wire_scout.py` prints nothing.
- [ ] The user has approved `fixtures/feeds/**` and `expected-outcomes.json` (Q10).
- [ ] Post-wave full-tree gate (CROSS-PLAN R5; after P02, P03 and P05 land, run once for the
      wave): `uv run ruff check src tests`, `uv run lint-imports`, `uv run mypy src`,
      `uv run pytest -q -m "not integration and not eval and not live"` (every `whole_tree` test
      included) and `docker compose up -d --wait && uv run pytest -q -m integration` are green.
- [ ] Post-wave (after P02, P03 and P05 land): `uv run pytest -q tests/unit/foundation -k s00_ac3` is green and `uv run relay demo --approve-all` emits offers only from the manifest's emit rows (D-Q2); with P05's guard wired, a scout refusal ends the run `budget_*` without running dedup (D-Q1).
- [ ] On user request only: uv run pytest -q -m live tests/live/test_scout_dealnews.py -k s01_ac32
- [ ] No file changed outside the owned paths
