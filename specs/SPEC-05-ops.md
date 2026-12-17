# SPEC-05: Ops — trigger, scheduler, guard, budgets, breakers, kill switch, alerts, tracing
Status: approved
Area: ops
Phases: P05 (wave 1)
Owns: AC-1, AC-2, AC-13, S05-AC-1..S05-AC-34
Depends on: P00 / PLAN-00 (graph topology with stop edges, `SourcingState` reducers, BLUEPRINT rev 3 §4.1 contracts `Budget`, `Usage` incl. `refused`, `Allowance`, `StopReason`, `SourceConfig`; `runs` and `model_usage` tables; Postgres checkpointer; `Alerts`, `OpsState` incl. `mark_run` and the usage ledger with `run_id`, `Telemetry` ports and their fakes), SPEC-01 (S01-AC-8 item / fetch caps, S01-AC-20 `Allowance` refusals in the scout loop, S01-AC-21 `source_unavailable`), SPEC-02 (whole-node outage leaves the node failed and resumable), SPEC-03 (critic does not mark `unavailable` on an `Allowance` refusal), SPEC-04 (AC-9..AC-12: the single resume path, its per-thread lock, S04-AC-34 `completed` after the last branch, the expiry path and its `orphaned` report), SPEC-06 (S06-AC-26 cost section reuses the S05-AC-29 metric definitions; S06-AC-35 e2e of the deadline exemption across approval); ADR-001, ADR-002, ADR-005, ADR-009, ADR-014

## Context

DESIGN §3.1 starts every run at node 1, **Trigger** ("per-source schedule, circuit breaker"), and
§3.4 bounds every run: token, cost, step and time budgets checked before every node, per-node
timeouts with backoff, a circuit breaker per source, a kill switch per source and global, a
Postgres checkpointer so a crashed worker resumes instead of re-paying, and one trace per run
with per-node latency, tokens and cost plus dashboards. Constitution P5 makes this binding; P4
makes alerts idempotent; P8 forbids invented metrics. DESIGN §5 phase 5 verifies it with AC-2,
AC-13 and "a runaway source is stopped"; DESIGN §6 adds "per-run budget enforcement with a
deliberately chatty source".

BLUEPRINT (rev 3) fixes the shape: one run per source with
`thread_id = run:<source>:YYYY-MM-DDTHH:MM:SS.ffffffZ` (§5.1, ADR-014); the guard wraps every node, checks
kill switches then budget, opens a span, runs the node, adds usage and a step; on kill or
exhaustion it sets `stop_reason`, skips the body, alerts through the `Alerts` port, and the
routers send the run to END with its checkpoint kept (§5.3). The deadline and step budget cover
only the **automated segment** (trigger to rank); approval branches are exempt from the deadline
but not from the kill switch or the cost budget (§5.3). Model-backed ports take an `Allowance`
and refuse before calling when the worst case exceeds it (§4). Unfinished runs are resumed by
`relay schedule` on startup and periodically (§5.5). Tracing modes are
`off|console|otlp|langsmith`, default `off`, with the SEC-TRACE content rule (§3, §7). P05 owns
the ops tables of migration 004 (`source_breakers`, `kill_switch`, `run_budgets`, `alerts`) and
the `relay run --source`, `relay schedule [--once]`, `relay kill`, `relay ops-report`
subcommands (§2.1). Exit codes are fixed by BLUEPRINT §2.1 (Gate 1 X9).

Gate 1 (`specs/CLARIFICATIONS.md`) resolved every open item of this spec; the resolutions that
shape it most are X4 (an `Allowance` refusal stops the run), X6 (LangSmith receives only our
allow-listed OTel spans), X7 (`relay schedule` runs the expiry sweep), X8 (approvals blocked by a
kill or the cost budget never get a PO automatically), X10 (`relay ops-report` kept, metric
definitions shared with SPEC-06), X16 (`OpsState.mark_run`) and X18 (operator alerts to Slack
only in socket/http mode).

### Bindings (gap analysis)

Constitution:
- P1 (fixed graph): the guard only sets `stop_reason`; the P00 stop routers end the run. Budget
  and kill decisions read settings, the clock, ops tables and `Usage`, never model output
  (S05-AC-9, S05-AC-16, S05-AC-31; topology snapshot from P00).
- P2 (human approves every action): a kill switch or a budget stop can only prevent actions,
  never cause them; S05-AC-10, S05-AC-31 and S05-AC-34 prove no PO after approval while killed or
  after the run stopped; ops never calls `ops-mcp`.
- P3 (quarantine): ops passes only `Budget` limits and an `Allowance` toward the scout; SEC-Q1's
  scout deps are unchanged.
- P4 (idempotency): one alert per key (S05-AC-27); resume never repeats checkpointed nodes and
  never counts usage twice (S05-AC-19, S05-AC-32); ledger and alerts survive retries without
  duplicates.
- P5 (bounded cost and steps): AC-2, AC-13, S05-AC-6, S05-AC-10..17, S05-AC-31, S05-AC-32.
- P6, P7: not affected by ops beyond the report reading decision rows.
- P8 (no invented metrics): S05-AC-29 prints only measured values with n, using metric
  definitions shared with SPEC-06.

Security:
- SEC-Q1: unchanged; ops adds no dependency to the scout node beyond the state `Budget` it reads
  and the `Allowance` its model calls receive.
- SEC-Q2: ops never holds `OpsClient`; alerts use the `Alerts` port (the trigger and guard are in
  the SEC-Q2 import-linter source list). S05-AC-10 and S05-AC-31 put the kill and stop checks in
  front of the approval body.
- SEC-Q3: ops consumes no model output except `Usage` numbers, range-checked.
- SEC-SL: the operator channel post is escaped, unfurl off, holds no payload fields.
- SEC-TRACE: S05-AC-22..25. SEC-SECRET: tracing key and (socket/http mode only) the bot token
  live only in `WorkerSettings` (BLUEPRINT §8 rev 3); masked content.
- SEC-SQL: ops tables written through parameterised access (P05 code review).

**Determinism**: injected clock drives schedules, deadlines, cool-downs, the expiry sweep and
backoff; jitter off under the seed; trace id derived from `run_id`; every unit criterion uses
fakes (`OpsState`, `Alerts`, `Telemetry`, FakeChat) and the in-memory checkpointer.

**Cross-area contracts**: `Budget`, `Usage` (incl. `refused`), `Allowance`, `StopReason` (incl.
`source_unavailable`), `runs` fields, `OpsState.mark_run` and the registry ops fields are fixed in
BLUEPRINT rev 3 §4 / §4.1 and pinned by PLAN-00 from this Contracts section. SPEC-01 honours
refusals and caps and sets `source_unavailable`; the guard writes `stopped` (also inside SPEC-04
resume-path invocations) and SPEC-04's resume path marks `completed` after the last branch
(S04-AC-34, CLARIFICATIONS D18); SPEC-04 reports blocked approvals as `orphaned`; SPEC-06 reuses the metric definitions
and runs the cross-phase deadline-exemption e2e.

**Failure modes**: model timeout (S05-AC-17), invalid output (owning node, counted as a normal
step), `Allowance` refusal (S05-AC-13), MCP server down (S05-AC-17, S05-AC-21, S05-AC-33),
Postgres unavailable (S05-AC-18), crash between nodes (S05-AC-19), resume after restart
(S05-AC-19..21, S05-AC-32), partial fan-out (no fan-out across sources by design; a failed
approval branch keeps its run resumable, S05-AC-33).

## Goals / Non-goals

**Goals**
- G1 (DESIGN G1). Each configured source runs on its own schedule as its own run; one failing,
  hanging or runaway source never blocks or changes the outcome of another (AC-1, AC-2).
- Every run is bounded by tokens, cost, steps and deadline; exhaustion stops it cleanly with
  its checkpoint kept and one operator alert (AC-13, P5).
- An operator can stop everything, or one source, at once (`relay kill`), and nothing gated
  happens while a switch is on or after a run has stopped.
- A worker crash costs at most the node that was in flight; unfinished runs resume from their
  last checkpoint and their lost spend still counts.
- Every node execution is measured (latency, tokens, cost, model, outcome) in a durable ledger
  and, when tracing is on, in spans that never carry untrusted text or private prices by
  default (SEC-TRACE).
- The DESIGN §3.4 dashboard figures are computed from recorded rows only (P8), with definitions
  shared with SPEC-06's eval report (X10).

**Non-goals**
- Autonomous purchasing, supplier contact, auction bidding (DESIGN §2.2). Ops never calls
  `ops-mcp` (SEC-Q2).
- Approval, resume-on-decision and expiry mechanics (SPEC-04, BLUEPRINT §5.4). Ops only guards
  the approval branches, triggers the expiry path on a timer (S05-AC-30) and never resumes a run
  that waits for a buyer.
- Recovering an approval blocked by a kill switch or a budget stop (X8): no automatic PO later;
  a manual re-approval flow is out of scope.
