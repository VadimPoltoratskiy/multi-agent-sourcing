# PLAN-SPEC-05: Ops (trigger, scheduler, guard, budgets, breakers, kill switch, alerts, tracing)
Spec: specs/SPEC-05-ops.md
Phases: P05
Execution mode: multi
Depends-on phases: P00

## Goal
Each configured source runs on its own schedule as its own run. A failing, hanging or runaway
source never blocks or changes another source. Every run is bounded by tokens, cost, steps and
deadline, and stops cleanly with its checkpoint kept and one operator alert. An operator can kill
everything or one source. A crashed worker resumes from its last checkpoint without counting
spend twice. Every node execution is measured in a durable ledger and, when tracing is on, in
spans that carry no untrusted text or private prices by default. The ops report is computed from
recorded rows only, with metric definitions shared with SPEC-06 (SPEC-05 Goals, AC-1, AC-2,
AC-13, S05-AC-1..34).

Binding inputs: BLUEPRINT rev 4 (§2 owned paths, §3 rules, §4 ports, §5.2-§5.5, §7, §8), SPEC-05
(approved), CLARIFICATIONS Parts A, B and D (X4, X6, X7, X8, X10, X16, X18, X20, D8, D14, D16,
D17, D18), R-01 (§3 interrupts and sibling re-execution, §4 checkpointer and crash resume, §5
timeouts and recursion limit), R-05 §6 (OTel, LangSmith). There is no `docs/INSIGHTS.md` yet.

**Assumed P00 contracts.** PLAN-00 is being written in parallel. This plan assumes the BLUEPRINT
§4 and §4.1 names, the SPEC-05 Contracts shapes, and the change requests CR-1..CR-16 under Open
questions. Where a CR is not adopted, its "Proposed default" column gives the fallback this plan
uses.

**Verified for D16** (researcher, from the pinned wheels; runtime precedence is still
UNVERIFIED and is pinned by a P05 unit test):
- `langsmith==0.18.0` `Client(hide_inputs=..., hide_outputs=..., hide_metadata=...)` accepts
  `bool | Callable[[dict], dict]` and applies them in `create_run` and `update_run` before upload.
- `langsmith.configure(client=...)` sets the process default client that langchain-core's
  `LangChainTracer` falls back to (`get_client()` -> `get_cached_client()`).
- `langsmith` is a hard transitive dependency of `langgraph` 1.3.4 (via `langchain-core>=1.4.7`).
- OTel 1.46.2 has `InMemorySpanExporter` and `SimpleSpanProcessor`. A caller-chosen trace id is
  set through a remote `NonRecordingSpan(SpanContext(...))` parent. `OTLPSpanExporter(...)`
  construction appears not to open sockets (UNVERIFIED at runtime).

## Phase P05: Ops (wave 1)
Owned paths (BLUEPRINT §2, expanded):
- `migrations/004_ops.sql`
- `src/relay_sourcing/domain/budget.py`, `src/relay_sourcing/domain/breaker.py`
- `src/relay_sourcing/graph/guard.py` (replaces the P00 pass-through stub; keeps its final signature)
- `src/relay_sourcing/graph/nodes/trigger.py` (replaces the P00 stub)
- `src/relay_sourcing/adapters/tracing.py`, `src/relay_sourcing/adapters/alerts.py`,
  `src/relay_sourcing/adapters/postgres/ops_state.py`
- `src/relay_sourcing/bootstrap/wire_ops.py` (replaces the P00 stub; keeps `provide` signature)
- `src/relay_sourcing/bootstrap/run.py`, `schedule.py`, `kill.py`, `ops_report.py`
- `tests/unit/ops/**`, `tests/integration/test_ops_*.py`, `tests/live/test_ops_*.py`

Not owned, read-only for P05: `config/sources.yaml` (P00; the `feed:chatty-fixture` entry and
the ops fields per CR-11), `migrations/001_core.sql` (`runs`, `model_usage`), `graph/build.py`
(guard application, stop routers, deps dataclasses), `graph/state.py`, `ports.py`,
`domain/models.py`, `domain/ids.py`, `adapters/fakes.py`, `bootstrap/common.py`, `config.py`,
`cli.py`, `tests/conftest.py`.

Concurrent phases in this wave (disjoint from P05; never edit these):
- **P01 scout**:
  - `fixtures/feeds/**`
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

**Test strategy for wave 1.** P01-P04 node bodies may not exist yet while P05 runs. Every P05
graph-level unit test therefore builds the real P00 topology with the real guard and trigger,
injects scripted node bodies for scout..learn through the P00 test hook (CR-2), and uses P00
fakes plus an `InMemorySaver`. The scripted bodies and the chatty and canary content live in
`tests/unit/ops/conftest.py`. The scripted approval body mimics the P04 contract: an idempotent
card post through the `OpsClient` spy, then `interrupt({"offer_id": ...})`, then
`DecisionStore.approval_for`, then `create_draft_po` on approve or edit. P06's e2e repeats the
cross-phase scenarios with real nodes (OQ-9).

### P05-T1: Pure budget and breaker rules
- Action: Implement the I/O-free decision logic in `domain` (ARCH-01: stdlib and pydantic only;
  no clock reads, because `now` is passed in; `Decimal` money).
  - `domain/budget.py`:
    - `resolve_limits(global_limits, source_cfg) -> BudgetLimits`. Overrides may only tighten.
      A looser value raises `LooserOverrideError(field, source)` (S05-AC-12).
    - `make_budget(limits, started_at) -> Budget`. `deadline_at = started_at + deadline_s`.
    - `consumed(state_usage, ledger_totals) -> Consumed`. The per-dimension max of tokens and
      cost (S05-AC-32).
    - `remaining(budget, consumed) -> Allowance`, floored at 0 (S05-AC-14).
    - `AUTOMATED_NODES = {trigger, scout, dedup, normalise, value, margin_risk, critic, rank}`.
      Every other node is deadline- and step-exempt (S05-AC-15).
    - `gate(kill, budget, consumed, steps, now, node) -> StopReason | None`. Evaluation order:
      global kill, source kill, tokens, cost, then steps and deadline for automated nodes only
      (S05-AC-9, S05-AC-15, S05-AC-16). The trigger has no budget yet, so only the kill checks
      apply to it.
    - `refusal_stop(usage) -> StopReason | None`: `refused=tokens` gives `budget_tokens`,
      `refused=cost` gives `budget_cost` (S05-AC-13, X4).
    - `validate_usage(usage)`: non-negative integers and a non-negative `Decimal`; anything else
      raises `UsageInvalid`, never counted as negative spend.
    - `classify_invocation(stop_reason, next_nodes, pending_tasks_all_interrupted) -> RunStatus`:
      `stopped`, `completed`, `awaiting_approval` or `running` (S05-AC-33).
    - `backoff_delays(max_attempts, initial=0.5, factor=2, cap=8, jitter: Callable | None)`.
      With a fixed seed the jitter is `None` (S05-AC-17).
    - `recursion_limit_for(max_steps) -> int`, equal to `max_steps + RECURSION_HEADROOM`. The
      headroom covers the approval, learn and END supersteps, so `budget_steps` always fires
      before `GraphRecursionError` (S05-AC-16, BLUEPRINT §5.5).
  - `domain/breaker.py`:
    - `BreakerPolicy(failures, cooldown_s)`.
    - `gate_fire(breaker, kill, now) -> FireDecision`. Results: `run`; `trial` when the
      breaker is open and the cool-down has ended; or `skip(reason in killed_global |
      killed_source | breaker_open, until | scope)`.
    - `classify_outcome(status, stop_reason, offers_emitted) -> failure | success | neutral`
      (S05-AC-7). `failed`, `budget_*` and `source_unavailable` are failures. Kill stops,
      skipped fires and zero-offer runs are neutral (OQ-1). An automated segment that ends
      without a stop is a success.
    - `apply_outcome(breaker, outcome, now, run_id, trial, policy) -> (BreakerState, opened: bool)`.
      Behaviour: the count reaches the threshold, then the breaker opens; a half-open success
      closes it; a half-open failure reopens it for a full cool-down (AC-2, S05-AC-8).
    - `breaker_alert_key(source, opened_at)`.
- Owned paths: `src/relay_sourcing/domain/budget.py`, `src/relay_sourcing/domain/breaker.py`,
  `tests/unit/ops/test_budget.py`, `tests/unit/ops/test_breaker.py`
- Depends-on: none (P00 landed: `Budget`, `Usage`, `Allowance`, `StopReason`, `SourceConfig` and
  the ops models of CR-5)
- Skills: python-architecture, security
- Acceptance:
  - AC-2: `test_ac02_breaker_opens_after_n_failures`. Three failures at `BREAKER_FAILURES=3`
    give state `open`, `opened=True` exactly once, and `cooldown_until = now + 1800 s`.
  - S05-AC-7: `test_s05_ac7_failure_counting_rules`. Table-driven over completed, failed,
    `budget_*`, `source_unavailable`, `killed_*`, skipped, zero offers and all-dropped, checked
    against the expected count.
  - S05-AC-8: `test_s05_ac8_half_open_single_trial`. Before the cool-down ends the fire is
    skipped. After it ends, the first fire is a `trial` and the breaker becomes `half_open`; a
    second fire while half-open is skipped. A trial success closes the breaker; a trial failure
    reopens it with a new `cooldown_until` and `opened=True`.
  - S05-AC-12: `test_s05_ac12_looser_override_refused`. A per-source `max_tokens` above the
    global value raises `LooserOverrideError` naming the field. Tighter values win.
  - S05-AC-9 and S05-AC-15 (pure parts):
    - `test_s05_ac9_gate_order_global_source_budget`: with every condition true the result is
      `killed_global`; without the global kill it is `killed_source`; then `budget_tokens`.
    - `test_s05_ac15_exempt_nodes_skip_deadline_and_steps`: `approval` and `learn` past the
      deadline and the step limit give `None`, but give a stop on kill or cost.
  - S05-AC-16 (pure): `test_s05_ac16_recursion_limit_exceeds_step_budget`.
  - S05-AC-13 (pure): `test_s05_ac13_refusal_maps_to_budget_reason`.
  - S05-AC-14 (pure): `test_s05_ac14_allowance_arithmetic_never_negative`. A seeded
    `random.Random(SEED)` property loop checks that `remaining` never goes below 0 and that
    `consumed` plus `remaining` equals the limit.
  - S05-AC-32 (pure): `test_s05_ac32_consumed_is_max_of_state_and_ledger`.
  - S05-AC-33 (pure): `test_s05_ac33_classify_invocation_table`.
