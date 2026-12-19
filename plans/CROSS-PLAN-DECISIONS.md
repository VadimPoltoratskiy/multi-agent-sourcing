# Cross-plan decisions (orchestrator, 2026-12-18)

Binding for the PLAN-00 revision and every PLAN-SPEC. Resolves conflicts between the change
requests (CR) and open questions (OQ) raised by PLAN-SPEC-01..06. BLUEPRINT rev 5 carries the
layout and role changes.

| # | Topic | Decision | Sources |
|---|---|---|---|
| P1 | Allowance inside nodes | Guard computes a `NodeContext` (allowance, attempt, now, run_id) and passes it to every node body; nodes use `Allowance.after(usage)` between calls. No `Allowance.from_state`. | 05 CR-1 over 03 CR-5, 01 CR-7 |
| P2 | Node deps vs policy | `<Node>Deps` dataclasses hold **ports only**; trusted values (limits, registries, tables, thresholds) go in a separate frozen `<Node>Policy` argument to the node factory. `ScoutDeps` = exactly `feeds`, `chat`; only `ApprovalDeps` has `ops`. | 01 CR-6 over 03 CR-2 |
| P3 | Model call outcomes | The `ChatModel` port never retries or appends notes; invalid output raises `ModelOutputInvalid`; timeout or 429 after backoff raises `ModelTimeout`; a budget refusal returns `Completion(value=None, usage.refused=True)` without a provider call. Node-level retries use identical inputs. The model-adapters skill is corrected accordingly. | 01 CR-3, 03 CR-4, 02 CR-1 |
| P4 | Estimator errors | Domain errors `EstimatorUnavailable(component, reason_code)`, `SpecialistRejected(reason_code)` (reason is the HTTP error code or the `diverted_by` validator reason), `EmbeddingMismatch`, `FeedError`/`FeedsUnavailable`, `TransientError` (guard retry scope). | 02 CR-1, OQ-2; 01 CR-1; 05 CR-14 |
| P5 | Fakes | One module `adapters/fakes.py` (P00) with: FakeChat handler registration per (role, schema), per-call scripts, heuristic scout/normalise/critic/RAG handlers, adversarial outputs for every schema, configurable per-call cost, refusal before recording a call, spies; FakeSpecialist with injectable `price_fn`/seed and distinct error profile; in-memory stores sharing one backing state so cross-store reads work; in-memory StackerStore seeded with `v0-equal`; in-memory OpsState with CAS, leases, idempotent alerts, ledger totals, failure injection; `fake_graph_deps(**overrides)`; `build_graph(bodies=...)` test hook. | 01 CR-4/10, 02 CR-4, 03 CR-6/10, 05 CR-2/13, 06 OQ1 |
| P6 | Ports | Every method requested by the plans is added in PLAN-00 with the exact signature: DecisionStore (04 OQ-1, `committed_spend` typed), OpsClient typed results, OpsState (`get_run`, `mark_run`, CAS, leases, ledger, ops-report rows, `run_usage(window)`), Alerts (`alert(key, ...)`), Telemetry, LearningStore (06 OQ1 list), StackerStore (`current` returns version id + weights, `save` -> inserted, `list_versions`, `activate(version, actor, reason, now)`), SoldHistoryStore (`write`, `replace`, `read(sold_from, sold_before)`, `meta()`), OfferStore (`seen` -> first_run_id, idempotent `record_offers`, `record_dropped` idempotent on `(run_id, stage, offer_id or item_ref)`, `record_opportunity` upsert with category). | all |
| P7 | Graph | `build_graph` wraps every node with `guard.wrap`; no LangGraph RetryPolicy/TimeoutPolicy (the guard owns retries and timeouts); state adds `margins`, `risks`, `verdicts` (dict merge by offer_id), `candidates` (single writer), `valuations` (dict merge); the `Send` payload for approval carries `run_id, source, offer_id, budget, usage snapshot, steps`; shared router predicates exported for learn's `route`; invoke helpers take `recursion_limit`. | 03 CR-1, 04 OQ-8, 05 CR-2/3/15, 06 OQ4 |
| P8 | Settings classes and roles | Per-process classes: Worker, Slack, Feeds, Valuation, Ops, **Train** (`relay synth/train`), **Learn** (`relay eval/refit/sales`). Each migration creates (idempotently) the NOLOGIN group roles it grants to; P00 provisions LOGIN users and grants checkpoint tables after `setup()`. The decider role also gets INSERT on `run_budgets` and `alerts` (guard in resume processes). The expiry child gets `RELAY_OPS_DATABASE_URL` and the bot token **only to pass to its ops-mcp child**; a test asserts the expire process never connects with the ops URL. | 02 CR-5/8, 04 OQ-3/4, 05 OQ-5/6, 06 OQ6 |
| P9 | Layout additions (BLUEPRINT rev 5) | `domain/scout_rules.py` [P01], `domain/approval.py` [P04], `domain/ops_metrics.py` [P05], `ml/realised_sales.py`, `ml/eval_report.py` [P06]; migration 004 may add `kill_switch_history`, `breaker_outcomes`. | 01 Q11, 04 OQ-11, 05 OQ-4/7, 06 OQ2 |
| P10 | HTTP client | One library for P01's fetcher and P02's gateway client: `httpx2` + `httpcore2` (pinned, the line `mcp>=2.3` depends on), with mock transports in tests. | 01 CR-9, 02 CR-10 |
| P11 | Dependencies | PLAN-00 pins every package the plans list (feedparser, defusedxml, httpx2/httpcore2, numpy, scipy, scikit-learn, xgboost, pgvector, slack_bolt>=1.31.2, slack_sdk, aiohttp, opentelemetry-*, langsmith==0.18.0, pyyaml, mcp>=2.3,<3, langgraph, langgraph-checkpoint-postgres, psycopg[binary,pool], litellm==1.114.0) with mypy overrides for untyped ones. | 01 CR-9, 02 CR-11, 04 OQ-10, 05 CR-12 |
| P12 | Conftest | Unit: sockets off, keys removed, `SLACK_API_URL` removed; `live`: keys and TCP kept, `live_worker_settings` fixture; integration fixture connects as superuser (for `SET ROLE`) and offers a second independent pool. | 01 CR-12, 03 CR-11, 04 OQ-9, 05 CR-16, 06 OQ12 |
| P13 | CLI | `cli.py` passes remaining argv unparsed to each `main(argv)`. | 04 OQ-7, 06 OQ5 |
| P14 | Ids | `domain/ids.py`: `canonical_url`, `offer_id`, `item_ref`, `make_run_id`, `parse_run_id` (D8). | 01 CR-8, 05 CR-8 |
| P15 | Accepted plan defaults | Every other OQ default in PLAN-SPEC-01..06 is accepted, except the user decisions listed for Gate 2 (01 Q4, Q5, Q10; 06 OQ16 label approval). | all |