- How the scout loops over items and fetches (SPEC-01, ADR-012); ops supplies the caps and the
  `Allowance`, SPEC-01 enforces them inside the loop.
- Model adapter internals, price table and backoff on HTTP 429 (ADR-009, model-adapters skill);
  ops consumes the `Usage` they return.
- Hosted dashboards (Grafana or similar), paging integrations, alert digests and rate limiting.
- A `--force` probe of an open breaker and a manual breaker reset.
- Cron syntax for schedules.
- Deployment scheduling on Modal (P06 deploy notes).
- Checkpoint pruning and retention.
- LangSmith regions other than the default US endpoint.

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| Source registry entries (id, enabled, schedule, per-source budget and cap overrides) | `RELAY_SOURCES_FILE` (P00 owns the file; ops fields per Contracts) | trusted | Validated as `SourceConfig` at load; unknown source or invalid schedule refuses to start that source with a logged reason. Overrides may only tighten global limits; a looser value is refused at load. |
| `RELAY_*` budget, breaker, scheduler, alert and tracing settings | Worker settings (BLUEPRINT §7, §8) | trusted | Read in bootstrap only; copied into the run's `Budget` by the trigger at run start. |
| Operator (`relay kill`, `relay run`, `relay schedule`, `relay ops-report`) | Local shell; identity = OS user name | trusted | Kill rows record the OS user and a reason capped at 200 chars; the reason is escaped before any Slack post. |
| Kill switch rows, breaker rows, run budget ledger, usage ledger, alerts, run rows | Ops tables (004), `runs` and `model_usage` (001) | trusted-private | Read by the guard and scheduler through the `OpsState` port; never sent to any model. |
| Decision rows (approval rate, cost per approved opportunity) | SPEC-04 tables (003) | trusted-private | Read only by the ops-report queries, as counts. |
| Budget limits and consumed totals in graph state | Written by trigger (limits) and guard (usage, steps) | trusted-private | Checkpointed after every node; never sent to any model. |
| `Usage` returned by model-backed ports | Provider response metadata (token counts) priced by our config price table (ADR-009) | trusted-private | Token counts must be non-negative integers and cost a non-negative Decimal; anything else is recorded as an adapter error, never as negative spend. Not model-generated content. |
| Prompt and response text of every model call | LLM inputs (contain feed / Offer text) and LLM outputs | untrusted | Never in spans, logs or alerts while `RELAY_TRACE_CONTENT=false` (S05-AC-22); masked when true (S05-AC-23). |
| Feed items, page bodies, offer titles, descriptions and URLs in state | Scout output from untrusted content | untrusted | Never copied into spans, logs, alerts or the ops report; only counts and `offer_id`s are (S05-AC-22). |
| Comparables and their prices, valuations | Relay sold history (valuation node) | trusted-private | Never in spans, logs or alerts by default (SEC-TRACE, S05-AC-22). |
| Exception messages and validation error texts raised inside nodes | May embed untrusted page or model text | untrusted | Spans, logs and alerts record the exception type and a closed reason code only (S05-AC-22). |
| Slack operator channel (alerts) | Outbound only; no inbound payloads handled by ops | trusted (destination) | Alert text is built from codes, ids and numbers only; mrkdwn-escaped; unfurl off (SEC-SL). |
| LangSmith OTel endpoint | Outbound only (`RELAY_TRACING=langsmith`) | trusted (destination) | Receives only the allow-listed spans of S05-AC-24 (X6). |
| Clock | Injected `now` (`RELAY_NOW` fixes it) | trusted | Deadlines, cool-downs, schedule fires and the expiry sweep use only the injected clock. |
| Checkpoints read on resume | Postgres checkpointer | trusted-private | Deserialised without pickle fallback (SEC-DEP); the resumed run keeps its original `Budget`. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| AC-1 | When a source's schedule fires, the system shall run the sourcing graph for that source only. |
| AC-2 | If a source fails a configured number of consecutive times, then the system shall open its circuit breaker and skip it until the cool-down ends, without affecting other sources. |
| AC-13 | If a run exceeds its token, cost, step or time budget, then the system shall stop it, keep its checkpoint and alert the operator. |
| S05-AC-1 | When `relay run --source <id>` is invoked for a registered, enabled source whose breaker is not open and which no kill switch covers, the system shall start exactly one run for that source with `run_id` equal to its `thread_id` `run:<source>:YYYY-MM-DDTHH:MM:SS.ffffffZ` (format in Contracts), run it until it completes, pauses for approval or stops, and print one summary line with `run_id`, status, `stop_reason`, tokens, cost and steps. |
| S05-AC-2 | If `relay run --source` names a source that is not in the source registry or is disabled, then the system shall start no run, print the unknown or disabled source id, and exit with code 2. |
| S05-AC-3 | If `relay run --source` names a source whose breaker is open or which a kill switch covers, then the system shall start no run, record the attempt as a skipped run with its skip reason, print the cool-down end or the kill scope, and exit with code 3. |
| S05-AC-4 | While `relay schedule` is running, the system shall start at most one automated segment per source at a time across all worker processes, and when a source's schedule fires while that source's previous run is still in its automated segment, it shall record the fire as skipped with reason `overlap` and start nothing. |
| S05-AC-5 | While a source's run is paused for approval, the system shall still start that source's next scheduled run. |
| S05-AC-6 | When the chatty fixture source and the demo fixture source are scheduled together, the system shall stop each chatty run with a budget `stop_reason`, open the chatty source's breaker after `RELAY_BREAKER_FAILURES` such runs, and complete every demo source run with the same offers, opportunities and approval cards as when the demo source runs alone. |
| S05-AC-7 | When a run ends with status `failed`, or `stopped` with a `budget_*` or `source_unavailable` `stop_reason`, the system shall increase its source's consecutive failure count by one; when a run's automated segment ends without a `stop_reason` or failure, the system shall reset the count to zero and close the breaker; kill stops, skipped fires, runs with zero offers and runs whose offers were all dropped shall leave the count unchanged. |
| S05-AC-8 | While a source's breaker is open and its cool-down has ended, the system shall allow exactly one trial run for that source; if the trial run succeeds the breaker shall close, and if it fails the breaker shall reopen for a new full cool-down. |
| S05-AC-9 | The guard shall, before every node, check the global kill switch, then the source kill switch, then the run budget, run the node body only if none of them stops the run, and after the body add the node's usage and one step to the run totals. |
| S05-AC-10 | While the global kill switch is on, the system shall start no run, resume no orphaned run from the scheduler, and stop every run at its next node boundary with `stop_reason` `killed_global`, including approval branches resumed after a buyer decision, so that no draft purchase order or confirmation is created; while a source kill switch is on, the system shall do the same for that source only with `stop_reason` `killed_source`. |
| S05-AC-11 | When `relay kill` engages or releases a switch, the system shall persist the scope, state, OS user, time and reason, apply it in every worker process at the next node boundary or schedule fire, raise one `kill` alert on engagement, and never restart a run that a kill switch stopped. |
| S05-AC-12 | When the trigger starts a run, the system shall fix the run's limits (tokens, cost USD, steps, deadline = `started_at` + `RELAY_RUN_DEADLINE_S`, items and fetches per run) from settings and the source's overrides, and those limits shall stay unchanged for the life of the run, including after any resume. |
| S05-AC-13 | If a model-backed call's worst-case tokens or cost exceed the run's remaining `Allowance`, then the system shall refuse the call before contacting the provider, keep the results the node completed before the refusal, and stop the run at the next node boundary with `stop_reason` `budget_tokens` or `budget_cost`. |
| S05-AC-14 | The system shall never record a run's consumed tokens or cost above its token and cost limits. |
| S05-AC-15 | While a run is in its approval branches or the learn node, the system shall not apply the deadline or the step budget to it, and shall still apply both kill switches and the token and cost budgets. |
| S05-AC-16 | If a run's step budget is exhausted, then the system shall stop the run with `stop_reason` `budget_steps` and its checkpoint kept, and shall never end it with an unhandled recursion-limit error. |
| S05-AC-17 | If a node attempt exceeds `RELAY_NODE_TIMEOUT_S` or raises a transient error, then the system shall cancel the attempt and retry it with exponential backoff up to `RELAY_NODE_MAX_ATTEMPTS`, and after the last failed attempt end the invocation with the checkpoint kept and the run left in status `running`, so that the resume scan of S05-AC-19 can continue it. |
| S05-AC-18 | If the guard cannot read the kill switches or the run budget, then the system shall not run the node body, set no `stop_reason`, and fail the step so that the run stays resumable from its last checkpoint. |
| S05-AC-19 | When `relay schedule` starts, and every `RELAY_RESUME_SCAN_S` while it runs, the system shall resume each orphaned run (status `running`, no `stop_reason`, held by no live worker process) from its last checkpoint, without re-executing nodes whose results were checkpointed and without counting their usage twice. |
| S05-AC-20 | The system shall never resume, from the scheduler, a run whose status is `awaiting_approval`, `completed`, `stopped`, `failed` or `skipped`. |
| S05-AC-21 | If an orphaned run has been resumed `RELAY_RESUME_MAX_ATTEMPTS` times without leaving status `running` (crashes or node failures after retries), then the system shall mark it `failed`, raise one `failure` alert and count it as one breaker failure for its source. |
| S05-AC-22 | While `RELAY_TRACE_CONTENT` is false, no span attribute, span event, log record or alert shall contain prompt or response text, feed item or page text, offer titles, descriptions or URLs, comparable prices, raw Slack payloads, exception messages from nodes, or secrets, and every span attribute key shall belong to the published attribute allow-list. |
| S05-AC-23 | Where `RELAY_TRACE_CONTENT` is true, the system shall attach prompt and response content to spans only after masking it (SEC-SECRET patterns redacted, each content attribute capped at 4000 characters) and shall still exclude raw Slack payloads and secrets. |
| S05-AC-24 | Where `RELAY_TRACING` is `console`, `otlp` or `langsmith`, the system shall emit one span per guarded node execution named `node.<node>`, carrying run id, source, node, step, attempt, outcome, tokens, cost and model, with latency as the span duration, and all spans of one run shall share one trace id derived from its `run_id`. |
| S05-AC-25 | Where `RELAY_TRACING` is `off`, the system shall configure no span exporter and leave LangSmith tracing disabled; where it is `langsmith`, the system shall export only the allow-listed spans of S05-AC-24 to LangSmith's OTel endpoint and shall enable LangGraph's automatic LangSmith tracing only where `RELAY_TRACE_CONTENT` is true and the LangSmith client's input/output masking hook is set to the S05-AC-23 mask (otherwise it stays off in every mode); in every mode the system shall register no LiteLLM callbacks. |
| S05-AC-26 | If the trace exporter or the operator Slack channel fails, then the system shall continue the run with an unchanged outcome and log the delivery failure without its payload. |
| S05-AC-27 | When a run is stopped by a budget or kill switch, when a run fails, or when a source's breaker opens, the system shall record exactly one alert per (kind, `run_id`) or per breaker opening in the `alerts` table and the log, also post it to `RELAY_OPS_ALERT_CHANNEL` where `RELAY_SLACK_MODE` is `socket` or `http`, and never raise a second alert for the same key after a retry or resume. |
| S05-AC-28 | The system shall record, for every guarded node execution in every tracing mode, one ledger row with `run_id`, source, node, step, attempt, start time, latency, input and output tokens, cost USD, model and outcome. |
| S05-AC-29 | When the operator requests the ops report for a time window, the system shall print offers per source, opportunities surfaced per run, approval rate, cost per approved opportunity, current breaker state per source, and per-node latency (p50, p95), tokens and cost, each computed only from recorded rows with the shared metric definitions of Contracts and shown with its row count n, printing `no data` for an empty figure. |
| S05-AC-30 | While `relay schedule` is running, the system shall run the SPEC-04 expiry sweep (the same path as `relay expire`) every `RELAY_EXPIRE_SWEEP_S`, including while a kill switch is on. |
| S05-AC-31 | While a run's `stop_reason` is set, the guard shall skip the body of every later node of that run, including approval branches resumed after the stop, record ledger outcome `skipped_stop`, and raise no further alert for that run. |
| S05-AC-32 | When the guard checks the token and cost budget of a resumed run, it shall use, for each of tokens and cost, the larger of the checkpointed consumed total and the usage-ledger total recorded for that `run_id`, so that spend of a node attempt lost in a crash counts against the budget. |
| S05-AC-33 | When a graph invocation started by `relay run` or `relay schedule` returns, the system shall record the run's status through `OpsState.mark_run` as `stopped` if a `stop_reason` is set, `completed` if the run reached END, `awaiting_approval` if every unfinished task waits at an approval interrupt, and otherwise leave it `running`. |
| S05-AC-34 | If the guard stops an approval branch whose offer has an `approve` or `edit` decision (kill switch or cost budget), then the system shall keep the decision, list that `offer_id` in the run's stop alert detail, and create no draft purchase order for that offer in any later run or resume. |