- Test command: `uv run pytest -q tests/unit/ops/test_budget.py tests/unit/ops/test_breaker.py -k "ac02 or s05_ac7 or s05_ac8 or s05_ac9 or s05_ac12 or s05_ac13 or s05_ac14 or s05_ac15 or s05_ac16 or s05_ac32 or s05_ac33"`
- Known gotchas:
  - No `datetime.now()` in `domain` (grep recipe in the python-architecture skill).
  - Money is `Decimal`; compare costs with `Decimal`, never float.
  - `StopReason` is a closed enum from P00; do not add values.
  - The breaker outcome is counted once per run, at the end of its automated segment (OQ-2).

### P05-T2: Migration 004 and the Postgres `OpsState`
- Action:
  - `migrations/004_ops.sql` (ADR-013 plain SQL, `IF NOT EXISTS`, no reference to 002, 003 or
    005 tables, valid whether 003 applied before or after it). Tables:
    - `source_breakers`: `source` PK, `state` CHECK in `closed|open|half_open`,
      `consecutive_failures`, `opened_at`, `cooldown_until`, `last_run_id`, and `version` for
      compare-and-set.
    - `breaker_outcomes`: `run_id` PK, `source`, `outcome`, `at`. It makes counting
      once-per-run idempotent (OQ-4).
    - `kill_switch`: `scope` CHECK in `global|source`, `source` (NOT NULL for scope `source`),
      `engaged`, `reason` (<= 200), `set_by`, `set_at`, unique on `(scope, coalesce(source,''))`.
    - `kill_switch_history`: append-only.
    - `run_budgets`: one row per guarded execution with the S05-AC-28 fields. `outcome` CHECK
      in the ledger enum. Unique key `(run_id, node, branch_key, step, attempt, started_at)`,
      where `branch_key` is the `offer_id` for approval branches and `''` otherwise. Index on
      `(started_at)` and `(run_id)`.
    - `alerts`: `alert_key` PK, `kind` CHECK in `budget|breaker|kill|failure`, `run_id`,
      `source`, `detail jsonb`, `raised_at`, `delivered text[]`; index on `(kind, raised_at)`.
    - Conditional grants in a `DO` block:
      - `relay_app`: DML on every 004 table.
      - `relay_decider`: SELECT on all, plus INSERT on `run_budgets` and `alerts` and UPDATE
        `alerts.delivered`, because the guard runs inside resume-path invocations (OQ-5).
    - No SQL views (spec: 004 may apply before 003).
  - `adapters/postgres/ops_state.py`: `PostgresOpsState(pool)` implements every `OpsState`
    method of CR-4 with parameterised SQL only (SEC-SQL). Semantics:
    - Breaker updates use compare-and-set (`UPDATE ... WHERE version = %s RETURNING`), so a
      half-open trial is acquired once across processes (S05-AC-8).
    - `mark_run` enforces the run-status transitions of the spec's run-status diagram with a
      `WHERE status IN (...)` guard, and never downgrades `completed`, `stopped`, `failed` or
      `skipped`.
    - `record_alert` is `INSERT ... ON CONFLICT (alert_key) DO NOTHING RETURNING`; `None`
      means a duplicate (P4).
    - `record_node_execution` is `ON CONFLICT DO NOTHING`.
    - `usage_totals(run_id)` sums `model_usage`.
    - `source_lease(source)` and `run_lease(run_id)` are async context managers. Each holds
      `pg_try_advisory_lock(hashtextextended(%s, 0))` on a **dedicated** pool connection for the
      block and unlocks in `finally`. The run key is the `run_id` (= `thread_id`), the same key
      that P04's `thread_lock` uses, so a scheduler resume and a P04 resume of one thread are
      mutually exclusive. The source key is `'source:' || source`.
    - `list_resumable()` returns runs with status `running` and no `stop_reason`.
    - `bump_resume_attempts`.
    - `report_rows(since, until)` (T9 fills its query).
    - Kill-switch read and write (row plus history in one transaction).
  - Contract test parametrised over `["fake", pytest.param("postgres", marks=pytest.mark.integration)]`.
    The fake is the P00 in-memory `OpsState`. If the fake fails a case, report a blocker against
    PLAN-00 (CR-13); never patch it.
- Owned paths: `migrations/004_ops.sql`, `src/relay_sourcing/adapters/postgres/ops_state.py`,
  `tests/integration/test_ops_state.py`
- Depends-on: P05-T1
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-8: `test_s05_ac8_half_open_trial_acquired_once[fake|postgres]`. Two concurrent
    `gate_fire` and compare-and-set attempts after the cool-down give exactly one `trial`.
  - S05-AC-4: `test_s05_ac4_source_lease_exclusive[fake|postgres]`. A second holder of the same
    source lease gets `False` while the first holds it, and `True` after release.
  - S05-AC-19: `test_s05_ac19_run_lease_detects_orphan[fake|postgres]`. A lease held by another
    connection reads as "live"; once that connection closes, the lease is acquirable.
  - S05-AC-20: `test_s05_ac20_list_resumable_only_running[fake|postgres]`.
  - S05-AC-33: `test_s05_ac33_mark_run_transitions[fake|postgres]`. Illegal transitions are
    no-ops, for example `completed` to `running`.
  - S05-AC-32: `test_s05_ac32_usage_totals_from_ledger[fake|postgres]`.
  - S05-AC-11: `test_s05_ac11_kill_switch_row_and_history[fake|postgres]`. The row and the
    history both hold scope, `set_by`, `set_at`, and a reason capped at 200.
  - S05-AC-27 (integration): `test_s05_ac27_alert_key_unique`. A second insert with the same
    key returns duplicate, and the row count stays 1.
  - S05-AC-28 (integration):
    - `test_s05_ac28_ledger_persisted`: a row round-trips with every field.
    - `test_s05_ac28_migration_004_applies_out_of_order`: 001 then 004 applies on an empty DB;
      003 applied before 004 also works where present.
