# PLAN-SPEC-05: Ops (trigger, scheduler, guard, budgets, breakers, kill switch, alerts, tracing)
Status: approved (Gate 2, 2026-12-18)
Spec: specs/SPEC-05-ops.md
Phases: P05
Execution mode: multi
Depends-on phases: P00

**Revision 5 (2026-12-18).** Applies CROSS-PLAN round 3 (R1-R5) and the plan reviews
(`verifications/ARCH-REVIEW-PLANS-04-06-plan.md` #3, #7; `SEC-REVIEW-PLANS-04-06-plan.md` #1, #2,
#3, #5, #11, #13; `SEC-REVIEW-PLANS-00-03-plan.md` #8). Binding layout: BLUEPRINT revision 6;
PLAN-00 Q30 call-site notes.
- T6: `configure_tracing` sets all four tracing names (`LANGSMITH_TRACING`,
  `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING_V2`, `LANGCHAIN_TRACING`) and clears langsmith's
  env-read cache before the graph compiles; new `test_s05_ac25_all_tracing_env_names_set`.
- T8 (R4): `load_child_secrets("expire")` only when the sweep is enabled; `EXPIRE_SWEEP_S=0`
  disables the scheduler's sweep; new `test_s05_ac30_scheduler_never_connects_with_child_urls`
  and `test_s05_ac30_expire_sweep_zero_disables_sweep`; the sweep child also performs P04's R2
  re-runs, while the scheduler still never lists `awaiting_approval` runs itself.
- T4 (R3): the guard imports `NodeAttemptsExhausted` from `domain/models.py` and raises it
  `from exc` (cause kept, never logged); new `test_s05_ac17_failure_surface_keeps_cause`;
  `GuardDeps` from `graph/deps.py` (R1).
- T3: local `AlertPoster` Protocol in `adapters/alerts.py` (no reference to P04's `SlackPoster`).
- T2: SELECT/INSERT only on the append-only 004 tables, with a test; databases from
  `pg_db_factory(only=["001_core", "004_ops"])`.
- Open question 9 cites PLAN-00 Q11 instead of characterising it. DoD: per-phase scoped gates
  plus the post-wave full-tree gate (R5).

## Goal
Each configured source runs on its own schedule as its own run. A failing, hanging or runaway
source never blocks or changes another source. Every run is bounded by tokens, cost, steps and
deadline, and stops cleanly with its checkpoint kept and one operator alert. An operator can kill
everything or one source. A crashed worker resumes from its last checkpoint without counting
spend twice. Every node execution is measured in a durable ledger and, when tracing is on, in
spans that carry no untrusted text or private prices by default. The ops report is computed from
recorded rows only, with metric definitions shared with SPEC-06 (SPEC-05 Goals, AC-1, AC-2,
AC-13, S05-AC-1..34).

**Binding inputs.** BLUEPRINT revision 6 (§2 owned paths incl. `domain/ops_metrics.py` and the
004 tables `kill_switch_history`, `breaker_outcomes`; §3 rules; §5.2-§5.5; §8 incl. the decider
INSERT grants on `run_budgets` and `alerts`); PLAN-00 **Appendix A** (A2, A3, A4.1, A4.2, A4.6
`TriggerPolicy`/`GuardPolicy`, A4.8, A6, A7, A8, A9, A10, A11, A13, A14, A16), which P05 builds
against field by field; `plans/CROSS-PLAN-DECISIONS.md` P1-P31 and R1-R5; SPEC-05 (approved; it wins over
Appendix A where they disagree, see Open questions); CLARIFICATIONS Parts A, B, D (X4, X6, X7,
X8, X10, X16, X18, X20, D8, D14, D16, D17, D18); R-01 (§3 interrupts and sibling re-execution,
§4 checkpointer and crash resume, §5 timeouts and recursion limit); R-05 §6 (OTel, LangSmith),
§7. There is no `docs/INSIGHTS.md` yet.

**Revision 3 (2026-12-18).** This revision re-checks CROSS-PLAN P31 for P05.
- Already in place: the 004 `relay_learn` SELECT grants (T2), `PostgresOpsState.run_usage`
  (T9) and the shared metrics in `domain/ops_metrics.py` (T9). This revision adds a
  `relay_learn` read test for `report_rows` and `run_usage` (T9).
- Aligned with P16-P23:
  - non-secret guard, trigger, breaker, alert and tracing values come from `PolicySettings`
    (P16);
  - pool keys are `"app"`/`"checkpoint"`, and spawning uses `spawn(kind, extra)` over P00's
    `child_env(kind, extra, *, settings, policy, ...)` (P17);
  - the guard retry scope and `GuardPolicy.retry_exempt = {"approval"}` follow P22, and the
    fake OpsState drops `awaiting_approval -> running` (P22);
  - `UsageTotals.models` feeds the ledger and span `model` (P23).
- These resolve former Open questions 2, 3, 4, 5 and 7.

**Revision 4 (2026-12-18).** Call sites conformed to PLAN-00 revision 3 Appendix A (final,
binding).
- `child_env(kind, extra, *, settings, policy, secrets=None, base_env=None)` (A13.3): the T8
  expiry spawn passes `settings=`, `policy=` and the injected `secrets=`.
- `make_clock(policy)`, `worker_runtime(settings, *, now=None, policy=None)`, `load_registry(policy)`
  (A13.1); `Runtime.policy` and `WireContext.policy` (A13.2, Open question 10 resolved).
- `RESUME_SCAN_S`, `RESUME_MAX_ATTEMPTS`, `SCHEDULE_MAX_CONCURRENT` are `WorkerSettings` fields
  (A2 "W"), not `PolicySettings`; the scheduler reads them from its `WorkerSettings`.
- Open question 1 is resolved by the A4.8 content rules, and 8 by the A13.4 signatures.

**Verified for D16** (researcher, from the pinned wheels; runtime precedence is still
UNVERIFIED and is pinned by a P05 unit test, PLAN-00 Q24):
- `langsmith==0.18.0` `Client(hide_inputs=..., hide_outputs=..., hide_metadata=...)` accepts
  `bool | Callable[[dict], dict]` and applies them in `create_run` and `update_run` before upload.
- `langsmith.configure(client=...)` sets the process default client that langchain-core's
  `LangChainTracer` falls back to (`get_client()` -> `get_cached_client()`).
- `langsmith` is a hard transitive dependency of `langgraph` 1.3.4 (via `langchain-core>=1.4.7`).
- OTel 1.46.2 has `InMemorySpanExporter` and `SimpleSpanProcessor`. A caller-chosen trace id is
  set through a remote `NonRecordingSpan(SpanContext(...))` parent. `OTLPSpanExporter(...)`
  construction appears not to open sockets (UNVERIFIED at runtime).

**PLAN-00 contracts P05 uses (Appendix A; never edited by P05).**
- Graph (A8): `NodeContext(run_id, source, node, attempt, allowance, now)`; `NodeBody =
  Callable[[SourcingState, NodeContext], Awaitable[SourcingUpdate]]` (approval: `ApprovalInput`);
  `ApprovalInput(run_id, source, offer_id, opportunity, budget, usage, steps)`;
  `GuardDeps(ops_state, alerts, telemetry, decisions, now: Clock, sleep, jitter)`;
  `GuardPolicy(node_timeout_s, node_max_attempts, retry_initial_s=0.5, retry_factor=2,
  retry_max_s=8, deadline_exempt={approval, learn}, retry_exempt={approval})` (CROSS-PLAN
  P22); `TriggerPolicy(sources, global_limits)`;
  `make_trigger(policy: TriggerPolicy)`; `wrap(node, body, deps: GuardDeps, policy: GuardPolicy)`;
  `build_graph(deps, policies, *, checkpointer, bodies=None)` (every node wrapped, no LangGraph
  `RetryPolicy`/`TimeoutPolicy`); `run_config(run_id, *, recursion_limit)`;
  `default_recursion_limit(max_steps) = max_steps + 20`; `pending_interrupts(snapshot)`;
  invocations pass `durability="sync"`, `version="v2"`; state `usage: UsageTotals` (`add_usage`),
  `steps` (`operator.add`, guard-written), `stop_reason` (`first_non_null`).
- Domain (A4, A6, A14): `Budget`, `BudgetLimits`, `UsageTotals` (with `models: dict[str, int]`,
  calls per model id, CROSS-PLAN P23), `Usage.refused: RefusedKind?`,
  `Allowance(run_id, node, remaining_tokens, remaining_cost_usd)` with `after`/`permits`,
  `RunStatus`, `SkipReason`, `FailureReason`, `StopReason`, `LedgerOutcome`, `AlertKind`,
  `AlertChannel`, `BreakerStateName`, `BreakerOutcome`, `RunTotals`, `RunRecord`, `BreakerState`
  (with `version`), `KillSwitch`, `KillState`, `ModelUsageRow`, `NodeExecution`, `AlertRecord`,
  `DecisionFact`, `OpsReportRows`, `RunUsage`, `Window`; exceptions `TransientError` and its
  subclasses (`ModelUnavailable`, `EstimatorUnavailable`, `FeedsUnavailable`, `StoreUnavailable`),
  `ModelTimeout`; `make_run_id`, `parse_run_id`, `mask_secrets`, `SECRET_PATTERNS`,
  `escape_mrkdwn`.
- Ports (A7): `OpsState`, `Alerts.alert(kind, key, run_id, source, detail) -> bool`, `Telemetry`
  (sync `span(node, run_id, *, source, step, attempt)` and `record_content`; `SpanHandle.set`,
  `.outcome`, `.error`), `DecisionStore` (`approval_for`, `cards`).
- Settings (A2, A3; CROSS-PLAN P16):
  - `PolicySettings` holds every shared non-secret value P05 reads: `RUN_MAX_*`,
    `RUN_DEADLINE_S`, `NODE_TIMEOUT_S`, `NODE_MAX_ATTEMPTS`, `BREAKER_FAILURES`,
    `BREAKER_COOLDOWN_S`, `EXPIRE_SWEEP_S`, `MAX_ITEMS_PER_RUN`, `MAX_FETCHES_PER_RUN`,
    `OPS_ALERT_CHANNEL`, `TRACING`, `TRACE_CONTENT`, `SLACK_MODE`, `DATA_DIR`, `SOURCES_FILE`,
    `NOW`, `SEED`, `LOG_LEVEL`. Every graph-building process loads it: worker, decider and demo;
    `kill` and `ops-report` load it too (A3).
  - `WorkerSettings` (run, schedule, demo, kill, ops-report) holds the secrets (`DATABASE_URL`,
    model keys, `LANGSMITH_API_KEY`, `SLACK_BOT_TOKEN`, effective only through
    `worker_bot_token(settings, policy)`) and the worker-only values `RESUME_SCAN_S`,
    `RESUME_MAX_ATTEMPTS`, `SCHEDULE_MAX_CONCURRENT` (A2 "W"). `SlackSettings` (decider
    processes) holds `DECIDER_DATABASE_URL`, the Slack tokens, `LANGSMITH_API_KEY` and the HTTP
    host/port.
  - `ChildSecrets` is loaded only per child kind through `load_child_secrets(kind)` (CROSS-PLAN
    R4; nothing holds the full set) and read only by `bootstrap.common.child_env` (and by `relay demo --postgres`,
    P00's).
- Composition (A13): `worker_runtime(settings: WorkerSettings, *, now: Clock | None = None,
  policy: PolicySettings | None = None)` (= `open_runtime(settings=settings, mode="worker",
  postgres=True, now=now, policy=policy)`; it loads the policy when not given), `Runtime`
  (`settings`, `policy`, `now`, `graph`, `checkpointer`, `deps`, `policies`, `sources`,
  `ops_state`, `alerts`, `telemetry`, `wirings`, `run_config(run_id)`), `WireContext(mode,
  settings, policy, now, seed, sources, categories, chat, offers, backing, stack, pools, spawn)`,
  `wire_ops.provide(ctx, *, decisions) -> OpsWiring(guard, guard_policy, trigger_policy,
  ops_state, alerts, telemetry)`. `ctx.policy: PolicySettings` (A13.2, CROSS-PLAN P16).
  `ctx.pools` keys are `"app"` (process-role pool) and `"checkpoint"` (saver pool), plus
  `"decider"` in `relay demo --postgres` only (CROSS-PLAN P17, P24). `child_env(kind, extra, *,
  settings, policy, secrets=None, base_env=None) -> dict[str, str]` copies allow-listed values
  from the parent's `policy`, `settings` and `secrets` (`None` calls `load_child_secrets(kind)`, R4) and makes
  `*_FILE` / `*_DIR` paths absolute (A13.3, P17). `spawn_cli_child(argv, env, cwd)`; metering
  wrappers writing `model_usage` (A13.4: `metered_chat(inner, *, ops_state, telemetry, now,
  trace_content, new_call_id=...)`, `metered_embedder` / `metered_specialist` /
  `metered_comparables` / `metered_classical(inner, *, ops_state, now, new_call_id=...)`;
  applied by `open_runtime`, never by `fake_graph_deps`); `make_clock(policy)`,
  `configure_logging(level)`, `load_registry(policy)`, `load_settings(cls)`,
  `fake_graph_deps(**overrides)`, `fake_graph_policies(**overrides)` (Q15).
- Tables (A9.2): `runs` and `model_usage` in 001 (P05 reads and writes them through `OpsState`;
  never alters them).
- Fakes (A11): `InMemoryBacking` (`fail(store, method, exc)`), `InMemoryOpsState`,
  `RecordingAlerts`, `RecordingTelemetry`, `InMemoryDecisionStore`, `FakeChat` (refusal before a
  recorded call; per-call cost), `FakeFeedsClient` (scriptable listings), `fixed_clock`,
  `StepClock`.
- Test fixtures (A16): `now`, `clock`, `settings_factory(cls, **overrides)`, `policy`,
  `backing`, `fake_deps`, `fake_policies`, `saver`, `live_worker_settings`, `live_policy`;
  integration `pg_db_factory(only=...)`, `pg_db`,
  `pg_pool`, `pg_second_pool`, `pg_saver` (superuser, can `SET ROLE`); `RELAY_NOW`
  `2026-12-17T09:00:00.000000Z`, `RELAY_SEED=7`, `RELAY_TRACING=off`, `LANGSMITH_*`/`OTEL_*`
  removed for unit tests.

## Phase P05: Ops (wave 1)
Owned paths (BLUEPRINT rev 6 §2, expanded):
- `migrations/004_ops.sql`
- `src/relay_sourcing/domain/budget.py`, `src/relay_sourcing/domain/breaker.py`,
  `src/relay_sourcing/domain/ops_metrics.py`
- `src/relay_sourcing/graph/guard.py` (replaces the P00 stub; keeps the A8.6 `wrap` signature)
- `src/relay_sourcing/graph/nodes/trigger.py` (replaces the P00 stub; keeps `make_trigger(policy)`)
- `src/relay_sourcing/adapters/tracing.py`, `src/relay_sourcing/adapters/alerts.py`,
  `src/relay_sourcing/adapters/postgres/ops_state.py`
- `src/relay_sourcing/bootstrap/wire_ops.py` (replaces the P00 stub; keeps the A13.2 `provide`
  signature and `OpsWiring` fields)
- `src/relay_sourcing/bootstrap/run.py`, `schedule.py`, `kill.py`, `ops_report.py`
- `tests/unit/ops/**`, `tests/integration/test_ops_*.py`, `tests/live/test_ops_*.py`

Read-only for P05 (P00-owned): `config/sources.yaml` (incl. `feed:chatty-fixture`, disabled),
`migrations/001_core.sql`, `graph/build.py`, `graph/state.py`, `ports.py`, `domain/models.py`,
`domain/ids.py`, `domain/text.py`, `adapters/fakes.py`, `adapters/postgres/pool.py`,
`bootstrap/common.py`, `config.py`, `cli.py`, `tests/conftest.py`. A gap in any of them is a
change request to PLAN-00 (Open questions), never a local edit.

Concurrent phases in this wave (disjoint from P05; never edit these):
- **P01 scout**:
  - `fixtures/feeds/**`, `src/relay_sourcing/domain/scout_rules.py`
  - `src/relay_sourcing/graph/nodes/{scout,dedup,normalise}.py`
  - `src/relay_sourcing/adapters/{mcp_feeds,fetch}.py`, `src/relay_sourcing/mcp_servers/feeds.py`
  - `src/relay_sourcing/bootstrap/wire_scout.py`
  - `tests/unit/scout/**`, `tests/integration/test_scout_*.py`, `tests/live/test_scout_*.py`
- **P02 valuation**:
  - `migrations/002_valuation.sql`, `eval/valuation/**`, `src/relay_sourcing/domain/valuation.py`
  - `src/relay_sourcing/graph/nodes/value.py`
  - `src/relay_sourcing/adapters/{factory_specialist,pgvector_comparables,xgb_pricer,mcp_valuation}.py`,
    `src/relay_sourcing/adapters/postgres/{valuation,sold_history}.py`
  - `src/relay_sourcing/mcp_servers/valuation.py`
  - `src/relay_sourcing/ml/{synth_sold_history,train_xgb,fit_stacker,metrics,eval_valuation}.py`
  - `src/relay_sourcing/bootstrap/{wire_valuation,synth,train}.py`
  - `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`, `tests/live/test_valuation_*.py`
- **P03 decision**:
  - `config/fees.yaml`, `config/risk.yaml`
  - `src/relay_sourcing/domain/{margin,risk,rank}.py`
  - `src/relay_sourcing/graph/nodes/{margin_risk,critic,rank}.py`
  - `src/relay_sourcing/bootstrap/wire_decision.py`
  - `tests/unit/decision/**`, `tests/live/test_decision_*.py`

**Test strategy for wave 1.** P01-P03 edit their node bodies concurrently in the same working
tree, and P04 (wave 2) has not replaced the approval and learn stubs yet. Every P05 graph-level
unit test therefore compiles the real P00 topology through `build_graph(fake_deps, fake_policies,
checkpointer=saver, bodies=SCRIPTED)` (A8.6 hook; `fake_graph_deps` / `fake_graph_policies` from
`relay_sourcing.bootstrap.common`, Q15), with the real P05 guard and trigger and scripted bodies
for scout..learn. `bodies` never overrides `trigger`, so `make_trigger(policy)` always runs. The
scripted bodies, the chatty and canary content and the `ops_graph(...)` factory live in
`tests/unit/ops/conftest.py`. Scripted bodies follow the A8.1 update convention (each returns its
own `usage` delta) and call `FakeChat` with `ctx.allowance`. The scripted approval body mimics the
P04 contract: an idempotent card post through the `SpyOpsClient`, then
`interrupt({"offer_id": ...})`, then `DecisionStore.approval_for`, then `create_draft_po` and
`post_confirmation` on approve or edit. Every fake shares the `backing` fixture so the OpsState,
DecisionStore and ops spy see one another's rows. P06's e2e repeats the cross-phase scenarios
with real nodes.

### P05-T1: Pure budget and breaker rules
- Action: I/O-free decision logic in `domain` (ARCH-01: stdlib and pydantic only; no clock reads,
  `now` is passed in; `Decimal` money; types from A4).
  - `domain/budget.py`:
    - `resolve_limits(global_limits: BudgetLimits, source: SourceConfig) -> BudgetLimits`. Applies
      `source.budget.{max_tokens, max_cost_usd, max_steps, deadline_s}` and
      `source.{max_items_per_run, max_fetches_per_run}`. Overrides may only tighten; a looser
      value raises `LooserOverrideError(field, source)` (P05 exception in this module; S05-AC-12;
      the P00 loader leaves this rule to P05, PLAN-00 CR-11).
    - `make_budget(limits, started_at) -> Budget`, with `deadline_at = started_at + deadline_s`.
    - `Consumed(tokens: int, cost_usd: Decimal)` (frozen; tokens = input + output) and
      `consumed(state_usage: UsageTotals, ledger: UsageTotals) -> Consumed`: the per-dimension
      max (S05-AC-32).
    - `allowance_for(budget, consumed, run_id, node) -> Allowance`: remaining tokens and cost,
      floored at 0 (S05-AC-14). The guard is the only caller (CROSS-PLAN P1).
    - `gate(kill: KillState, budget: Budget | None, consumed, steps, now, node, deadline_exempt)
      -> StopReason | None`. Order: global kill, source kill, tokens (`consumed.tokens >=
      max_tokens`), cost (`consumed.cost_usd >= max_cost_usd`), then steps (`steps >= max_steps`)
      and deadline (`now >= deadline_at`) only for nodes outside `deadline_exempt` (S05-AC-9,
      S05-AC-15, S05-AC-16). With `budget is None` (the trigger) only the kill checks apply.
    - `refusal_stop(refused: RefusedKind | None) -> StopReason | None`: `tokens` gives
      `budget_tokens`, `cost` gives `budget_cost` (S05-AC-13, X4).
    - `validate_usage(usage: UsageTotals)`: non-negative ints and a non-negative `Decimal`;
      anything else raises `UsageInvalid`, never counted as negative spend.
    - `classify_invocation(stop_reason, reached_end: bool, all_pending_interrupted: bool) ->
      RunStatus`: `stopped`, `completed`, `awaiting_approval` or `running` (S05-AC-33).
    - `backoff_delays(policy: GuardPolicy, jitter: Callable[[float], float] | None) ->
      tuple[float, ...]`: `node_max_attempts - 1` delays from `retry_initial_s`, `retry_factor`,
      capped at `retry_max_s` (0.5, 1.0, 2.0, ...; S05-AC-17).
    - `RECURSION_HEADROOM = 20` and `recursion_limit_for(max_steps) -> int` = `max_steps +
      RECURSION_HEADROOM`, equal to P00's `default_recursion_limit`. The fixed graph has at most
      10 supersteps per invocation, so `budget_steps` always fires before `GraphRecursionError`
      (S05-AC-16, BLUEPRINT §5.5, PLAN-00 Q19).
  - `domain/breaker.py`:
    - `BreakerPolicy(failures: int, cooldown_s: int)` (frozen; P05-local, built from
      `PolicySettings.BREAKER_*`, CROSS-PLAN P16).
    - `gate_fire(breaker: BreakerState, kill: KillState, now) -> FireDecision`: `run`; `trial`
      when the breaker is open and the cool-down has ended; or `skip(reason: SkipReason in
      killed_global | killed_source | breaker_open, until | scope)`.
    - `classify_outcome(status: RunStatus, stop_reason, offers_emitted: int) -> BreakerOutcome`
      (S05-AC-7). `failed`, `budget_*` and `source_unavailable` are `failure`. Kill stops,
      skipped fires and runs whose scout emitted zero valid offers are `neutral`. An automated
      segment that ends without a stop (`completed` or `awaiting_approval`) is `success`.
    - `apply_outcome(breaker, outcome, now, run_id, trial, policy) -> tuple[BreakerState, bool]`
      (new state with `version + 1`, `opened`). The count reaching the threshold opens the
      breaker; a half-open success closes it; a half-open failure reopens it for a full cool-down
      (AC-2, S05-AC-8).
    - `breaker_alert_key(source, opened_at) -> str` = `breaker:<source>:<opened_at>`.
- Owned paths: `src/relay_sourcing/domain/budget.py`, `src/relay_sourcing/domain/breaker.py`,
  `tests/unit/ops/test_budget.py`, `tests/unit/ops/test_breaker.py`
- Depends-on: none (P00 landed)
- Skills: python-architecture, security
- Acceptance:
  - AC-2: `test_ac02_breaker_opens_after_n_failures`. Three failures with `failures=3` give state
    `open`, `opened=True` exactly once, and `cooldown_until = now + 1800 s`.
  - S05-AC-7: `test_s05_ac7_failure_counting_rules`. Table-driven over completed,
    awaiting_approval, failed, `budget_*`, `source_unavailable`, `killed_*`, skipped and zero
    offers, checked against the expected `BreakerOutcome`.
  - S05-AC-8: `test_s05_ac8_half_open_single_trial`. Before the cool-down ends the fire is
    skipped. After it ends, the first fire is a `trial`; a trial success closes the breaker; a
    trial failure reopens it with a new `cooldown_until` and `opened=True`.
  - S05-AC-12: `test_s05_ac12_looser_override_refused`. A per-source `max_tokens` (and each other
    field) above the global value raises `LooserOverrideError` naming the field. Tighter values win.
  - S05-AC-9 (pure): `test_s05_ac9_gate_order_global_source_budget`. With every condition true the
    result is `killed_global`; without the global kill it is `killed_source`; then
    `budget_tokens`, then `budget_cost`.
  - S05-AC-15 (pure): `test_s05_ac15_exempt_nodes_skip_deadline_and_steps` (`approval` and `learn`
    past the deadline and the step limit give `None`, but give a stop on kill or cost) and
    `test_s05_ac15_guard_policy_default_exempt_set` (`GuardPolicy().deadline_exempt ==
    {"approval", "learn"}`; the trigger..rank nodes are not exempt).
  - S05-AC-16 (pure): `test_s05_ac16_recursion_limit_exceeds_step_budget` (also asserts
    `recursion_limit_for(n) == graph.build.default_recursion_limit(n)`).
  - S05-AC-13 (pure): `test_s05_ac13_refusal_maps_to_budget_reason`.
  - S05-AC-14 (pure): `test_s05_ac14_allowance_arithmetic_never_negative`. A seeded
    `random.Random(7)` property loop checks that the allowance never goes below 0 and that
    consumed plus remaining equals the limit while below it.
  - S05-AC-32 (pure): `test_s05_ac32_consumed_is_max_of_state_and_ledger`.
  - S05-AC-33 (pure): `test_s05_ac33_classify_invocation_table`.
  - S05-AC-17 (pure): `test_s05_ac17_backoff_delays` (`[0.5, 1.0]` for 3 attempts; cap 8).
- Test command: `uv run pytest -q tests/unit/ops/test_budget.py tests/unit/ops/test_breaker.py -k "ac02 or s05_ac7 or s05_ac8 or s05_ac9 or s05_ac12 or s05_ac13 or s05_ac14 or s05_ac15 or s05_ac16 or s05_ac17 or s05_ac32 or s05_ac33"`
- Known gotchas:
  - No `datetime.now()` in `domain` (grep recipe in the python-architecture skill).
  - Money is `Decimal`; compare costs with `Decimal`, never float. `GuardPolicy` timing fields
    are `Decimal`; convert to float only at the `sleep` call.
  - `StopReason`, `SkipReason`, `BreakerOutcome` and `RunStatus` are closed P00 enums; add no
    values.
  - The breaker outcome is counted once per run, at the end of its automated segment.
  - `GuardPolicy.deadline_exempt` is the single source of the exempt set; do not hard-code a
    second copy in `budget.py`.

### P05-T2: Migration 004 and the Postgres `OpsState`
- Action:
  - `migrations/004_ops.sql` (ADR-013 plain SQL; `IF NOT EXISTS`; no reference to 002, 003 or 005
    tables; valid whether 003 applied before or after it; no `CREATE INDEX CONCURRENTLY`; no SQL
    views). Tables (BLUEPRINT rev 6 §2):
    - `source_breakers`: `source` PK, `state` CHECK in `BreakerStateName`,
      `consecutive_failures`, `opened_at`, `cooldown_until`, `last_run_id`, `version int NOT NULL
      DEFAULT 0` for compare-and-set.
    - `breaker_outcomes`: `run_id` PK, `source`, `outcome` CHECK in `BreakerOutcome`, `at`. It
      makes counting once per run idempotent.
    - `kill_switch`: `scope` CHECK in `global|source`, `source` (NOT NULL iff scope `source`),
      `engaged`, `reason` (`char_length <= 200`), `set_by` (<= 64), `set_at`, unique on
      `(scope, coalesce(source, ''))`.
    - `kill_switch_history`: append-only copy of every `set_kill` (`id bigserial` PK).
    - `run_budgets`: the `NodeExecution` fields (A4.8: `run_id`, `source`, `node` CHECK in
      `NodeName`, `step`, `attempt`, `started_at`, `latency_ms`, `input_tokens`, `output_tokens`,
      `cost_usd numeric(14,6)`, `model`, `outcome` CHECK in `LedgerOutcome`) with a surrogate
      `id bigserial` PK. Append-only: one row per guarded execution, no unique business key,
      because parallel approval branches share `(run_id, node, step, attempt, started_at)` under a
      fixed clock and `NodeExecution` carries no branch key. Indexes on `(started_at)` and
      `(run_id)`.
    - `alerts`: `alert_key` PK (<= 200), `kind` CHECK in `AlertKind`, `run_id`, `source`,
      `detail jsonb`, `raised_at`, `delivered text[]` (values in `AlertChannel`); index on
      `(kind, raised_at)`.
    - Roles and grants (CROSS-PLAN P8, BLUEPRINT §8): a `DO` block creates the NOLOGIN group roles
      `relay_app`, `relay_decider`, `relay_learn` if absent. `relay_app`: SELECT, INSERT, UPDATE on
      the mutable tables `source_breakers`, `kill_switch` and `alerts`; **SELECT and INSERT only**
      on the append-only tables `kill_switch_history`, `breaker_outcomes` and `run_budgets` (P2
      audit trail; SEC review 04-06 #11); USAGE on the sequences. `REVOKE UPDATE, DELETE,
      TRUNCATE` on those three append-only tables from `PUBLIC` and from `relay_app`,
      `relay_decider`, `relay_learn`. `relay_decider`: SELECT on every 004 table,
      INSERT on `run_budgets` and `alerts`, UPDATE (`delivered`) on `alerts`, USAGE on the
      `run_budgets` sequence (the guard runs in resume processes; Open question 6).
      `relay_learn`: SELECT on every 004 table (PLAN-SPEC-06 #6).
  - `adapters/postgres/ops_state.py`: `PostgresOpsState(pool)` implements every A7 `OpsState`
    method with parameterised SQL only (SEC-SQL); `report_rows` and `run_usage` are completed in
    T9. Semantics:
    - `cas_breaker` is `UPDATE ... WHERE source = %s AND version = %s RETURNING` (insert the
      closed row with version 0 on first `get_breaker`), so a half-open trial is acquired once
      across processes (S05-AC-8).
    - `record_breaker_outcome` is `INSERT ... ON CONFLICT (run_id) DO NOTHING RETURNING`; no row
      means it was already counted.
    - `mark_run(run_id, status, *, at, ...)` upserts with the SPEC-05 run-status diagram as the
      transition guard: new -> `running` | `skipped`; `running` -> `running` | `awaiting_approval`
      | `completed` | `stopped` | `failed`; `awaiting_approval` -> `completed` | `stopped`;
      `completed`, `stopped`, `failed`, `skipped` are terminal. A refused transition returns
      `False` and changes nothing. `ended_at = at` for terminal statuses; `totals` stored as
      `RunTotals` JSON; `updated_at = at`.
    - `record_alert` is `INSERT ... ON CONFLICT (alert_key) DO NOTHING RETURNING`; `False` means a
      duplicate (P4). `mark_alert_delivered` appends a channel once.
    - `record_node_execution` is a plain INSERT. `record_model_usage` is `ON CONFLICT (call_id)
      DO NOTHING RETURNING` (A9.2). `usage_totals(run_id)` sums `model_usage` (`refused` = first
      non-null by `at`).
    - `source_lease(source)` and `run_lease(run_id)` are sync methods returning async context
      managers (A7). Each takes a **dedicated** pool connection for the block, runs
      `pg_try_advisory_lock(hashtextextended(%s, 0))`, yields the result and unlocks in `finally`.
      The run key is the `run_id` (= `thread_id`), the same key PLAN-SPEC-04's
      `pg_thread_lock` uses, so a scheduler resume and a P04 resume of one thread exclude each
      other. The source key is `'source:' || source`.
    - `list_resumable()` returns runs with status `running` and no `stop_reason`.
      `bump_resume_attempts` returns the new count.
    - `set_kill` writes the row (upsert) and the history row in one transaction;
      `kill_state(source)` reads both scopes in one query.
    - Connection failures (`psycopg.OperationalError`, pool timeout) are raised as
      `StoreUnavailable("ops_state")` (A6) without the driver message.
  - Contract test parametrised over `["fake", pytest.param("postgres",
    marks=pytest.mark.integration)]`. The fake is `InMemoryOpsState(backing)` from A11. If the
    fake fails a case, report a change request against PLAN-00 (PLAN-00 Q26); never patch it.
  - Integration databases come from `pg_db_factory(only=["001_core", "004_ops"])` (CROSS-PLAN R5,
    PLAN-00 Q30e), never the all-migrations `pg_db`, while P01-P03 are in flight in the shared
    tree; the `[postgres]` contract param builds its pool on that URL.
- Owned paths: `migrations/004_ops.sql`, `src/relay_sourcing/adapters/postgres/ops_state.py`,
  `tests/integration/test_ops_state.py`
- Depends-on: P05-T1
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-8: `test_s05_ac8_half_open_trial_acquired_once[fake|postgres]`. Two concurrent
    `cas_breaker` attempts with the same expected version after the cool-down give exactly one
    `True`.
  - S05-AC-4: `test_s05_ac4_source_lease_exclusive[fake|postgres]`. A second holder of the same
    source lease gets `False` while the first holds it, and `True` after release.
  - S05-AC-19: `test_s05_ac19_run_lease_detects_orphan[fake|postgres]`. A lease held by another
    connection (postgres: `pg_second_pool`) reads as live; once released or its connection
    closes, the lease is acquirable.
  - S05-AC-20: `test_s05_ac20_list_resumable_only_running[fake|postgres]`.
  - S05-AC-33: `test_s05_ac33_mark_run_transitions[fake|postgres]`. Table over the diagram above;
    illegal transitions (for example `completed` -> `running`, `awaiting_approval` ->
    `running`, new -> `stopped`) return `False` and change nothing.
  - S05-AC-32: `test_s05_ac32_usage_totals_from_ledger[fake|postgres]` (a repeated `call_id`
    is counted once).
  - S05-AC-11: `test_s05_ac11_kill_switch_row_and_history[fake|postgres]`. The row and the
    history both hold scope, `set_by`, `set_at`, and a reason of at most 200 characters.
  - S05-AC-27: `test_s05_ac27_alert_key_unique[fake|postgres]`. A second insert with the same key
    returns `False` and the row count stays 1.
  - S05-AC-28 (integration):
    - `test_s05_ac28_ledger_persisted`: two rows with identical `(run_id, node, step, attempt,
      started_at)` are both stored; every field round-trips.
    - `test_s05_ac28_migration_004_applies_out_of_order`: `pg_db_factory(only=["001_core",
      "004_ops"])` applies on an empty database; applying 004 twice is a no-op; where
      `003_approval.sql` exists (after P04) it applies after 004 (skipped with a reason before
      P04 lands, never deleted).
    - `test_s05_ac28_role_grants`: under `SET ROLE relay_decider` an INSERT into `run_budgets`
      and `alerts` and an UPDATE of `alerts.delivered` succeed, and writes to `kill_switch` and
      `source_breakers` raise `InsufficientPrivilege`; under `relay_learn` every 004 table is
      readable and not writable.
    - `test_s05_ac28_append_only_tables_no_update`: under `SET ROLE relay_app` an INSERT into
      `kill_switch_history`, `breaker_outcomes` and `run_budgets` succeeds, while UPDATE, DELETE
      and TRUNCATE on each raise `InsufficientPrivilege` and leave the rows unchanged (checked
      as superuser); the same for `relay_decider` on `run_budgets`.
  - S05-AC-18: `test_s05_ac18_store_unavailable_on_connection_loss` (integration: a closed pool
    raises `StoreUnavailable` with no DSN in its message).
- Test command: `uv run pytest -q -m "not integration" tests/integration/test_ops_state.py -k "s05_ac4 or s05_ac8 or s05_ac11 or s05_ac19 or s05_ac20 or s05_ac27 or s05_ac32 or s05_ac33"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_state.py`
- Known gotchas:
  - Advisory locks are re-entrant **per session**. Hold each lease on its own connection, never
    one shared with the try-lock caller (R-01 §4, R-05 §7.5).
  - The checkpointer pool (`autocommit`, `dict_row`) is separate from the app pool (R-05 §7.5);
    `PostgresOpsState` gets the app pool only.
  - `ON CONFLICT DO NOTHING RETURNING` returns no row on conflict; treat that as a duplicate
    (R-05 §7.14).
  - Migration files run in the A9.1 runner's per-file transaction and take no bound parameters.
  - Roles are cluster-wide: create them in `DO $$ ... IF NOT EXISTS (SELECT FROM pg_roles ...)
    $$` blocks, never bare `CREATE ROLE`.
  - The `runs` and `model_usage` tables belong to 001 (A9.2); 004 never alters them.

### P05-T3: Tracing and alerts adapters
- Action:
  - `adapters/tracing.py` implements the A7 `Telemetry` port (ARCH-04: no `config` import;
    `wire_ops` passes values in).
    - `build_telemetry(mode, trace_content, *, langsmith_api_key: str | None = None,
      exporter=None, otlp_endpoint=None, otlp_headers=None) -> OtelTelemetry | NoopTelemetry`.
      Mode `off` gives a no-op telemetry and builds no `TracerProvider`. `console` gives a
      `ConsoleSpanExporter`, or the injected exporter in tests. `otlp` gives an HTTP
      `OTLPSpanExporter` with the standard `OTEL_EXPORTER_OTLP_*` settings. `langsmith` gives an
      `OTLPSpanExporter(endpoint="https://api.smith.langchain.com/otel/v1/traces",
      headers={"x-api-key": <key>})`. A missing key refuses to start tracing (logged, no-op
      telemetry), never the run (Edge cases).
    - The adapter uses its own `TracerProvider` instance and never calls
      `trace.set_tracer_provider` (no global state in tests). `SimpleSpanProcessor` for
      `console`, `BatchSpanProcessor` for `otlp`/`langsmith`.
    - `span(node, run_id, *, source, step, attempt)` (sync context manager) opens `node.<node>`
      under a remote, non-recording parent. The parent's `trace_id` is the first 16 bytes of
      `sha256(run_id)`, forced non-zero; the parent's `span_id` is derived from `(run_id,
      process segment nonce)`. So every span of a run shares one trace id and each process
      segment is its own root (S05-AC-24). It sets `relay.run_id`, `relay.source`, `relay.node`,
      `relay.step`, `relay.attempt` and stores the handle in a `contextvars.ContextVar` for
      `record_content`.
    - `SpanHandle.set(key, value)`: the allow-list is the spec's key set (one constant table).
      Any other key is dropped and counted. `relay.rule` and `relay.reason_code` accept closed
      codes only. Values are ints, bools, `Decimal` rendered as string, or enum strings.
      `.outcome(LedgerOutcome)` sets `relay.outcome`; `.error(type_name, reason_code)` sets
      `error.type` and `relay.reason_code`.
    - `record_content(prompt, response)` (called by the P00 metering wrapper inside a guarded
      body) attaches `relay.content.prompt` and `relay.content.response` to the current span only
      when `trace_content` is true. It applies `domain.text.mask_secrets`, caps each value at
      4000 characters, and never accepts Slack payload keys (`response_url`, `trigger_id`,
      `token`) (S05-AC-23).
    - `SafeExporter` wraps every exporter. An exception or a FAILURE result logs one warning per
      process with the exception type only; the payload is never logged (S05-AC-26). The
      `opentelemetry` exporter loggers are raised to ERROR in `wire_ops`.
    - Owner-only adapter methods (PLAN-00 Q17): `flush()` and `shutdown()`; `wire_ops` registers
      `shutdown` on the runtime exit stack.
  - `adapters/alerts.py` implements the A7 `Alerts` port.
    - `AlertPoster` is a local `typing.Protocol` defined in `adapters/alerts.py` (arch review
      04-06 #7): `async post_text(channel: str, text: str) -> None`. P04's wave-2 `SlackPoster`
      class is never named or imported here (it does not exist during wave 1); the poster
      `slack_poster(...)` returns matches the Protocol structurally.
    - `OpsAlerts(store: OpsState, *, now: Clock, poster: AlertPoster | None, channel: str | None)`.
    - `alert(kind, key, run_id, source, detail) -> bool` validates `detail` against a closed
      schema (enums, ids, counts, tokens, money, node names, `blocked_offer_ids`; SEC-TRACE),
      then calls `store.record_alert(AlertRecord(..., delivered=("log", "table")))`. On a
      duplicate it returns `False` and does nothing else. On a new row it writes one structured
      log line (enums, ids, counts, money; no free text).
    - It then posts to Slack only when a poster and a channel exist. The text is the spec's
      plain-text template built with `domain.text.escape_mrkdwn`, posted with
      `unfurl_links=False`, `unfurl_media=False` and no blocks, then
      `store.mark_alert_delivered(key, "slack")`.
    - A poster exception logs the delivery failure (type only) and leaves the alert recorded
      (S05-AC-26, S05-AC-27, SEC-SL).
    - `slack_poster(token: str, base_url: str = "https://slack.com/api/") -> AlertPoster` builds
      a small private class over an `AsyncWebClient` with an explicit `base_url` through a lazy
      `slack_sdk` import inside the factory (TEST-01).
- Owned paths: `src/relay_sourcing/adapters/tracing.py`, `src/relay_sourcing/adapters/alerts.py`,
  `tests/unit/ops/test_tracing.py`, `tests/unit/ops/test_alerts.py`
- Depends-on: P05-T1
- Skills: security, python-architecture
- Acceptance:
  - S05-AC-23: `test_s05_ac23_trace_content_masked`. With `trace_content=True` the content
    attributes exist and are at most 4000 characters, and planted `sk-ant-...`, `xoxb-...`,
    `lsv2_...` and `postgres://u:p@h` strings are redacted. With `False` there are no content
    attributes.
  - S05-AC-24: `test_s05_ac24_trace_id_derived_from_run_id_across_segments`. Two adapter
    instances (two segments) produce spans for the same `run_id` with an equal trace id
    (in-memory exporter) and different parents.
  - S05-AC-22 (adapter-level): `test_s05_ac22_attribute_allow_list_enforced`. A non-allow-listed
    key and a free-text `relay.reason_code` never reach the exporter.
  - S05-AC-26 (adapter-level):
    - `test_s05_ac26_exporter_failure_logged_without_payload`: a raising exporter produces one
      warning with no attribute values.
    - `test_s05_ac26_slack_failure_keeps_alert_recorded`.
  - S05-AC-27:
    - `test_s05_ac27_one_alert_per_key_adapter`: two `alert()` calls with one key give one row,
      one log line and one post.
    - `test_s05_ac27_slack_only_with_poster_and_channel`: the poster is called only when a
      poster and a channel are present; the text is escaped and unfurl is off; `delivered`
      gains `slack` only after a successful post.
    - `test_s05_ac27_alert_poster_protocol_local`: a plain recording class with `post_text`
      satisfies `AlertPoster`; an AST scan of `adapters/alerts.py` finds no `slack_app` import and
      no name `SlackPoster`.
- Test command: `uv run pytest -q tests/unit/ops/test_tracing.py tests/unit/ops/test_alerts.py -k "s05_ac22 or s05_ac23 or s05_ac24 or s05_ac26 or s05_ac27"`
- Known gotchas:
  - `BatchSpanProcessor` drops spans unless flushed. Use `SimpleSpanProcessor` with the
    in-memory exporter in tests (R-05 §7.11).
  - `Telemetry.span` is a sync context manager wrapped around an awaited body: keep the current
    span in a `ContextVar` (each `Send` branch runs in its own task with a copied context), never
    in an instance attribute.
  - The GenAI semconv names are in flux. Keep every attribute name in one constant table; use no
    `gen_ai.*` keys other than the allow-listed three.
  - Do not use `logger.exception`; a traceback carries the message text (S05-AC-22).
  - Unit tests run with sockets disabled, so never call `export()` against a real endpoint. For
    `otlp`/`langsmith` assert on the constructed exporter's endpoint and headers only.
  - Use `domain.text.mask_secrets` (A14); do not copy the regexes.

### P05-T4: Guard core and trigger node
- Action:
  - `graph/guard.py` replaces the P00 stub with the A8.6 signature `wrap(node: NodeName, body:
    NodeBody, deps: GuardDeps, policy: GuardPolicy) -> Callable[[Any], Awaitable[SourcingUpdate]]`.
    It imports `domain`, `ports` and `langgraph` only (ARCH-03) and never touches `OpsClient`
    (SEC-Q2). It imports `NodeAttemptsExhausted(node, error_type)` from `domain/models.py` (A6;
    CROSS-PLAN R3, PLAN-00 Q30b) and never defines it. It imports `GuardDeps` from the cycle-free
    `graph/deps.py` (R1), never `graph.build`. Per execution, in this order:
    1. Read the run's stop state: state `stop_reason`, otherwise `OpsState.get_run(run_id)`
       when its status is `stopped`. If either is set, write one ledger row with outcome
       `skipped_stop`, return `{}` (no body, no alert) (S05-AC-31, PLAN-00 Q18).
    2. Read `OpsState.kill_state(source)`.
    3. Compute `consumed(state usage, OpsState.usage_totals(run_id))` (S05-AC-32).
    4. `gate(...)` from T1 with `policy.deadline_exempt`. If any read in steps 1-3 raises, raise
       `StoreUnavailable("ops_state")` from `None` before the body: no `stop_reason`, no ledger
       row, no retry, the step fails and the run stays resumable (S05-AC-18).
    5. On a stop: return `{"stop_reason": ...}`, call `OpsState.mark_run(run_id, "stopped",
       at=now, stop_reason=...)` (D18), raise one alert (`kill` or `budget`, key
       `<kind>:<run_id>`, detail `stop_reason`, `node`, consumed, limit, `blocked_offer_ids`),
       and write ledger outcome `skipped_stop`.
    6. Otherwise open `Telemetry.span(node, run_id, source=..., step=..., attempt=...)` and run
       the body with `NodeContext(run_id, source, node, attempt, allowance=allowance_for(...),
       now=deps.now())` inside `asyncio.timeout(float(policy.node_timeout_s))`. `now` is read once
       per attempt.
    7. Retry `TimeoutError`, `ConnectionError`, `TransientError` (and its A6 subclasses) and
       `ModelTimeout` (the CROSS-PLAN P22 retry set) with `backoff_delays(policy, deps.jitter)`
       through `deps.sleep`, up to `policy.node_max_attempts`.
       - For a node in `policy.retry_exempt` (default `{"approval"}`, P22) the guard makes one
         attempt only. A failure is raised as `NodeAttemptsExhausted` after that single
         attempt, so the body is never re-entered in the same task after its `interrupt()` was
         answered. P04's `ApprovalActFailed` (a `RuntimeError`) is outside the retry set anyway.
       - Write one ledger row per attempt with `attempt`, `latency_ms` from a monotonic timer,
         and outcome `timeout` or `error`. Every other exception fails at once (outcome
         `error`).
    8. After the last attempt (or at once for a non-retryable error or a `retry_exempt` node)
       raise `NodeAttemptsExhausted(node, type(exc).__name__) from exc` (CROSS-PLAN R3: `__cause__`
       kept so P04 can assert `error_type == "ApprovalActFailed"` and the cause chain at graph
       level). The exception's own `str()` holds only `node` and `error_type`; the guard never
       logs or exports the cause's message (logs and spans carry `error.type` and a closed
       `reason_code` only, S05-AC-22). LangGraph keeps the checkpoint and the run stays `running`
       (or `awaiting_approval`); no alert (S05-AC-17).
    9. On success, `validate_usage` the update's `usage`. Write the ledger row (outcome `ok`, or
       `refused_budget` when `usage.refused` is set). `model` comes from `usage.models`
       (CROSS-PLAN P23): `"none"` when empty, the id when there is one, otherwise the sorted
       ids joined with `,` and capped at 64. Then set the span attributes, including
       `relay.models` as `id=count` pairs in sorted order: counts from a closed node-to-state-key map (`offers`, `new_offer_ids`,
       `normalised`, `valuations`, `candidates`, `verdicts`, `opportunities`, `dropped`), tokens,
       cost, model, `stacker_version` (from `valuations` values), remaining budget.
    10. Add `steps: 1` to the update (the node already returns its own `usage` delta, A8.1, so it
        is not added twice). If `usage.refused` is set, add `stop_reason` from `refusal_stop`,
        `mark_run(stopped)` and one `budget` alert (S05-AC-13).
    11. Re-raise `langgraph.errors.GraphBubbleUp` (interrupts, `ParentCommand`) and
        `asyncio.CancelledError` untouched, before any retry handling. A body that interrupts
        writes ledger outcome `ok` with zero usage and span `relay.reason_code=interrupted`.
    12. Logs carry node, `run_id`, outcome, `error.type` and a closed `reason_code` only.
  - `graph/nodes/trigger.py` replaces the P00 stub, keeping `make_trigger(policy: TriggerPolicy)
    -> NodeBody` (CROSS-PLAN P2: no deps, values in the policy). The body reads `ctx.run_id` and
    `ctx.source`; if `budget` is already in the state it returns `{}`; otherwise it takes
    `started_at` from `parse_run_id(ctx.run_id)` (A14; the run id timestamp is the trigger-time
    clock, SPEC-05 Run id), applies `resolve_limits(policy.global_limits,
    policy.sources[source])` and `make_budget`, and returns `{"budget": budget}` only. It writes
    no store and no alert and needs no `OpsClient`, `FeedsClient` or model (AC-1, SEC-Q1,
    SEC-Q2).
- Owned paths: `src/relay_sourcing/graph/guard.py`, `src/relay_sourcing/graph/nodes/trigger.py`,
  `tests/unit/ops/conftest.py` (scripted bodies, chatty and canary content, `ops_graph(...)`
  factory over `build_graph(..., bodies=...)`), `tests/unit/ops/test_guard.py`,
  `tests/unit/ops/test_trigger.py`
- Depends-on: P05-T1
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - AC-1: `test_ac01_trigger_writes_source_and_budget_only`. The trigger body's update keys are
    exactly `{"budget"}` (the guard adds `steps`). `budget.started_at` equals the `run_id`
    timestamp; `deadline_at = started_at + RUN_DEADLINE_S`.
  - AC-13 (InMemorySaver):
    - One test per budget dimension: `test_ac13_token_budget_stops_run`,
      `test_ac13_cost_budget_stops_run`, `test_ac13_step_budget_stops_run`,
      `test_ac13_deadline_stops_run` (deadline via `StepClock`). Each ends with its `budget_*`
      `stop_reason`, and the body spy of the next node is never called.
    - `test_ac13_checkpoint_kept_and_alert`: `aget_state` still holds the last values and
      `next == ()`; exactly one `budget` alert row; `mark_run(stopped)` recorded on the
      `InMemoryOpsState`.
  - S05-AC-9: `test_s05_ac9_guard_check_order_and_accounting`. An ordered spy over the OpsState
    fake and the body records kill read, then ledger read, then the body. `steps` rises by 1 and
    `usage` by the body's delta, not twice.
  - S05-AC-12: `test_s05_ac12_limits_fixed_at_start_and_after_resume`. The budget after the
    trigger equals the settings tightened by overrides. After a node raises once and
    `ainvoke(None)` resumes, `model_dump_json()` of the budget is byte-identical.
  - S05-AC-13:
    - `test_s05_ac13_allowance_refusal_no_provider_call_and_stop`: the scripted scout calls
      `FakeChat` with `ctx.allowance` (then `allowance.after(usage)`) until refused; the FakeChat
      spy holds no call for the refused request; the run ends `budget_tokens` or `budget_cost`.
    - `test_s05_ac13_completed_work_kept`: offers emitted before the refusal are in the state.
  - S05-AC-14: `test_s05_ac14_consumed_never_above_limits`. Over the chatty source and 50 seeded
    random usage sequences, state usage `<=` limits and `OpsState.usage_totals <=` limits hold
    after every node.
  - S05-AC-16: `test_s05_ac16_step_budget_not_recursion_error`. With `max_steps=3` and
    `run_config(run_id, recursion_limit=recursion_limit_for(3))`, the run ends `budget_steps` and
    no `GraphRecursionError` escapes.
  - S05-AC-17: `test_s05_ac17_timeout_retry_then_resumable`. With
    `GuardPolicy(node_timeout_s=Decimal("0.05"), node_max_attempts=3)` (through
    `fake_graph_policies(guard=...)`) a body awaits longer than the timeout. There are 3
    attempts, the recorded sleeps are `[0.5, 1.0]`, three ledger rows have outcome `timeout`, and
    `ainvoke` raises `NodeAttemptsExhausted`. Afterwards `aget_state().next` holds the node, the
    run row is still `running`, and no alert exists. `test_s05_ac17_model_timeout_retried` and
    `test_s05_ac17_non_transient_not_retried` (a `ValueError` fails after one attempt).
    `test_s05_ac17_retry_set_and_exempt_nodes` (CROSS-PLAN P22):
    - with `node_max_attempts=3`, each of `TransientError`, `TimeoutError`, `ConnectionError`
      and `ModelTimeout` raised by a scripted `value` body gives 3 attempts;
    - the same errors raised by a scripted `approval` body give exactly 1 attempt, 0 sleeps and
      `NodeAttemptsExhausted`;
    - a `RuntimeError` subclass (the shape of P04's `ApprovalActFailed`) gives 1 attempt in
      every node;
    - `GuardPolicy().retry_exempt == {"approval"}`.
    `test_s05_ac17_failure_surface_keeps_cause` (CROSS-PLAN R3): for a scripted `approval` body
    raising a local `class ApprovalActFailed(RuntimeError)` and a `value` body raising
    `TransientError("planted-canary")` three times, the graph-level `ainvoke` raises
    `NodeAttemptsExhausted` with `node` and `error_type` equal to `("approval",
    "ApprovalActFailed")` / `("value", "TransientError")`, `exc.__cause__` is the original
    exception, and neither `str(exc)` nor any captured log record or span attribute contains
    `planted-canary`.
  - S05-AC-28 / P23 (`test_s05_ac28_ledger_model_from_usage_models`): a body returning
    `UsageTotals(models={"fake/small": 2})` writes ledger `model == "fake/small"`, and one with
    two ids writes them sorted and comma-joined; the span carries the same value.
  - S05-AC-18: `test_s05_ac18_ops_state_unreadable_fails_step_resumable`. With
    `backing.fail("ops_state", "kill_state", ...)` the body spy is not called, `stop_reason` is
    `None`, no ledger row is written, and the node is still in `next`.
  - S05-AC-28: `test_s05_ac28_ledger_row_per_node_in_every_mode`, parametrised over
    `off|console`. Each guarded execution writes one row with every `NodeExecution` field.
  - S05-AC-32: `test_s05_ac32_resume_budget_reconciled_with_ledger`. The ledger holds spend of an
    attempt that crashed before its checkpoint. After resume the guard uses the ledger total and
    stops with `budget_cost` when that total reaches the limit.
  - S05-AC-10 (SEC-Q2): `test_s05_ac10_guard_and_trigger_have_no_ops_client`. No field of
    `GuardDeps` or `TriggerPolicy` (`dataclasses.fields` / `model_fields`) is typed `OpsClient`,
    and `make_trigger` takes only `policy`.
- Test command: `uv run pytest -q tests/unit/ops/test_guard.py tests/unit/ops/test_trigger.py -k "ac01 or ac13 or s05_ac9 or s05_ac10 or s05_ac12 or s05_ac13 or s05_ac14 or s05_ac16 or s05_ac17 or s05_ac18 or s05_ac28 or s05_ac32"`
- Known gotchas:
  - `GraphInterrupt` subclasses `Exception`. Catch `GraphBubbleUp` first and re-raise it, or
    approval interrupts become errors and get retried (R-01 §3, §7).
  - `build.py` sets no `RetryPolicy`/`TimeoutPolicy` (CROSS-PLAN P7); the guard owns both.
  - `asyncio.timeout` is cooperative. Bodies must be async and must not block (R-01 §5).
  - The wrapper exposes LangGraph's `(state)` signature (A8.6). Do not copy the body's signature
    onto it with `functools.wraps`; LangGraph inspects parameters.
  - With `durability="sync"` a node that raised writes no update, so its `steps` and usage never
    reach the state. Only the per-call `model_usage` ledger (P00 metering, A13.4) sees that spend,
    which is why S05-AC-32 uses the max.
  - The trigger has no budget in its input; `gate` gets `budget=None` and checks kills only. The
    P00 guard stub's zero allowance for a missing budget stays correct for the trigger.
  - `operator.add` reducers duplicate on re-run. The guard returns `steps: 1` only on a
    successful body.
  - Never read the wall clock; use `deps.now()` and `deps.sleep`. Latency uses
    `time.perf_counter`, reported only, never used for decisions.
  - Tests that need `model_usage` rows from model calls use the P00 metering wrapper (Open
    question 8) or seed `record_model_usage` directly.
  - `retry_exempt` is checked before any `deps.sleep`. Never infer it from `deadline_exempt`:
    `learn` is deadline-exempt but retryable.

### P05-T5: Guard in approval branches, kill switch and run-level telemetry
- Action:
  - Extend `graph/guard.py` for `Send` branches and the learn join.
    - The approval input is `ApprovalInput` (A8.3: `run_id`, `source`, `offer_id`,
      `opportunity`, `budget`, `usage` snapshot, `steps`). The stop state comes from the run row
      because the payload is frozen at fan-out. Consumed comes from `max(payload usage, ledger)`
      (S05-AC-32). Kill and cost or token checks apply; deadline and steps do not
      (`policy.deadline_exempt`, S05-AC-15). `learn` reads `stop_reason` from its state as in T4.
    - `blocked_offer_ids` for a stop in an approval branch: the offers of this `run_id` whose card
      is `decided` (`DecisionStore.cards(["decided"])` filtered by `run_id`) and whose
      `approval_for(offer_id).action` is `approve` or `edit`. This is computed at alert time, so
      the list does not depend on which sibling branch raises the alert first. A branch blocked
      after the alert key exists is logged with `run_id` and `offer_id` only (S05-AC-34, X8).
      Automated-segment stops list `[]`.
    - The guard never updates the card and never touches `OpsClient` (SEC-Q2). The branch update
      never writes `budget` (BLUEPRINT §5.2). Spans of approval branches set `relay.offer_id`.
    - Approval branches are never retried in-process (`retry_exempt`, T4, CROSS-PLAN P22). A
      failed branch keeps its checkpoint, the run stays `awaiting_approval`, and P04's
      `resume.sweep` re-runs it (CROSS-PLAN R2: bounded by `RESUME_MAX_ATTEMPTS` through
      `bump_resume_attempts`, kill-gated); the scheduler's expiry-sweep child (T8) is what runs that
      sweep on schedule. The guard's kill check inside that re-run is the second gate.
  - Wire the real tracing adapter into graph-level tests and run the canary scenario:
    - The scripted scout emits offers whose titles, descriptions and URLs hold canary strings,
      plus copies of the BLUEPRINT §9 injection kinds built in `tests/unit/ops/conftest.py`.
    - Valuations carry canary comparable prices.
    - One body raises `ValueError("<canary-exception>")` once.
    - A fake secret sits in the env and in a prompt.
    - The test asserts that no canary appears in any exported span attribute or event, any
      `caplog` record (DEBUG, all loggers), or any alert row or post, and that every attribute
      key is in the allow-list (S05-AC-22, BLUEPRINT §10 safety scenario).
- Owned paths: `src/relay_sourcing/graph/guard.py`, `tests/unit/ops/test_guard_approval.py`,
  `tests/unit/ops/test_trace_content.py`
- Depends-on: P05-T3, P05-T4
- Skills: security, python-architecture
- Acceptance:
  - S05-AC-10:
    - `test_s05_ac10_global_kill_stops_all`: two sources' runs at their next node end
      `killed_global`.
    - `test_s05_ac10_source_kill_stops_one`: only that source ends `killed_source`; the other
      completes.
    - `test_s05_ac10_kill_blocks_po_after_approval`: two branches wait at interrupts and an
      approve decision is recorded. With the kill on, `Command(resume={iid: offer_id})` leaves
      zero `create_draft_po` and zero `post_confirmation` calls on the `SpyOpsClient`. The run
      ends `stopped killed_global` with one `kill` alert, and INV-AC10 holds.
  - S05-AC-15: `test_s05_ac15_approval_exempt_from_deadline_and_steps`. The clock passes the
    deadline and the step limit while branches wait; an approve then creates the PO and learn
    runs. With the cost consumed at the limit in the ledger, a resumed branch stops `budget_cost`.
  - S05-AC-31: `test_s05_ac31_stopped_run_skips_later_branches`.
    - Graph level: the kill stops the first resumed branch. The sibling re-executes in the same
      superstep and is also stopped (R-01 §3). After the kill is released, a further resume or
      `ainvoke(None)` calls no body, creates no PO and raises no second alert; `learn`'s body is
      skipped.
    - Guard level: with the run row `stopped` and the kill released, a wrapped approval call
      writes `skipped_stop` and calls no body.
  - S05-AC-34: `test_s05_ac34_blocked_approval_listed_no_later_po`.
    - The kill alert detail lists the approved `offer_id`, also when the sibling without a
      decision is ordered first.
    - After release, a resume and a fresh run of the same source (scripted dedup over the shared
      `InMemoryOfferStore`) give zero `create_draft_po` for it, and the decision is unchanged.
  - S05-AC-27:
    - `test_s05_ac27_one_alert_per_key_after_resume`: a budget stop followed by two resumes gives
      one alert row.
    - `test_s05_ac27_budget_alert`: the detail holds `stop_reason`, consumed, limit and node,
      and every value is an enum, id or number.
  - S05-AC-22: `test_s05_ac22_no_content_in_spans_logs_alerts` (canary scenario above, console
    mode routed to `InMemorySpanExporter`, `trace_content=False`).
  - S05-AC-24: `test_s05_ac24_one_span_per_node_shared_trace_id`. There is one `node.<name>` span
    per ledger row, and every span has the `run_id`-derived trace id, also across a
    crash-and-resume segment. Attributes include run id, source, node, step, attempt, outcome,
    tokens, cost and model.
  - S05-AC-26: `test_s05_ac26_exporter_and_slack_failure_do_not_change_run`. With a raising
    exporter and a raising poster, the final state equals the baseline run and one payload-free
    warning is logged per channel.
- Test command: `uv run pytest -q tests/unit/ops/test_guard_approval.py tests/unit/ops/test_trace_content.py -k "s05_ac10 or s05_ac15 or s05_ac22 or s05_ac24 or s05_ac26 or s05_ac27 or s05_ac31 or s05_ac34"`
- Known gotchas:
  - On every resume, all still-pending sibling branches re-execute up to their interrupt
    (R-01 §3). With the kill on, one resume stops every sibling. Assert that behaviour; do not
    fight it.
  - Resume only with an id map (`pending_interrupts(snapshot)`, A8.6).
  - `Send` branches see the payload, not the state. Never read `state["stop_reason"]` there; use
    the run row.
  - The `first_non_null` `stop_reason` reducer resolves parallel branch stops. The alert key
    de-duplicates the rest.
  - `caplog` must capture at DEBUG for the root logger. Third-party loggers (`langgraph`,
    `opentelemetry`) are included; if one echoes exception text, `wire_ops` lowers its level
    (T6), never the test.
  - The OTel provider is per test. Never set the global provider (cross-test leakage).

### P05-T6: Ops wiring and tracing modes
- Action: `bootstrap/wire_ops.py` replaces the P00 stub, keeping `provide(ctx: WireContext, *,
  decisions: DecisionStore) -> OpsWiring(guard, guard_policy, trigger_policy, ops_state, alerts,
  telemetry)` (A13.2).
  - Every non-secret value (guard, trigger, breaker, alert channel, tracing mode and content,
    `SLACK_MODE`) is read from `ctx.policy` (`PolicySettings`, CROSS-PLAN P16), identically in
    worker, decider and demo mode.
  - Only the secrets (`SLACK_BOT_TOKEN`, `LANGSMITH_API_KEY`) are read from `ctx.settings`
    (`WorkerSettings` or `SlackSettings`) as `SecretStr | None`; the worker's bot token only
    through `config.worker_bot_token(ctx.settings, ctx.policy)` (A3: `None` unless
    `policy.slack_mode` is socket/http).
  - `OpsState`: `PostgresOpsState(ctx.pools["app"])` when `ctx.pools` is given (CROSS-PLAN
    P17), otherwise `InMemoryOpsState(ctx.backing)`.
  - `Alerts`: `OpsAlerts(ops_state, now=ctx.now, poster=..., channel=...)`. The poster and the
    bot token are read only when `SLACK_MODE` is `socket|http`, `OPS_ALERT_CHANNEL` is set and the
    token is present (X18, BLUEPRINT §8).
  - `Telemetry`: `build_telemetry(...)` (T3); `ctx.stack.callback(telemetry.shutdown)`.
  - `GuardDeps(ops_state, alerts, telemetry, decisions, now=ctx.now, sleep=asyncio.sleep,
    jitter=None)` (no jitter: `RELAY_SEED` always has a value, so the spec's "fixed seed" rule
    always applies).
  - `GuardPolicy(node_timeout_s=Decimal(NODE_TIMEOUT_S), node_max_attempts=NODE_MAX_ATTEMPTS)`
    with the A4.6 defaults for retry timing, `deadline_exempt` and `retry_exempt` (P22).
  - `TriggerPolicy(sources, global_limits)`: `global_limits = BudgetLimits(RUN_MAX_TOKENS,
    RUN_MAX_COST_USD, RUN_MAX_STEPS, RUN_DEADLINE_S, MAX_ITEMS_PER_RUN, MAX_FETCHES_PER_RUN)`,
    all from `ctx.policy` (P16, so decider mode needs no defaults); `sources` = `ctx.sources`
    minus every source whose
    overrides are looser (`resolve_limits` raises), each removal logged with source id and field
    (S05-AC-12).
  - `configure_tracing(policy: PolicySettings, settings: WorkerSettings | SlackSettings)`
    (mode and `TRACE_CONTENT` from `policy`, the LangSmith key from `settings`):
    - Tracing env names (SEC-TRACE; SEC review 00-03 #8, 04-06 #1): `TRACING_ENV_NAMES =
      ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2",
      "LANGCHAIN_TRACING")`. When the mode is `langsmith` and `TRACE_CONTENT` is true, set all
      four to `"true"`; otherwise set all four to `"false"` (an explicit `false`, overriding
      ambient values, after P00's `open_runtime` has already removed them; PLAN-00 A13.1). Any
      `*_V2` variant can otherwise win over `LANGSMITH_TRACING`.
    - LangSmith caches env reads: `configure_tracing` runs inside `wire_ops.provide`, i.e. before
      `open_runtime` compiles the graph and before any tracer or `Client` is created, and after
      writing the variables it clears the langsmith env-read caches (`langsmith.utils.get_env_var`
      and `tracing_is_enabled` caches where the pinned 0.18.0 has them; spike once and pin the
      exact attribute names in the test, UNVERIFIED).
    - In the `true` case, construct `langsmith.Client(api_key=<SecretStr value>,
      hide_inputs=mask_tree, hide_outputs=mask_tree, hide_metadata=True)`, where `mask_tree`
      applies `mask_secrets` and the 4000-character cap to every string leaf, then call
      `langsmith.configure(client=client)`. A unit test verifies that `LangChainTracer().client`
      is that client (D16 runtime precedence). If that check cannot pass on the pinned release,
      auto-tracing stays off in every mode and the implementer reports it.
    - Register no LiteLLM callbacks and never import `litellm` here.
    - Raise the `opentelemetry` exporter loggers to ERROR.
  - Owner-only helper for `kill` and `ops-report` (PLAN-00 Q17): `open_ops_only(settings:
    WorkerSettings, *, stack: AsyncExitStack, now: Clock) -> tuple[OpsState, Alerts]`, which opens
    one app pool with `adapters.postgres.pool.open_pool(settings.database_url, name="ops")` and
    builds `PostgresOpsState` and `OpsAlerts` without compiling the graph or spawning MCP
    children. Without `DATABASE_URL` it raises a settings error naming `RELAY_DATABASE_URL`.
- Owned paths: `src/relay_sourcing/bootstrap/wire_ops.py`, `tests/unit/ops/test_wire_ops.py`,
  `tests/live/test_ops_langsmith.py`
- Depends-on: P05-T2, P05-T3, P05-T4
- Skills: security, python-architecture
- Acceptance:
  - S05-AC-25: `test_s05_ac25_tracing_modes_and_no_litellm_callbacks`. Parametrised over the four
    modes and `TRACE_CONTENT` true and false:
    - `off` builds no exporter and sets all four `TRACING_ENV_NAMES` to `false`.
    - `langsmith` with `TRACE_CONTENT=false` builds an OTLP exporter whose endpoint is the
      LangSmith OTel URL with an `x-api-key` header, and all four names are `false`; with
      `TRACE_CONTENT=true` they are `true`.
    - An AST scan of `src/relay_sourcing/bootstrap` and `src/relay_sourcing/adapters` finds no
      `litellm.callbacks`, `success_callback`, `failure_callback` or `_async_success_callback`;
      `litellm` is not in `sys.modules` after `provide`.
  - S05-AC-25: `test_s05_ac25_all_tracing_env_names_set` (SEC review 04-06 #1). With ambient
    `LANGSMITH_TRACING_V2=true`, `LANGCHAIN_TRACING_V2=true`, `LANGCHAIN_TRACING=true` and
    `LANGSMITH_TRACING=true` set by `monkeypatch`, for each mode other than `langsmith` with
    content (and for `langsmith` with `TRACE_CONTENT=false`), after `configure_tracing` all four
    names are `"false"` and `langsmith.utils.tracing_is_enabled()` (the pinned release's own
    check, cache cleared) is false; with `langsmith` and content all four are `"true"`. A call
    to `tracing_is_enabled()` made **before** `configure_tracing` (warming the cache with
    `true`) does not keep it enabled afterwards.
  - S05-AC-25: `test_s05_ac25_langsmith_hook_masks_auto_traces`. The configured client's
    `hide_inputs` and `hide_outputs` mask a content marker and a planted `lsv2_...` secret and
    cap strings at 4000. `LangChainTracer().client is client` (client construction only,
    `auto_batch_tracing=False` in the test; no network).
  - S05-AC-12: `test_s05_ac12_looser_source_removed_at_wiring` (the source is absent from
    `trigger_policy.sources` and one log record names it and the field).
  - S05-AC-27 and X18: `test_s05_ac27_slack_poster_built_only_in_socket_or_http`. In console
    mode the poster is `None` and the bot token is never read.
  - S05-AC-12 / CROSS-PLAN P16, P17 (`test_s05_ac12_wire_ops_policy_settings_and_pools`):
    - with `ctx.settings = settings_factory(SlackSettings)` (decider) and, as `ctx.policy`, a
      `PolicySettings` with `RUN_MAX_TOKENS=1234`, `MAX_ITEMS_PER_RUN=7` and
      `NODE_MAX_ATTEMPTS=2`,
      `trigger_policy.global_limits` and `guard_policy` carry those values;
    - `PostgresOpsState` is built on the object at `ctx.pools["app"]`;
    - `guard_policy.retry_exempt == {"approval"}`.
  - S05-AC-25 (live, opt-in, only on user request): `test_s05_ac25_langsmith_live` runs the demo
    fixture with `TRACING=langsmith` (`live_worker_settings`). The exporter reports success and
    the exported spans carry no `relay.content.*`.
- Test command: `uv run pytest -q tests/unit/ops/test_wire_ops.py -k "s05_ac12 or s05_ac25 or s05_ac27"` (live, on user request only: `uv run pytest -q -m live tests/live/test_ops_langsmith.py -k s05_ac25_langsmith`)
- Known gotchas:
  - `tests/conftest.py` strips `LANGSMITH_*`, `LANGCHAIN_*` and `OTEL_*`. Use
    `monkeypatch.setenv`/`delenv`, because `configure_tracing` mutates `os.environ`.
  - `LANGSMITH_HIDE_INPUTS=true` would blank everything. Do not set it; use the callable.
  - If an `anonymizer` is set, it runs before `hide_*`. Set none.
  - The `Langsmith-Project` header plus agent headers return HTTP 400 (R-05 §6). Send only
    `x-api-key`.
  - Settings are instantiated inside functions only (`settings_factory` in tests for both
    `WorkerSettings`/`SlackSettings` and `PolicySettings`, always `_env_file=None`).
  - The bot token and LangSmith key are `SecretStr`; call `.get_secret_value()` only inside the
    client constructor.
  - Use `rt.policies.trigger.sources` (validated) downstream, never the raw `rt.sources`, which
    still contains sources with looser overrides (the P00 loader does not reject them).

### P05-T7: `relay run`, run outcome bookkeeping and `relay kill`
- Action:
  - `bootstrap/run.py`:
    - `main(argv) -> int` parses `--source` from the unparsed argv tail (CROSS-PLAN P13), builds
      `WorkerSettings` (and `PolicySettings`, CROSS-PLAN P16) inside the function and opens
      `common.worker_runtime(settings, now=common.make_clock(policy), policy=policy)` with
      `settings = load_settings(WorkerSettings)` and `policy = load_settings(PolicySettings)`
      (A13.1, A3). Without `DATABASE_URL` it exits 1 with one line naming
      `RELAY_DATABASE_URL`.
    - Shared `run_source(rt, source, *, breaker_policy, origin) -> RunResult` (also used by
      schedule):
      1. Registry check against `rt.policies.trigger.sources`: unknown or `enabled: false`
         exits 2 with the id printed (S05-AC-2).
      2. `run_id = make_run_id(source, rt.now())` (A14).
      3. `gate_fire` over `kill_state(source)` and `get_breaker(source)`. A skip writes
         `mark_run(run_id, "skipped", skip_reason=...)` and exits 3, printing the cool-down end or
         kill scope (S05-AC-3). A `trial` takes the half-open breaker with `cas_breaker`; losing
         the race is a `skipped breaker_open`.
      4. `async with rt.ops_state.source_lease(source)`: `False` writes a `skipped overlap` row and
         exits 3 (S05-AC-4).
      5. `mark_run(run_id, "running", source=..., trial=...)`.
      6. Inside `async with rt.ops_state.run_lease(run_id)`, `await rt.graph.ainvoke({"run_id":
         run_id, "source": source}, run_config(run_id,
         recursion_limit=recursion_limit_for(limits.max_steps)), durability="sync",
         version="v2")`, where `limits = resolve_limits(global_limits, source_config)`.
      7. Catch every exception from the invocation and log its type only.
      8. Read `aget_state`; `classify_invocation(stop_reason, reached_end=not snapshot.next,
         all_pending_interrupted=...)` from the snapshot's tasks; `mark_run(status,
         stop_reason=..., totals=RunTotals(...))` (S05-AC-33).
      9. If the status is not `running`, apply the breaker outcome once:
         `record_breaker_outcome` (first wins), then `apply_outcome` and `cas_breaker` (re-read
         and retry on a lost CAS), then a `breaker` alert with `breaker_alert_key` when it opens.
      10. Print the summary line in the spec format. Exit 0 for `completed` or
          `awaiting_approval`; 1 for `stopped`, `failed` or still `running`.
    - It prints no stack trace, DSN or secret.
  - `bootstrap/kill.py`: `relay kill on [--source <id>] --reason <text>`, `relay kill off
    [--source <id>]` and `relay kill status`, on `wire_ops.open_ops_only` and
    `common.load_registry(policy)` (`policy = load_settings(PolicySettings)`, A13.1).
    - An unknown source or a missing reason on `on` exits 2.
    - The reason is capped at 200. `set_by = "os:" + getpass.getuser()` (capped at 64).
    - Engaging calls `set_kill(...)` (row and history) and raises one `kill` alert with key
      `kill:<scope>:<set_at>`.
    - Releasing writes the row and history and raises no alert; no run is restarted (S05-AC-11).
    - `status` prints the spec's table: global, source switches, and breakers per source.
- Owned paths: `src/relay_sourcing/bootstrap/run.py`, `src/relay_sourcing/bootstrap/kill.py`,
  `tests/unit/ops/test_run_cli.py`, `tests/unit/ops/test_kill_cli.py`,
  `tests/integration/test_ops_checkpoint.py`, `tests/integration/test_ops_kill.py`
- Depends-on: P05-T1, P05-T4, P05-T6
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-1:
    - `test_s05_ac1_run_cli_one_run_and_summary`: one `running` row then a final status, one
      invocation, and one summary line matching the spec regex.
    - `test_s05_ac1_run_id_format_and_parse`: the id matches the A4.1 `RunId` pattern and
      `parse_run_id` returns the source and timestamp.
  - S05-AC-2: `test_s05_ac2_unknown_or_disabled_source_exit_2`. No row is written and no
    invocation happens (`feed:chatty-fixture` is disabled in `config/sources.yaml`).
  - S05-AC-3: `test_s05_ac3_run_refused_when_breaker_open_or_killed`. Exit 3; the skipped row has
    reason `breaker_open`, `killed_global` or `killed_source`; the output names the cool-down end
    or the scope.
  - S05-AC-33: `test_s05_ac33_run_status_after_invocation`. Table: END reached, all branches at
    interrupts, one branch failed with siblings at interrupts (stays `running`), and a stop reason
    set. Each records the expected status on `InMemoryOpsState`.
  - S05-AC-7 and AC-2: `test_s05_ac7_run_outcome_updates_breaker`. Through `run_source`,
    budget-stopped runs count, a kill stop does not, and an `awaiting_approval` run resets.
  - S05-AC-27: `test_s05_ac27_breaker_open_alert`. The third failure opens the breaker with one
    `breaker` alert, and re-applying the same run's outcome raises none.
  - S05-AC-11: `test_s05_ac11_kill_cli_persists_and_alerts`. The row holds `os:<user>`, time and
    reason (a 250-character reason is stored as 200). Engaging gives one alert. Releasing gives
    no alert and starts nothing.
  - AC-13 (integration): `test_ac13_stop_keeps_postgres_checkpoint`. On `pg_saver` a cost stop
    leaves `aget_state` with `stop_reason=budget_cost`, the `runs` row `stopped` and one `alerts`
    row.
  - S05-AC-11 (integration): `test_s05_ac11_kill_seen_by_other_process`. A kill engaged through a
    `PostgresOpsState` on `pg_pool` is seen by a guard using `pg_second_pool` at its next node.
    The run ends `killed_source` and one kill alert row exists.
- Test command: `uv run pytest -q tests/unit/ops/test_run_cli.py tests/unit/ops/test_kill_cli.py -k "s05_ac1 or s05_ac2 or s05_ac3 or s05_ac7 or s05_ac11 or s05_ac27 or s05_ac33"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py`
- Known gotchas:
  - A failed branch makes `ainvoke` raise after the superstep while sibling interrupts stay
    pending (D17). Always classify from `aget_state`, never from the exception.
  - `durability="sync"` and `version="v2"` on every invocation (A8.6); never mix v1 and v2
    outputs.
  - A fresh `thread_id` per run; hold the run lease for the whole invocation, so the resume scan
    never treats a live run as orphaned.
  - Do not cache kill state anywhere.
  - Unit tests do not open Postgres: they call `run_source` with a runtime assembled from
    `fake_deps`/`fake_policies` and `InMemoryOpsState`, and `main` only for argument and exit-code
    paths with an injected runtime factory.
  - Monkeypatch `getpass.getuser()` per test; never globally.

### P05-T8: `relay schedule`
- Action: `bootstrap/schedule.py` defines `Scheduler(rt, *, settings, breaker_policy, clock,
  sleep, spawner, child_env_factory)` and `main(argv)` (`--once`). `settings` is the
  `WorkerSettings` (`RESUME_SCAN_S`, `RESUME_MAX_ATTEMPTS`, `SCHEDULE_MAX_CONCURRENT`, A2 "W");
  `EXPIRE_SWEEP_S`, `DATA_DIR` and the breaker values come from `rt.policy`.
  `child_env_factory: Callable[[ChildKind, Mapping[str, str]], dict[str, str]]` defaults to
  `functools.partial(common.child_env, settings=settings, policy=rt.policy,
  secrets=child_secrets)`, with `child_secrets = load_child_secrets("expire")` built in `main`
  (CROSS-PLAN R4, PLAN-00 Q30d: only the `expire` kind's fields, never a full `ChildSecrets`)
  and **only when `rt.policy.expire_sweep_enabled`**; with `EXPIRE_SWEEP_S=0` the scheduler
  loads no child secret at all.
  - Startup:
    - Use `rt.policies.trigger.sources` (looser sources already removed and logged by
      `wire_ops`).
    - Run the resume scan, then one expiry sweep (skipped when `EXPIRE_SWEEP_S=0`).
    - Every enabled source fires once, then every `schedule.every_s`.
  - Fires go through `run_source` (T7) on an `asyncio.Semaphore(SCHEDULE_MAX_CONCURRENT)` with a
    FIFO queue, so excess sources wait in fire order and none is skipped for capacity. Overlap is
    recorded `skipped` (S05-AC-4).
  - Resume scan, every `RESUME_SCAN_S`:
    - Under a global kill nothing is resumed; orphans of a killed source are skipped
      (S05-AC-10).
    - `list_resumable()`, then for each run whose `run_lease` can be acquired: if its source is
      removed or disabled, `mark_run(failed, failure_reason=source_unknown)` with one `failure`
      alert (`failure:<run_id>`) and no breaker change.
    - Otherwise, if `resume_attempts >= RESUME_MAX_ATTEMPTS`, `mark_run(failed,
      failure_reason=resume_attempts_exhausted)` with one `failure` alert and one breaker failure
      (`record_breaker_outcome` + `apply_outcome`).
    - Otherwise `bump_resume_attempts`, then `ainvoke(None, run_config(run_id,
      recursion_limit=...), durability="sync", version="v2")` under the run lease and the source
      lease, followed by the S05-AC-33 marking and the breaker outcome (S05-AC-19..21).
    - Runs that are `awaiting_approval`, `completed`, `stopped`, `failed` or `skipped` are never
      listed (S05-AC-20).
  - `EXPIRE_SWEEP_S=0` (CROSS-PLAN R4; `policy.expire_sweep_enabled is False`, A2) turns the
    scheduler's sweep off entirely: no startup sweep, no periodic spawn, no `load_child_secrets`
    call, and one startup log line `expiry sweep disabled (run relay expire separately)`. That is
    the deployment setting (`docs/deploy-modal.md`, P06; PLAN-00 Q11).
  - Expiry sweep, every `EXPIRE_SWEEP_S` (> 0) and also while killed: spawn the child through
    `common.spawn_cli_child([sys.executable, "-c", "import sys; from
    relay_sourcing.bootstrap.expire import main; sys.exit(main([]))"], env, cwd)` with `env =
    child_env_factory("expire", {})`, i.e. `common.child_env("expire", {}, settings=settings,
    policy=rt.policy, secrets=child_secrets)` (A13.3). The second argument is only the extra
    keys (CROSS-PLAN P17). The env holds:
    - every `PolicySettings` field (A13.3 `expire` row), with `*_FILE` / `*_DIR` paths
      absolute;
    - from the `expire` kind's `ChildSecrets`: `RELAY_DECIDER_DATABASE_URL`, and `RELAY_OPS_DATABASE_URL` for its
      ops-mcp child;
    - the bot token, only in socket/http mode; `RELAY_LANGSMITH_API_KEY` only when
      `policy.tracing == "langsmith"`;
    - the baseline keys;
    - never the worker's `RELAY_DATABASE_URL`.
    The `cwd` is
    a fresh directory under `DATA_DIR/run/` with no `.env` (S05-AC-30, D14, PLAN-00 Q11). The
    child's exit code is logged; a failing sweep never stops the scheduler. The per-kind
    `ChildSecrets` is constructed inside `main` and handed to `child_env` only; its values are
    never read, logged, parsed or used to connect here.
  - The sweep child runs P04's whole `resume.sweep`, which also re-runs `awaiting_approval` runs
    with an errored task (CROSS-PLAN R2; bounded by `RESUME_MAX_ATTEMPTS`, kill-gated). The
    scheduler's own resume scan keeps listing only `running` runs (`list_resumable`, S05-AC-20)
    and never lists `awaiting_approval` runs itself: discovery of those is the sweep's (PLAN-SPEC-04
    T5), so the scheduler needs no decider credential for R2.
  - `--once` runs one scan, one sweep and every due source once, waits for their automated
    segments (not the approvals), then exits 0. A startup error exits 1.
  - A tick that hits an `OpsState` error (`StoreUnavailable`) logs the type only, starts nothing
    and retries on the next tick. SIGINT and SIGTERM give a clean shutdown with telemetry flushed
    (runtime exit stack).
- Owned paths: `src/relay_sourcing/bootstrap/schedule.py`, `tests/unit/ops/test_schedule.py`,
  `tests/integration/test_ops_schedule.py`
- Depends-on: P05-T7
- Skills: python-architecture, security
- Acceptance:
  - AC-1: `test_ac01_schedule_fire_runs_only_that_source`. Two sources run on a fixed clock.
    Advancing past one interval starts exactly one run whose state `source` is that source, and
    the other source's scripted feed spy is not called.
  - AC-2:
    - `test_ac02_open_breaker_skips_until_cooldown`: after 3 failing runs, fires before
      `cooldown_until` give `skipped breaker_open` rows; the first fire after it is the trial.
    - `test_ac02_other_sources_unaffected`: the other source's runs and outputs are unchanged.
  - S05-AC-4:
    - `test_s05_ac4_overlap_skipped`: a fire during a running automated segment gives
      `skipped overlap`.
    - `test_s05_ac4_max_concurrent_waits`: 6 due sources with `max_concurrent=4` all start, and
      the last two start in fire order after slots free up.
  - S05-AC-5: `test_s05_ac5_paused_run_does_not_block_next_run`.
  - S05-AC-6: `test_s05_ac6_chatty_source_stopped_others_unchanged`. Chatty (test registry with
    `feed:chatty-fixture` enabled, `FakeFeedsClient` scripted with many items, `FakeChat`
    `cost_per_call`) and demo sources are scheduled together for 4 intervals. Every chatty run
    ends `budget_*`, and the breaker opens after 3. The demo runs' offers, opportunities and card
    spy calls equal the demo-only baseline.
  - S05-AC-10: `test_s05_ac10_kill_blocks_new_runs_and_orphan_resume`. Under a global kill, fires
    record `skipped killed_global` and orphans are not resumed. Under a source kill, only that
    source is skipped.
  - S05-AC-18: `test_s05_ac18_scheduler_tick_survives_ops_state_outage`.
  - S05-AC-19: `test_s05_ac19_orphan_resumed_completed_nodes_not_rerun`. The `value` body raises,
    leaving the run `running`. After a scan the call counts of trigger, scout, dedup and
    normalise stay at 1, the run completes, and the usage totals are not doubled.
  - S05-AC-20: `test_s05_ac20_scheduler_never_resumes_paused_or_ended`. A spy on `ainvoke(None)`
    holds no call for those statuses.
  - S05-AC-21:
    - `test_s05_ac21_resume_cap_marks_failed`: a run that fails on every resume ends `failed`
      after 3, with one `failure` alert and one breaker failure.
    - `test_s05_ac21_removed_source_marked_failed`: `failed source_unknown` with no breaker
      change.
  - S05-AC-30: `test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed`. Advancing the fixed
    clock by `EXPIRE_SWEEP_S` gives one spawn per interval, also under a global kill. With
    `RELAY_DATABASE_URL`, `RELAY_DECIDER_DATABASE_URL`, `RELAY_OPS_DATABASE_URL` and model keys in
    the monkeypatched env (`secrets=load_child_secrets("expire")` through the default
    `child_env_factory`), the
    spawned env keys are a subset of the A13.3 expire list plus the baseline, contain
    `RELAY_DECIDER_DATABASE_URL`, and never contain `RELAY_DATABASE_URL` or a model key. Every
    `RELAY_*_FILE` value in it is an absolute path (P17), and the `cwd` holds no `.env`.
  - S05-AC-30 / CROSS-PLAN R4 (`test_s05_ac30_scheduler_never_connects_with_child_urls`; SEC
    review 04-06 #3): with distinct sentinel URLs for `RELAY_DATABASE_URL`,
    `RELAY_DECIDER_DATABASE_URL` and `RELAY_OPS_DATABASE_URL` in the monkeypatched env,
    `schedule.main(["--once"])` runs with `adapters.postgres.pool.open_pool`,
    `psycopg.AsyncConnection.connect` and `psycopg_pool.AsyncConnectionPool.__init__` patched to
    record their conninfo (and return in-memory stand-ins) and `common.spawn_cli_child` patched to
    record `env`. Every recorded conninfo equals the worker sentinel; the decider and ops
    sentinels appear only in the env given to `spawn_cli_child`; a walk of the `Scheduler` and
    `Runtime` dataclass fields and pydantic models finds neither sentinel outside the
    `child_secrets` object; captured logs contain neither.
  - S05-AC-30 / CROSS-PLAN R4 (`test_s05_ac30_expire_sweep_zero_disables_sweep`): with
    `EXPIRE_SWEEP_S=0`, advancing the clock by several default intervals gives zero
    `spawn_cli_child` calls, `load_child_secrets` (spy) is never called, and the startup log
    line is present; the resume scan and the fires are unchanged.
  - S05-AC-4 (integration): `test_s05_ac4_single_flight_across_processes`. Two `Scheduler`
    instances on `pg_pool` and `pg_second_pool` run `--once` concurrently. Each source gets one
    run, and the other instance records `overlap`.
  - S05-AC-19 (integration): `test_s05_ac19_kill_worker_and_resume_postgres`.
    - A subprocess (`sys.executable -c <harness>`, the harness source held as a constant in the
      test module) runs a source with scripted bodies on the Postgres saver, blocks in `value`,
      and receives SIGKILL.
    - The status stays `running`. `Scheduler --once` in the test process resumes it.
    - The per-node call counts, appended to a file in `tmp_path`, stay at 1 for completed nodes,
      and the `model_usage` totals are unchanged.
- Test command: `uv run pytest -q tests/unit/ops/test_schedule.py -k "ac01 or ac02 or s05_ac4 or s05_ac5 or s05_ac6 or s05_ac10 or s05_ac18 or s05_ac19 or s05_ac20 or s05_ac21 or s05_ac30"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_schedule.py`
- Known gotchas:
  - Never `asyncio.sleep` on wall time in unit tests. The scheduler takes `clock` and `sleep`, and
    tests drive `tick()` directly with `StepClock`.
  - `--once` must await the automated segments, not the approvals.
  - The child `relay expire` must not inherit `os.environ`; the env comes from `child_env` only
    (SEC-SECRET). `bootstrap/expire.py` is P04's (wave 2); before it lands the child exits
    non-zero and the scheduler logs it.
  - Integration tests have TCP to 127.0.0.1 only (A16).
  - Under `--import-mode=importlib`, multiprocessing cannot pickle test-module functions; use a
    subprocess with `-c` and the source string. Do not reuse P00's `_crash_worker.py`.
  - The decider and ops URLs are passed through, never logged or parsed.

### P05-T9: Shared metric definitions, `report_rows`, `run_usage` and `relay ops-report`
- Action:
  - `domain/ops_metrics.py` (BLUEPRINT rev 5; ARCH-01; imports `domain.models` only): the X10
    definitions as pure functions over `OpsReportRows` (A4.8). `Figure(value, n)` (frozen;
    `value is None` when `n == 0`, rendered `no data`). Functions:
    - `offers_per_source(rows)`: `offers_first_seen` per source; n = that source's runs in
      `rows.runs` with status other than `skipped`.
    - `surfaced_per_run(rows)`: mean of `opportunities_per_run` over non-skipped runs (absent =
      0); n = those runs.
    - `approval_rate(rows)`: human (`via in {slack, console}`) decisions with `decided_at` in
      `[since, until)`: approved (`approve|edit`) / (approved + `reject`); n = the denominator;
      `no data` when `decisions_available` is false.
    - `cost_per_approved(rows)`: sum of `run_costs` over runs in `rows.runs` / approved human
      decisions whose `run_id` is one of those runs; n = the approved count.
    - `budget_stops_per_reason(rows)`: runs with status `stopped` and a `budget_*` reason, per
      reason; n = runs in the window.
    - `breaker_trips_per_source(rows)`: `breaker_alerts` per source; n = those alerts.
    - `breaker_states(rows)`: current `breakers`; n = sources.
    - `node_latency(rows)`: nearest-rank p50 and p95 (`ceil(p * n)`-th smallest) of `latency_ms`
      over `node_rows` with outcome other than `skipped_stop`, per node; n = rows.
    - `node_tokens_cost(rows)`: token and cost sums over the same rows, per node.
    - `run_cost_summary(usages: Sequence[RunUsage])`: cost and tokens per run (SPEC-06 S06-AC-26).
  - Complete `PostgresOpsState.report_rows(since, until)` (parameterised SELECTs) with the
    semantics pinned by PLAN-00 A4.8 (former Open question 1): `runs` started in `[since, until)`;
    `offers_first_seen` from `offers.first_seen_at` in the window; `opportunities_per_run` and
    `run_costs` (sum of `model_usage.cost_usd`) for those runs; `decisions` = 003 `decisions`
    joined to `opportunities.run_id`, for decisions decided in the window **or** on offers of
    those runs, only when `to_regclass('public.decisions')` is not null (else empty and
    `decisions_available=False`); `node_rows` = `run_budgets` with `started_at` in the window;
    `breaker_alerts` = `alerts` of kind `breaker` raised in the window; `breakers` = every
    `source_breakers` row.
  - Complete `PostgresOpsState.run_usage(window)`: one `RunUsage` per run started in the window
    with status other than `skipped`; tokens and cost summed from `model_usage`; `steps` from
    `runs.totals`.
  - Contract test for `report_rows` and `run_usage` over `[fake|postgres]` on one seeded data
    set; a fake mismatch is reported to PLAN-00, never patched.
  - `bootstrap/ops_report.py`: `relay ops-report [--since <Nd|Nh|Nm>]`, default `7d`, on
    `wire_ops.open_ops_only`. The window is `[now - since, now)` by the injected clock. It prints
    the spec layout (ids, counts, money only). An invalid duration exits 2.
- Owned paths: `src/relay_sourcing/domain/ops_metrics.py`,
  `src/relay_sourcing/adapters/postgres/ops_state.py` (complete `report_rows`, `run_usage`),
  `src/relay_sourcing/bootstrap/ops_report.py`, `tests/unit/ops/test_ops_metrics.py`,
  `tests/unit/ops/test_ops_report_cli.py`, `tests/integration/test_ops_report.py`
- Depends-on: P05-T1, P05-T2, P05-T6
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-29:
    - `test_s05_ac29_report_measured_with_n_and_no_data`: a frozen `OpsReportRows` with `demo`
      and `system` decisions, a decision outside the window on an in-window run, `skipped_stop`
      ledger rows and skipped runs. Every figure and its n equal hand-computed values; an empty
      window prints `no data`; `decisions_available=False` gives `no data` for both approval
      figures.
    - `test_s05_ac29_shared_metric_definitions`: `domain.ops_metrics` imports no I/O module (AST)
      and fixed inputs give fixed outputs; nearest-rank p50/p95 on `[1..10]` give 5 and 10.
    - `test_s05_ac29_since_parse_exit_2`.
    - `test_s05_ac29_report_rows_contract[fake|postgres]` and
      `test_s05_ac29_run_usage_contract[fake|postgres]`: one seeded data set gives equal rows.
  - S05-AC-29 (integration): `test_s05_ac29_report_over_postgres`. The same seeded rows through
    Postgres print the same figures. With 003 absent the approval figures read `no data`; with
    003 present (after P04) they equal the hand-computed values (skipped with a reason before P04
    lands, never deleted).
  - S05-AC-29 / CROSS-PLAN P31 (integration, `test_s05_ac29_learn_role_reads_report_rows`):
    - on a pool whose connections `SET ROLE relay_learn`, `PostgresOpsState.report_rows(since,
      until)` and `run_usage(window)` return the same rows as on the superuser pool;
    - neither method writes (the statement log holds SELECTs only), because P06's `relay eval`
      calls both on its `relay_learn` pool;
    - `get_breaker`'s lazy insert is never used by them.
- Test command: `uv run pytest -q tests/unit/ops/test_ops_metrics.py tests/unit/ops/test_ops_report_cli.py -k s05_ac29` and `uv run pytest -q -m "not integration" tests/integration/test_ops_report.py -k s05_ac29` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_report.py`
- Known gotchas:
  - P8: never change a metric definition to pass a test; definition changes need user approval.
    SPEC-06 imports these functions (X10).
  - Compute percentiles in Python from the rows, not with `percentile_disc`, so the fake and
    Postgres agree.
  - The window is half-open; `decided_at == until` is outside.
  - `report_rows` and `run_usage` are strictly read-only: no lazy `INSERT` (unlike
    `get_breaker`), no temp tables, no advisory locks. `relay_learn` has SELECT only on 001,
    003 and 004.
  - The exported names in `domain/ops_metrics.py` (`Figure`, `approval_rate`,
    `cost_per_approved`, `budget_stops_per_reason`, `breaker_trips_per_source`,
    `run_cost_summary`, and the rest above) are a cross-plan contract that P06 imports
    (CROSS-PLAN P9, P31). They must not move to `domain/budget.py`.
  - Two static queries for the 003 branch (checked with `to_regclass` first); no SQL built from
    strings (SEC-SQL).
  - The report prints ids, counts and money only (SEC-TRACE).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-1 | T4, T8 | `test_ac01_trigger_writes_source_and_budget_only`, `test_ac01_schedule_fire_runs_only_that_source` | unit |
| AC-2 | T1, T7, T8 | `test_ac02_breaker_opens_after_n_failures`, `test_ac02_open_breaker_skips_until_cooldown`, `test_ac02_other_sources_unaffected` (+ `test_s05_ac7_run_outcome_updates_breaker`) | unit |
| AC-13 | T4, T7 | `test_ac13_{token,cost,step}_budget_stops_run`, `test_ac13_deadline_stops_run`, `test_ac13_checkpoint_kept_and_alert`; `test_ac13_stop_keeps_postgres_checkpoint` | unit; integration |
| S05-AC-1 | T7 | `test_s05_ac1_run_cli_one_run_and_summary`, `test_s05_ac1_run_id_format_and_parse` | unit |
| S05-AC-2 | T7 | `test_s05_ac2_unknown_or_disabled_source_exit_2` | unit |
| S05-AC-3 | T7 | `test_s05_ac3_run_refused_when_breaker_open_or_killed` | unit |
| S05-AC-4 | T2, T8 | `test_s05_ac4_source_lease_exclusive`, `test_s05_ac4_overlap_skipped`, `test_s05_ac4_max_concurrent_waits`; `test_s05_ac4_single_flight_across_processes` | unit; integration |
| S05-AC-5 | T8 | `test_s05_ac5_paused_run_does_not_block_next_run` | unit |
| S05-AC-6 | T8 | `test_s05_ac6_chatty_source_stopped_others_unchanged` | unit |
| S05-AC-7 | T1, T7 | `test_s05_ac7_failure_counting_rules`, `test_s05_ac7_run_outcome_updates_breaker` | unit |
| S05-AC-8 | T1, T2 | `test_s05_ac8_half_open_single_trial`, `test_s05_ac8_half_open_trial_acquired_once` | unit; integration |
| S05-AC-9 | T1, T4 | `test_s05_ac9_gate_order_global_source_budget`, `test_s05_ac9_guard_check_order_and_accounting` | unit |
| S05-AC-10 | T4, T5, T8 | `test_s05_ac10_global_kill_stops_all`, `test_s05_ac10_source_kill_stops_one`, `test_s05_ac10_kill_blocks_po_after_approval`, `test_s05_ac10_kill_blocks_new_runs_and_orphan_resume`, `test_s05_ac10_guard_and_trigger_have_no_ops_client` | unit |
| S05-AC-11 | T2, T7 | `test_s05_ac11_kill_switch_row_and_history`, `test_s05_ac11_kill_cli_persists_and_alerts`; `test_s05_ac11_kill_seen_by_other_process` | unit; integration |
| S05-AC-12 | T1, T4, T6 | `test_s05_ac12_looser_override_refused`, `test_s05_ac12_limits_fixed_at_start_and_after_resume`, `test_s05_ac12_looser_source_removed_at_wiring`, `test_s05_ac12_wire_ops_policy_settings_and_pools` | unit |
| S05-AC-13 | T1, T4 | `test_s05_ac13_refusal_maps_to_budget_reason`, `test_s05_ac13_allowance_refusal_no_provider_call_and_stop`, `test_s05_ac13_completed_work_kept` | unit |
| S05-AC-14 | T1, T4 | `test_s05_ac14_allowance_arithmetic_never_negative`, `test_s05_ac14_consumed_never_above_limits` | unit |
| S05-AC-15 | T1, T5 | `test_s05_ac15_exempt_nodes_skip_deadline_and_steps`, `test_s05_ac15_guard_policy_default_exempt_set`, `test_s05_ac15_approval_exempt_from_deadline_and_steps` | unit |
| S05-AC-16 | T1, T4 | `test_s05_ac16_recursion_limit_exceeds_step_budget`, `test_s05_ac16_step_budget_not_recursion_error` | unit |
| S05-AC-17 | T1, T4 | `test_s05_ac17_backoff_delays`, `test_s05_ac17_timeout_retry_then_resumable`, `test_s05_ac17_model_timeout_retried`, `test_s05_ac17_non_transient_not_retried`, `test_s05_ac17_retry_set_and_exempt_nodes`, `test_s05_ac17_failure_surface_keeps_cause` | unit |
| S05-AC-18 | T2, T4, T8 | `test_s05_ac18_ops_state_unreadable_fails_step_resumable`, `test_s05_ac18_scheduler_tick_survives_ops_state_outage`; `test_s05_ac18_store_unavailable_on_connection_loss` | unit; integration |
| S05-AC-19 | T2, T8 | `test_s05_ac19_run_lease_detects_orphan`, `test_s05_ac19_orphan_resumed_completed_nodes_not_rerun`; `test_s05_ac19_kill_worker_and_resume_postgres` | unit; integration |
| S05-AC-20 | T2, T8 | `test_s05_ac20_list_resumable_only_running`, `test_s05_ac20_scheduler_never_resumes_paused_or_ended` | unit |
| S05-AC-21 | T8 | `test_s05_ac21_resume_cap_marks_failed`, `test_s05_ac21_removed_source_marked_failed` | unit |
| S05-AC-22 | T3, T5 | `test_s05_ac22_attribute_allow_list_enforced`, `test_s05_ac22_no_content_in_spans_logs_alerts` | unit |
| S05-AC-23 | T3 | `test_s05_ac23_trace_content_masked` | unit |
| S05-AC-24 | T3, T5 | `test_s05_ac24_trace_id_derived_from_run_id_across_segments`, `test_s05_ac24_one_span_per_node_shared_trace_id` | unit |
| S05-AC-25 | T6 | `test_s05_ac25_tracing_modes_and_no_litellm_callbacks`, `test_s05_ac25_all_tracing_env_names_set`, `test_s05_ac25_langsmith_hook_masks_auto_traces`; `test_s05_ac25_langsmith_live` | unit; live |
| S05-AC-26 | T3, T5 | `test_s05_ac26_exporter_failure_logged_without_payload`, `test_s05_ac26_slack_failure_keeps_alert_recorded`, `test_s05_ac26_exporter_and_slack_failure_do_not_change_run` | unit |
| S05-AC-27 | T2, T3, T5, T6, T7 | `test_s05_ac27_alert_key_unique`, `test_s05_ac27_one_alert_per_key_adapter`, `test_s05_ac27_slack_only_with_poster_and_channel`, `test_s05_ac27_one_alert_per_key_after_resume`, `test_s05_ac27_budget_alert`, `test_s05_ac27_breaker_open_alert`, `test_s05_ac27_slack_poster_built_only_in_socket_or_http`, `test_s05_ac27_alert_poster_protocol_local` | unit; integration |
| S05-AC-28 | T2, T4 | `test_s05_ac28_ledger_row_per_node_in_every_mode`, `test_s05_ac28_ledger_model_from_usage_models`; `test_s05_ac28_ledger_persisted`, `test_s05_ac28_migration_004_applies_out_of_order`, `test_s05_ac28_role_grants`, `test_s05_ac28_append_only_tables_no_update` | unit; integration |
| S05-AC-29 | T9 | `test_s05_ac29_report_measured_with_n_and_no_data`, `test_s05_ac29_shared_metric_definitions`, `test_s05_ac29_since_parse_exit_2`, `test_s05_ac29_report_rows_contract`, `test_s05_ac29_run_usage_contract`; `test_s05_ac29_report_over_postgres`, `test_s05_ac29_learn_role_reads_report_rows` | unit; integration |
| S05-AC-30 | T8 | `test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed`, `test_s05_ac30_scheduler_never_connects_with_child_urls`, `test_s05_ac30_expire_sweep_zero_disables_sweep` | unit |
| S05-AC-31 | T5 | `test_s05_ac31_stopped_run_skips_later_branches` | unit |
| S05-AC-32 | T1, T2, T4 | `test_s05_ac32_consumed_is_max_of_state_and_ledger`, `test_s05_ac32_usage_totals_from_ledger`, `test_s05_ac32_resume_budget_reconciled_with_ledger` | unit |
| S05-AC-33 | T1, T2, T7 | `test_s05_ac33_classify_invocation_table`, `test_s05_ac33_mark_run_transitions`, `test_s05_ac33_run_status_after_invocation` | unit |
| S05-AC-34 | T5 | `test_s05_ac34_blocked_approval_listed_no_later_po` | unit |

The `[fake]` contract cases in `tests/integration/test_ops_state.py` and
`tests/integration/test_ops_report.py` carry no marker and run in the default suite; their
`[postgres]` twins carry `integration`.

## Settled since the previous revision
Absorbed by PLAN-00 Appendix A or BLUEPRINT rev 5 (removed from Open questions): CR-1 (A8.2),
CR-2 (A8.6; values split into `GuardPolicy`, trigger takes `TriggerPolicy` only), CR-3 (A8.3),
CR-4 (A7, plus `run_usage`, implemented in T9), CR-5 (A4.8), CR-6 (A13.4), CR-7 (A9.2), CR-8
(A14), CR-9 (A2, A3), CR-10 (A13.1, A13.2), CR-11 (A10; tighten-only check stays in P05), CR-12
(A1), CR-13 (A11), CR-14 (A6), CR-15 (A8.6 `run_config`), CR-16 (A16, A9.1 `only`); OQ-4 and OQ-7
(BLUEPRINT rev 5 §2), OQ-5 (BLUEPRINT rev 5 §8; residual in Open question 6), OQ-6 (A13.3), OQ-10
(A4.8 `decisions_available`), OQ-11 (A10), OQ-14 (PLAN-00 Q24; pinned by the T6 test).

Defaults accepted by CROSS-PLAN P15 and now plan text: zero valid scout offers is breaker-neutral
(the AC wins over the "empty feed" edge-case row); the breaker outcome is counted once per run at
the end of the automated segment (`breaker_outcomes`); an interrupting execution writes ledger
outcome `ok` with zero usage; canary copies of the §9 injection kinds are built in P05 tests; wave-1
tests use scripted bodies and P06's e2e covers the real nodes; the 003 branch of the report is
verified after P04; `relay run` exits 1 when the run stays `running`; `run`, `schedule`, `kill`
and `ops-report` need Postgres. Plan choices made in this revision: the ledger is append-only with
a surrogate key (`NodeExecution` has no branch key); the trigger takes `started_at` from the run
id; jitter is always off (`RELAY_SEED` always has a value); `blocked_offer_ids` is computed from
the run's decided cards, independent of branch order.

## Open questions

Resolved in revision 4 and removed from the table:
- 1, by PLAN-00 A4.8 / A11: the `OpsReportRows` content rules and `RunUsage` semantics are
  pinned in Appendix A and bind the fake; T9's `[fake|postgres]` contract tests check them;
- 8, by PLAN-00 A13.4: the metering wrapper signatures are pinned (`metered_chat(inner, *,
  ops_state, telemetry, now, trace_content, new_call_id=...)`), and `fake_graph_deps` applies
  no metering; S05-AC-14 / S05-AC-32 tests wrap `FakeChat` with `metered_chat` or seed
  `OpsState.record_model_usage` directly;
- 10, by PLAN-00 A13.1/A13.2: `WireContext.policy` and `Runtime.policy`; `worker_runtime(...,
  policy=None)` loads the policy when not given.

Resolved in revision 3 and removed from the table:
- 2, by CROSS-PLAN P22: the fake drops `awaiting_approval -> running`, and the T2 contract
  table keeps that transition illegal;
- 3, by P22: the guard retry set includes `ModelTimeout`, plus `retry_exempt = {"approval"}`;
- 4, by P23: `UsageTotals.models` gives the ledger and span model;
- 5, by P17: pool keys `"app"` and `"checkpoint"`;
- 7, by P16: `PolicySettings` holds the trigger limits in every process.

PLAN-SPEC-06 finding 9 is closed:
- (a) the T2 004 grants plus `test_s05_ac28_role_grants`;
- (b) `run_usage` in T9 plus the contract test and `test_s05_ac29_learn_role_reads_report_rows`;
- (c) T9's `domain/ops_metrics.py`.

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 6 | **Residual of old OQ-5 (BLUEPRINT §8).** Rev 5 grants the decider role INSERT on `run_budgets` and `alerts`. `OpsAlerts` also marks Slack delivery in decider processes (socket/http), which needs UPDATE on `alerts.delivered`, and the `run_budgets` surrogate key needs USAGE on its sequence. | 004 grants `relay_decider` UPDATE (`delivered`) on `alerts` and USAGE on the `run_budgets` sequence (T2, tested by `test_s05_ac28_role_grants`); BLUEPRINT §8 records it at the next revision. | Without it, alert delivery marking in `serve-slack`/`decide`/`expire` fails (alert stays recorded; S05-AC-26 behaviour). |
| 9 | **Dependency on PLAN-00 Q11 (Gate 2; SEC review 04-06 #2).** The user decision and its only wording are PLAN-00 **Q11**; this plan cites it and does not restate or characterise it. P05's part of the R4 hardening: `load_child_secrets("expire")` only when the sweep is enabled, `EXPIRE_SWEEP_S=0` turns the sweep off, and `test_s05_ac30_scheduler_never_connects_with_child_urls`. | Implement A13.3 as pinned and hardened by R4; if Gate 2 rejects Q11, the alternative is the one Q11 states (S05-AC-30 is re-planned). | S05-AC-30; SEC-SECRET posture. |

## Definition of done
Per-phase gate (CROSS-PLAN R5, PLAN-00 Q30e; wave 1 shares one tree, so P05's gate covers its own
paths plus `tests/unit/foundation` without `whole_tree` tests; whole-tree `mypy src`,
`lint-imports` and every `whole_tree` test run post-wave; a failure inside a sibling's path is
reported, not fixed):
- [ ] `uv run ruff check src/relay_sourcing/domain/budget.py src/relay_sourcing/domain/breaker.py src/relay_sourcing/domain/ops_metrics.py src/relay_sourcing/graph/guard.py src/relay_sourcing/graph/nodes/trigger.py src/relay_sourcing/adapters/tracing.py src/relay_sourcing/adapters/alerts.py src/relay_sourcing/adapters/postgres/ops_state.py src/relay_sourcing/bootstrap/wire_ops.py src/relay_sourcing/bootstrap/run.py src/relay_sourcing/bootstrap/schedule.py src/relay_sourcing/bootstrap/kill.py src/relay_sourcing/bootstrap/ops_report.py tests/unit/ops tests/integration/test_ops_state.py tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py tests/integration/test_ops_schedule.py tests/integration/test_ops_report.py tests/live/test_ops_langsmith.py` (`migrations/004_ops.sql` is checked by the T2 migration tests)
- [ ] `uv run ruff format --check` on the same Python paths
- [ ] `uv run mypy --follow-imports=silent src/relay_sourcing/domain/budget.py src/relay_sourcing/domain/breaker.py src/relay_sourcing/domain/ops_metrics.py src/relay_sourcing/graph/guard.py src/relay_sourcing/graph/nodes/trigger.py src/relay_sourcing/adapters/tracing.py src/relay_sourcing/adapters/alerts.py src/relay_sourcing/adapters/postgres/ops_state.py src/relay_sourcing/bootstrap/wire_ops.py src/relay_sourcing/bootstrap/run.py src/relay_sourcing/bootstrap/schedule.py src/relay_sourcing/bootstrap/kill.py src/relay_sourcing/bootstrap/ops_report.py` (scoped aid; the binding `mypy src` and `lint-imports` run in the post-wave gate, PLAN-00 Q30e)
- [ ] `uv run pytest -q tests/unit/ops tests/integration/test_ops_state.py tests/integration/test_ops_report.py tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"` (the `[fake]` contract params live in the integration files)
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_state.py tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py tests/integration/test_ops_schedule.py tests/integration/test_ops_report.py` (every database from `pg_db_factory(only=["001_core", "004_ops"])`; the 003 branch of the report and the out-of-order 003 case run post-wave-2)
- [ ] `uv run pytest --collect-only -q -k "ac01 or ac02 or ac13 or s05_ac"` lists at least one test for every AC row above; `uv run pytest --collect-only -q -m live tests/live/test_ops_langsmith.py` lists `test_s05_ac25_langsmith_live`.
- [ ] Grep checks print nothing:
  - `grep -rn "OpsClient" src/relay_sourcing/graph/guard.py src/relay_sourcing/graph/nodes/trigger.py src/relay_sourcing/bootstrap/wire_ops.py`
  - `grep -rnE "datetime\.(now|utcnow)\(|time\.time\(" src/relay_sourcing/domain src/relay_sourcing/graph`
  - `grep -rnE "litellm" src/relay_sourcing/bootstrap/wire_ops.py src/relay_sourcing/adapters/tracing.py`
  - `grep -rnE 'f"(SELECT|INSERT|UPDATE|DELETE)' src/relay_sourcing/adapters/postgres/ops_state.py`
- [ ] Safety scenarios (BLUEPRINT §10) green: chatty source trips budget and breaker while others run (S05-AC-6); worker killed mid-run resumes (S05-AC-19 integration); no span, log or alert contains page text or comparable prices with `TRACE_CONTENT=false` (S05-AC-22).
- [ ] Post-wave full-tree gate (CROSS-PLAN R5, PLAN-00 Q30e; once for wave 1, after P01, P02, P03
      land): `uv run ruff check src tests`, `uv run lint-imports` (ARCH-01 for `domain.budget`,
      `domain.breaker`, `domain.ops_metrics`; ARCH-03 and SEC-Q2 for `graph.guard`,
      `graph.nodes.trigger`; ARCH-04 for `adapters.tracing`, `adapters.alerts`,
      `adapters.postgres.ops_state`; ADR-009 no `litellm` in `bootstrap`), `uv run mypy src`,
      `uv run pytest -q -m "not integration and not eval and not live"` (every `whole_tree`
      test included) and `docker compose up -d --wait && uv run pytest -q -m integration` are
      green.
- [ ] No file changed outside the P05 owned paths.