## Diagrams

`relay schedule` loop (the same checks run for every source independently):

```mermaid
flowchart TB
  S0([relay schedule starts]) --> RS[resume scan<br/>S05-AC-19]
  RS --> T{timer}
  T -- every RESUME_SCAN_S --> RS
  T -- every EXPIRE_SWEEP_S<br/>also while killed --> EX[SPEC-04 expiry path<br/>S05-AC-30]
  T -- source S due --> F([schedule fires for S])
  F --> R{S in registry<br/>and enabled?}
  R -- no --> X1[log reason, start nothing]
  R -- yes --> K{global or S<br/>kill switch on?}
  K -- yes --> SK1[record skipped run<br/>reason killed_*]
  K -- no --> B{breaker of S}
  B -- open, cool-down running --> SK2[record skipped run<br/>reason breaker_open]
  B -- open, cool-down ended --> HO[half-open:<br/>this run is the trial]
  B -- closed --> O{S already in its<br/>automated segment?}
  HO --> O
  O -- yes --> SK3[record skipped run<br/>reason overlap]
  O -- no --> RUN[start one run for S<br/>thread run:S:started_at]
  RUN --> OUT{automated segment outcome}
  OUT -- ended without stop_reason --> OK[reset failures, close breaker]
  OUT -- failed, budget_* or<br/>source_unavailable --> FL[failures + 1;<br/>open breaker at threshold<br/>+ one breaker alert]
  OUT -- killed_* --> NC[count unchanged]
```

Breaker per source:

```mermaid
stateDiagram-v2
  [*] --> closed
  closed --> closed: success (count = 0)
  closed --> closed: failure (count < BREAKER_FAILURES)
  closed --> open: failure (count reaches BREAKER_FAILURES) / breaker alert
  open --> open: schedule fires before cool-down end / skipped run
  open --> half_open: schedule fires after cool-down end
  half_open --> closed: trial run succeeds
  half_open --> open: trial run fails / new cool-down, breaker alert
```

Guard around every node:

```mermaid
sequenceDiagram
  autonumber
  participant G as Guard
  participant OS as OpsState
  participant N as Node body
  participant T as Telemetry
  participant A as Alerts
  alt stop_reason already set (S05-AC-31)
    G->>OS: ledger row outcome skipped_stop
    G-->>G: skip body, route to END, no alert
  else
    G->>OS: read global kill, source kill
    alt unreadable
      G-->>G: fail the step (run stays resumable, no stop_reason)
    else kill on
      G->>A: kill alert (once per run, blocked offer_ids)
      G->>OS: mark_run stopped
      G-->>G: stop_reason killed_*, skip body, route to END
    else
      G->>OS: consumed = max(checkpoint, usage ledger) on resume
      G->>G: check tokens, cost (all nodes);<br/>steps, deadline (trigger..rank only)
      alt exhausted
        G->>A: budget alert (once per run, blocked offer_ids)
        G->>OS: mark_run stopped
        G-->>G: stop_reason budget_*, skip body, route to END
      else within budget
        G->>T: open span node.<name>
        G->>N: run with Allowance = remaining tokens and cost
        N-->>G: update + Usage (+ refused)
        G->>OS: ledger row (latency, tokens, cost, outcome)
        G->>T: close span (allow-listed attributes)
        G-->>G: add usage, steps + 1; refused sets stop_reason budget_*
      end
    end
  end
```

Run status (writer in brackets):

```mermaid
stateDiagram-v2
  [*] --> running: trigger starts run [ops]
  [*] --> skipped: breaker open / killed / overlap [ops]
  running --> awaiting_approval: every unfinished task at an interrupt [ops, mark_run]
  running --> completed: reached END without stop_reason [ops, mark_run]
  running --> stopped: stop_reason set (budget_*, killed_*, source_unavailable) [guard / ops]
  running --> failed: resume attempts exhausted, or source unknown [scheduler]
  running --> running: failed task or orphaned, resumed by scheduler [ops]
  awaiting_approval --> completed: last branch decided [SPEC-04 resume path, mark_run]
  awaiting_approval --> stopped: kill or cost stop in a resumed branch [guard, mark_run]
```

## Contracts

All money is a decimal string; all times are ISO-8601 UTC from the injected clock. Field lists
for BLUEPRINT §4.1 contracts are pinned by PLAN-00 from the shapes below.

### Run id

`run_id` equals the LangGraph `thread_id`: `run:<source>:YYYY-MM-DDTHH:MM:SS.ffffffZ`, where
`<source>` matches SPEC-01's source id pattern `^(feed|supplier|auction):[a-z0-9][a-z0-9-]{0,39}$`
(exactly one `:`) and the timestamp is the injected clock at trigger time in UTC with microseconds
and `Z` (BLUEPRINT §5.1, CLARIFICATIONS D8). Parsing: the source is the text after `run:` up to
the second `:` after it; the timestamp is the rest. Every example in every spec uses this format,
e.g. `run:feed:demo-deals:2026-12-17T09:00:00.000000Z`.