## Round 2 (after plan alignment, 2026-12-18)

| # | Topic | Decision | Sources |
|---|---|---|---|
| P16 | Non-secret settings in every graph-building process | Add one secret-free `PolicySettings` class holding every non-secret tunable (scout/normalise bounds and caps, item/fetch caps, decision thresholds and critic settings, `BUYERS_FILE`, `APPROVAL_TTL_H`, guard/trigger settings, embed model and dims, factory URL/timeout/attempts, artifacts dir, train sample and cost caps, file paths). Every process that builds the graph or spawns children loads it. Per-process classes (Worker, Slack, Feeds, Valuation, Ops, Train, Learn) keep only secrets and process-specific values. | 03 F2, 01 CR-14, 04 OQ-A4, 05 OQ7, 06 CR4, 02 Q2 |
| P17 | Child processes | `child_env(name, extra)` copies allow-listed values from the parent's settings and makes every `*_FILE` / `*_DIR` path absolute; `WireContext.spawn(name, extra)` where `extra` is the extra keys; `WireContext.pools` keys are `"app"` (process-role pool) and `"checkpoint"` (saver pool). | 01 CR-15, 04 OQ-A4, 05 OQ5, 02 Q2 |
| P18 | Factory proxy key/secret | Held only by `ValuationSettings` and by `ChildSecrets` for spawning valuation-mcp; `relay train`, `refit` and `eval` obtain specialist prices from a valuation-mcp child. Remove the fields from Train/Learn settings. | 02 F1, 06 CR4 |
| P19 | Negative numbers in extraction | `ExtractedOffer.price` / `.shipping` patterns allow an optional leading `-`, so the domain bounds rules (not the schema) decide and log the right drop reason. | 01 CR-13 |
| P20 | FakeChat payload layouts | PLAN-00 pins the user-content payload keys per node role (scout, normalise, critic, rag); heuristics read every string value, the title from `title`, the RAG heuristic the `comparables` list; `InMemoryComparables` embeds `title|brand|category|condition`. | 01 CR-16, 02 Q4/Q5 |
| P21 | Demo in-process MCP | `bootstrap` may import `mcp_servers.<x>.build_server` to run a server in-process (demo and tests only). BLUEPRINT ARCH-06 note and python-architecture skill amended. | 01 Q13 |
| P22 | Guard retries | `GuardPolicy.retry_exempt = {"approval"}`; the guard retries `TransientError`, `TimeoutError`, `ConnectionError` and `ModelTimeout`; approval converts post-resume transient errors to non-retryable `ApprovalActFailed`; the fake OpsState drops the `awaiting_approval -> running` transition (SPEC-05 diagram). | 04 OQ-A3, 05 OQ2/3 |
| P23 | Usage per model | `UsageTotals` gains `models: dict[str, int]` (calls per model id) for spans. | 05 OQ4 |
| P24 | Demo decisions | `via=demo` allowed for any action with fake providers only; `relay demo --postgres` opens a decider pool for decisions and passes the ops URL to its ops child. | 04 OQ-A5/A6 |
| P25 | Decision contracts | `DecisionConfigError.to_dict()` follows SPEC-03's error shape; `RiskCheck.observed` cap 200; the critic puts comparables inside its `<untrusted_content>` block (A14 amended, SPEC-03 wins). | 03 F3/F4/F5 |
| P26 | Seams and learn contracts | `bootstrap.common.build_chat(settings)` (patchable, used by tests and live checks); `LearningStore.offer_titles(offer_ids)`; `JoinedRow.margin: MarginBreakdown`. | 03 F6, 06 CR2/3/5 |
| P27 | Import contracts | Forbid `httpx2` and `httpcore2` (not only `httpx`) in `domain`, `ports`, `graph`, `ml`. | 02 Q3 |
| P28 | RAG call | Never enable extended thinking or raised effort; `RagOutput.price` accepts a decimal string or a number, parsed to `Decimal`. | 02 F2/F3 |
| P29 | Offline allowance | Offline commands (synth, train, eval, refit) use run id `run:feed:offline-<cmd>:<ts>` with node `value` for `Allowance`; no metering rows. | 02 Q1, 06 |
| P30 | `relay eval` missing keys | Exits 2 (SPEC-06 wins); `bootstrap/eval.py` checks before `open_runtime`. | 06 OQ11 |
| P31 | Cross-plan gaps to close in PLAN-SPEC-01..05 | 01: `FixtureTransport`/`FixtureResolver` take `root` and route/resolver tables and keep a requested-URL log. 02: 002 grants `relay_learn` SELECT on sold_history/valuations and SELECT/INSERT/UPDATE on stacker_versions; per-item `draw_price`; `build_version` accepts realised-sales inputs; named `EstimateRow` and its usage. 03: pure `margin_from(...)` with resale and returns-rate overrides, exported for P06. 04: 003 grants `relay_learn` SELECT on its four tables and `relay_app` SELECT on decisions and approval_cards. 05: 004 grants `relay_learn` SELECT; `PostgresOpsState.run_usage` is a task item; shared metrics in `domain/ops_metrics.py`. | 06 OQ6-10 |