- Test command: `uv run pytest -q tests/integration/test_ops_state.py -k "s05_ac4 or s05_ac8 or s05_ac11 or s05_ac19 or s05_ac20 or s05_ac32 or s05_ac33"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_state.py`
- Known gotchas:
  - Advisory locks are re-entrant **per session**. Hold each lease on its own connection, never
    one shared with the try-lock caller (R-01 §4, R-05 §7.5).
  - The checkpointer pool (`autocommit`, `dict_row`) is separate from the app pool (R-05 §7.5).
  - `ON CONFLICT DO NOTHING RETURNING` returns no row on conflict; treat that as a duplicate
    (R-05 §7.14).
  - Multi-statement migration files take no bound parameters.
  - Roles may not exist yet when 004 applies (P00's 001 creates them per PLAN-SPEC-04 OQ-4).
    Guard each GRANT with `IF EXISTS (SELECT 1 FROM pg_roles ...)`.
  - The test DSN must be able to `SET ROLE` (P00 fixture).

### P05-T3: Tracing and alerts adapters
- Action:
  - `adapters/tracing.py` implements the `Telemetry` port (ARCH-04: no `config` import; settings
    values are passed in by `wire_ops`).
    - `build_telemetry(mode, trace_content, exporter=None, otlp_endpoint=None, otlp_headers=None)`.
      Mode `off` gives a no-op telemetry and builds no `TracerProvider`. `console` gives a
      `ConsoleSpanExporter`, or the injected exporter in tests. `otlp` gives an HTTP
      `OTLPSpanExporter` with the standard `OTEL_EXPORTER_OTLP_*` settings. `langsmith` gives an
      `OTLPSpanExporter(endpoint="https://api.smith.langchain.com/otel/v1/traces",
      headers={"x-api-key": <key>})`. A missing key refuses to start tracing (logged), never
      the run (Edge cases).
    - The adapter uses its own `TracerProvider` instance and never calls
      `trace.set_tracer_provider` (avoids global state in tests).
    - `span(node, run_id, ...)` opens `node.<node>` under a remote, non-recording parent. The
      parent's `trace_id` is derived from the first 16 bytes of `sha256(run_id)`, forced
      non-zero. The parent's `span_id` is derived from `(run_id, process segment nonce)`. So
      every span of a run shares one trace id, and each process segment is its own root
      (S05-AC-24).
    - The attribute allow-list is the spec's key set (a constant). Any other key is dropped and
      counted. `relay.rule` and `relay.reason_code` accept closed codes only. Values are ints,
      `Decimal`-as-string or enum strings.
    - `record_content(prompt, response)` attaches `relay.content.prompt` and
      `relay.content.response` only when `trace_content` is true. It applies
      `mask_content(text)` first: the SEC-SECRET regexes from the security skill are redacted,
      each value is capped at 4000 characters, and Slack payload keys (`response_url`,
      `trigger_id`, `token`) are never accepted (S05-AC-23).
    - `SafeExporter` wraps every exporter. An exception or a FAILURE result logs one warning
      per process with the exception type only; the payload is never logged (S05-AC-26). The
      `opentelemetry.exporter` loggers are raised to ERROR so their own messages cannot carry
      span payloads.
    - Spans are flushed (`force_flush`) at segment end; `shutdown()` runs on process exit.
  - `adapters/alerts.py` implements the `Alerts` port.
    - `OpsAlerts(store: OpsState, log, poster: SlackPoster | None, channel: str | None, now)`.
    - `alert(kind, key, run_id, source, detail)` first calls `store.record_alert`. On a
      duplicate it returns `False` and does nothing else. On a new row it writes one structured
      log line (enums, ids, counts, money; no free text).
    - It then posts to Slack only when a poster and a channel exist. The text is the spec's
      plain-text template, mrkdwn-escaped (`&`, `<`, `>`), posted with `unfurl_links=False` and
      `unfurl_media=False` and no blocks. It updates `delivered`.
    - A poster exception logs the delivery failure (type only) and leaves the alert recorded
      (S05-AC-26, S05-AC-27, SEC-SL).
    - `detail` is validated against a closed schema of enums, ids, counts, tokens, money and
      node names before storage (SEC-TRACE).
    - `slack_poster(token, base_url)` builds an `AsyncWebClient` with an explicit `base_url`
      through a lazy `slack_sdk` import inside the factory (TEST-01).
- Owned paths: `src/relay_sourcing/adapters/tracing.py`, `src/relay_sourcing/adapters/alerts.py`,
  `tests/unit/ops/test_tracing.py`, `tests/unit/ops/test_alerts.py`
- Depends-on: P05-T1
- Skills: security, python-architecture
- Acceptance:
  - S05-AC-23: `test_s05_ac23_trace_content_masked`. With `trace_content=True` the content
    attributes exist and are at most 4000 characters, and planted `sk-ant-...`, `xoxb-...` and
    `postgres://u:p@h` strings are redacted. With `False` there are no content attributes.
  - S05-AC-24: `test_s05_ac24_trace_id_derived_from_run_id_across_segments`. Two adapter
    instances (two segments) produce spans for the same `run_id` with an equal trace id
    (in-memory exporter) and different parents.
  - S05-AC-22 (adapter-level): `test_s05_ac22_attribute_allow_list_enforced`. A non-allow-listed
    key and a free-text `relay.reason_code` never reach the exporter.
  - S05-AC-26 (adapter-level):
    - `test_s05_ac26_exporter_failure_logged_without_payload`: a raising exporter produces
      one warning with no attribute values.
    - `test_s05_ac26_slack_failure_keeps_alert_recorded`.
  - S05-AC-27:
    - `test_s05_ac27_one_alert_per_key_adapter`: two `alert()` calls with one key give one
      row, one log line and one post.
    - `test_s05_ac27_slack_only_in_socket_or_http`: the poster is called only when a poster
      and a channel are present; the text is escaped and unfurl is off.
- Test command: `uv run pytest -q tests/unit/ops/test_tracing.py tests/unit/ops/test_alerts.py -k "s05_ac22 or s05_ac23 or s05_ac24 or s05_ac26 or s05_ac27"`
- Known gotchas:
  - `BatchSpanProcessor` drops spans unless flushed. Use `SimpleSpanProcessor` with the
    in-memory exporter in tests (R-05 §7.11).
  - The GenAI semconv names are in flux. Keep every attribute name in one constant table.
  - Use no `gen_ai.*` keys other than the allow-listed three.
  - Do not use `logger.exception`; a traceback carries the message text (S05-AC-22).
  - Unit tests run with sockets disabled, so never call `export()` against a real endpoint.
    For `otlp`/`langsmith` assert on the constructed exporter's endpoint and headers only.

### P05-T4: Guard core and trigger node
- Action:
  - `graph/guard.py` replaces the P00 pass-through with the final signature of CR-2:
    `wrap(node, body, deps: GuardDeps)`. It imports `domain`, `ports` and `langgraph` only
    (ARCH-03), and it is in the SEC-Q2 import-linter source list (it never touches
    `OpsClient`). Per execution, in this order:
    1. Read the run's stop state: state `stop_reason`, otherwise `OpsState.get_run(run_id)`
       when its status is `stopped`. If either is set, write one ledger row with outcome
       `skipped_stop`, return no body result and no alert (S05-AC-31).
    2. Read kill switches (global, then source).
    3. Compute consumed = `consumed(state usage, OpsState.usage_totals(run_id))` (S05-AC-32).
    4. `gate(...)` from T1. If any read in steps 1-3 fails, raise `GuardUnavailable` before the
       body: no `stop_reason`, no ledger row, the step fails and the run stays resumable
       (S05-AC-18).
    5. On a stop, return an update with `stop_reason`, call
       `OpsState.mark_run(run_id, "stopped", stop_reason=...)` (D18), raise one alert (`kill`
       or `budget`, key `<kind>:<run_id>`), and write ledger outcome `skipped_stop`.
    6. Otherwise open `Telemetry.span`. Run the body with
       `NodeContext(run_id, source, node, attempt, allowance=remaining(...), now)` (CR-1) inside
       `asyncio.timeout(NODE_TIMEOUT_S)`.
    7. Retry `TimeoutError`, `ConnectionError` and the P00 `TransientError` (CR-14) with
       `backoff_delays` through the injected `sleep`, up to `NODE_MAX_ATTEMPTS`. Write one
       ledger row per attempt with `attempt`, `latency_ms` from a monotonic timer, and outcome
       `timeout` or `error`.
    8. After the last attempt, raise `NodeAttemptsExhausted(node, error_type) from None`. The
       original message is dropped. LangGraph keeps the checkpoint and the run stays `running`;
       there is no alert (S05-AC-17).
    9. On success, validate the update's `usage` (`validate_usage`). Write the ledger row
       (outcome `ok`, or `refused_budget` when `usage.refused` is set) and set the span
       attributes: counts per node from a closed node-to-state-key map, tokens, cost, model,
       `stacker_version`, remaining budget.
    10. Add `steps: 1` to the update. The node already returns its usage (P00 convention, so it
        is not added twice). If `usage.refused` is set, add `stop_reason` from `refusal_stop`,
        `mark_run(stopped)` and a `budget` alert (S05-AC-13).
    11. Re-raise `langgraph.errors.GraphBubbleUp` (interrupts, `ParentCommand`) and
        `asyncio.CancelledError` untouched, before any retry handling. A body that interrupts
        writes ledger outcome `ok` with zero usage (OQ-3).
    12. Logs carry the node, `run_id`, outcome, `error.type` and a closed `reason_code` only.
  - `graph/nodes/trigger.py` replaces the P00 stub. `make_trigger(deps: TriggerDeps)` returns a
    node that reads `run_id` and `source` from the input, parses `started_at` from the `run_id`
    (`domain/ids.parse_run_id`, CR-8), applies `resolve_limits(global, sources[source])` and
    `make_budget`, and returns an update with only `budget`. The trigger writes no other key, no
    store and no alert. It needs no `OpsClient`, no `FeedsClient` and no model (AC-1, SEC-Q1,
    SEC-Q2).
- Owned paths: `src/relay_sourcing/graph/guard.py`, `src/relay_sourcing/graph/nodes/trigger.py`,
  `tests/unit/ops/conftest.py` (fake clock, scripted bodies, chatty and canary content, graph
  factory over the P00 test hook), `tests/unit/ops/test_guard.py`, `tests/unit/ops/test_trigger.py`
- Depends-on: P05-T1
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - AC-1: `test_ac01_trigger_writes_source_and_budget_only`. The trigger update keys are exactly
    `{"budget"}` (plus the guard's `steps`). `budget.started_at` equals the `run_id` timestamp;
    `deadline_at = started_at + RUN_DEADLINE_S`.
  - AC-13 (InMemorySaver):
    - One test per budget dimension: `test_ac13_token_budget_stops_run`,
      `test_ac13_cost_budget_stops_run`, `test_ac13_step_budget_stops_run`,
      `test_ac13_deadline_stops_run`. Each ends with its `budget_*` `stop_reason`, and the
      body spy of the next node is never called.
    - `test_ac13_checkpoint_kept_and_alert`: `aget_state` still holds the last values and
      `next == ()`; exactly one `budget` alert on the Alerts fake; `mark_run(stopped)` recorded.
  - S05-AC-9: `test_s05_ac9_guard_check_order_and_accounting`. An ordered spy over the OpsState
    fake and the body records the sequence kill reads, then budget reads, then the body. `steps`
    rises by 1 and `usage` by the body's `Usage`, not twice.
  - S05-AC-12: `test_s05_ac12_limits_fixed_at_start_and_after_resume`. The budget after the
    trigger equals the settings tightened by overrides. After a node raises once and
    `ainvoke(None)` resumes, `model_dump_json()` of the budget is byte-identical.
  - S05-AC-13:
    - `test_s05_ac13_allowance_refusal_no_provider_call_and_stop`: the scripted scout calls
      FakeChat until refused; the FakeChat spy holds no provider call for the refused request;
      the run ends `budget_tokens` or `budget_cost`.
    - `test_s05_ac13_completed_work_kept`: offers emitted before the refusal are in the state.
  - S05-AC-14: `test_s05_ac14_consumed_never_above_limits`. Over the chatty source and 50
    seeded random usage sequences, `state usage <= limits` and
    `OpsState.usage_totals <= limits` hold after every node.
  - S05-AC-16: `test_s05_ac16_step_budget_not_recursion_error`. With `RUN_MAX_STEPS=3` and
    `recursion_limit=recursion_limit_for(3)`, the run ends `budget_steps` and no
    `GraphRecursionError` escapes.
  - S05-AC-17: `test_s05_ac17_timeout_retry_then_resumable`. A body awaits longer than
    `NODE_TIMEOUT_S=0.05`. There are `NODE_MAX_ATTEMPTS` attempts, the recorded sleeps are
    `[0.5, 1.0]`, three ledger rows have outcome `timeout`, and `ainvoke` raises
    `NodeAttemptsExhausted`. Afterwards `get_state().next` holds the node, the run status is
    still `running`, and no alert exists.
  - S05-AC-18: `test_s05_ac18_ops_state_unreadable_fails_step_resumable`. With an OpsState fake
    raising on read, the body spy is not called, `stop_reason` is `None`, and the node is still
    in `next`.
  - S05-AC-28: `test_s05_ac28_ledger_row_per_node_in_every_mode`, parametrised over
    `off|console`. Each guarded execution writes one row with every listed field.
  - S05-AC-32: `test_s05_ac32_resume_budget_reconciled_with_ledger`. The ledger fake holds spend
    of an attempt that crashed before its checkpoint. After resume the guard uses the ledger
    total and stops with `budget_cost` when that total reaches the limit.
  - S05-AC-10 (SEC-Q2): `test_s05_ac10_guard_and_trigger_deps_have_no_ops_client`. The fields
    of `GuardDeps` and `TriggerDeps` (`dataclasses.fields`) contain no `OpsClient`.
- Test command: `uv run pytest -q tests/unit/ops/test_guard.py tests/unit/ops/test_trigger.py -k "ac01 or ac13 or s05_ac9 or s05_ac10 or s05_ac12 or s05_ac13 or s05_ac14 or s05_ac16 or s05_ac17 or s05_ac18 or s05_ac28 or s05_ac32"`
- Known gotchas:
  - `GraphInterrupt` subclasses `Exception`. Catch `GraphBubbleUp` first and re-raise it, or
    approval interrupts become "errors" and get retried (R-01 §3, §7).
  - `TimeoutPolicy` and `RetryPolicy` must not also be set on nodes in `build.py` (CR-2), or
    retries double.
  - `asyncio.timeout` is cooperative. Bodies must be async and must not block (R-01 §5).
  - The LangGraph node callable must expose `(state)` (optionally `config`). Do not copy the
    body's signature onto the wrapper with `functools.wraps`, because LangGraph inspects
    parameters.
  - With `durability="sync"` a node that raised writes no update, so its `steps` and usage never
    reach the state. Only the per-call `model_usage` ledger sees that spend, which is why
    S05-AC-32 uses the max.
  - The trigger has no budget in its input; skip the budget checks for it.
  - `operator.add` reducers duplicate on re-run. The guard returns `steps: 1` only on a
    successful body.
  - Never read the wall clock; use `deps.now` and the injected `sleep`. Latency uses
    `time.perf_counter`, which is not a clock read for decisions, and is reported only.

### P05-T5: Guard in approval branches, kill switch and run-level telemetry
- Action:
  - Extend `graph/guard.py` for `Send` branches.
    - The approval payload (CR-3) carries `run_id`, `source`, `offer_id`, `budget` and the usage
      snapshot. The stop state comes from the run row because the payload is frozen at fan-out.
      Consumed comes from the ledger max (S05-AC-32). Kill and cost or token checks apply; the
      deadline and steps do not (S05-AC-15).
    - When the guard stops a branch whose `DecisionStore.approval_for(offer_id)` is
      `approve`/`edit`, it lists that `offer_id` in `detail.blocked_offer_ids` of the run's stop
      alert. A branch blocked after the alert key exists is logged with `run_id` and `offer_id`
      only (S05-AC-34, X8).
    - The guard never updates the card and never touches `OpsClient` (SEC-Q2).
    - The branch update never writes `budget` (BLUEPRINT §5.2).
  - Wire the real tracing adapter into the graph-level tests. Run the canary scenario:
    - The scripted scout emits offers whose titles, descriptions and URLs hold canary strings,
      plus copies of the BLUEPRINT §9 injection kinds built in `tests/unit/ops/conftest.py`
      (OQ-8).
    - Valuations carry canary comparable prices.
    - One body raises `ValueError("<canary-exception>")` once.
    - A fake secret sits in the env and in a prompt.
    - The test asserts that no canary appears in any exported span attribute or event, any
      `caplog` record (DEBUG, all loggers), or any alert row or post.
    - Every attribute key is in the allow-list (S05-AC-22, BLUEPRINT §10 safety scenario).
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
      approve decision is recorded. With the kill on, `Command(resume={id: offer_id})` leaves
      zero `create_draft_po` and zero `post_confirmation` calls on the ops spy. The run ends
      `stopped killed_global` with one `kill` alert, and INV-AC10 holds.
  - S05-AC-15: `test_s05_ac15_approval_exempt_from_deadline_and_steps`. The clock passes the
    deadline and the step limit while branches wait; an approve then creates the PO and learn
    runs. With the cost consumed at the limit in the ledger, a resumed branch stops
    `budget_cost`.
  - S05-AC-31: `test_s05_ac31_stopped_run_skips_later_branches`.
    - Graph level: the kill stops the first resumed branch. The sibling re-executes in the same
      superstep and is also stopped (R-01 §3). After the kill is released, a further resume or
      `ainvoke(None)` calls no body, creates no PO and raises no second alert.
    - Guard level: with the run row `stopped` and the kill released, a wrapped approval call
      writes `skipped_stop` and calls no body.
  - S05-AC-34: `test_s05_ac34_blocked_approval_listed_no_later_po`.
    - The kill alert detail lists the approved `offer_id`.
    - After release, a resume and a fresh run of the same source (scripted dedup over the P00
      `OfferStore` fake) give zero `create_draft_po` for it, and the decision row is unchanged.
  - S05-AC-27:
    - `test_s05_ac27_one_alert_per_key_after_resume`: a budget stop followed by two resumes
      gives one alert row.
    - `test_s05_ac27_budget_alert`: the detail holds `stop_reason`, consumed, limit and node,
      and every value is an enum, id or number.
  - S05-AC-22: `test_s05_ac22_no_content_in_spans_logs_alerts` (canary scenario above, with
    `TRACING=console` routed to `InMemorySpanExporter` and `TRACE_CONTENT=false`).
  - S05-AC-24: `test_s05_ac24_one_span_per_node_shared_trace_id`. There is one `node.<name>`
    span per ledger row, and every span has the `run_id`-derived trace id, also across a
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
  - Resume only with an id map.
  - Send branches see the payload, not the state. Never read `state["stop_reason"]` there; use
    the run row.
  - The first-non-null `stop_reason` reducer resolves parallel branch stops. The alert key
    de-duplicates the rest.
  - `caplog` must capture at DEBUG for the root logger. Third-party loggers (`langgraph`,
    `opentelemetry`) are included; if one echoes exception text, `wire_ops` lowers its level
    (T6), never the test.
  - The OTel provider must be per-test. Never set the global provider (cross-test leakage).

### P05-T6: Ops wiring and tracing modes
- Action: `bootstrap/wire_ops.py` replaces the P00 stub, keeping the `provide` signature of
  CR-10.
  - Build `OpsState`: Postgres when a pool is given, otherwise the P00 in-memory fake for
    `relay demo` without `--postgres`.
  - Build `Alerts`. The Slack poster and the bot token are read only when `SLACK_MODE` is
    `socket|http` and `RELAY_OPS_ALERT_CHANNEL` is set (X18, BLUEPRINT §8).
  - Build `Telemetry` (T3).
  - Build `GuardDeps(ops_state, alerts, telemetry, decisions, now, sleep, node_timeout_s,
    node_max_attempts, jitter)`. Jitter is `None` when `RELAY_SEED` or `RELAY_NOW` is fixed.
  - Build `TriggerDeps(now, global_limits, sources)` from the validated registry. A source with
    a looser override is removed with a logged reason (S05-AC-12).
  - `configure_tracing(settings)`:
    - Set `os.environ["LANGSMITH_TRACING"]` to `"true"` only when mode is `langsmith` and
      `TRACE_CONTENT=true`; otherwise set it to `"false"`, overriding ambient values.
    - In the `true` case, construct `langsmith.Client(api_key=<SecretStr value>,
      hide_inputs=mask_tree, hide_outputs=mask_tree, hide_metadata=True)`, where `mask_tree`
      applies `mask_content` to every string leaf. Then call `langsmith.configure(client=client)`.
      A unit test verifies that the default `LangChainTracer().client` is that client
      (runtime precedence, D16). If that check cannot pass on the pinned release, auto-tracing
      stays off in every mode and the implementer reports it.
    - Register no LiteLLM callbacks and never import `litellm` here.
    - Quiet the `opentelemetry` exporter loggers to ERROR.
- Owned paths: `src/relay_sourcing/bootstrap/wire_ops.py`, `tests/unit/ops/test_wire_ops.py`,
  `tests/live/test_ops_langsmith.py`
- Depends-on: P05-T2, P05-T3, P05-T4
- Skills: security, python-architecture
- Acceptance:
  - S05-AC-25: `test_s05_ac25_tracing_modes_and_no_litellm_callbacks`. Parametrised over the
    four modes and `TRACE_CONTENT` true and false:
    - `off` builds no exporter and sets `LANGSMITH_TRACING=false`.
    - `langsmith` with `TRACE_CONTENT=false` builds an OTLP exporter whose endpoint is the
      LangSmith OTel URL with an `x-api-key` header, and `LANGSMITH_TRACING` is `false`.
    - With `TRACE_CONTENT=true` it is `true`.
    - An AST scan of `src/relay_sourcing/bootstrap` and `adapters` finds no `litellm.callbacks`,
      `success_callback`, `failure_callback` or `_async_success_callback` (no LiteLLM import in
      unit tests).
  - S05-AC-25: `test_s05_ac25_langsmith_hook_masks_auto_traces`. The configured client's
    `hide_inputs` and `hide_outputs` mask a content marker and a planted `lsv2_...` secret and
    cap strings at 4000. `LangChainTracer().client is client` (no network: client construction
    only, `auto_batch_tracing=False` in the test).
  - S05-AC-27 and X18: `test_s05_ac27_slack_poster_built_only_in_socket_or_http`. In console
    mode the poster is `None` and the bot token is never read.
  - S05-AC-25 (live, opt-in, only on user request): `test_s05_ac25_langsmith_live` runs the demo
    fixture with `TRACING=langsmith`. The exporter reports success and the exported spans carry
    no `relay.content.*`.
- Test command: `uv run pytest -q tests/unit/ops/test_wire_ops.py -k "s05_ac25 or s05_ac27"` (live: `uv run pytest -q -m live tests/live/test_ops_langsmith.py -k s05_ac25_langsmith`)
- Known gotchas:
  - `tests/conftest.py` strips `LANGSMITH_*` and `OTEL_*`. Use `monkeypatch.setenv` and
    `monkeypatch.delenv`, because `configure_tracing` mutates `os.environ`.
  - `LANGSMITH_HIDE_INPUTS=true` would blank everything. Do not set it; use the callable.
  - If an `anonymizer` is set, it runs before `hide_*` (research Q1). Set none.
  - The `Langsmith-Project` header plus agent headers return HTTP 400 (R-05 §6). Send only
    `x-api-key`.
  - Settings are instantiated inside functions only.
  - The bot token is `SecretStr`; pass `.get_secret_value()` only into the client constructor.

### P05-T7: `relay run`, run outcome bookkeeping and `relay kill`
- Action:
  - `bootstrap/run.py`:
    - `main(argv) -> int` parses `--source`, builds the worker runtime through
      `bootstrap/common.py` (CR-10) and calls `run_command(args, rt) -> int`.
    - Shared `run_source(rt, source, *, origin) -> RunResult` (also used by schedule):
      1. Registry check: unknown or disabled exits 2 with the id printed (S05-AC-2).
      2. `make_run_id(source, now())` (CR-8).
      3. `gate_fire` over `OpsState` kill and breaker. A skip writes a `skipped` row with its
         reason and exits 3, printing the cool-down end or kill scope (S05-AC-3).
      4. `source_lease`. A busy lease writes a `skipped overlap` row and exits 3 (S05-AC-4).
      5. Write the `running` row, with `trial` when half-open.
      6. Invoke inside `run_lease(run_id)`:
         `ainvoke({"run_id", "source"}, config(thread_id=run_id,
         recursion_limit=recursion_limit_for(budget.max_steps)), durability="sync")`.
      7. Catch every exception and log its type only.
      8. Read `aget_state` and `classify_invocation`, then `mark_run(...)` (S05-AC-33).
      9. If the automated segment ended (status not `running`), apply the breaker outcome once
         (`record_breaker_outcome`, then compare-and-set `apply_outcome`, then a `breaker`
         alert on opening with key `breaker:<source>:<opened_at>`).
      10. Print the summary line in the spec format. Exit 0 for `completed` or
          `awaiting_approval`, 1 for `stopped`, `failed` or still `running` (OQ-12).
    - It prints no stack trace, DSN or secret.
  - `bootstrap/kill.py`: `relay kill on [--source <id>] --reason <text>`,
    `relay kill off [--source <id>]` and `relay kill status`.
    - An unknown source or a missing reason on `on` exits 2.
    - The reason is capped at 200. `set_by = "os:" + getpass.getuser()`.
    - Engaging persists the row and history and raises one `kill` alert with key
      `kill:<scope>:<set_at>`.
    - Releasing writes the row and history and raises no alert; no run is restarted
      (S05-AC-11).
    - `status` prints the spec's table: global, source switches, and breakers per source.
- Owned paths: `src/relay_sourcing/bootstrap/run.py`, `src/relay_sourcing/bootstrap/kill.py`,
  `tests/unit/ops/test_run_cli.py`, `tests/unit/ops/test_kill_cli.py`,
  `tests/integration/test_ops_checkpoint.py`, `tests/integration/test_ops_kill.py`
- Depends-on: P05-T4, P05-T6
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-1:
    - `test_s05_ac1_run_cli_one_run_and_summary`: one `running` row then a final status, one
      invocation, and one summary line matching the spec regex.
    - `test_s05_ac1_run_id_format_and_parse`: the id matches
      `^run:(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$`
      and parses back to the source and timestamp.
  - S05-AC-2: `test_s05_ac2_unknown_or_disabled_source_exit_2`. No row is written and no
    invocation happens.
  - S05-AC-3: `test_s05_ac3_run_refused_when_breaker_open_or_killed`. Exit 3; the skipped row
    has reason `breaker_open`, `killed_global` or `killed_source`; the output names the
    cool-down end or the scope.
  - S05-AC-33: `test_s05_ac33_run_status_after_invocation`. Table: END reached, all branches at
    interrupts, one branch failed with siblings at interrupts (stays `running`), and a stop
    reason set. Each records the expected status on the OpsState fake.
  - S05-AC-7 and AC-2: `test_s05_ac7_run_outcome_updates_breaker`. Through `run_source`,
    budget-stopped runs count, a kill stop does not, and an `awaiting_approval` run resets.
  - S05-AC-27: `test_s05_ac27_breaker_open_alert`. The third failure opens the breaker with one
    `breaker` alert, and a repeat of the same outcome raises none.
  - S05-AC-11: `test_s05_ac11_kill_cli_persists_and_alerts`. The row holds `os:<user>`, time and
    reason (a 250-character reason is stored as 200). Engaging gives one alert. Releasing gives
    no alert and starts nothing.
  - AC-13 (integration): `test_ac13_stop_keeps_postgres_checkpoint`. On the P00
    `AsyncPostgresSaver` a cost stop leaves `aget_state` with `stop_reason=budget_cost`, the
    `runs` row `stopped` and one `alerts` row.
  - S05-AC-11 (integration): `test_s05_ac11_kill_seen_by_other_process`. A kill engaged through
    one `PostgresOpsState` pool is seen by a guard using a second, independent pool at its next
    node. The run ends `killed_source` and one kill alert row exists.
- Test command: `uv run pytest -q tests/unit/ops/test_run_cli.py tests/unit/ops/test_kill_cli.py -k "s05_ac1 or s05_ac2 or s05_ac3 or s05_ac7 or s05_ac11 or s05_ac27 or s05_ac33"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py`
- Known gotchas:
  - A failed branch makes `ainvoke` raise after the superstep while sibling interrupts stay
    pending (D17). Always classify from `aget_state`, never from the exception.
  - Use `durability="sync"` (R-01 §4).
  - Use a fresh `thread_id` per run.
  - Hold the run lease for the whole invocation, so the resume scan never treats a live run as
    orphaned.
  - Do not cache kill state anywhere.
  - Do not stub `getpass.getuser()` globally; monkeypatch it in tests.

### P05-T8: `relay schedule`
- Action: `bootstrap/schedule.py` defines
  `Scheduler(rt, clock, sleep, spawner, max_concurrent, resume_scan_s, expire_sweep_s,
  resume_max_attempts)` and `main(argv)` (`--once`).
  - Startup:
    - Load and validate the registry. An invalid or looser source is refused with a logged
      reason; the other sources continue.
    - Run the resume scan, then one expiry sweep.
    - Every enabled source fires once, then every `schedule.every_s`.
  - Fires go through `run_source` (T7) on an `asyncio.Semaphore(max_concurrent)` with a FIFO
    queue, so excess sources wait in fire order and none is skipped for capacity. Overlap is
    recorded `skipped` (S05-AC-4).
  - Resume scan, every `RESUME_SCAN_S`:
    - Under a global kill, nothing is resumed. Orphans of a killed source are skipped
      (S05-AC-10).
    - `list_resumable()`, then for each run whose lease can be acquired: if its source is
      removed or disabled, mark it `failed source_unknown` with a `failure` alert and no
      breaker change.
    - Otherwise, if `resume_attempts >= RESUME_MAX_ATTEMPTS`, mark it
      `failed resume_attempts_exhausted` with one `failure` alert and one breaker failure.
    - Otherwise `bump_resume_attempts`, then `ainvoke(None, cfg)` under the run lease and the
      source lease, followed by the S05-AC-33 marking and the breaker outcome (S05-AC-19..21).
    - Runs that are `awaiting_approval`, `completed`, `stopped`, `failed` or `skipped` are never
      listed (S05-AC-20).
  - Expiry sweep, every `EXPIRE_SWEEP_S` and also while killed:
    - Spawn the child `relay expire` through `common.spawn_cli_child`.
    - Its env allow-list is `RELAY_DATABASE_URL` set from the decider URL passthrough,
      `RELAY_OPS_DATABASE_URL`, `RELAY_SLACK_MODE`, `RELAY_NOW` and `RELAY_SEED` when set,
      `PATH`, and the bot token only in socket/http mode (S05-AC-30, D14, OQ-6).
    - The `cwd` has no `.env`.
  - `--once` runs one scan, one sweep and every due source once, waits for their automated
    segments, then exits 0. A startup error exits 1.
  - A tick that hits an `OpsState` error logs it (type only), starts nothing and retries on the
    next tick. SIGINT and SIGTERM give a clean shutdown with telemetry flushed.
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
  - S05-AC-6: `test_s05_ac6_chatty_source_stopped_others_unchanged`. Chatty and demo sources are
    scheduled together for 4 intervals. Every chatty run ends `budget_*`, and the breaker opens
    after 3. The demo runs' offers, opportunities and card spy calls equal the demo-only
    baseline.
  - S05-AC-10: `test_s05_ac10_kill_blocks_new_runs_and_orphan_resume`. Under a global kill,
    fires record `skipped killed_global` and orphans are not resumed. Under a source kill, only
    that source is skipped.
  - S05-AC-18: `test_s05_ac18_scheduler_tick_survives_ops_state_outage`.
  - S05-AC-19: `test_s05_ac19_orphan_resumed_completed_nodes_not_rerun`. The `value` body
    raises, leaving the run `running`. After a scan the call counts of trigger, scout, dedup and
    normalise stay at 1, the run completes, and the usage totals are not doubled.
  - S05-AC-20: `test_s05_ac20_scheduler_never_resumes_paused_or_ended`. A spy on `ainvoke(None)`
    holds no call for those statuses.
  - S05-AC-21:
    - `test_s05_ac21_resume_cap_marks_failed`: a run that fails on every resume ends `failed`
      after 3, with one `failure` alert and one breaker failure.
    - `test_s05_ac21_removed_source_marked_failed`: `failed source_unknown` with no breaker
      change.
  - S05-AC-30: `test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed`. Advancing the fixed
    clock by `EXPIRE_SWEEP_S` gives one spawn per interval, also under a global kill. The
    spawned env keys are a subset of the allow-list and contain the decider URL, never the
    worker `RELAY_DATABASE_URL`.
  - S05-AC-4 (integration): `test_s05_ac4_single_flight_across_processes`. Two `Scheduler`
    instances with separate pools on one Postgres run `--once` concurrently. Each source gets
    one run, and the other instance records `overlap`.
  - S05-AC-19 (integration): `test_s05_ac19_kill_worker_and_resume_postgres`.
    - A subprocess (`sys.executable -c <harness>`, with the harness source held as a constant
      in the test module) runs a source with scripted bodies on the Postgres saver, blocks in
      `value`, and receives SIGKILL.
    - The status stays `running`. `Scheduler --once` in the test process resumes it.
    - The per-node call counts, appended to a file in `tmp_path`, stay at 1 for completed
      nodes, and the `model_usage` totals are unchanged.
- Test command: `uv run pytest -q tests/unit/ops/test_schedule.py -k "ac01 or ac02 or s05_ac4 or s05_ac5 or s05_ac6 or s05_ac10 or s05_ac18 or s05_ac19 or s05_ac20 or s05_ac21 or s05_ac30"` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_schedule.py`
- Known gotchas:
  - Never `asyncio.sleep` on wall time in unit tests. The scheduler takes `clock` and `sleep`,
    and tests drive `tick()` directly.
  - `--once` must await the automated segments, not the approvals.
  - The child `relay expire` must not inherit `os.environ`. Build the env from the allow-list
    only (SEC-SECRET).
  - Integration tests re-enable TCP to 127.0.0.1 only (P00 fixture).
  - Under `--import-mode=importlib`, multiprocessing cannot pickle test-module functions; use a
    subprocess with `-c` and the source string.
  - The decider URL is passed through, never logged or parsed.

### P05-T9: `relay ops-report` and shared metric definitions
- Action:
  - Add the shared metric definitions to `domain/budget.py` (OQ-7) as pure functions over
    `OpsReportRows` (CR-5): offers per source, surfaced per run, approval rate (human
    `via in (slack, console)`, approved = `approve|edit`), cost per approved opportunity
    (usage-ledger cost), budget stops per reason, breaker trips per source, breaker state,
    per-node p50 and p95 by nearest rank excluding `skipped_stop`, and per-node tokens and cost.
    Each figure returns a value and its `n`; `n = 0` gives `no data`. SPEC-06 imports these
    functions (X10).
  - Implement `PostgresOpsState.report_rows(since, until)`: parameterised SELECTs over `runs`,
    `offers`, `opportunities`, `model_usage`, `run_budgets`, `alerts` and `source_breakers`.
    Decisions come from 003 only when `to_regclass('public.decisions')` is not null; otherwise
    an empty list, so the approval figures read `no data` (OQ-10).
  - `bootstrap/ops_report.py`: `relay ops-report [--since <Nd|Nh|Nm>]`, default `7d`. The window
    is `[now - since, now)` by the injected clock. It prints the spec layout. An invalid
    duration exits 2.
- Owned paths: `src/relay_sourcing/domain/budget.py` (append),
  `src/relay_sourcing/adapters/postgres/ops_state.py` (append), `src/relay_sourcing/bootstrap/ops_report.py`,
  `tests/unit/ops/test_ops_report.py`, `tests/integration/test_ops_report.py`
- Depends-on: P05-T2
- Skills: python-architecture, security
- Acceptance:
  - S05-AC-29:
    - `test_s05_ac29_report_measured_with_n_and_no_data`: seeded rows include `demo` and
      `system` decisions, `skipped_stop` ledger rows and skipped runs. Every figure and its n
      equal hand-computed values, and an empty window prints `no data`.
    - `test_s05_ac29_shared_metric_definitions`: the functions are importable from `domain`
      without I/O, and a frozen snapshot of `OpsReportRows` gives fixed outputs.
    - `test_s05_ac29_since_parse_exit_2`.
  - S05-AC-29 (integration): `test_s05_ac29_report_over_postgres`. The same seeded rows through
    Postgres give the same figures. When 003 is absent the approval figures read `no data`.
    When 003 is present (after P04) they equal the hand-computed values.
- Test command: `uv run pytest -q tests/unit/ops/test_ops_report.py -k s05_ac29` then `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_report.py`
- Known gotchas:
  - P8: never change a metric definition to pass a test; definition changes need user
    approval.
  - The nearest-rank percentile is `ceil(p * n)`-th smallest; in SQL that is
    `percentile_disc`, but compute it in Python from the rows so the fake and Postgres agree.
  - The window is half-open.
  - The report prints ids, counts and money only (SEC-TRACE).

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-1 | T4, T8 | `test_ac01_trigger_writes_source_and_budget_only`, `test_ac01_schedule_fire_runs_only_that_source` | unit |
| AC-2 | T1, T8 | `test_ac02_breaker_opens_after_n_failures`, `test_ac02_open_breaker_skips_until_cooldown`, `test_ac02_other_sources_unaffected` | unit |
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
| S05-AC-10 | T4, T5, T8 | `test_s05_ac10_global_kill_stops_all`, `test_s05_ac10_source_kill_stops_one`, `test_s05_ac10_kill_blocks_po_after_approval`, `test_s05_ac10_kill_blocks_new_runs_and_orphan_resume`, `test_s05_ac10_guard_and_trigger_deps_have_no_ops_client` | unit |
| S05-AC-11 | T2, T7 | `test_s05_ac11_kill_switch_row_and_history`, `test_s05_ac11_kill_cli_persists_and_alerts`; `test_s05_ac11_kill_seen_by_other_process` | unit; integration |
| S05-AC-12 | T1, T4 | `test_s05_ac12_looser_override_refused`, `test_s05_ac12_limits_fixed_at_start_and_after_resume` | unit |
| S05-AC-13 | T1, T4 | `test_s05_ac13_refusal_maps_to_budget_reason`, `test_s05_ac13_allowance_refusal_no_provider_call_and_stop`, `test_s05_ac13_completed_work_kept` | unit |
| S05-AC-14 | T1, T4 | `test_s05_ac14_allowance_arithmetic_never_negative`, `test_s05_ac14_consumed_never_above_limits` | unit |
| S05-AC-15 | T1, T5 | `test_s05_ac15_exempt_nodes_skip_deadline_and_steps`, `test_s05_ac15_approval_exempt_from_deadline_and_steps` | unit |
| S05-AC-16 | T1, T4 | `test_s05_ac16_recursion_limit_exceeds_step_budget`, `test_s05_ac16_step_budget_not_recursion_error` | unit |
| S05-AC-17 | T4 | `test_s05_ac17_timeout_retry_then_resumable` | unit |
| S05-AC-18 | T4, T8 | `test_s05_ac18_ops_state_unreadable_fails_step_resumable`, `test_s05_ac18_scheduler_tick_survives_ops_state_outage` | unit |
| S05-AC-19 | T2, T8 | `test_s05_ac19_run_lease_detects_orphan`, `test_s05_ac19_orphan_resumed_completed_nodes_not_rerun`; `test_s05_ac19_kill_worker_and_resume_postgres` | unit; integration |
| S05-AC-20 | T2, T8 | `test_s05_ac20_list_resumable_only_running`, `test_s05_ac20_scheduler_never_resumes_paused_or_ended` | unit |
| S05-AC-21 | T8 | `test_s05_ac21_resume_cap_marks_failed`, `test_s05_ac21_removed_source_marked_failed` | unit |
| S05-AC-22 | T3, T5 | `test_s05_ac22_attribute_allow_list_enforced`, `test_s05_ac22_no_content_in_spans_logs_alerts` | unit |
| S05-AC-23 | T3 | `test_s05_ac23_trace_content_masked` | unit |
| S05-AC-24 | T3, T5 | `test_s05_ac24_trace_id_derived_from_run_id_across_segments`, `test_s05_ac24_one_span_per_node_shared_trace_id` | unit |
| S05-AC-25 | T6 | `test_s05_ac25_tracing_modes_and_no_litellm_callbacks`, `test_s05_ac25_langsmith_hook_masks_auto_traces`; `test_s05_ac25_langsmith_live` | unit; live |
| S05-AC-26 | T3, T5 | `test_s05_ac26_exporter_failure_logged_without_payload`, `test_s05_ac26_slack_failure_keeps_alert_recorded`, `test_s05_ac26_exporter_and_slack_failure_do_not_change_run` | unit |
| S05-AC-27 | T2, T3, T5, T6, T7 | `test_s05_ac27_one_alert_per_key_adapter`, `test_s05_ac27_slack_only_in_socket_or_http`, `test_s05_ac27_one_alert_per_key_after_resume`, `test_s05_ac27_budget_alert`, `test_s05_ac27_breaker_open_alert`, `test_s05_ac27_slack_poster_built_only_in_socket_or_http`; `test_s05_ac27_alert_key_unique` | unit; integration |
| S05-AC-28 | T2, T4 | `test_s05_ac28_ledger_row_per_node_in_every_mode`; `test_s05_ac28_ledger_persisted`, `test_s05_ac28_migration_004_applies_out_of_order` | unit; integration |
| S05-AC-29 | T9 | `test_s05_ac29_report_measured_with_n_and_no_data`, `test_s05_ac29_shared_metric_definitions`, `test_s05_ac29_since_parse_exit_2`; `test_s05_ac29_report_over_postgres` | unit; integration |
| S05-AC-30 | T8 | `test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed` | unit |
| S05-AC-31 | T5 | `test_s05_ac31_stopped_run_skips_later_branches` | unit |
| S05-AC-32 | T1, T2, T4 | `test_s05_ac32_consumed_is_max_of_state_and_ledger`, `test_s05_ac32_usage_totals_from_ledger`, `test_s05_ac32_resume_budget_reconciled_with_ledger` | unit |
| S05-AC-33 | T1, T2, T7 | `test_s05_ac33_classify_invocation_table`, `test_s05_ac33_mark_run_transitions`, `test_s05_ac33_run_status_after_invocation` | unit |
| S05-AC-34 | T5 | `test_s05_ac34_blocked_approval_listed_no_later_po` | unit |

The unit-marked contract cases in `tests/integration/test_ops_state.py` (`[fake]` parameter)
run in the default suite. Their `[postgres]` twins carry the `integration` marker.

## Open questions
Change requests to PLAN-00 (CR-n) come first, then spec interpretations and cross-plan items (OQ-n).

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| CR-1 | **PLAN-00 (graph/state.py, build.py): node-body calling convention.** The guard must hand each body the `Allowance` computed from max(state, ledger) (S05-AC-14, S05-AC-32), plus the attempt and the clock. PLAN-SPEC-03 CR-5 proposes `Allowance.from_state(...)` inside nodes instead. | Bodies are `async def body(state, ctx: NodeContext) -> dict`. `NodeContext(run_id, source, node, attempt, allowance, now)` is a frozen dataclass in `graph/state.py`. The guard adapts bodies to LangGraph's `(state)` signature. `Allowance.after(usage)` (domain) reduces it between calls inside a node, which is compatible with P03 CR-5's second half. If `from_state` is chosen instead, the guard still gates at every boundary, but after a crash a node may spend up to the unreconciled difference (the S05-AC-14 risk is recorded). | P01, P02, P03 and P04 node signatures. |
| CR-2 | **PLAN-00 (build.py): guard application and test hook.** | `build_graph(deps, checkpointer, *, bodies: Mapping[str, NodeBody] \| None = None)` wraps **every** node as `guard.wrap(name, body, deps.guard)`. `bodies` overrides node bodies for tests only. `GuardDeps(ops_state: OpsState, alerts: Alerts, telemetry: Telemetry, decisions: DecisionStore, now, sleep: Callable[[float], Awaitable[None]], node_timeout_s, node_max_attempts, jitter: Callable[[float], float] \| None)`. `TriggerDeps(now, global_limits: BudgetLimits, sources: Mapping[str, SourceConfig])`. No `RetryPolicy` or `TimeoutPolicy` on any node (the guard owns retries and timeouts). The stop router runs after every node, including approval -> END. Stub `guard.wrap` passes through with `ctx` built from state. | T4 and T5 cannot run graph-level tests without the hook. |
| CR-3 | **PLAN-00 (state.py): approval `Send` payload.** | `ApprovalInput` TypedDict: `run_id`, `source`, `offer_id`, `opportunity`, `budget`, `usage` (snapshot at fan-out), `steps`. Aligns with PLAN-SPEC-04 OQ-8. | Without `run_id`, `budget` and `offer_id` the guard cannot check branches (S05-AC-10, 15, 31, 34). |
| CR-4 | **PLAN-00 (ports.py): exact `OpsState`, `Alerts`, `Telemetry` methods.** | See the table under this one. | T2 through T9. |
| CR-5 | **PLAN-00 (domain/models.py §4.1): ops models.** | `RunStatus`, `SkipReason` (`breaker_open\|killed_global\|killed_source\|overlap`), `FailureReason` (`resume_attempts_exhausted\|source_unknown`), `LedgerOutcome` (`ok\|skipped_stop\|refused_budget\|timeout\|error`), `AlertKind`, `KillSwitch`, `KillState`, `BreakerState` (with `version`), `RunRecord` (spec `runs` row), `NodeExecution` (ledger row), `AlertRecord`, `UsageTotals`, `BudgetLimits`, `OpsReportRows`. `Budget` holds the spec fields. `Usage(input_tokens>=0, output_tokens>=0, cost_usd>=0, model, refused: tokens\|cost\|None)`. `Allowance(remaining_tokens, remaining_cost_usd, run_id)` with `after(usage)`. A `TransientError` exception (CR-14). | Shared with P04 (`get_run`, `mark_run`) and P06 (`report_rows`). |
| CR-6 | **PLAN-00: per-call usage ledger (ADR-009, Gate 1 #18).** | `bootstrap/common.py` wraps every model-backed port (real and fake) in a metering decorator. After each call it writes one `model_usage` row (`run_id` from `Allowance.run_id`, node, call id, tokens, cost, model, at; idempotent on call id) through `OpsState.record_model_usage`. When `TRACE_CONTENT=true` it calls `Telemetry.record_content(prompt, response)`. | Without it S05-AC-32 has no durable source of truth and S05-AC-23 has no content path. P05 unit tests seed the ledger directly, so they still run. |
| CR-7 | **PLAN-00 (001): `runs` and `model_usage` columns.** | `runs`: `run_id` PK, `source`, `status` CHECK (6 values), `stop_reason`, `skip_reason`, `failure_reason`, `trial`, `resume_attempts`, `started_at`, `ended_at`, `totals jsonb`. Index `(status)` and `(source, started_at)`. `model_usage`: `call_id` PK, `run_id`, `node`, `model`, `input_tokens`, `output_tokens`, `cost_usd numeric`, `at`. Index `(run_id)`. | T2, T7, T9. |
| CR-8 | **PLAN-00 (domain/ids.py): run id helpers.** | `make_run_id(source, at) -> str` and `parse_run_id(run_id) -> (source, at)` per D8. P05 and P04 use them. Advisory keys stay in SQL (`hashtextextended(key, 0)`), as PLAN-SPEC-04 uses. | S05-AC-1; P04 thread parsing. |
| CR-9 | **PLAN-00 (config.py): `WorkerSettings` fields.** | All SPEC-05 settings with the Contracts defaults: `NODE_MAX_ATTEMPTS`, `RESUME_SCAN_S`, `RESUME_MAX_ATTEMPTS`, `SCHEDULE_MAX_CONCURRENT`, `EXPIRE_SWEEP_S`, `OPS_ALERT_CHANNEL`. The bot token is read only in socket/http mode. `LANGSMITH_API_KEY` is `SecretStr`. Also a pass-through env name for the expire child (see OQ-6). `SlackSettings` exposes the same guard and tracing fields, because the guard also runs in resume-path processes. | T6, T7, T8. |
| CR-10 | **PLAN-00 (bootstrap/common.py): runtime API.** | `async with worker_runtime(settings, *, now) as rt` gives `rt.graph`, `rt.checkpointer`, `rt.ops_state`, `rt.alerts`, `rt.telemetry`, `rt.sources` (validated `SourceConfig` map), `rt.settings` and `rt.now`. Also `spawn_cli_child(argv, env: Mapping[str, str], cwd)` reusing the MCP child-spawn env discipline. `wire_ops.provide(settings, *, now, app_pool \| None, decisions: DecisionStore) -> OpsDeps(guard: GuardDeps, trigger: TriggerDeps, ops_state, alerts, telemetry)`. The P00 stub returns fakes. | T6, T7, T8. |
| CR-11 | **PLAN-00 (config/sources.yaml, SourceConfig).** | The ops fields per the SPEC-05 registry contract (`enabled`, `schedule.every_s`, optional `budget.*`, caps). The P00 loader does **not** reject looser overrides; P05 does at load (S05-AC-12). Add `feed:chatty-fixture` (`every_s: 300`, `enabled: false`, see OQ-11). | T6, T8. |
| CR-12 | **PLAN-00 (pyproject, uv.lock): dependencies.** | `opentelemetry-api`, `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` `==1.46.2`. `langsmith==0.18.0` as a direct pin (already transitive via langchain-core). `slack_sdk` direct (PLAN-SPEC-04 OQ-10). No other P05 dependency. | T3, T6. |
| CR-13 | **PLAN-00 (adapters/fakes.py): fake semantics P05 tests rely on.** | `FakeChat` refuses before recording a provider call when the worst case exceeds the `Allowance`. It returns `Completion(value=None, usage=Usage(refused=...))` (aligns with P03 CR-4), and its per-call usage is scriptable. In-memory `OpsState` semantics: <br>• breaker compare-and-set by `version`<br>• idempotent `record_alert`<br>• `usage_totals`<br>• exclusive leases<br>• `mark_run` transition guard<br>• `list_resumable`<br>• `bump_resume_attempts`<br>• `report_rows`<br>• failure injection (raise on read)<br>The `Alerts` fake records calls; the `Telemetry` fake records spans and attributes; the `DecisionStore` fake gives `approval_for`. | T2 runs a contract test against the fake. A mismatch is reported, not patched. |
| CR-14 | **PLAN-00: transient error type.** | `domain.models.TransientError`, raised by adapters for retryable outages (MCP child down, provider 5xx after the adapter's own backoff, DB connection loss). The guard retries it plus `TimeoutError` and `ConnectionError`; everything else fails without retry. | S05-AC-17 retry scope. |
| CR-15 | **PLAN-00 (invocation config).** | If PLAN-00 adds an invoke helper (v2 output, `durability="sync"`), it takes `recursion_limit`. P05 passes `recursion_limit_for(budget.max_steps)`, and P04's `resume.py` should do the same. | S05-AC-16 in resume-path invocations (P04). |
| CR-16 | **PLAN-00 (tests/conftest.py).** | The Postgres fixture yields a DSN that can `SET ROLE` and create a second independent pool (S05-AC-11, S05-AC-4 integration). It also exposes the migration runner for 001+004 only. | T2, T7, T8 integration tests. |
| OQ-1 | S05-AC-7 (zero offers or all dropped leave the count unchanged) conflicts with Edge cases ("Empty feed ... breaker counts it as success"). | The AC wins. A run whose scout emitted zero valid offers (empty feed, provider down for every item, every item dropped) is `neutral`. | The breaker never resets on empty runs. |
| OQ-2 | When is a run's breaker outcome counted, given that a cost stop can happen later in an approval branch in another process? | Once per run, when its automated segment ends (the invocation returns with status not `running`) or when the scheduler marks it `failed`. `breaker_outcomes(run_id PK)` makes this idempotent. Later branch stops do not count again. | Matches "automated segment ends" in S05-AC-7. |
| OQ-3 | The ledger `outcome` enum has no value for an execution that ends in `interrupt()`. Sibling branches re-execute on every resume. | Record `ok` with zero usage; the span gets `relay.reason_code=interrupted`. Alternative: add `interrupted` to the enum (spec change). | Approval-node latency in `ops-report` includes card-post re-executions. |
| OQ-4 | 004 adds `kill_switch_history` (spec) and `breaker_outcomes` (OQ-2) beyond the four BLUEPRINT §2 table names. | Accept and note them in BLUEPRINT §2 at the next revision. | None functionally. |
| OQ-5 | BLUEPRINT §8 says the decider role "reads 004", but the guard runs in resume-path invocations and writes ledger rows and alerts (PLAN-SPEC-04 OQ-4 grants SELECT only). | 004 grants `relay_decider` INSERT on `run_budgets` and `alerts` and UPDATE of `alerts.delivered`, guarded by `IF EXISTS` on the role. Update §8. | Without it, guard writes in `serve-slack`/`decide`/`expire` fail, and the step fails as in S05-AC-18. |
| OQ-6 | The expire child env: D14 says "the worker never holds the decider credential", yet the schedule must pass it. PLAN-SPEC-04 OQ-3 also asks for `RELAY_OPS_DATABASE_URL` in that child. | The schedule passes the env vars `RELAY_DECIDER_DATABASE_URL` -> the child's `RELAY_DATABASE_URL`, and `RELAY_OPS_DATABASE_URL`, by name from its own environment. They are not `WorkerSettings` fields and are never parsed or logged. Accept PLAN-SPEC-04 OQ-3 and record the weaker role separation in the deploy notes (P06). | S05-AC-30; SEC-SECRET posture. |
| OQ-7 | Where do the shared metric definitions (X10) live? BLUEPRINT gives P05 only `domain/budget.py` and `domain/breaker.py`. | Put them in `domain/budget.py` (T9). Preferred: a BLUEPRINT amendment adding `src/relay_sourcing/domain/ops_metrics.py [P05]`; T9 would then move them there. | P06 import path. |
| OQ-8 | S05-AC-22 asks to run "the fixture feed including the planted injection pages", but `fixtures/feeds/**` is P01's and is written concurrently. | P05 builds canary copies of the seven §9 injection kinds in `tests/unit/ops/conftest.py`. P06's e2e repeats the scenario over the frozen P01 fixtures (BLUEPRINT §10). | No cross-phase file read in wave 1. |
| OQ-9 | S05-AC-6, S05-AC-10, S05-AC-31 and S05-AC-34 involve real scout, dedup and approval bodies (P01, P04). | Wave-1 tests use scripted bodies that follow those specs' contracts. P06's e2e (S06-AC-35) covers the real nodes. | Residual risk until P06. |
| OQ-10 | The ops report reads 003 `decisions`, which does not exist in wave 1. | The report query checks `to_regclass('public.decisions')`; when it is absent the approval figures are `no data`. The 003-present branch of the integration test runs once P04 has landed (it is skipped with a reason before that, not deleted). | S05-AC-29 approval figures are fully verified only after wave 2. |
| OQ-11 | Should `feed:chatty-fixture` be enabled by default in `config/sources.yaml`? Its content exists only in the ops tests. | `enabled: false`. Tests enable it through a test registry. | `relay schedule` on the demo does not fire a source with no content. |
| OQ-12 | `relay run` exit code when the invocation ends with a failed node (status stays `running`). | Exit 1, with the summary line showing `status=running`. | CLI contract. |
| OQ-13 | Do `relay run`, `schedule`, `kill` and `ops-report` need Postgres? | Yes. Without `RELAY_DATABASE_URL` they exit 1 with one line naming the setting. `relay demo` (P00) keeps the in-memory path through `wire_ops` fakes. | Manual verification steps need `docker compose up`. |
| OQ-14 | D16 hook precedence: `langsmith.configure(client=...)` versus a context client is UNVERIFIED at runtime. | T6 pins it with a unit test (`LangChainTracer().client is client`). If that fails on the pinned release, auto-tracing stays off in every mode (the D16 fallback) and the result is reported. | Only affects `TRACING=langsmith` with `TRACE_CONTENT=true`. |

**CR-4 detail** (proposed `ports.py` signatures; all async; domain types only):

| Port | Method | Notes |
|---|---|---|
| `OpsState` | `kill_state(source) -> KillState`; `set_kill(scope, source, engaged, set_by, reason, at) -> KillSwitch`; `list_kill_switches()` | `set_kill` writes the row and the history |
| | `get_breaker(source) -> BreakerState`; `list_breakers()`; `cas_breaker(source, expected_version, new) -> bool`; `record_breaker_outcome(run_id, source, outcome, at) -> bool` | first wins per `run_id` |
| | `mark_run(run_id, status, *, source=None, stop_reason=None, skip_reason=None, failure_reason=None, trial=False, totals=None, at) -> bool`; `get_run(run_id) -> RunRecord \| None`; `list_resumable() -> list[RunRecord]`; `bump_resume_attempts(run_id) -> int` | upsert with a transition guard; `get_run` is shared with P04 |
| | `source_lease(source) -> AbstractAsyncContextManager[bool]`; `run_lease(run_id) -> AbstractAsyncContextManager[bool]` | non-blocking try-locks |
| | `record_node_execution(row: NodeExecution)`; `record_model_usage(...)`; `usage_totals(run_id) -> UsageTotals` | |
| | `record_alert(rec: AlertRecord) -> bool`; `mark_alert_delivered(key, channel)` | |
| | `report_rows(since, until) -> OpsReportRows` | P06 also uses it (S06-AC-26) |
| `Alerts` | `alert(kind, key, run_id, source, detail) -> bool` | adds `key` to BLUEPRINT's list |
| `Telemetry` | `span(node, run_id, *, source, step, attempt) -> AbstractContextManager[SpanHandle]`; `SpanHandle.set(key, value)`, `.outcome(...)`, `.error(type_name, reason_code)`; `record_content(prompt, response)` | allow-list enforced in the adapter |

## Definition of done
- [ ] `uv run ruff check src/relay_sourcing/domain/budget.py src/relay_sourcing/domain/breaker.py src/relay_sourcing/graph/guard.py src/relay_sourcing/graph/nodes/trigger.py src/relay_sourcing/adapters/tracing.py src/relay_sourcing/adapters/alerts.py src/relay_sourcing/adapters/postgres/ops_state.py src/relay_sourcing/bootstrap/wire_ops.py src/relay_sourcing/bootstrap/run.py src/relay_sourcing/bootstrap/schedule.py src/relay_sourcing/bootstrap/kill.py src/relay_sourcing/bootstrap/ops_report.py tests/unit/ops tests/integration/test_ops_state.py tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py tests/integration/test_ops_schedule.py tests/integration/test_ops_report.py tests/live/test_ops_langsmith.py` (`migrations/004_ops.sql` is checked by the T2 migration tests)
- [ ] `uv run ruff format --check` on the same Python paths
- [ ] `uv run lint-imports` (ARCH-01, ARCH-03, ARCH-04, ARCH-06 and SEC-Q2 contracts for `graph.guard` and `graph.nodes.trigger`)
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q -m "not integration and not eval and not live"`
- [ ] `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_ops_state.py tests/integration/test_ops_checkpoint.py tests/integration/test_ops_kill.py tests/integration/test_ops_schedule.py tests/integration/test_ops_report.py`
- [ ] `uv run pytest --collect-only -q -k "ac01 or ac02 or ac13 or s05_ac"` lists at least one test for every AC row above. `uv run pytest --collect-only -q -m live tests/live/test_ops_langsmith.py` lists `test_s05_ac25_langsmith_live`.
- [ ] Grep checks print nothing:
  - `grep -rn "OpsClient" src/relay_sourcing/graph/guard.py src/relay_sourcing/graph/nodes/trigger.py src/relay_sourcing/bootstrap/wire_ops.py`
  - `grep -rnE "datetime\.(now|utcnow)\(|time\.time\(" src/relay_sourcing/domain src/relay_sourcing/graph`
  - `grep -rnE "litellm" src/relay_sourcing/bootstrap/wire_ops.py src/relay_sourcing/adapters/tracing.py`
  - `grep -rnE 'f"(SELECT|INSERT|UPDATE|DELETE)' src/relay_sourcing/adapters/postgres/ops_state.py`
- [ ] Safety scenarios (BLUEPRINT §10) green: chatty source trips budget and breaker while others run (S05-AC-6); worker killed mid-run resumes (S05-AC-19 integration); no span, log or alert contains page text or comparable prices with `TRACE_CONTENT=false` (S05-AC-22).
- [ ] No file changed outside the P05 owned paths.