### Source registry: ops fields per source

Required: `id`, `enabled`, `schedule.every_s`. Optional overrides (may only be lower than the
global setting; a higher value is refused at load): `budget.max_tokens`, `budget.max_cost_usd`,
`budget.max_steps`, `budget.deadline_s`, `max_items_per_run`, `max_fetches_per_run` (the last two
shared with SPEC-01). Every enabled source fires once when the scheduler starts, then every
`every_s` seconds.

| Source | `schedule.every_s` |
|---|---|
| `feed:demo-deals`, `supplier:demo-pricelist` (SPEC-01 fixtures) | 300, 3600 |
| `feed:chatty-fixture` (built for P05 tests; content in the ops unit tests) | 300 |
| `feed:dealnews-electronics` (SPEC-01, `enabled: false`, live only) | 900 (SPEC-01 C1: no more often than every 600 s) |

```json
{
  "id": "feed:demo-deals",
  "enabled": true,
  "schedule": {"every_s": 300},
  "budget": {"max_tokens": 100000, "max_cost_usd": "0.50", "max_steps": 40, "deadline_s": 600},
  "max_items_per_run": 50,
  "max_fetches_per_run": 20
}
```

### Settings (BLUEPRINT §7; spec-added ones accepted by Gate 1 X20)

| Setting | Default | Status |
|---|---|---|
| `RELAY_RUN_MAX_TOKENS` | 200000 | BLUEPRINT §7 |
| `RELAY_RUN_MAX_COST_USD` | 1.00 | BLUEPRINT §7 |
| `RELAY_RUN_MAX_STEPS` | 40 | BLUEPRINT §7 |
| `RELAY_RUN_DEADLINE_S` | 900 (automated segment only) | BLUEPRINT §7 |
| `RELAY_NODE_TIMEOUT_S` | 120 | BLUEPRINT §7 |
| `RELAY_MAX_ITEMS_PER_RUN`, `RELAY_MAX_FETCHES_PER_RUN` | 50, 20 (SPEC-01 C4) | BLUEPRINT §7 |
| `RELAY_BREAKER_FAILURES` | 3 | BLUEPRINT §7 |
| `RELAY_BREAKER_COOLDOWN_S` | 1800 (one half-open trial, no escalation) | BLUEPRINT §7 |
| `RELAY_TRACING` | `off` (`relay demo` and local development may set `console`) | BLUEPRINT §7 |
| `RELAY_TRACE_CONTENT` | `false` | BLUEPRINT §7 |
| `RELAY_LANGSMITH_API_KEY` | unset (SecretStr) | BLUEPRINT §7 |
| `RELAY_NODE_MAX_ATTEMPTS` | 3 (backoff 0.5 s, factor 2, cap 8 s, no jitter under a fixed seed) | spec-added (X20) |
| `RELAY_RESUME_SCAN_S` | 60 | spec-added (X20) |
| `RELAY_RESUME_MAX_ATTEMPTS` | 3 | spec-added (X20) |
| `RELAY_SCHEDULE_MAX_CONCURRENT` | 4 (excess due sources wait for a free slot in fire order; not skipped) | spec-added (X20) |
| `RELAY_EXPIRE_SWEEP_S` | 300 | spec-added (X20, X7) |
| `RELAY_OPS_ALERT_CHANNEL` | unset (table + log only) | spec-added (X20, X18) |

`WorkerSettings` holds `RELAY_SLACK_BOT_TOKEN` only for operator alerts, and only reads it where
`RELAY_SLACK_MODE` is `socket` or `http` (BLUEPRINT §8 rev 3, X18).

### Graph state written by ops (BLUEPRINT §5.2)

`budget` is written only by the trigger (and never inside the approval fan-out). `usage` and
`steps` are additive; `stop_reason` is first-non-null-wins.

```json
{
  "run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
  "source": "feed:demo-deals",
  "budget": {
    "max_tokens": 200000,
    "max_cost_usd": "1.00",
    "max_steps": 40,
    "started_at": "2026-12-17T09:00:00.000000Z",
    "deadline_at": "2026-12-17T09:15:00.000000Z",
    "max_items_per_run": 50,
    "max_fetches_per_run": 20
  },
  "usage": {"input_tokens": 18210, "output_tokens": 2304, "cost_usd": "0.0412", "refused": null},
  "steps": 5,
  "stop_reason": null
}
```

`StopReason` (closed enum): `killed_global`, `killed_source`, `budget_tokens`, `budget_cost`,
`budget_steps`, `budget_deadline` (set by the guard), `source_unavailable` (set only by the scout,
SPEC-01 S01-AC-21).

`Usage.refused` (closed enum or null): `tokens`, `cost`. A model-backed port that refuses a call
for lack of `Allowance` reports it here; the node returns the results it completed before the
refusal; the guard converts the refusal into `budget_tokens` or `budget_cost` after the body
(S05-AC-13, X4). A node may set the same stop reason itself (SPEC-02); first non-null wins. An
`Allowance` refusal is never an `unavailable` critic verdict (SPEC-03, X4).

### Allowance passed to model-backed ports (BLUEPRINT §4)

```json
{"remaining_tokens": 12000, "remaining_cost_usd": "0.31"}
```

### `runs` row (table from 001)

`status`: `running`, `awaiting_approval`, `completed`, `stopped`, `failed`, `skipped`.
`skip_reason` (only for `skipped`): `breaker_open`, `killed_global`, `killed_source`, `overlap`.
`failure_reason` (only for `failed`): `resume_attempts_exhausted`, `source_unknown`.
`stop_reason` (only for `stopped`): a `StopReason` value.