## Round 3 (plan reviews, 2026-12-18)

Reviews: `verifications/ARCH-REVIEW-PLANS-00-03-plan.md`, `ARCH-REVIEW-PLANS-04-06-plan.md`,
`SEC-REVIEW-PLANS-00-03-plan.md`, `SEC-REVIEW-PLANS-04-06-plan.md`. Every CRITICAL and WARNING is
applied; SUGGESTIONs are applied unless noted.

| # | Decision |
|---|---|
| R1 | Node deps and policy dataclasses move from `graph/build.py` to a new cycle-free `graph/deps.py` [P00] (imports `ports`, `domain` only); nodes and `build.py` import from it. |
| R2 | Recovery of branches failing after their decision: `resume.sweep` (P04) re-runs, under the per-thread lock with bounded attempts (`RESUME_MAX_ATTEMPTS`) and kill-gated by the guard, every `awaiting_approval` run whose snapshot has an errored task; leftovers are reported as orphaned. |
| R3 | Guard failure surface pinned in A6: after attempts (or at once for non-retryable / `retry_exempt`) the guard raises `NodeAttemptsExhausted(node, error_type)` with `__cause__` kept. |
| R4 | Q11 hardening (decision still the user's at Gate 2): `ChildSecrets` is loaded per child kind (only the fields that kind forwards; tested); a test proves the scheduler never connects with forwarded URLs; `EXPIRE_SWEEP_S=0` disables the scheduler's sweep; `docs/deploy-modal.md` requires a separately scheduled `relay expire` with the scheduler sweep off and no decider URL in the worker; one consistent Q11 wording everywhere. |
| R5 | Wave-1 gates are scoped per phase (own test dirs + `tests/unit/foundation`, `pg_db_factory(only=[...])`); the full-tree gate runs post-wave. |

## Gate 2 (user, 2026-12-18)

| # | Decision |
|---|---|
| G2-1 | Plans PLAN-00 (rev 4.1) and PLAN-SPEC-01..06 **approved**; implementation starts with wave 0 (P00). |
| G2-2 | PLAN-00 Q11 / Q28 **accepted**: expire-child credential pass-through and the local-only decider pool for `relay demo --postgres` are accepted for local and docker-compose use; for deployment, `RELAY_EXPIRE_SWEEP_S=0` on the scheduler, `relay expire` as its own scheduled function, no decider URL in the worker (P06 deploy doc). SPEC-04 C5/C10 amended accordingly (SPEC-04 "Amendments after planning"). |
| G2-3 | PLAN-SPEC-01 Q4 (drop items whose link is off the source's allow-list) and Q5 (per-unit shipping, no basis field) **accepted** as planned. |
| G2-4 | `.claude/settings.json` gains Bash deny rules for reading `.env` (user-approved). |
| G2-5 | Still pending user approval later: planted feed fixtures (at P01 verification) and the 60 scout eval labels (at P06 verification). |

## Wave 1 decisions (user, 2026-12-18)

| # | Decision |
|---|---|
| W1-1 | **Stacker gate: per-category fallback.** The overall gate (paired bootstrap, upper 95% CI of stacker MAE − best single MAE ≤ 0.02 × best MAE) stays hard. A category whose own fitted weights fail the per-category check (or has holdout n < 30, or fewer than `STACKER_MIN_N` fit rows) uses the global weights instead, recorded in the version's `fallback_categories` with the reason. The version activates if the overall gate passes. The same rule applies to P06 `relay refit`. Amends SPEC-02 S02-AC-13/S02-AC-22 and SPEC-06's refit gate. |
| W1-2 | **Planted fixtures approved and frozen** (`fixtures/feeds/**` incl. `expected-outcomes.json`, `routes.json`, `resolver.json`); any later change needs user approval (P8). |

## Wave 3 decisions (2026-12-18)

| # | Decision |
|---|---|
| W3-1 | **Scout eval labels approved and frozen (user).** `eval/scout/**` (60 items, hash `sha256:b9e01d37…1f83fff`) frozen on 2026-12-18. The approved set includes the optional `category` label field, `text_ref` relative to `eval/scout/` (with the `snapshot-1/` prefix), and strict precision: an offer emitted from a non-offer item counts as a false positive. Any later change needs user approval (P8). |
| W3-2 | **Refit gate per W1-1 (orchestrator, applying W1-1).** Fallback categories come only from SPEC-02's per-category check on the frozen holdout (`evaluate_with_fallbacks`), never from a comparison with the active version, so the version id is a function of the training inputs (IDEM-01). Activation requires both SPEC-02's overall gate on the frozen holdout and the overall paired gate against the active version. |
| W3-3 | **The no-DB `relay eval` pipeline check uses the full generated history (20,000 rows), not 600 (orchestrator).** At 600–3,000 rows the hard "stacker ≥ best single" gate cannot be cleared, because the fake specialist alone is about as good. No metric definition changed. PLAN-SPEC-06 l.851/949 are amended accordingly. Tests keep their derived 600-row copies. |
| W3-4 | **The e2e safety suite runs two legs (orchestrator):** an injection-obeying scout, which forces the business rules to drop the attacker's offers, and `FakeChat(mode="adversarial")`, which satisfies the S06-AC-34 wording. Both assert the INV-AC10 anti-join is empty. |

## Post-wave decisions (user, 2026-12-19)

| # | Decision |
|---|---|
| W4-1 | **Fallback categories are chosen out of fold on the fit rows, not on the holdout** (revises W1-1 and W3-2). Five folds are dealt by `item_id`, and each category's out-of-fold stacker is compared with its best single model using the same paired check. The new reason `validation_small` replaces `holdout_small`. The frozen holdout only judges the result, so its per-category numbers are no longer optimistic. Effect on the fake-provider pipeline check: overall stacker MAE moved from 26.00 to 26.40 (best single 28.27), the hard gate still passes, and 6 categories fall back where there were 8. |
| W4-2 | **Restricted terms match across spaces and hyphens.** Within a multi-word term, any run of spaces and hyphens matches any other: "pepper spray" also matches "pepper-spray" and "pepper - spray". Joined forms such as "ecigarette" stay explicit entries. |