| Transition | Writer (through `OpsState.mark_run`) |
|---|---|
| new row `running` or `skipped` | trigger / `relay run` / scheduler |
| `stopped` | guard, in whichever process sets or meets the stop (including invocations by SPEC-04's resume path); ops after an invocation whose state has a `stop_reason` (S05-AC-33) |
| `awaiting_approval`, `completed` (no approval branch), stays `running` | ops, after an invocation it started returns (S05-AC-33) |
| `completed` after the last approval branch | SPEC-04 resume path (S04-AC-34, X16) |
| `failed` | scheduler (S05-AC-21; orphan whose source is removed or disabled: `source_unknown`) |

```json
{
  "run_id": "run:feed:chatty-fixture:2026-12-17T09:00:00.000000Z",
  "source": "feed:chatty-fixture",
  "status": "stopped",
  "stop_reason": "budget_cost",
  "skip_reason": null,
  "failure_reason": null,
  "trial": false,
  "resume_attempts": 0,
  "started_at": "2026-12-17T09:00:00.000000Z",
  "ended_at": "2026-12-17T09:01:12.000000Z",
  "totals": {"input_tokens": 190020, "output_tokens": 9980, "cost_usd": "1.00", "steps": 2}
}
```

### Ledgers

- Usage ledger (`model_usage`, 001, ADR-009): one row per model call with `run_id`; the source of
  truth for consumed tokens and cost (S05-AC-32) and for run cost in the ops report.
- Run budget ledger (`run_budgets`, 004): one row per guarded node execution (S05-AC-28):

```json
{"run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z", "source": "feed:demo-deals",
 "node": "value", "step": 5, "attempt": 1, "started_at": "2026-12-17T09:00:41.200000Z",
 "latency_ms": 1840, "input_tokens": 6100, "output_tokens": 420, "cost_usd": "0.0153",
 "model": "frontier", "outcome": "ok"}
```

`outcome`: `ok`, `skipped_stop`, `refused_budget`, `timeout`, `error`. `model` is the configured
model role or id, never prompt content.

### Ops tables (migration 004, owned by P05)

`source_breakers`, one row per source:

```json
{"source": "feed:chatty-fixture", "state": "open", "consecutive_failures": 3,
 "opened_at": "2026-12-17T09:30:01Z", "cooldown_until": "2026-12-17T10:00:01Z",
 "last_run_id": "run:feed:chatty-fixture:2026-12-17T09:30:00.000000Z"}
```

`state`: `closed`, `open`, `half_open`.

`kill_switch`, one row per scope (`global` or one source), plus an append-only history:

```json
{"scope": "source", "source": "feed:chatty-fixture", "engaged": true,
 "reason": "runaway spend drill", "set_by": "os:<user>", "set_at": "2026-12-17T09:31:00Z"}
```

`alerts`, keyed for idempotency (P4):

```json
{"alert_key": "kill:run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
 "kind": "kill", "run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
 "source": "feed:demo-deals",
 "detail": {"stop_reason": "killed_global", "node": "approval",
            "blocked_offer_ids": ["9b1c4e…"]},
 "raised_at": "2026-12-17T11:02:00Z", "delivered": ["log", "table", "slack"]}
```

```json
{"alert_key": "budget:run:feed:chatty-fixture:2026-12-17T09:00:00.000000Z",
 "kind": "budget", "run_id": "run:feed:chatty-fixture:2026-12-17T09:00:00.000000Z",
 "source": "feed:chatty-fixture",
 "detail": {"stop_reason": "budget_cost", "consumed": {"cost_usd": "1.00", "input_tokens": 190020},
            "limit": {"cost_usd": "1.00", "max_tokens": 200000}, "node": "scout",
            "blocked_offer_ids": []},
 "raised_at": "2026-12-17T09:01:12Z", "delivered": ["log", "table"]}
```

`kind`: `budget`, `breaker`, `kill`, `failure` (BLUEPRINT §4 `Alerts`). Key: `<kind>:<run_id>`;
for breaker openings `breaker:<source>:<opened_at>`; for a `relay kill` engagement
`kill:<scope>:<set_at>`. `detail` holds only enums, ids, counts, tokens, money and node names.
`blocked_offer_ids` lists the offers with an `approve` or `edit` decision whose branch the stop
blocked at that moment (S05-AC-34, X8); offers blocked later in the same run are logged with the
`run_id` and appear in SPEC-04's `orphaned` report. `delivered` contains `slack` only where
`RELAY_SLACK_MODE` is `socket` or `http` and `RELAY_OPS_ALERT_CHANNEL` is set.

### Operator Slack alert (only where `RELAY_SLACK_MODE` is `socket` or `http`)

Posted to `RELAY_OPS_ALERT_CHANNEL` with the bot token; plain text, mrkdwn-escaped, unfurl off,
no buttons:

```
[relay] budget stop: feed:chatty-fixture run run:feed:chatty-fixture:2026-12-17T09:00:00.000000Z
stop_reason=budget_cost consumed 1.00/1.00 USD at node scout
```

### CLI (BLUEPRINT §2.1; exit codes per X9)

Every subcommand: 2 on a usage error, 4 when its target is not implemented yet.

| Command | Behaviour | Exit codes |
|---|---|---|
| `relay run --source <id>` | One run for that source (S05-AC-1..3) | 0 completed or awaiting approval; 1 stopped or failed; 2 unknown or disabled source; 3 skipped (breaker open or killed) |
| `relay schedule [--once]` | Long-running scheduler: resume scan at start and every `RELAY_RESUME_SCAN_S`, expiry sweep every `RELAY_EXPIRE_SWEEP_S`, fires per source schedule. The sweep runs as a child `relay expire` process (CLARIFICATIONS D14) with an explicit env allow-list: the decider-role database URL and, in socket/http mode, the bot token for its ops-mcp child; the worker itself never holds the decider credential. `--once` runs one resume scan, one expiry sweep and every due source once, waits for their automated segments, then exits (tests and cron) | 0 normal shutdown; 1 startup error |
| `relay kill on [--source <id>] --reason <text>` | Engage the global or a source switch | 0; 2 unknown source or missing reason |
| `relay kill off [--source <id>]` | Release it | 0; 2 unknown source |
| `relay kill status` | Print kill switches and breaker state per source | 0 |
| `relay ops-report [--since <duration>]` | Ops report (S05-AC-29); window ends at the injected now; default `--since 7d` | 0; 2 invalid duration |

`relay run` summary line:

```
run=run:feed:demo-deals:2026-12-17T09:00:00.000000Z status=awaiting_approval stop_reason=- tokens=20514/200000 cost=0.0412/1.00 steps=8/40
```

`relay kill status`:

```
global      off
source      feed:chatty-fixture  on   since 2026-12-17T09:31:00Z  by os:<user>  reason "runaway spend drill"
breaker     feed:demo-deals      closed  failures 0
breaker     feed:chatty-fixture  open    failures 3  until 2026-12-17T10:00:01Z
```

### Span (Telemetry port; SEC-TRACE attribute allow-list)

Name `node.<node>` (`node.trigger`, `node.scout`, ..., `node.approval`, `node.learn`). Allowed
attribute keys: `relay.run_id`, `relay.source`, `relay.node`, `relay.step`, `relay.attempt`,
`relay.outcome`, `relay.stop_reason`, `relay.offer_id`, `relay.offer_count_in`,
`relay.offer_count_out`, `relay.dropped_count`, `relay.rule`, `relay.reason_code`,
`relay.stacker_version`, `relay.cost_usd`, `relay.budget.remaining_tokens`,
`relay.budget.remaining_cost_usd`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`,
`gen_ai.usage.output_tokens`, `error.type`. With `RELAY_TRACE_CONTENT=true` only, also
`relay.content.prompt` and `relay.content.response` (masked, each capped at 4000 characters).
`relay.rule` and `relay.reason_code` are closed codes, never free text.

Trace identity: every span of a run carries the trace id derived deterministically from its
`run_id`; each process segment of the run (first invocation, scheduler resume, each SPEC-04
resume) is a separate root span under that trace.

Exporters by mode: `off` none; `console` stdout (tests: in-memory); `otlp` the standard OTLP
endpoint settings; `langsmith` LangSmith's OTel ingestion endpoint
(`https://api.smith.langchain.com/otel`, header `x-api-key` from `RELAY_LANGSMITH_API_KEY`,
R-05 §6) with the same allow-listed spans. LangGraph's automatic LangSmith tracing
(`LANGSMITH_TRACING`) is set by bootstrap only in `langsmith` mode with
`RELAY_TRACE_CONTENT=true`, and only together with the LangSmith client's input/output processing
hook set to the S05-AC-23 mask (X6, CLARIFICATIONS D16); the planner verifies the hook in the
pinned `langsmith` release. If the pinned release has no such hook, auto-tracing stays off in
every mode and content reaches LangSmith only as masked attributes on our spans.

```json
{"name": "node.value", "trace_id": "<derived from run_id>", "duration_ms": 1840,
 "attributes": {"relay.run_id": "run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
   "relay.source": "feed:demo-deals", "relay.node": "value", "relay.step": 5,
   "relay.attempt": 1, "relay.outcome": "ok", "relay.offer_count_in": 4,
   "relay.offer_count_out": 4, "relay.stacker_version": "stk-3f9a1c2b7d40",
   "gen_ai.request.model": "frontier", "gen_ai.usage.input_tokens": 6100,
   "gen_ai.usage.output_tokens": 420, "relay.cost_usd": "0.0153",
   "relay.budget.remaining_cost_usd": "0.9435"}}
```

### Shared metric definitions (X10; ops-report queries, also used by SPEC-06 through `OpsState`)

The window is `[now - since, now)` by the injected clock. "Human decision" means `via` in
`slack`, `console` (X17: `system` and `demo` are excluded). Approved means `action` in
`approve`, `edit`. A figure with n = 0 prints `no data`; SPEC-06 additionally applies its
`EVAL_MIN_N` rule when it renders the same figure.

| Figure | Definition | n |
|---|---|---|
| Offers per source | `offers` rows first recorded in the window, per source | runs of that source started in the window (not `skipped`) |
| Opportunities surfaced per run | mean of opportunities recorded per run started in the window (not `skipped`) | those runs |
| Approval rate | approved human decisions / (approved + `reject`) human decisions, decided in the window | denominator |
| Cost per approved opportunity | usage-ledger cost of runs started in the window / approved human decisions on offers of those runs | approved count |
| Budget stops per reason | runs started in the window with status `stopped` and a `budget_*` stop reason, per reason | runs started in the window |
| Breaker trips per source | `breaker` alerts raised in the window, per source | breaker alerts |
| Breaker state per source | current `source_breakers` row (not windowed) | sources |
| Per-node latency p50 / p95 | nearest-rank percentiles of `latency_ms` over run-budget ledger rows in the window with outcome other than `skipped_stop`, per node | rows |
| Per-node tokens and cost | sums over the same ledger rows, per node | rows |

Ops report example output:

```
ops report 2026-12-10T00:00Z .. 2026-12-17T00:00Z
offers per source        feed:demo-deals 212 (runs n=96)   feed:chatty-fixture 0 (runs n=3, stopped 3)
surfaced per run         mean 1.9 (n=96)
approval rate            41% (approved 75 / decided 183)
cost per approved opp    0.018 USD (cost 1.35 USD / approved 75)
breakers                 feed:demo-deals closed; feed:chatty-fixture open until 2026-12-17T10:00:01Z
node latency p50/p95     scout 2.1s/6.4s (n=99)  value 1.8s/3.0s (n=96)  ...
tokens / cost by node    scout 1.2M / 0.61 USD  value 0.6M / 0.70 USD  ...
```

No SQL views are added in 004 (004 may apply before 003; the approval figures read 003 tables
through the report queries).

Errors: CLI errors print one line with a code and the source id or setting name; never a stack
trace, connection string or secret.

## Edge cases

| Case | Expected outcome |
|---|---|
| Empty feed | Run completes (dedup router to learn); counts are zero; breaker counts it as success. |
| Scout model provider down for every item (SPEC-01 C18) | Items are dropped by the scout; the run completes with zero offers; no alert; not a breaker failure (S05-AC-7). |
| Feed unreachable (the remote source refused, failed, timed out, rate-limited or sent a refused document; `source_unavailable`) | Scout sets `source_unavailable` (SPEC-01 S01-AC-21); feeds-mcp itself down is a node failure instead (row below; SPEC-01 S01-AC-37); run `stopped`; one breaker failure; no per-run alert; the breaker alert fires when the threshold is reached (S05-AC-7, S05-AC-27). |
| Chatty source (many items, huge pages) | Scout stops at the item / fetch caps (SPEC-01; logged with a count, not a failure) or its model calls are refused for lack of `Allowance`; run stops `budget_tokens` or `budget_cost`; one budget alert; consumed never above limits; after `RELAY_BREAKER_FAILURES` such runs the breaker opens; other sources unaffected (S05-AC-6, S05-AC-14). |
| Budget exhausted between nodes | Guard sets `stop_reason`, skips the body, routes to END; run row `stopped`; checkpoint kept; one alert (AC-13). Offers already recorded count as seen and are not valued by a later run (SPEC-01 C9, X15). |
| `Allowance` refusal inside the scout, value or critic node | The port refuses before any provider call; the node returns the work it completed with `Usage.refused`; the guard stops the run with `budget_*` at the next boundary (S05-AC-13, X4). A refusal in the critic stops the run before rank, so nothing from that run is surfaced; no candidate is marked `unavailable` for it. |
| Deadline passes while a node is running | The node finishes or times out (`RELAY_NODE_TIMEOUT_S`); the next guard in the automated segment stops the run with `budget_deadline`. Rate-limit waits inside feeds-mcp count against the deadline (SPEC-01 C20). |
| Deadline passes while the run waits for a buyer | No effect: approval and learn are exempt from deadline and steps (S05-AC-15); expiry is SPEC-04's path, run on a timer by `relay schedule` (S05-AC-30). |
| Step budget reached | `budget_steps`, never a recursion-limit error (S05-AC-16). |
| Breaker open when the schedule fires | Skipped run row `breaker_open`; no graph run; no alert (the alert was raised when it opened). |
| `relay run` on an open breaker | Refused, exit 3 (S05-AC-3); no `--force` probe, no manual reset. |
| Breaker half-open trial fails | Reopens for a full cool-down; one new breaker alert (new opening key). |
| Kill switch engaged mid-run | In-flight node finishes (bounded by `RELAY_NODE_TIMEOUT_S`); the next guard stops the run `killed_*`; one kill alert per run. |
| Kill switch on when a buyer approves | Decision stays recorded by SPEC-04's resume path; the guard stops the resumed branch before its body; run `stopped` `killed_*`; no draft PO and no confirmation; the kill alert lists the `offer_id` (S05-AC-10, S05-AC-34, X8). The card is not updated. |
| Cost budget exhausted when a buyer approves | Same as the kill case with `budget_cost` and a budget alert (S05-AC-15, S05-AC-34). |
| Sibling branch of a stopped run decided later (kill released meanwhile) | SPEC-04's resume path reads the run status first: for a `stopped` or `failed` run it records the decision but does not resume (outcome `recorded_run_stopped`, `relay decide` exit 0; SPEC-04 S04-AC-41, CLARIFICATIONS D15); an approve/edit there shows as `orphaned` in `relay expire --report` (S04-AC-39). If such a branch is nevertheless resumed, the guard sees the run's `stop_reason` and skips the body (S05-AC-31): no PO. |
| Kill switch released | Stopped runs stay stopped; no automatic PO for blocked approvals (X8); the next schedule fire starts a fresh run. |
| Expiry sweep while a kill switch is on | The sweep still runs (S05-AC-30); SPEC-04 records `expired`; the guard stops the resumed branch (no card update), run `stopped` `killed_*`, one kill alert per run; an expired branch never creates a PO. |
| Worker crash mid-run | Run row stays `running`; on the next scan the scheduler resumes it from its last checkpoint; completed nodes are not re-executed; the in-flight node re-runs from its start (S05-AC-19); its earlier lost spend counts through the usage ledger (S05-AC-32). |
| Crash while paused for approval | Status `awaiting_approval`; the scheduler does not touch it (S05-AC-20); SPEC-04's resume path continues it on decision or expiry. |
| Card post failed in one approval branch while siblings wait at interrupts | The invocation ends with a failed task; the run stays `running` (S05-AC-33), so the resume scan retries it up to `RELAY_RESUME_MAX_ATTEMPTS`; only the failed branch re-runs while sibling interrupts stay pending (P00 capability test, CLARIFICATIONS D17), and the re-run branch re-reaches its interrupt idempotently (SPEC-04); then `awaiting_approval`. |
| Repeated crash or repeated node failure of the same run | After `RELAY_RESUME_MAX_ATTEMPTS` resumes: `failed`, one failure alert, one breaker failure (S05-AC-21). |
| Two `relay schedule` processes, or `relay run` during `relay schedule` | Per-source single flight holds across processes; the second start is a skipped `overlap` row (S05-AC-4); an orphan is resumed by one process only. |
| More due sources than `RELAY_SCHEDULE_MAX_CONCURRENT` | Excess sources wait for a free slot in fire order; none is skipped for it. |
| Postgres unavailable | Guard fails the step without running the body and without `stop_reason`; the run stays resumable (S05-AC-18); the scheduler logs and retries on its next tick; no new runs start. |
| feeds-mcp list call, valuation-mcp, ops-mcp or a model provider down for a whole node | The node fails after `RELAY_NODE_MAX_ATTEMPTS`; the run stays `running` with its checkpoint (offers are not dropped, SPEC-02 #14a, X15); the resume scan retries it up to `RELAY_RESUME_MAX_ATTEMPTS`; then `failed`, one failure alert, one breaker failure for that source only. Another source's runs are unaffected. |
| Model timeout or invalid output | Timeout: retried per S05-AC-17. Invalid output: dropped and logged by the owning node (SEC-Q3); for ops it is a normal step with its usage counted. |
| Source removed from or disabled in the registry while one of its runs is orphaned | Not resumed; marked `failed` with `source_unknown`; one failure alert; no breaker change. |
| Trace exporter unreachable, or `RELAY_LANGSMITH_API_KEY` missing with `TRACING=langsmith` | Run outcome unchanged; one logged delivery warning per process (S05-AC-26); a missing key refuses to start tracing (logged), not the run. |
| `TRACING=langsmith` with `TRACE_CONTENT=true` | Our masked spans and LangGraph's auto-traces both reach LangSmith; traces may appear twice (R-05 §6, unverified de-duplication); local debugging only; auto-traced content passes through the S05-AC-23 mask hook, or auto-tracing stays off when the pinned release has no hook (D16). |
| Operator Slack channel post fails, or `RELAY_SLACK_MODE=console` | Alert stays recorded in the table and log; run unchanged (S05-AC-26); in console mode no Slack post is attempted and the worker holds no bot token. |
| Duplicate alert after a resume or retry | Suppressed by the alert key (S05-AC-27, P4). |
| Two `relay run` calls for one source in quick succession | Single flight per source; `run_id` carries microseconds, so ids stay unique per source. |
| Clock fixed by `RELAY_NOW` | Schedules, deadlines, cool-downs and sweeps are computed from the injected clock only; tests advance it explicitly. |
| Partial fan-out failure | There is no source fan-out inside a run (ADR-014); each source is a separate run, so one run's failure cannot cancel another. A failed approval branch keeps its run resumable (S05-AC-33). |

## Untrusted-input handling

| Untrusted input | Cap / normalise | Validation | Never | Proved by |
|---|---|---|---|---|
| Prompt and response text of model calls | Masked and capped at 4000 characters per attribute only when `RELAY_TRACE_CONTENT=true` | SEC-SECRET patterns redacted before export | In spans, logs, alerts or the report by default | S05-AC-22, S05-AC-23 |
| Feed, page and offer text in state (titles, descriptions, URLs) | Not exported; only counts and `offer_id` | Attribute allow-list enforced at span creation; LangSmith auto-tracing off while `RELAY_TRACE_CONTENT=false` | In spans, logs, alerts, ops report | S05-AC-22, S05-AC-25 |
| Exception and validation messages from nodes | Reduced to `error.type` and a closed `reason_code` | Reason codes are a closed enum | Message text exported or alerted | S05-AC-22 |
| Comparable prices and valuations (trusted-private, treated like untrusted for export) | Not exported; only `stacker_version` | Allow-list | In spans or alerts by default | S05-AC-22 |
| `Usage` numbers from provider metadata | Non-negative integers and Decimal | Range-checked before they reach the ledger or the budget | Used to choose an edge other than the stop router | S05-AC-13, S05-AC-14 |
| Model output in general | n/a for ops | Ops never reads model output for control decisions; budget and kill decisions read only `Usage`, settings, the clock and ops tables (P1, ARCH-08) | Selecting an edge, node or tool | S05-AC-9, S05-AC-31, topology snapshot (P00) |

No untrusted value is ever passed to a model by ops; ops makes no model calls.

## [NEEDS CLARIFICATION]

None: every Gate 1 item (#1-#29) is folded in above; #30 (masking of LangSmith auto-traces) was
accepted as CLARIFICATIONS D16 and is folded into S05-AC-25, the tracing contract and Edge cases.

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| AC-1 | DESIGN §2.3, §3.1 node 1; BLUEPRINT §5.1; ADR-014 | `test_ac01_schedule_fire_runs_only_that_source`, `test_ac01_trigger_writes_source_and_budget_only` | unit |
| AC-2 | DESIGN §2.3, §3.4; P5; BLUEPRINT §7 Breakers | `test_ac02_breaker_opens_after_n_failures`, `test_ac02_open_breaker_skips_until_cooldown`, `test_ac02_other_sources_unaffected` | unit |
| AC-13 | DESIGN §2.3, §3.4; P5; BLUEPRINT §5.3 | `test_ac13_token_budget_stops_run`, `test_ac13_cost_budget_stops_run`, `test_ac13_step_budget_stops_run`, `test_ac13_deadline_stops_run`, `test_ac13_checkpoint_kept_and_alert`; `test_ac13_stop_keeps_postgres_checkpoint` | unit; integration |
| S05-AC-1 | BLUEPRINT §2.1, §5.1; SPEC-01 C2 | `test_s05_ac1_run_cli_one_run_and_summary`, `test_s05_ac1_run_id_format_and_parse` | unit |
| S05-AC-2 | BLUEPRINT §2.1 exit codes (X9) | `test_s05_ac2_unknown_or_disabled_source_exit_2` | unit |
| S05-AC-3 | DESIGN §3.4; AC-2; BLUEPRINT §2.1 | `test_s05_ac3_run_refused_when_breaker_open_or_killed` | unit |
| S05-AC-4 | DESIGN G1; BLUEPRINT §5.1 | `test_s05_ac4_overlap_skipped`, `test_s05_ac4_max_concurrent_waits`; `test_s05_ac4_single_flight_across_processes` | unit; integration |
| S05-AC-5 | BLUEPRINT §5.3 (automated segment); ADR-014 | `test_s05_ac5_paused_run_does_not_block_next_run` | unit |
| S05-AC-6 | DESIGN §5 phase 5, §6 cost tests; BLUEPRINT §6 P05, §10 | `test_s05_ac6_chatty_source_stopped_others_unchanged` | unit |
| S05-AC-7 | AC-2; P5; SPEC-01 C18 | `test_s05_ac7_failure_counting_rules` | unit |
| S05-AC-8 | AC-2 | `test_s05_ac8_half_open_single_trial` | unit |
| S05-AC-9 | BLUEPRINT §5.3; P1, ARCH-08 | `test_s05_ac9_guard_check_order_and_accounting` | unit |
| S05-AC-10 | DESIGN §3.4, §7 rollback; P2, P5; INV-AC10 | `test_s05_ac10_global_kill_stops_all`, `test_s05_ac10_source_kill_stops_one`, `test_s05_ac10_kill_blocks_po_after_approval` | unit |
| S05-AC-11 | DESIGN §7 rollback; BLUEPRINT §2.1 | `test_s05_ac11_kill_cli_persists_and_alerts`; `test_s05_ac11_kill_seen_by_other_process` | unit; integration |
| S05-AC-12 | BLUEPRINT §5.2, §5.3, §7 | `test_s05_ac12_limits_fixed_at_start_and_after_resume`, `test_s05_ac12_looser_override_refused` | unit |
| S05-AC-13 | BLUEPRINT §4 Allowance, §5.3; ADR-009; X4 | `test_s05_ac13_allowance_refusal_no_provider_call_and_stop`, `test_s05_ac13_completed_work_kept` | unit |
| S05-AC-14 | P5; ADR-009 | `test_s05_ac14_consumed_never_above_limits` | unit |
| S05-AC-15 | BLUEPRINT §5.3; §6 P06 (cross P04/P05) | `test_s05_ac15_approval_exempt_from_deadline_and_steps` | unit |
| S05-AC-16 | BLUEPRINT §5.5 recursion limit; R-01 §5 | `test_s05_ac16_step_budget_not_recursion_error` | unit |
| S05-AC-17 | DESIGN §3.4 timeouts and backoff; R-01 §5 | `test_s05_ac17_timeout_retry_then_resumable` | unit |
| S05-AC-18 | Security skill "fail closed"; R-01 §5 | `test_s05_ac18_ops_state_unreadable_fails_step_resumable` | unit |
| S05-AC-19 | DESIGN §3.4 durability; BLUEPRINT §5.5; R-01 §4 | `test_s05_ac19_orphan_resumed_completed_nodes_not_rerun`; `test_s05_ac19_kill_worker_and_resume_postgres` | unit; integration |
| S05-AC-20 | BLUEPRINT §5.4, §5.5 | `test_s05_ac20_scheduler_never_resumes_paused_or_ended` | unit |
| S05-AC-21 | P5 | `test_s05_ac21_resume_cap_marks_failed`, `test_s05_ac21_removed_source_marked_failed` | unit |
| S05-AC-22 | BLUEPRINT SEC-TRACE, §10; DESIGN §2.5 | `test_s05_ac22_no_content_in_spans_logs_alerts` (in-memory exporter, fixture feed incl. injection pages, canary strings in titles, page bodies, comparable prices, exception messages) | unit |
| S05-AC-23 | BLUEPRINT SEC-TRACE | `test_s05_ac23_trace_content_masked` | unit |
| S05-AC-24 | DESIGN §3.4 observability; R-05 §6 | `test_s05_ac24_one_span_per_node_shared_trace_id` | unit |
| S05-AC-25 | BLUEPRINT SEC-TRACE, TEST-01; R-05 §6; X6; D16; U3 | `test_s05_ac25_tracing_modes_and_no_litellm_callbacks`; `test_s05_ac25_langsmith_live` | unit; live |
| S05-AC-26 | DESIGN G1; R-05 §7 | `test_s05_ac26_exporter_and_slack_failure_do_not_change_run` | unit |
| S05-AC-27 | P4; BLUEPRINT §4 Alerts, §8, SEC-Q2; X18 | `test_s05_ac27_one_alert_per_key_after_resume`, `test_s05_ac27_breaker_open_alert`, `test_s05_ac27_budget_alert`, `test_s05_ac27_slack_only_in_socket_or_http`; `test_s05_ac27_alert_key_unique` | unit; integration |
| S05-AC-28 | DESIGN §3.4; ADR-009; R-05 §6 | `test_s05_ac28_ledger_row_per_node_in_every_mode`; `test_s05_ac28_ledger_persisted` | unit; integration |
| S05-AC-29 | DESIGN §3.4 dashboards; P8; X10, X11 | `test_s05_ac29_report_measured_with_n_and_no_data`, `test_s05_ac29_shared_metric_definitions`; `test_s05_ac29_report_over_postgres` | unit; integration |
| S05-AC-30 | X7; D14; SPEC-04 AC-12; DESIGN §7 rollback; ADR-014; BLUEPRINT §8 | `test_s05_ac30_schedule_runs_expiry_sweep_even_when_killed` | unit |
| S05-AC-31 | BLUEPRINT §5 stop routers; S05-AC-11; X8; P2 | `test_s05_ac31_stopped_run_skips_later_branches` | unit |
| S05-AC-32 | ADR-009; Gate 1 #18; P5 | `test_s05_ac32_resume_budget_reconciled_with_ledger` | unit |
| S05-AC-33 | X16; SPEC-04 S04-AC-34; Gate 1 #9; R-01 §4 | `test_s05_ac33_run_status_after_invocation` | unit |
| S05-AC-34 | X8; SPEC-04 C-13; P2; INV-AC10 | `test_s05_ac34_blocked_approval_listed_no_later_po` | unit |

## Verification

| AC | Recipe |
|---|---|
| AC-1 | `uv run pytest -q -k ac01`: with two fixture sources and a fixed clock, advancing the clock past one source's interval starts exactly one run whose state `source` is that source; no other source's feed fake is called. |
| AC-2 | `uv run pytest -q -k ac02`: a fake feed failing `BREAKER_FAILURES` times opens the breaker; fires before the cool-down end produce `skipped` rows with `breaker_open`; the other source's runs are unchanged. |
| AC-13 | `uv run pytest -q -k ac13` then `uv run pytest -q -m integration -k "ops and ac13"`: each budget dimension stops the run with its `stop_reason`, the node body after the stop is never called (spy), the checkpoint (in-memory checkpointer, then Postgres) still holds the last state, and exactly one `budget` alert is recorded. |
| S05-AC-1 | `uv run pytest -q -k s05_ac1`: one run, `run_id` matches the Contracts format and parses back to source and timestamp; manual: `uv run relay run --source feed:demo-deals` prints one summary line and exits 0. |
| S05-AC-2 | `uv run pytest -q -k s05_ac2`; manual: `uv run relay run --source feed:nope` prints the id and exits 2. |
| S05-AC-3 | `uv run pytest -q -k s05_ac3`; manual: `uv run relay kill on --source feed:demo-deals --reason drill`, then `uv run relay run --source feed:demo-deals` exits 3 and prints the kill scope; `uv run relay kill off --source feed:demo-deals`. |
| S05-AC-4 | `uv run pytest -q -k s05_ac4` and `uv run pytest -q -m integration -k "ops and s05_ac4"`: two scheduler instances on one Postgres start one automated segment per source; the other records `overlap`; with more due sources than `SCHEDULE_MAX_CONCURRENT`, the excess start later in fire order and none is skipped. |
| S05-AC-5 | `uv run pytest -q -k s05_ac5`: a run paused at approval does not prevent the next fire for the same source from starting a run. |
| S05-AC-6 | `uv run pytest -q -k s05_ac6`: chatty and demo fixtures scheduled together; chatty runs end `budget_*`, the breaker opens after the configured count, and the demo runs' offers, opportunities and card spy calls equal a demo-only baseline. |
| S05-AC-7 | `uv run pytest -q -k s05_ac7`: table-driven outcomes (completed, failed, budget stop, `source_unavailable`, kill stop, skipped, zero offers, all dropped) against the expected failure count. |
| S05-AC-8 | `uv run pytest -q -k s05_ac8`: after the cool-down only one trial run starts; success closes, failure reopens with a new `cooldown_until`. |
| S05-AC-9 | `uv run pytest -q -k s05_ac9`: spies record the order kill-global, kill-source, budget, body; usage and steps increase by the node's values. |
| S05-AC-10 | `uv run pytest -q -k s05_ac10`: global kill stops runs of every source at the next node; source kill stops only that source; with kill on, a recorded approve decision and a resumed branch produce zero `create_draft_po` and zero confirmation calls on the ops spy (INV-AC10 holds). |
| S05-AC-11 | `uv run pytest -q -k s05_ac11` and `uv run pytest -q -m integration -k "ops and s05_ac11"`: the switch row has OS user, time and reason; another process sees it at its next node; one `kill` alert; releasing it restarts nothing. |
| S05-AC-12 | `uv run pytest -q -k s05_ac12`: the budget in state after trigger equals settings tightened by overrides; a looser override is refused at load; after a simulated crash and resume the budget is byte-identical. |
| S05-AC-13 | `uv run pytest -q -k s05_ac13`: with a small `Allowance`, the FakeChat spy records no call for the refused request; offers or valuations completed before it are in state; the run ends `budget_tokens` or `budget_cost`. |
| S05-AC-14 | `uv run pytest -q -k s05_ac14`: across the chatty fixture and randomised (seeded) usage sequences, recorded consumed tokens and cost are always <= limits. |
| S05-AC-15 | `uv run pytest -q -k s05_ac15`: advancing the clock past the deadline and the step budget while branches wait, then approving, still creates the PO; a kill or a cost exhaustion at that point stops the branch. |
| S05-AC-16 | `uv run pytest -q -k s05_ac16`: a graph with a retrying fake reaches `RUN_MAX_STEPS`; the run ends `budget_steps`, no recursion-limit exception escapes. |
| S05-AC-17 | `uv run pytest -q -k s05_ac17`: a fake node sleeping past the timeout is attempted `NODE_MAX_ATTEMPTS` times with the backoff sequence on the fixed clock; the invocation ends with the checkpoint kept, status `running`, the failed node still pending, and no alert yet. |
| S05-AC-18 | `uv run pytest -q -k s05_ac18`: an `OpsState` fake that raises on read; the node body spy is not called; `stop_reason` stays null; the run's next node is still pending. |
| S05-AC-19 | `uv run pytest -q -k s05_ac19` then `uv run pytest -q -m integration -k "ops and s05_ac19"`: a worker process killed during `value` leaves status `running`; `relay schedule --once` resumes it; trigger, scout, dedup and normalise call counts stay at 1; ledger totals are not doubled. |
| S05-AC-20 | `uv run pytest -q -k s05_ac20`: runs in each excluded status are never passed to resume (spy). |
| S05-AC-21 | `uv run pytest -q -k s05_ac21`: a run that crashes on every resume ends `failed` after the cap with one alert and one breaker failure; an orphan whose source was removed ends `failed` `source_unknown` with no breaker change. |
| S05-AC-22 | `uv run pytest -q -k s05_ac22`: with `TRACING=console` routed to an in-memory exporter and a captured log, run the fixture feed including the planted injection pages; assert no canary string (page body, title, URL, comparable price, exception message, fake secret) appears in any span attribute, span event, log record or alert, and every attribute key is in the allow-list. Matches the BLUEPRINT §10 safety scenario. |
| S05-AC-23 | `uv run pytest -q -k s05_ac23`: with `TRACE_CONTENT=true`, content attributes exist, are capped at 4000 characters, and a planted fake key is redacted. |
| S05-AC-24 | `uv run pytest -q -k s05_ac24`: the in-memory exporter holds one `node.<name>` span per guarded execution, all with the trace id derived from the `run_id` (also across a resume in a second segment), with the listed attributes. |
| S05-AC-25 | `uv run pytest -q -k s05_ac25`: `off` configures no exporter and leaves LangSmith tracing unset; `langsmith` with `TRACE_CONTENT=false` configures an OTLP exporter to the LangSmith OTel endpoint with the `x-api-key` header and leaves `LANGSMITH_TRACING` unset, and sets it only with `TRACE_CONTENT=true` together with the masking hook (a content marker and a planted secret in a node input reach the hook's output masked and capped); LiteLLM's callback lists stay empty in every mode (checked without importing LiteLLM in unit tests: the bootstrap never registers callbacks). Live (opt-in, only on user request, needs `RELAY_LANGSMITH_API_KEY`): `uv run pytest -q -m live -k s05_ac25_langsmith` runs the demo fixture with `TRACING=langsmith`; the exporter reports successful delivery and the exported spans carry no content attribute. |
| S05-AC-26 | `uv run pytest -q -k s05_ac26`: an exporter and a Slack alert fake that raise; the run's final state equals the baseline; one warning logged without payload. |
| S05-AC-27 | `uv run pytest -q -k s05_ac27` and `uv run pytest -q -m integration -k "ops and s05_ac27"`: a budget stop resumed twice and a breaker opening produce exactly one alert row each; the Slack alert fake is called only with `SLACK_MODE` socket or http and the channel set; the alert key is unique in Postgres. |
| S05-AC-28 | `uv run pytest -q -k s05_ac28` and `uv run pytest -q -m integration -k "ops and s05_ac28"`: with `TRACING=off` the ledger still has one row per guarded execution with the listed fields. |
| S05-AC-29 | `uv run pytest -q -k s05_ac29` and `uv run pytest -q -m integration -k "ops and s05_ac29"`: on seeded rows (including `demo` and `system` decisions and `skipped_stop` ledger rows) the report figures equal hand-computed values from the shared definitions with their n; an empty window prints `no data`. Manual: `uv run relay ops-report --since 7d`. |
| S05-AC-30 | `uv run pytest -q -k s05_ac30`: advancing the fixed clock by `EXPIRE_SWEEP_S` under `relay schedule` invokes the expiry path once per interval (spy: one child `relay expire` spawn whose env holds only allow-listed keys and the decider-role URL), also with the global kill switch on. |
| S05-AC-31 | `uv run pytest -q -k s05_ac31`: two approval branches; a kill stops the first resumed branch; the kill is released; resuming the second branch calls no node body (spy), writes a `skipped_stop` ledger row, creates no PO and no second alert. |
| S05-AC-32 | `uv run pytest -q -k s05_ac32`: the usage-ledger fake holds spend for a node attempt that crashed before its checkpoint; after resume the guard's budget check uses the ledger total and stops the run when that total reaches the limit. |
| S05-AC-33 | `uv run pytest -q -k s05_ac33`: table-driven invocations (END reached, all branches at interrupts, one branch failed with siblings at interrupts, stop reason set) record `completed`, `awaiting_approval`, `running`, `stopped` on the `OpsState` fake. |
| S05-AC-34 | `uv run pytest -q -k s05_ac34`: with kill on, an approved branch resumed; the kill alert detail lists its `offer_id`; after release, a resume and a fresh run of the same source produce zero `create_draft_po` calls for it. |

Whole-area gate: `make check` green, then `make integration`; the BLUEPRINT §10 safety
scenarios "a chatty source trips its budget and breaker while other sources run" (S05-AC-6),
"worker killed mid-run resumes" (S05-AC-19) and "no span contains page text or comparable
prices with `TRACE_CONTENT=false`" (S05-AC-22) pass.
