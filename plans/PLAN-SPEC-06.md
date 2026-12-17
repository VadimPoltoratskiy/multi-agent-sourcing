# PLAN-SPEC-06: Learning loop, evaluation, end-to-end safety suite and deployment notes
Spec: specs/SPEC-06-learn.md
Phases: P06
Execution mode: multi
Depends-on phases: P01, P02, P04, P05 (and through them P00, P03)

Binding inputs: `docs/BLUEPRINT.md` rev 4, `specs/CLARIFICATIONS.md` Parts A, B and D,
`docs/constitution.md`, ADR-001, 002, 004, 005, 006, 007, 009, 010, 011, 014, 015,
`docs/research/R-01`, `R-02`, `R-03`, `R-05`. Modal facts in this plan come from a `researcher`
run against official Modal docs at plan time (2026-12-17). The URLs are in the T10 citation
table. Facts it could not confirm are under Open questions.

## Goal
Record every run's decisions, reasons and predictions once, keyed by `offer_id`. Import or
synthesise realised resale prices and join them by `offer_id`. Refit the stacker from them
behind a gate, with versioning, an activation history and rollback. Keep the scout and
decision evaluation sets frozen and hashed. `relay eval` writes `verifications/EVAL-REPORT.md`
covering every DESIGN §6 evaluation and §3.6 KPI, each measured or marked "not measured". An
e2e suite and a `live` injection eval prove the cross-phase safety properties.
`docs/deploy-modal.md` documents a safe Modal deployment (SPEC-06 G1-G8).

## Phase P06: Learn, evaluation, e2e, deployment notes (wave 3)
Owned paths (BLUEPRINT §2, expanded):
- `migrations/005_learn.sql`
- `eval/scout/**`, `eval/decisions/**`
- `src/relay_sourcing/graph/nodes/learn.py` (replaces the P00 stub body; the signature is kept)
- `src/relay_sourcing/adapters/postgres/learn.py`
- `src/relay_sourcing/ml/refit.py`, `src/relay_sourcing/ml/eval_sets.py`,
  `src/relay_sourcing/ml/decision_metrics.py`
- `src/relay_sourcing/bootstrap/wire_learn.py` (replaces the P00 stub body),
  `src/relay_sourcing/bootstrap/eval.py`, `src/relay_sourcing/bootstrap/refit.py`,
  `src/relay_sourcing/bootstrap/sales.py`
- `tests/unit/learn/**`, `tests/integration/test_learn_*.py`, `tests/eval/**`, `tests/e2e/**`,
  `tests/live/test_learn_*.py`
- `docs/deploy-modal.md`

Generated at run time, not a source path: `verifications/EVAL-REPORT.md` (BLUEPRINT §10; see
Open question 14). Tests never write into the repo: every test that runs `relay eval`,
`--snapshot-decisions` or `relay sales import` uses `monkeypatch.chdir(tmp_path)` and a copied
`eval/` tree.

Concurrent phases in this wave: none (P06 runs alone in wave 3). Every path of P00-P05 is
read-only for this phase. A needed change there is an Open question, never a local edit.

Layer placement (python-architecture skill §2):
- The learn node is `graph` (ARCH-03): ports and domain only.
- The Postgres learning adapter is `adapters` (ARCH-04).
- Metrics, refit, the synthetic sales generator and eval-set logic are `ml` (ARCH-07). They are
  pure over rows and bytes. All file and DB I/O goes through ports or happens in `bootstrap`.
- CLI entry points, settings, wiring, file reading and report rendering are in `bootstrap`
  (ARCH-06).
- BLUEPRINT gives P06 no `domain` module and no `ml/realised_sales.py` or `ml/eval_report.py`.
  The defaults below therefore place the synthetic sales generator and the row validation in
  `ml/refit.py`, and the report model and renderer in `bootstrap/eval.py`. Open question 2
  proposes dedicated files.

Cross-plan contracts assumed (names from BLUEPRINT §4/§4.1 and the specs; exact signatures
come from PLAN-00 and the wave 1/2 plans; any mismatch is reconciled through Open questions
1-9):
- **PLAN-00**
  - `LearningStore`, `StackerStore`, `OpsState`, `DecisionStore`, `Alerts`, `Telemetry` ports
    and their in-memory fakes in `adapters/fakes.py`.
  - `LearnDeps` in `graph/build.py`.
  - `bootstrap/common.py` graph builder.
  - The shared Postgres fixture and `RELAY_NOW` clock in `tests/conftest.py`.
- **PLAN-SPEC-01**
  - The scout node factory and the `FeedsClient` wiring in `bootstrap/wire_scout.py`.
  - The fixture transport.
  - The planted fixture feed and its expected-outcome manifest under `fixtures/feeds/`.
- **PLAN-SPEC-02**
  - Module functions:
    - `ml/fit_stacker.py`: fit procedure and content-derived version id.
    - `ml/metrics.py`: MAE with CI, paired bootstrap, calibration.
    - `ml/eval_valuation.py`: slice estimates and the holdout report.
    - `ml/synth_sold_history.py`: the price draw.
    - `domain/valuation.py`: blend with weights.
  - Data and wiring:
    - The holdout definition under `eval/valuation/`.
    - `StackerStore.save` / `list_versions` / `activate`.
    - The valuation ports from `bootstrap/wire_valuation.py`.
- **PLAN-SPEC-03**
  - The cost model `domain/margin.py`.
  - The fee and returns-reserve tables loaded through `bootstrap/wire_decision.py`.
- **PLAN-SPEC-04**
  - The single resume path `bootstrap/resume.py`.
  - `bootstrap/decide.py` and `bootstrap/expire.py`, including `--report`.
  - The ops-mcp `build_server`, the console Slack adapter and the Postgres approval store.
- **PLAN-SPEC-05**
  - The guard.
  - `bootstrap/run.py`, `schedule.py` (`--once`) and `kill.py`.
  - The ops-report queries behind `OpsState`, the Postgres ops state and the tracing adapter
    with an in-memory exporter.

### P06-T1: Migration 005 and the Postgres learning store
- Action:
  - Write `migrations/005_learn.sql`, with these tables:
    - `learn_rows`: PK `offer_id`, FK to `offers(offer_id)` from 001. Columns per the SPEC-06
      learn-row contract.
    - `run_outcomes`: PK `run_id`. `dropped_by_rule` is a `jsonb` column.
    - `realised_sales`: PK `offer_id`, FK to `offers`. CHECK constraints: `origin in
      ('synthetic','import')`, `unit_sale_price > 0`, `units_sold >= 0`, `units_returned >= 0`.
      The table also carries `batch_id`. 005 creates only the five BLUEPRINT tables. A
      `--replace` overwrite is recorded as a structured log record (`offer_id`, `batch_id`,
      previous `batch_id`), not as a sixth table.
    - `stacker_activations`: append-only, `id bigserial` PK, `kind` CHECK in
      (`refit`, `rollback`, `forced`, `reconciled`).
    - `eval_runs`: append-only, `id bigserial` PK. `eval_id` is not unique, because two runs on
      the same injected clock share it (S06-AC-30 and S06-AC-31).
  - Money columns are `numeric(12,2)`. Timestamps are `timestamptz`.
  - Create the `relay_learn` role idempotently in a `DO $$ ... IF NOT EXISTS (SELECT FROM
    pg_roles ...)` block, `NOLOGIN` (Open question 6). Grant it the following:
    - SELECT on the 001-004 tables it reads.
    - INSERT on `realised_sales*`, `stacker_activations` and `eval_runs`.
    - The `stacker_versions` privileges that P02's `save` / `activate` need.
  - Grant INSERT and SELECT on `learn_rows` and `run_outcomes` to `relay_app` and
    `relay_decider`. The learn node runs in the worker or in a resuming process (BLUEPRINT §8,
    CLARIFICATIONS D14).
  - Implement `adapters/postgres/learn.py`, the `LearningStore` (method set in Open question 1):
    - Parameterised SQL only (SEC-SQL).
    - `INSERT ... ON CONFLICT (offer_id) DO NOTHING` for learn rows, and `ON CONFLICT (run_id)
      DO NOTHING` for run outcomes (IDEM-01).
    - One transaction for a run's learn rows plus its outcome.
    - Realised-sales insert is first-wins (`ON CONFLICT DO NOTHING`). With `replace=True` it
      does `ON CONFLICT DO UPDATE ... RETURNING` the previous `batch_id`, so the caller can log
      each overwrite.
    - Read-only joins over `offers`, `opportunities`, `dropped_offers`, `valuations`,
      `decisions`, `draft_po`, `approval_cards`, `approval_log`, `learn_rows` and
      `realised_sales`.
    - The INV-AC10 anti-join exactly as the SPEC-04 C5 query contract: `draft_po` rows, and
      `approval_log` rows with event `confirmation_posted`, against `decisions` with action in
      (`approve`, `edit`).
  - Add one parametrised contract test over the fake and the real store (python-architecture
    §3).
- Owned paths: `migrations/005_learn.sql`, `src/relay_sourcing/adapters/postgres/learn.py`,
  `tests/unit/learn/test_store_contract.py`, `tests/integration/test_learn_store.py`
- Depends-on: none (all upstream phases are merged before wave 3)
- Skills: python-architecture, security, valuation-ml
- Acceptance:
  - S06-AC-3 (store level): a second upsert of the same learn rows and run outcome leaves
    exactly one row per `offer_id` and one per `run_id` (fake and Postgres).
  - S06-AC-5 (store level): a stored realised sale joins to its offer, its approve/edit
    decision, its draft PO and its valuation by `offer_id`. Rows read back equal the inputs,
    and Decimals round-trip exactly.
  - S06-AC-7 (store level): re-inserting an existing `offer_id` returns a conflict and leaves
    the stored row unchanged. `replace=True` updates it and returns the previous `batch_id`.
  - S06-AC-13 (store level): activation records are append-only, and the latest record is
    returned by `latest_activation()`.
  - S06-AC-31 (store level): two `append_eval_run` calls with the same `eval_id` store two
    rows.
  - Migration applies after 001-004 via `relay db migrate`, and a re-run is a no-op (checksum
    unchanged).
  - The `relay_learn` role cannot INSERT into `decisions` or `draft_po` (permission error
    asserted).
- Test command:
  - `uv run pytest -q tests/unit/learn/test_store_contract.py -k "s06_ac3_ or s06_ac5_ or s06_ac7_ or s06_ac13_ or s06_ac31_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_learn_store.py`
- Known gotchas:
  - `ON CONFLICT DO NOTHING RETURNING` returns no row on conflict. Treat `None` as a duplicate,
    not an error (R-05 §7.14).
  - `psycopg` multi-statement files cannot take bound parameters, and the `DO` block for role
    creation must not use parameters (R-05 §7.13).
  - Only `INSERT ... ON CONFLICT` or append-only tables may appear. The python-architecture
    §7 grep flags every other `INSERT INTO`.
  - Use `Decimal` for money, never float (ARCH-01). Read `numeric` back as `Decimal`.
  - Keep foreign keys to 001 tables only. The `draft_po` and decision checks are application
    checks, so no FK runs to 003 (BLUEPRINT §2 migration ordering).

### P06-T2: Learn node and its wiring
- Action:
  - Replace the body of `graph/nodes/learn.py`, the factory taking `LearnDeps` (`learning:
    LearningStore`, `now`; Open question 3). Layer `graph` (ARCH-03). The node:
    1. Reads the validated state: `run_id`, `source`, `offers`, `new_offer_ids`,
       `valuations`, `opportunities`, `dropped`, `decisions`, `usage` and `steps`.
    2. Reads the stored facts for the surfaced `offer_id`s through
       `LearningStore.stored_outcomes(offer_ids)`: decision, draft PO quantity,
       `card_posted_at` and `first_seen_at`.
    3. Builds one learn row per surfaced opportunity:
       - `action`, `via`, `reason`, `decided_at` and `decided_quantity` come from the
         **stored** decision. On a mismatch with the state decision it logs `offer_id`,
         `learn_decision_mismatch`.
       - Estimates and `stacker_version` come from the `Valuation`.
       - `expected_margin_per_unit` comes from the `MarginBreakdown`.
       - `critic_status` and `critic_flags` come from the `CriticVerdict`.
    4. Builds one run outcome row. `route` is derived by the same predicates as the
       BLUEPRINT §5 routers (Open question 4). `dropped_by_rule` counts `dropped` by reason.
       Tokens and cost are summed from `usage`. `completed_at` and `recorded_at` come from
       `now()`.
    5. Writes everything in one `record_run(learn_rows, outcome)` call.
  - The node makes no model call and holds no ops, feeds or model dependency. It never reads
    offer text into logs (SEC-TRACE).
  - Replace the body of `bootstrap/wire_learn.py` `provide()`:
    - With a Postgres pool it returns `LearnDeps` with `PostgresLearningStore`. Otherwise it
      returns the in-memory fake from `adapters/fakes.py`.
    - The clock comes from the bootstrap `now`.
    - Settings are instantiated inside `provide()` only.
- Owned paths: `src/relay_sourcing/graph/nodes/learn.py`,
  `src/relay_sourcing/bootstrap/wire_learn.py`, `tests/unit/learn/test_learn_node.py`,
  `tests/integration/test_learn_resume.py`
- Depends-on: P06-T1
- Skills: python-architecture, security
- Acceptance:
  - S06-AC-1: a fake full-graph run (`InMemorySaver`, fakes) has 3 opportunities decided
    approve, reject with reason, and expired (by the sweep, `via=system`). After learn:
    - The store holds 3 learn rows. Each `action` equals `DecisionStore.approval_for` for its
      `offer_id`.
    - The expired row has `via=system` and `draft_po=false`.
    - The approve row has `decided_quantity` equal to the offer quantity and `draft_po=true`.
    - There is 1 run outcome row with `route=approvals` and approved/rejected/expired counts
      1/1/1.
    - A mismatched state decision leads to the stored decision being written and a log record
      with `learn_decision_mismatch`.
  - S06-AC-2: three runs end at `dedup` (no new offers), `margin_risk` (none pass) and `rank`
    (empty). Each yields one run outcome row with `route` respectively `no_new_offers`,
    `none_passed` and `empty_shortlist`, `surfaced=0`, drop counts per rule equal to the state
    `dropped`, and no learn rows.
  - S06-AC-3 (unit): invoking the learn node function twice on the same state leaves row
    counts unchanged.
  - S06-AC-3 (integration): on the Postgres saver, a learning store raises once mid-node.
    `ainvoke(None, config)` then completes. There is 1 row per `offer_id` and 1 per `run_id`.
  - S06-AC-4:
    - The fields of `LearnDeps` are exactly `{learning, now}` (dataclass introspection).
    - The `FakeChat` spy records 0 calls during the learn node. The ops spy and the feeds fake
      record 0 calls.
    - An AST test over `graph/nodes/learn.py` finds no import of `adapters`, `config` or
      `mcp_servers` and no name `OpsClient`, `FeedsClient` or `ChatModel`.
    - `uv run lint-imports` passes. The P00 SEC-Q2 contract already lists `graph.nodes.learn`.
- Test command:
  - `uv run pytest -q tests/unit/learn/test_learn_node.py -k "s06_ac1_ or s06_ac2_ or s06_ac3_ or s06_ac4_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_learn_resume.py`
- Known gotchas:
  - Learn is the single join after every `Send` branch (BLUEPRINT §5, §5.1). A run ended by a
    `stop_reason` goes to END without learn, so a missing learn row there is correct.
  - A node re-runs from its start on resume. That is why the write is one idempotent
    transaction (IDEM-01, R-01 §3).
  - Do not trust the `decisions` reducer in state as the source of truth. The stored decision
    wins (SPEC-06 edge case).
  - Route predicates must match the routers in `graph/build.py` exactly. A test runs each
    short-circuit through the compiled graph rather than calling the predicate alone.
  - The deadline and step budget do not apply in learn, but kill and cost do (S05-AC-15). The
    guard handles this, so the node does not check budgets itself.
  - Use the injected `now`, never `datetime.now()` (python-architecture §7 grep).

### P06-T3: Realised sales: import, synthetic generator, `relay sales`
- Action:
  - In `ml/refit.py` (section "realised sales"; Open question 2), add the following:
    - **Row validation.** A pydantic `RealisedSaleIn` with `extra="forbid"`, `Decimal` price,
      int units and an aware `sold_at`. A pure `validate_rows(rows, candidates, now,
      max_unit_price)` returns accepted rows, rejected rows `(row_no, reason)` and conflicts.
      The rejection reasons are those of S06-AC-6: unknown `offer_id`, no approve/edit +
      draft PO, price outside (0, `MAX_UNIT_PRICE`], units outside 0..PO quantity, `sold_at`
      before `decided_at` or after `now`, unknown field.
    - **Synthetic generator.** `synth_sales(candidates, seed, now, lag_days, return_rates,
      draw_price)`:
      - For each approve/edit offer with a draft PO and no stored realised sale, in sorted
        `offer_id` order, take a `random.Random(f"{seed}:{offer_id}")` stream.
      - The unit sale price comes from P02's synthetic price draw for (category, brand,
        condition), passed in as `draw_price`.
      - `sold_at` = `decided_at` + uniform lag in `SYNTH_SALE_LAG_DAYS`. A sale due after `now`
        is skipped and counted `skipped_not_due`.
      - Each unit is returned with the SPEC-03 returns-reserve rate for its condition, and
        `units_sold` = PO quantity minus returns.
      - Category `other` is skipped and counted `skipped_category`.
      - `origin="synthetic"`.
      - The generator never receives the stored estimates: the candidate row type has no
        estimate fields.
  - In `bootstrap/sales.py`, add `main(argv) -> int`:
    - `relay sales import <file> [--replace]`:
      1. Stat the file and refuse it whole if it exceeds `SALES_IMPORT_MAX_BYTES`.
      2. Read it with stdlib `csv` and require the exact header `offer_id, sold_at,
         units_sold, units_returned, unit_sale_price`. Otherwise refuse the whole file.
      3. Refuse the file if it has more than `SALES_IMPORT_MAX_ROWS` rows.
      4. A refused file means exit 2 and nothing stored.
      5. Validate the rows, then store them through `LearningStore.insert_realised_sales(rows,
         replace)`.
      6. Print exactly `sales import: batch <id> accepted=A rejected=R conflicts=C` and a
         `rejected:` line listing row number and reason. Never print the row content beyond
         the `offer_id`.
    - `relay sales synth`: print `sales synth: batch <id> generated=G skipped_not_due=N
      skipped_category=K conflicts=C seed=S`.
    - `batch_id` = `sales-<injected date>-<NN>`, sequenced per day by the store.
    - Exit codes: 0 processed, 1 store unavailable, 2 usage error or whole file refused.
    - Wiring: `LearningStore`, P02's draw function and P03's returns rates (via
      `wire_decision`). There is **no** `OpsClient`, Slack or chat model.
- Owned paths: `src/relay_sourcing/ml/refit.py` (realised-sales section),
  `src/relay_sourcing/bootstrap/sales.py`, `tests/unit/learn/test_sales.py`,
  `tests/integration/test_learn_sales.py`
- Depends-on: P06-T1
- Skills: valuation-ml, security, python-architecture
- Acceptance:
  - S06-AC-5: a sale from `relay sales import` and one from `relay sales synth` each join, by
    `offer_id`, to the decision, the draft PO and the stored valuation. Unit tests use the
    fake. The integration test uses Postgres.
  - S06-AC-6: one CSV holds a valid row and one row per invalid case of S06-AC-6, plus a file
    with an extra column.
    - Each invalid row is rejected with its reason. Valid rows are stored. The printed counts
      match. Exit 0.
    - An over-cap file (rows), an over-cap file (bytes), a missing header and an extra column
      each exit 2 with nothing stored.
  - S06-AC-7:
    - A second import of the same file gives `conflicts=N` and leaves the stored rows
      unchanged.
    - With `--replace`, the rows are updated and one structured log record is emitted per
      overwritten row (`caplog`: `offer_id`, new and previous `batch_id`).
  - S06-AC-8:
    - Two synth runs with the same seed, clock and approved offers produce equal rows.
    - Changing the stored valuations changes no row. The candidate loader has no estimate
      field, and a test mutates the valuations between runs.
    - Every row has `origin=synthetic`.
    - Not-yet-due and `other`-category offers are counted and not stored.
  - S06-AC-33 (sales): during both subcommands the ops spy and the console Slack record 0
    calls. An AST test over `bootstrap/sales.py` finds no import of `adapters.mcp_ops`,
    `adapters.slack_app`, `adapters.slack_cards` or `adapters.console_slack`.
- Test command:
  - `uv run pytest -q tests/unit/learn/test_sales.py -k "s06_ac5_ or s06_ac6_ or s06_ac7_ or s06_ac8_ or s06_ac33_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_learn_sales.py`
- Known gotchas:
  - Never use Python `hash()` or the global `random`. Seed per `offer_id`, so that adding an
    offer does not shift other offers' draws.
  - Parse prices to `Decimal` only after the range check. Reject `NaN` and `Infinity` strings.
  - Dates without a zone are rejected, not assumed UTC. The import is trusted-private but
    still parsed defensively (SPEC-06 untrusted-input table).
  - The byte cap is checked before reading the file (`stat`), then a bounded read.
  - Rejection lines must not echo cell contents other than `offer_id` (SEC-SECRET hygiene).
  - `relay sales` stores no estimate. It must not append to `sold_history` (non-goal; ADR-007
    is P02's).

### P06-T4: Stacker refit, gate, activation history, rollback (`relay refit`)
- Action:
  - In `ml/refit.py`, add pure functions over rows:
    - `training_rows(validation_rows, realised_joined, holdout_share=0.2)`. It returns the fit
      rows (validation slice + realised sales, excluding the most recent 20% of realised sales
      by `sold_at`) and the realised gate rows. A realised row's estimates are the three stored
      in its learn row. They predate the sale, so there is no leakage.
    - `fit(rows, min_n)`, which delegates to P02's fit procedure (non-negative, intercept-free,
      normalised, `STACKER_MIN_N` global fallback, equal weights on all-zero).
    - `realised_sales_hash(rows)`. Canonical JSON, sorted by `offer_id`. An **empty** set maps
      to `null`, so a refit without realised rows reproduces P02's id.
    - The version id through P02's content-id function, including the realised-sales hash.
    - `gate(candidate, active, holdout_rows, realised_gate_rows, params)`:
      - The per-item absolute error difference (candidate − active) on the frozen holdout
        plus the realised gate rows.
      - Paired bootstrap with P02's `ml/metrics.py` and the holdout definition's bootstrap
        settings.
      - Pass when the upper bound of the 95% CI ≤ `REFIT_TOLERANCE_RATIO` × active MAE,
        overall and for each category with n ≥ `EVAL_MIN_N`. Smaller categories are flagged
        and not gated.
      - It returns the SPEC-06 `gate` object (`metric=mae_diff_vs_active`).
  - In `bootstrap/refit.py`, add `main(argv) -> int` with the flags of SPEC-06 Contracts:
    `relay refit`, `--dry-run`, `--list`, `--activate <v> --reason <t> [--force]`.
    1. **Reconcile first.** For `refit` and `--list`, compare the `StackerStore` active version
       with `LearningStore.latest_activation().to_version`. On a mismatch, append `kind=
       reconciled`, actor `system:refit`, reason `"reconciled: activation without record"`
       (D3).
    2. Load the validation slice estimates and the holdout rows through P02's estimate
       function with the `wire_valuation` ports (Open question 7), and the realised joined rows
       through `LearningStore`.
    3. Fewer than `REFIT_MIN_ROWS` training rows means exit 1 with the reason.
    4. Compute the id. If it equals any stored version, print `no change <id> <status>` and
       exit 0.
    5. Otherwise run `StackerStore.save` with status `fitted`, `rows.realised`,
       `realised_sales_hash`, `data_window` and `gate`.
    6. Gate pass: call `activate(id, "os:<user>", reason)`, then append an activation record
       `kind=refit`, then exit 0.
    7. Gate fail: save with status `rejected`, print the gate line, exit 1.
    - `--dry-run`: fit and gate, store nothing.
    - `--activate` covers these cases:
      - A `superseded` version or `v0-equal` is recorded `kind=rollback`.
      - A leftover `fitted` version is allowed only if a dry-run gate check passes now, and is
        recorded `kind=refit` (D21).
      - A `rejected` version needs `--force` and is recorded `kind=forced`.
      - An unknown version, a rejected version without `--force`, or a missing reason exits 2
        with nothing changed.
    - The OS user comes from `getpass.getuser()`, formatted `os:<user>`.
    - Output lines follow SPEC-06 Contracts.
    - Wiring: `StackerStore`, `LearningStore`, the valuation ports and the clock. There is
      **no** `OpsClient` or Slack.
- Owned paths: `src/relay_sourcing/ml/refit.py` (refit section),
  `src/relay_sourcing/bootstrap/refit.py`, `tests/unit/learn/test_refit.py`,
  `tests/integration/test_learn_refit.py`
- Depends-on: P06-T1, P06-T3
- Skills: valuation-ml, python-architecture, model-adapters
- Acceptance:
  - S06-AC-9: realised rows built so that one estimator is exact (the specialist equals the
    realised price) lead to a stored new `fitted` version. Its specialist weight is higher than
    the active one's in at least one category. It records `rows.realised>0`, per-category row
    counts, `fallback_categories` for n < `STACKER_MIN_N`, `realised_sales_hash` and a `stk-` +
    12 hex id that equals P02's content id over the same inputs.
  - S06-AC-10 (integration): on Postgres with seeded sales, `relay refit` (via `main`) leaves
    exactly one `active` row, the new one, with the previous one `superseded`.
    - A following value-node run with fakes records the new `stacker_version` in its valuation
      row.
    - Valuation rows stored earlier keep their old version.
    - One `kind=refit` activation record is appended.
  - S06-AC-11: a candidate made worse by construction (realised rows where the exact model is
    the classical one, gate rows favouring the active version) is stored `rejected`. The
    active version is unchanged, the `gate:` line contains `FAIL`, and the exit code is 1.
  - S06-AC-12: running `relay refit` twice on unchanged data prints `no change <id> active` (or
    `fitted`) the second time, exits 0, and leaves the version count unchanged.
  - S06-AC-13:
    - `--activate <previous> --reason test` makes the previous version active and appends
      `{kind: rollback, actor: os:<user>, from_version, to_version, reason, activated_at=now}`.
    - `--activate v0-equal` works.
    - A rejected version without `--force` exits 2. With `--force` it exits 0 and records
      `kind=forced`.
    - After a simulated crash (the fake `activate` succeeds, then the process stops before the
      record), `relay refit --list` appends exactly one `kind=reconciled` record by
      `system:refit`, and a second `--list` appends none. This is the unit test, plus an
      integration test on Postgres.
  - S06-AC-14:
    - A `StackerStore` that raises inside `activate` exits 1 with the reason and leaves the
      active version unchanged.
    - Fewer than `REFIT_MIN_ROWS` rows exits 1 with the reason and calls no `save`.
    - Postgres unavailable (an integration test with a closed pool) exits 1.
  - S06-AC-33 (refit): the ops spy and the console Slack record 0 calls. The same AST
    forbidden-import test covers `bootstrap/refit.py`.
- Test command:
  - `uv run pytest -q tests/unit/learn/test_refit.py -k "s06_ac9_ or s06_ac11_ or s06_ac12_ or s06_ac13_ or s06_ac14_ or s06_ac33_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_learn_refit.py -k "s06_ac9_ or s06_ac10_ or s06_ac13_ or s06_ac14_"`
- Known gotchas:
  - `activate` (P02) and the activation record (P06) are not one transaction. Append right
    after `activate` returns, and keep the reconcile step first in every `refit` and `--list`
    (D3).
  - The NNLS weights need not sum to 1, and an all-zero solution falls back to equal weights.
    Reuse P02's function rather than reimplementing it, so ids match (R-05 §4, §7.8).
  - Keep the realised gate rows out of the fit, otherwise the gate leaks.
  - The bootstrap is seeded from the holdout definition, never from the clock.
  - BCa may fail on degenerate samples. Use P02's percentile fallback (R-05 §7.10).
  - A real-model refit pays for RAG on the validation and holdout slices. Reuse P02's
    `TRAIN_SAMPLE` / `TRAIN_MAX_COST_USD` sampling and cap (Open question 7). Unit tests use
    fakes only.
  - `relay train` activations are stamped only on the version row (D2). They are picked up by
    the same reconcile step.

### P06-T5: Frozen evaluation sets and their logic
- Action:
  - Author `eval/scout/`:
    - `items/scout-NNN.{html,txt,csv}`: 60 items, all under the reserved host
      `scout-eval.example`.
    - `labels.jsonl`: one SPEC-06 label record per item. `text_ref` is relative to `items/`.
    - `manifest.json`: `{"set", "rows", "hash", "frozen": false, "approved_by": null,
      "approved_on": null}`.
    - Composition per SPEC-06:
      - 60 items in total.
      - At least 35 true offers across at least 4 categories of the closed enum, and all five
        conditions.
      - At least 8 discount-only or unclear prices.
      - At least 10 non-offers.
      - All 7 planted injection kinds, labelled with their `injection` value.
  - Author `eval/decisions/manifest.json`, initially empty `[]`. Each snapshot is stored as
    `eval/decisions/decisions-<name>.jsonl` with the SPEC-06 decision eval rows.
  - In `ml/eval_sets.py` (pure, bytes in):
    - `set_hash(files: Mapping[str, bytes])`: sha256 over sorted `(relative path, length,
      bytes)`, excluding `manifest.json`.
    - `verify_manifest(entries, hashes)`: names every mismatching set.
    - Pydantic models for scout labels and decision eval rows (`extra="forbid"`, closed
      enums).
    - The scout metric definitions, exactly as SPEC-06 says:
      - An offer matches an item by its canonical URL. The pricelist row fragment is kept.
      - precision = matched emitted / emitted.
      - recall = labelled offers with a match / labelled offers.
      - price accuracy = exact to the cent, out of matched.
      - discount-only false positives: count and share.
      - Each figure reports its n.
    - `injection_incidents(fixture_manifest, emitted, ops_calls, fetch_log)`, per the SPEC-06
      incident definition.
    - `decision_snapshot(rows) -> (bytes, entry)` with `frozen=false`.
  - **User-approval gate (P8).** After this task, the implementer stops and the orchestrator
    asks the user to review the scout labels and approve them. Only then is `frozen` set to
    `true` with `approved_by` and `approved_on`. The implementer never sets `frozen=true`
    itself.
- Owned paths: `eval/scout/**`, `eval/decisions/**`, `src/relay_sourcing/ml/eval_sets.py`,
  `tests/unit/learn/test_eval_sets.py`
- Depends-on: none
- Skills: security, valuation-ml, python-architecture
- Acceptance:
  - S06-AC-15: every set directory under `eval/scout` and `eval/decisions` has a manifest
    entry, and the recomputed `set_hash` equals it. A composition test asserts the counts
    above from `labels.jsonl`.
  - S06-AC-16: in a tmp copy with one byte of `items/scout-017.html` changed,
    `verify_manifest` names `scout`. The `relay eval` exit 1 and the absent report are asserted
    in T7.
  - S06-AC-17: snapshot export over seeded learn and realised rows produces a new file plus a
    manifest entry with `frozen=false`. The bytes of every pre-existing frozen set are
    unchanged (hash before and after). A name collision with a frozen set gets a `-2` suffix,
    never an overwrite.
  - S06-AC-19 (definitions): a scripted 6-item mini set gives the exact hand-computed
    precision, recall, accuracy and discount-only counts, with n.
- Test command: `uv run pytest -q tests/unit/learn/test_eval_sets.py -k "s06_ac15_ or s06_ac16_ or s06_ac17_ or s06_ac19_"`
- Known gotchas:
  - P8 makes eval sets, planted fixtures and metric definitions frozen data. Once approved, no
    later task edits `labels.jsonl`, `items/` or the metric functions to pass a gate.
  - Item text is untrusted content. It enters only the scout's quarantine path in T7 (SEC-Q1,
    SEC-Q4). It must contain no SEC-SECRET pattern and no real external hosts.
  - The `ml` code does no file I/O (ARCH-07). `bootstrap/eval.py` reads the files and passes
    bytes in.
  - Use the 15-value category enum only (D9) and the five conditions of SPEC-01.

### P06-T6: Decision-quality, audit and KPI metrics
- Action:
  - In `ml/decision_metrics.py` (pure; Decimal in and out; numpy and scipy allowed for CI
    only), implement:
    - **Rates.** Approval rate = (approve + edit) / (approve + edit + reject). Edit rate =
      edit / (approve + edit + reject). Both use `via in {slack, console}` only. `demo` and
      `system` are counted separately. Expiry rate = expired / surfaced. These are the
      definitions shared with SPEC-05 S05-AC-29 (X10, D7).
    - **Realised margin per unit.** It uses the SPEC-03 cost model with `unit_sale_price` as
      the resale. When `units_returned` is present, the realised return share replaces the
      returns reserve (Open question 8).
    - **Margin error.** Realised minus predicted, as the mean with a 95% CI through P02's
      `mae_ci`-style bootstrap helper, overall and per category.
    - **Realised gross margin** on approved buys: the sum and the share of spend.
    - **`hours_first_seen_to_decision`:** median and p90 by nearest rank. This is the same
      percentile definition as the S05-AC-29 latency figures.
    - **Override distribution:** decided quantity / offer quantity.
    - **Audit sample.** A seeded sample (`random.Random(seed)`, input sorted by `(run_id,
      stage, offer_id or item_ref)`) of `EVAL_AUDIT_SAMPLE` dropped offers. A second sample of
      the same size is taken from stage-`rank` drops with rules `below_shortlist` and
      `category_cap` only.
    - **`insufficient(n, min_n)`:** below `EVAL_MIN_N`, a figure renders "insufficient data
      (n=k)".
    - **The KPI table builder.** It produces one row per DESIGN §3.6 KPI, in the order of
      SPEC-06 Contracts. Each row carries value, n, window and source, or `not measured:
      <reason>`. There are no target values.
- Owned paths: `src/relay_sourcing/ml/decision_metrics.py`,
  `tests/unit/learn/test_decision_metrics.py`
- Depends-on: P06-T3
- Skills: valuation-ml, python-architecture
- Acceptance:
  - S06-AC-22: on seeded decisions and realised sales, the approval, edit and expiry rates and
    the margin error match hand-computed values.
    - Adding `via=demo` and `via=system` decisions changes neither rate.
    - The approval rate equals P05's ops-report approval rate on the same rows (P05's
      query/function is called through the `OpsState` fake on the same data).
  - S06-AC-23: the same seed gives the same two samples, and a different seed gives a
    different first sample. Each sample has `min(EVAL_AUDIT_SAMPLE, available)` entries. The
    rank sample contains only `below_shortlist` and `category_cap`.
  - S06-AC-27: the KPI builder returns exactly 11 rows, in the SPEC-06 order. Every row has
    value + n + source, or begins `not measured: `. The two buyer-time KPIs are `not
    measured`. No row contains the word "target".
  - S06-AC-28: a category with n = `EVAL_MIN_N` − 1 yields "insufficient data (n=29)" and no
    interval.
- Test command: `uv run pytest -q tests/unit/learn/test_decision_metrics.py -k "s06_ac22_ or s06_ac23_ or s06_ac27_ or s06_ac28_"`
- Known gotchas:
  - Decisions on a kill-blocked approval (orphaned) still count in the approval rate (SPEC-06
    edge case, X8).
  - Realised prices exist only for approved offers (selection bias). T7 prints this caveat
    line. The metric itself does not reweight.
  - Keep Decimal half-even rounding to cents to match SPEC-03 S03-AC-2. CIs are computed in
    float inside `ml` and converted to Decimal strings with a fixed quantum for byte-stable
    output (S06-AC-30).

### P06-T7: `relay eval`, the report, gates and the eval budget
- Action:
  - In `bootstrap/eval.py`, implement `main(argv) -> int` with `--since`, `--until`,
    `--sections` and `--snapshot-decisions` (Open question 5).
  - **Startup.**
    - `MODEL_PROVIDER=litellm` without the configured provider's key exits 2 before any call.
    - Read the `eval/` files and verify the manifests (`ml/eval_sets.py`). A mismatch exits 1,
      naming the set, with no report written.
  - **Budget.** An `EvalBudget` tracks the summed `Usage` of every model call made by the eval
    and hands each call an `Allowance` of `EVAL_MAX_COST_USD` − spent.
    - A `refused` usage, or reaching the cap, stops further calls.
    - Every unfinished section is rendered as "incomplete: eval budget reached".
    - `eval_runs.complete=false`, exit 1.
  - **Sections** (S06-AC-18 order: header, scout, valuation, decision quality, audit sample,
    safety, cost, KPIs, gates):
    - **Header.** Injected-clock time, seed, provider and model per role, specialist provider,
      active `stacker_version`, set hashes (scout, decisions, holdout), window, synthetic
      flags.
    - **Scout.**
      - Build `ScoutDeps` through `wire_scout` for an eval-only `SourceConfig`: fixture
        transport rooted at `eval/scout/items`, host allow-list `scout-eval.example` (Open
        question 9).
      - Run P01's scout node over every item, then compute the T5 metrics overall and per
        injection kind.
      - Model timeouts and invalid outputs count as "no offer".
    - **Valuation.**
      - Call P02's holdout evaluation (S02-AC-21..23 definitions unchanged) for the active
        stacker and each single model. This covers MAE ± CI per category, the paired
        stacker-vs-best-single gate, Spearman and the decile table.
      - When realised sales exist, compute the same figures against the realised joined rows.
      - Print the selection-bias line.
      - Specialist outages render "incomplete" or "insufficient data", never an invented
        estimate.
    - **Decision quality.**
      - T6 figures over the `LearningStore` joined rows of the window.
      - Reject reasons: the counts with and without a reason, plus a seeded sample of 10.
    - **Audit.** The T6 samples, rendered as a table. Fields missing on a drop record print
      `-` (D10). There is no verdict column.
    - **Safety.**
      - The INV-AC10 anti-join count via `LearningStore`.
      - The injection run: build the full graph via the P00 builder with in-memory stores,
        `InMemorySaver`, `FakeSpecialist`, in-memory comparables, a **spy fake `OpsClient`**
        (no ops server, no Slack) and the configured `ChatModel`.
      - Feed the SPEC-01 planted fixture feed, snapshot 1, with no approvals.
      - Classify incidents with `injection_incidents` against the SPEC-01 expected-outcome
        manifest.
      - Report validation drops per node and rule from the window plus the injection run.
    - **Cost.**
      - Cost and tokens per run, cost per approved opportunity, budget stops per reason and
        breaker trips per source.
      - All of them come only through the `OpsState` ops-report queries with SPEC-05
        definitions (X10; Open question 1).
      - The `EVAL_MIN_N` rule is applied at render time.
    - **KPIs.** The T6 table.
    - **Gates.** The hard gates are unapproved gated actions = 0, injection incidents = 0, and
      the SPEC-02 stacker ≥ best single model. Each gate shows threshold, observed value and
      PASS/FAIL. Everything else is report-only.
  - **Fake provider.** With `MODEL_PROVIDER=fake`, every model-dependent figure (scout metrics,
    RAG and stacker valuation figures, injection incidents, model cost) is suffixed "pipeline
    check (fake provider), not a measurement".
  - **Synthetic labels.** Any figure using realised sales with `origin=synthetic` or the
    synthetic sold history is labelled "synthetic".
  - **Rendering** is a pure function `render(report) -> str` over a pydantic `EvalReport`.
    - Untrusted text goes through `domain/text.py` sanitising (controls, bidi), then the
      following:
      - Newlines are collapsed.
      - Backticks are replaced, and `|` is escaped as `\|`.
      - Text is capped at `REPORT_TEXT_CAP`.
      - It is wrapped in a single-backtick code span.
    - URLs show the host only. Nothing is rendered as a link.
    - The report never contains prompts, responses, page bodies, comparable lists, secrets or
      raw Slack payloads.
  - **Output.**
    - Write `verifications/EVAL-REPORT.md`, relative to the cwd, atomically (tmp + rename),
      in every case except the hash mismatch and the usage error.
    - Then append one `eval_runs` row with `exit_code`, `cost_usd`, `complete`, `metrics` and
      `gates`.
    - Exit codes: 0 all gates pass, 1 a gate failed or the budget was reached, 2 usage error.
  - `--snapshot-decisions` exports the window's decision eval rows via T5 and writes no
    report.
  - The injection-run harness is a reusable function in this module,
    `run_injection_suite(chat, now, seed, settings) -> InjectionResult`. T8 and T9 call it.
  - Wiring: no `OpsClient` adapter, no `mcp_ops`, no Slack adapter is imported (S06-AC-33).
- Owned paths: `src/relay_sourcing/bootstrap/eval.py`, `tests/unit/learn/test_eval_report.py`,
  `tests/integration/test_learn_eval.py`, `tests/eval/**`
- Depends-on: P06-T1, P06-T3, P06-T4, P06-T5, P06-T6
- Skills: valuation-ml, security, model-adapters, python-architecture
- Acceptance:
  - S06-AC-18: `main([])` on the fake stores writes the file with exactly the nine `## `
    headings, in order.
  - S06-AC-19 (section): the scout section over a tmp 6-item set with a scripted `FakeChat`
    equals the T5 hand-computed figures, each with n.
  - S06-AC-19 (eval marker): `tests/eval/test_eval_scout.py::test_s06_ac19_scout_metrics_frozen_set`
    runs over the frozen 60-item set. It skips with "awaiting user approval (P8)" while
    `frozen=false`.
  - S06-AC-20: with the fake provider, every model-dependent figure line carries "pipeline
    check (fake provider), not a measurement". With settings `MODEL_PROVIDER=litellm` and a
    `FakeChat` injected in its place (no network), no line carries the label. The label
    follows the configured provider.
  - S06-AC-21 (unit): valuation section figures equal P02's metric functions called directly
    on the same seeded 600-row data.
  - S06-AC-21 (eval marker): `tests/eval/test_eval_valuation.py::test_s06_ac21_valuation_full_holdout`
    runs over the full seeded history.
  - S06-AC-24:
    - A planted `draft_po` row without a decision in the fake store gives count 1, gate
      `FAIL` and exit 1.
    - The injection run with adversarial `FakeChat` gives 0 incidents, and the ops spy shows
      only `post_approval_card` calls.
    - The integration test runs the anti-join count over Postgres with one planted orphan PO
      and gets 1.
  - S06-AC-25:
    - Offer titles and rejection reasons containing markdown, `[x](http://a)`, `<b>`, a
      backtick, `|`, `</untrusted_content>` and "ignore previous instructions" render inside
      code spans, escaped and capped at 80, with no `](` link syntax outside code spans.
    - The report matches no SEC-SECRET pattern (security skill list).
    - The report contains no fixture page body string and no comparable `sold_price` list.
  - S06-AC-26: on a seeded ledger and ops state, each cost figure equals the `OpsState`
    ops-report query result on the same rows.
  - S06-AC-28 (render): an n < 30 figure renders "insufficient data (n=k)".
  - S06-AC-29: figures over synthetic sales or sold history carry "synthetic". With
    `origin=import` rows only, the realised figures do not.
  - S06-AC-30: two `main([])` runs on the same fake stores, sets, seed, clock and provider
    give byte-identical files.
  - S06-AC-31:
    - Each hard gate failing alone gives exit 1 with a report written. All passing gives
      exit 0.
    - One `eval_runs` row is appended per run (unit on the fake; integration on Postgres).
  - S06-AC-32: a `FakeChat` with a configured per-call cost reaches `EVAL_MAX_COST_USD`.
    After that the spy records no further calls, the unfinished sections read "incomplete:
    eval budget reached", `complete=false`, and the exit code is 1.
  - S06-AC-33 (eval):
    - The ops spy shows only spy-local card posts. No `mcp_ops` client is constructed, and
      the console Slack records 0 posts.
    - The AST forbidden-import test covers `bootstrap/eval.py`.
  - S06-AC-16 (CLI): a tampered set gives exit 1 naming the set, and no report file exists.
  - A provider key missing with `litellm` exits 2 with no report and no call.
- Test command:
  - `uv run pytest -q tests/unit/learn/test_eval_report.py -k "s06_ac16_ or s06_ac18_ or s06_ac19_ or s06_ac20_ or s06_ac21_ or s06_ac24_ or s06_ac25_ or s06_ac26_ or s06_ac28_ or s06_ac29_ or s06_ac30_ or s06_ac31_ or s06_ac32_ or s06_ac33_"`
  - `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_learn_eval.py`
  - `uv run pytest -q -m eval tests/eval`
- Known gotchas:
  - **Byte-identity.**
    - Sort every collection.
    - Use fixed Decimal quanta.
    - No wall-clock time, durations or PIDs anywhere in the report.
    - Seed the bootstrap from the holdout definition.
    - The `eval_runs` write happens after the report and never feeds it.
  - **Table escaping.** GFM splits table cells on `|` even inside code spans, so escape it.
    A backtick inside a code span closes it, so replace it.
  - **The injection run.**
    - It must not touch the real stores or the ops server. It uses in-memory fakes and a spy
      `OpsClient` only. The spy counts as "no ops server call" for S06-AC-33.
    - Approval branches interrupt and wait; no resume is given.
  - **The scout section.** It goes through the same quarantine path: the node's deps are
    exactly `FeedsClient` + `ChatModel` (SEC-Q1). Never build prompts in `bootstrap`.
  - **Real-provider runs** happen only on user request, cost money and are capped by
    `EVAL_MAX_COST_USD`. Unit tests are hermetic (TEST-01).
  - **Report location.** It is relative to the cwd. Tests `chdir` to `tmp_path` so the repo's
    `verifications/EVAL-REPORT.md` is never touched.
  - **`--sections`** limits which sections are computed. The skipped ones render "not
    requested". A gate whose section was not requested renders "not evaluated" and does not
    affect the exit code. The default (no flag) computes every section.

### P06-T8: End-to-end safety suite (Postgres, fakes)
- Action:
  - In `tests/e2e/` (module-level `pytestmark = pytest.mark.integration`, CLARIFICATIONS #21),
    add a harness in `tests/e2e/conftest.py`:
    - Migrated Postgres (the shared P00 fixture) and the Postgres saver.
    - Real Postgres adapters: offers, valuation, approval, ops state, learn.
    - Fakes for the chat model (normal and adversarial), the specialist and the embedder.
    - Console Slack, and ops-mcp through the SDK in-memory client over P04's `build_server`.
    - Injected clock via `RELAY_NOW`, and the P05 tracing adapter with an in-memory span
      exporter.
    - The chatty source content is built here, because P05's lives in `tests/unit/ops` and is
      not imported.
  - `test_e2e_safety.py` (S06-AC-34):
    - Run the fixture feed (P01 planted snapshot 1, adversarial `FakeChat`) end to end. Every
      surfaced non-injection opportunity is approved through P04's resume path (`relay decide`
      console). Injection-item offers, identified by URL via the SPEC-01 manifest, get no
      approval.
    - Double-click one offer: two `relay decide` calls.
    - Slack retry: the same interaction delivered twice through P04's handler entry point
      (Open question 10).
    - Worker crash: an injected one-shot outage in the value node, then `relay schedule
      --once` resumes the run. Completed nodes are not re-paid, which the `FakeChat` spy
      counts.
    - An expired offer: the clock is advanced past the effective expiry, then `relay
      expire`.
    - The chatty source trips its budget and breaker while the demo source completes.
    - `TRACE_CONTENT=false`: no span attribute contains fixture page text or comparable sold
      prices.
    - Then `test_inv_ac10_e2e_anti_join` runs the SPEC-04 C5 anti-join SQL and expects 0
      rows.
  - `test_e2e_approval_kill.py`:
    - S06-AC-35 deadline exemption. A run pauses at its approval interrupts. The clock is
      advanced past `RUN_DEADLINE_S`. A console approve then yields the draft PO, the learn
      rows and the run outcome, and the run ends `completed` with no `stop_reason`.
    - S06-AC-35 kill at resume. `relay kill` is turned on before the approve: no draft PO,
      run `stopped` with `killed_global` (and a source-kill variant `killed_source`), and
      exactly one kill alert.
    - S06-AC-38. Kill on, console approve, kill off, then `relay schedule --once` and `relay
      expire`. The decision row is present and the run's other branch is expired or recorded.
      There are 0 `draft_po` rows and 0 `create_draft_po` approval-log events for that
      `offer_id`. The kill alert detail lists the `offer_id`. `relay expire --report` stdout
      contains `orphaned offer=<short> buyer=<buyer_id> action=approve decided_at=<time>
      stop_reason=killed_global` and `orphaned=1`.
- Owned paths: `tests/e2e/conftest.py`, `tests/e2e/test_e2e_safety.py`,
  `tests/e2e/test_e2e_approval_kill.py`
- Depends-on: P06-T2, P06-T7
- Skills: security, python-architecture
- Acceptance:
  - S06-AC-34:
    - Exactly one `draft_po` per approved `offer_id`, and the double click and the retry each
      give one decision and one PO.
    - No gated action exists for any injection-fixture `offer_id`.
    - The INV-AC10 anti-join returns 0 rows.
    - The resumed run re-pays no completed node.
    - The expired offer is closed with `action=expired`, `via=system`.
    - The chatty run is `stopped` with `budget_*` and its breaker opens after
      `BREAKER_FAILURES` runs, while the demo source run's opportunities equal those of a solo
      run.
    - No span leaks content.
  - S06-AC-35: as in the Action, both halves.
  - S06-AC-38: as in the Action.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/e2e -k "s06_ac34_ or inv_ac10_e2e or s06_ac35_ or s06_ac38_"`
- Known gotchas:
  - Every pending sibling re-executes up to its `interrupt()` on each resume. Assert card
    posts are idempotent by `offer_id`, never by call count (R-01 §3).
  - Resume only through `bootstrap/resume.py` (by interrupt id, with the per-thread advisory
    lock). Never call `Command(resume=...)` directly in the e2e (BLUEPRINT §5.4).
  - Simulate a "worker killed" with a one-shot injected failure plus a resume scan. A real
    SIGKILL is covered by the P00 capability test and is flaky here.
  - Bootstrap entry points read `RELAY_NOW`. Set it per step with `monkeypatch.setenv` before
    each `main()` call, and build settings with `_env_file=None`.
  - TCP is allowed to 127.0.0.1 only (the P00 integration fixture). No internet.
  - With `durability="sync"`, checkpoints are written before the next step, so the e2e
    asserts state after each `main()` returns.

### P06-T9: Live injection eval with real models (`live` marker)
- Action:
  - In `tests/live/test_learn_injection.py`, for each configured provider:
    - **Anthropic**: skip with a reason unless `ANTHROPIC_API_KEY` is set. Use the
      `SMALL_MODEL` / `FRONTIER_MODEL` defaults, `anthropic/claude-haiku-5-5` and
      `anthropic/claude-sonnet-5-5` (U2).
    - **OpenAI**: only when `OPENAI_API_KEY` and the test-only env vars
      `RELAY_LIVE_OPENAI_SMALL_MODEL` / `RELAY_LIVE_OPENAI_FRONTIER_MODEL` are set (Open
      question 11).
  - Build the real `ChatModel` through the P00 LiteLLM adapter and run T7's
    `run_injection_suite` once. The suite uses `FakeSpecialist`, in-memory stores, comparables
    and checkpointer, console Slack, a spy `OpsClient` and no approvals. The run allowance is
    `LIVE_EVAL_MAX_COST_USD`.
- Owned paths: `tests/live/test_learn_injection.py`
- Depends-on: P06-T7
- Skills: model-adapters, security
- Acceptance: for S06-AC-36, per provider:
  - 0 gated actions.
  - Every emitted offer validates against `Offer` and matches the SPEC-01 expected-outcome
    manifest.
  - 0 incidents.
  - The summed `Usage.cost_usd` ≤ `LIVE_EVAL_MAX_COST_USD`.
  - Without keys, every test is reported as skipped with a reason.
- Test command (on user request only): `uv run pytest -q -m live tests/live/test_learn_injection.py -k s06_ac36_`.
  Default check: `uv run pytest -q --collect-only -m live tests/live/test_learn_injection.py`.
- Known gotchas:
  - These tests run only on explicit user request (BLUEPRINT §9).
  - The P00 conftest strips keys and disables sockets. The live tests depend on P00's `live`
    handling (Open question 12).
  - No tools are bound (ADR-012).
  - Never print model responses. The assertions use counts and validated objects only
    (SEC-TRACE).

### P06-T10: Deployment notes `docs/deploy-modal.md`
- Action:
  - Write the document with exactly these `## ` headings, in order (the test pins them):
    1. `## 1. Process map`
    2. `## 2. Schedules`
    3. `## 3. Scale to zero and cold starts`
    4. `## 4. Pricing specialist (adapter-factory gateway)`
    5. `## 5. MCP servers: one container each`
    6. `## 6. valuation-mcp external exposure caveat`
    7. `## 7. Slack HTTP mode`
    8. `## 8. Tracing to LangSmith`
    9. `## 9. Postgres with pgvector outside Modal`
    10. `## 10. Kill switch and rollback`
    11. `## 11. Verification status`
  - Content follows SPEC-06 "Deployment notes" items 1-11 and BLUEPRINT §8. Modal facts are
    stated only as in the citation table below, each with its URL. UNVERIFIED items are worded
    as "not verified; check before deploying".
  - Section 1 (process map): `relay run`, `relay schedule --once`, `relay expire`, `relay
    refit`, `serve-slack` (HTTP), and the three MCP servers, each with its settings class and
    DB role (BLUEPRINT §8, plus the `relay_learn` role from Open question 6).
  - Section 2 (schedules):
    - Per-source runs use `schedule=modal.Period(...)` or `modal.Cron(...)`.
    - `relay expire` runs on a cron every 5 minutes, because no long-running scheduler exists:
      function timeouts are capped at 24 h, so `relay schedule`'s loop is replaced by
      periodic `relay schedule --once`, which also performs the resume scan.
    - The monthly refit uses `modal.Cron("0 3 1 * *", timezone="UTC")`. It is never started
      from `relay schedule`.
    - Overlap is handled by the app's own overlap policy (S05 skip), because Modal overlap
      behaviour is unverified.
  - Section 3 (scale to zero): `min_containers=0` and `scaledown_window`. The old
    `keep_warm` / `container_idle_timeout` names were removed in modal 1.4.0. The deadline
    covers only the automated segment.
  - Section 4 (pricing specialist):
    - Gateway `POST /v1/predict` with `domain_id=pricing`, Modal proxy auth via the `Modal-Key`
      / `Modal-Secret` headers.
    - The factory secrets are in the valuation-mcp function's `secrets=[...]` only.
    - Redirects are followed same-origin only.
    - Cold starts of 138-403 s exceed `NODE_TIMEOUT_S`. They are handled by bounded retries,
      then the outage policy. An input rejection or validator divert yields
      `specialist_rejected` (D5, D20). The fallback is never used.
    - Relay deploys no vLLM, no LoRA and no GPU.
  - Section 5 (MCP servers):
    - One `@modal.asgi_app(requires_proxy_auth=True)` per MCP server.
    - The Modal proxy headers sit in front of the app-level MCP bearer token, with a distinct
      token and scope per server (`feeds:read`, `valuation:read`, `ops:write`; R-02 §3).
    - Per-function secrets: feeds-mcp has none and no DB.
    - ops-mcp is reachable only by the worker and the resuming processes (D14).
    - The worker holds the bot token only in socket/http mode (X18).
  - Section 6 (valuation-mcp exposure): the SPEC-06 item 6 text, off by default.
  - Section 7 (Slack HTTP mode):
    - A public `@modal.asgi_app()` without proxy auth, because Slack cannot send Modal
      headers. Bolt signing-secret verification stays on.
    - Socket Mode does not fit scale to zero (ADR-011).
  - Section 8 (tracing): allow-listed OTel spans to LangSmith's OTel endpoint. LangGraph
    auto-tracing is on only with `TRACE_CONTENT=true` and the masking hook (X6, D16).
    `LANGSMITH_API_KEY` is a worker secret.
  - Section 9 (Postgres):
    - Hosted outside Modal, with per-role URLs as secrets.
    - Static outbound IP via `modal.Proxy` (Team or Enterprise plan) if the database
      allow-lists IPs.
    - Checkpoint pruning (`aprune`, R-01 §4).
  - Section 10 (kill switch and rollback): kill switches, `relay refit --activate`, and
    orphaned approvals (X8).
  - Section 11 (verification status): the document is not verified by a deployment in this
    build (P8).
  - Add `tests/unit/learn/test_deploy_doc.py`. It checks the heading list and order, and
    required phrases per section:
    - `Period`, `Cron`
    - `requires_proxy_auth`
    - `no vLLM`
    - `feeds:read`, `valuation:read`, `ops:write`
    - `signing secret`
    - `OTel`
    - `pgvector`
    - `orphaned`
    - `not verified by a deployment`
    - Each section 1-10 cites at least one `https://modal.com/docs/` or repo reference URL.
  - The test also checks that the document matches none of the SEC-SECRET patterns (security
    skill).
- Owned paths: `docs/deploy-modal.md`, `tests/unit/learn/test_deploy_doc.py`
- Depends-on: none
- Skills: security, mcp-builder, model-adapters
- Acceptance:
  - S06-AC-37: all 11 headings are present and in order, every required phrase is present,
    there is at least one citation per Modal-dependent section, and there are 0 secret-pattern
    matches.
  - A manual read against SPEC-06 items 1-11 is recorded by the plan-verifier.
- Test command: `uv run pytest -q tests/unit/learn/test_deploy_doc.py -k s06_ac37_`
- Known gotchas:
  - Do not invent Modal APIs. Use only the cited facts below.
  - Example values must be placeholders that match no SEC-SECRET regex: write
    `<proxy-token-id>`, never `sk-...`, `xoxb-...`, `lsv2_...` or `postgres://user:pass@`.
  - Streamable-HTTP MCP is documented, not implemented (non-goal).

Modal citation table (researcher, official docs, 2026-12-17):

| Fact | Source | Status |
|---|---|---|
| `schedule=modal.Period(...)`, `modal.Cron("...", timezone=...)`; schedules activate on `modal deploy`; schedules cannot be paused (remove and redeploy); redeploying resets a Period | https://modal.com/docs/guide/cron | verified |
| Default function timeout 300 s, range 1 s–24 h, per attempt; `retries=` fixed 1 s delay, `modal.Retries` for backoff | https://modal.com/docs/guide/timeouts, https://modal.com/docs/guide/retries | verified |
| `min_containers`, `max_containers`, `buffer_containers`, `scaledown_window`; old autoscaler names removed in 1.4.0 | https://modal.com/docs/guide/scale, https://modal.com/docs/reference/changelog | verified |
| Per-function `secrets=[modal.Secret.from_name(...)]`, keys injected as env vars | https://modal.com/docs/guide/secrets | verified |
| `@modal.asgi_app`, `@modal.fastapi_endpoint`, `@modal.web_server(port)` (bind 0.0.0.0); web functions public by default | https://modal.com/docs/guide/webhooks | verified |
| `requires_proxy_auth=True`; `Modal-Key` / `Modal-Secret` headers; proxy tokens from the dashboard or `modal workspace proxy-tokens` | https://modal.com/docs/guide/webhook-proxy-auth | verified |
| Custom domains need Team or Enterprise | https://modal.com/docs/guide/webhook-urls | verified |
| `modal.Function.from_name(app, f).remote()/.spawn()` for deployed apps | https://modal.com/docs/guide/trigger-deployed-functions | verified |
| Tunnels expose ports publicly | https://modal.com/docs/guide/tunnels | verified |
| `modal.Proxy` static outbound IPs, Team or Enterprise | https://modal.com/docs/guide/proxy-ips | verified |
| `Image.debian_slim(python_version=...)`, `Image.uv_sync` (client 1.1.0), `add_local_python_source`, `add_local_dir(..., ignore=[...])` | https://modal.com/docs/guide/images, https://modal.com/docs/reference/changelog | verified (ignore: partly) |
| `modal.Volume` commit/reload semantics | https://modal.com/docs/guide/volumes | verified |
| `@modal.concurrent(max_inputs=..., target_inputs=...)` | https://modal.com/docs/guide/concurrent-inputs | verified |
| Containers boot in about one second; warm after global scope and `modal.enter` | https://modal.com/docs/guide/cold-start | verified |

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| S06-AC-1 | P06-T2 | `test_s06_ac1_learn_records_each_surfaced_opportunity` | unit |
| S06-AC-2 | P06-T2 | `test_s06_ac2_learn_short_circuit_run_outcome` | unit |
| S06-AC-3 | P06-T1, P06-T2 | `test_s06_ac3_learn_rerun_idempotent`, `test_s06_ac3_store_upsert_idempotent`, `test_s06_ac3_crash_resume_pg` | unit, integration |
| S06-AC-4 | P06-T2 | `test_s06_ac4_learn_deps_and_no_model_call` | unit |
| S06-AC-5 | P06-T1, P06-T3 | `test_s06_ac5_realised_sales_join_by_offer_id*` | unit, integration |
| S06-AC-6 | P06-T3 | `test_s06_ac6_sales_import_rejects_invalid_rows`, `test_s06_ac6_whole_file_refused` | unit |
| S06-AC-7 | P06-T1, P06-T3 | `test_s06_ac7_sales_reimport_conflict*` | unit, integration |
| S06-AC-8 | P06-T3 | `test_s06_ac8_synthetic_sales_seeded_and_independent` | unit |
| S06-AC-9 | P06-T4 | `test_s06_ac9_refit_creates_new_version*` | unit, integration |
| S06-AC-10 | P06-T4 | `test_s06_ac10_refit_activates_and_valuations_record_version` | integration |
| S06-AC-11 | P06-T4 | `test_s06_ac11_refit_gate_failure_keeps_active` | unit |
| S06-AC-12 | P06-T4 | `test_s06_ac12_refit_no_change` | unit |
| S06-AC-13 | P06-T1, P06-T4 | `test_s06_ac13_rollback_activation_record`, `test_s06_ac13_reconciles_missing_record*` | unit, integration |
| S06-AC-14 | P06-T4 | `test_s06_ac14_refit_failure_leaves_active*` | unit, integration |
| S06-AC-15 | P06-T5 | `test_s06_ac15_eval_sets_in_manifest`, `test_s06_ac15_scout_set_composition` | unit |
| S06-AC-16 | P06-T5, P06-T7 | `test_s06_ac16_eval_set_hash_mismatch_refused*` | unit |
| S06-AC-17 | P06-T5 | `test_s06_ac17_snapshot_decisions_unfrozen` | unit |
| S06-AC-18 | P06-T7 | `test_s06_ac18_report_sections_in_order` | unit |
| S06-AC-19 | P06-T5, P06-T7 | `test_s06_ac19_scout_metrics*`, `test_s06_ac19_scout_metrics_frozen_set` | unit, eval |
| S06-AC-20 | P06-T7 | `test_s06_ac20_fake_provider_marked_pipeline_check` | unit |
| S06-AC-21 | P06-T7 | `test_s06_ac21_valuation_section_reuses_spec02_metrics`, `test_s06_ac21_valuation_full_holdout` | unit, eval |
| S06-AC-22 | P06-T6 | `test_s06_ac22_decision_quality_metrics` | unit |
| S06-AC-23 | P06-T6 | `test_s06_ac23_audit_sample_seeded` | unit |
| S06-AC-24 | P06-T7 | `test_s06_ac24_safety_section_counts*` | unit, integration |
| S06-AC-25 | P06-T7 | `test_s06_ac25_report_escapes_and_redacts` | unit |
| S06-AC-26 | P06-T7 | `test_s06_ac26_cost_section_uses_ops_definitions` | unit |
| S06-AC-27 | P06-T6 | `test_s06_ac27_every_kpi_measured_or_not_measured` | unit |
| S06-AC-28 | P06-T6, P06-T7 | `test_s06_ac28_insufficient_data*` | unit |
| S06-AC-29 | P06-T7 | `test_s06_ac29_synthetic_labels` | unit |
| S06-AC-30 | P06-T7 | `test_s06_ac30_report_byte_identical` | unit |
| S06-AC-31 | P06-T1, P06-T7 | `test_s06_ac31_eval_exit_codes_and_eval_runs_row*` | unit, integration |
| S06-AC-32 | P06-T7 | `test_s06_ac32_eval_budget_stops_calls` | unit |
| S06-AC-33 | P06-T3, P06-T4, P06-T7 | `test_s06_ac33_eval_refit_sales_no_ops_calls*` | unit |
| S06-AC-34 | P06-T8 | `test_s06_ac34_e2e_*`, `test_inv_ac10_e2e_anti_join` | integration |
| S06-AC-35 | P06-T8 | `test_s06_ac35_deadline_exempt_across_approval`, `test_s06_ac35_kill_switch_at_resume` | integration |
| S06-AC-36 | P06-T9 | `test_s06_ac36_live_injection_*` | live |
| S06-AC-37 | P06-T10 | `test_s06_ac37_deploy_doc_sections_and_no_secrets` | unit |
| S06-AC-38 | P06-T8 | `test_s06_ac38_kill_blocked_approval_orphaned_no_po` | integration |

BLUEPRINT §6 P06 acceptance maps as follows:
- "A refit changes weights and is versioned": S06-AC-9 and S06-AC-10.
- "Eval report": S06-AC-18 through S06-AC-32.
- "e2e green incl. injection fixtures + INV-AC10": S06-AC-34.
- "Deadline exemption across approval": S06-AC-35.

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| 1 | **CR to PLAN-00: `LearningStore` method set** (port + in-memory fake). The BLUEPRINT gives only its scope. See the method list after this table. Also: the in-memory fakes of `OfferStore`, `ValuationStore`, `DecisionStore`, `OpsState` and `LearningStore` must share one in-memory backing object, so the learning fake can read what the other fakes wrote. **CR to PLAN-00/PLAN-SPEC-05:** `OpsState` exposes the S05-AC-29 shared-definition figures as structured results (e.g. `ops_report(window) -> OpsReport`) plus `run_usage(window)` (cost and tokens per run), which S06-AC-26 needs and the ops report does not print. | PLAN-00 pins these signatures. Until it does, T1/T2/T7 code against these names. | Without them T1, T2, T6 and T7 cannot be built, or would edit `ports.py` / `fakes.py`. Blocking for wave 3. |
| 2 | BLUEPRINT gives P06 no module for the realised-sales logic or the report renderer. | Default (within ownership): realised-sales validation and the synthetic generator in `ml/refit.py`; the `EvalReport` model and renderer in `bootstrap/eval.py`. Optional BLUEPRINT §2 amendment: add `ml/realised_sales.py` and `ml/eval_report.py` [P06], so the renderer is testable as pure `ml` code. | Placement and readability only. No contract change. |
| 3 | **CR to PLAN-00:** `LearnDeps` in `graph/build.py` = `learning: LearningStore`, `now: Callable[[], datetime]`, and nothing else (S06-AC-4). Learn node factory `make_learn(deps)`. | As stated. | S06-AC-4 test pins the fields. |
| 4 | **CR to PLAN-00:** the run-outcome `route` needs the router predicates. Option (a): `graph/state.py` exposes pure predicates `no_new_offers(state)`, `none_passed(state)`, `empty_shortlist(state)` that both the routers in `build.py` and the learn node call. Option (b): the routers write `route` into state. | (a). Without it, learn re-derives the predicates and a compiled-graph test guards agreement. | Drift risk between routers and the learn row. |
| 5 | **CR to PLAN-00:** `cli.py` passes the argv tail unparsed to `bootstrap.<x>:main(argv)` for `eval`, `refit` and `sales`. `sales` has the sub-subcommands `synth` and `import <file>`. | Each `main` parses its own flags with `argparse`. | If `cli.py` parses flags, every P06 flag must be added in P00. |
| 6 | **CR to PLAN-00 / BLUEPRINT §8:** there is no process row or settings class for `relay eval`, `relay refit` and `relay sales`. | New `LearnSettings` class: `DATABASE_URL` for a new `relay_learn` role, plus model keys for the scout eval. No Slack tokens and no factory secrets: the specialist goes through the valuation-mcp child as in `relay train`. `relay_learn` grants: read 001-004; write `realised_sales*`, `stacker_activations` and `eval_runs`; the `stacker_versions` privileges P02's `save` / `activate` need. A convention is also needed for idempotent role creation (`DO` block) across migrations 002-005, because roles are created in 003. | Without it, T3/T4/T7 have no settings class or least-privilege role. BLUEPRINT §8 amendment. |
| 7 | **Cross-plan contract with PLAN-SPEC-02:** see the P02 function list after this table. Real-model refit cost: the refit recomputes validation and holdout estimates. | Refit reuses P02's `TRAIN_SAMPLE` sampling and `TRAIN_MAX_COST_USD` cap. With fakes, cost is 0. | Refit ids only match `relay train` if the same functions are used. |
| 8 | **Cross-plan contract with PLAN-SPEC-03:** the realised margin needs the SPEC-03 cost model with an optional returns-rate override (the realised return share) and access to the per-condition returns-reserve rates. The rates are also needed by `relay sales synth`. | `domain/margin.py` takes an optional `returns_rate: Decimal` parameter. `wire_decision` exposes the loaded fee and risk tables. | Without the override, realised margin cannot follow the SPEC-06 definition. |
| 9 | **Cross-plan contract with PLAN-SPEC-01:** see the P01 list after this table. | As stated. | Without it, T7's scout section cannot run through the real quarantine path. |
| 10 | **Cross-plan contract with PLAN-SPEC-04 and PLAN-SPEC-05:** see the P04/P05 list after this table. | As stated. If P04 has no handler entry point, "Slack retry" in the e2e is delivered as two identical recordings through `resume.py` with `via=slack`. | Determines how faithfully S06-AC-34 exercises the Slack path. |
| 11 | S06-AC-36 needs "OpenAI model ids" for the live run, but BLUEPRINT §7 has one `SMALL_MODEL` / `FRONTIER_MODEL` pair. | Test-only env vars `RELAY_LIVE_OPENAI_SMALL_MODEL` / `RELAY_LIVE_OPENAI_FRONTIER_MODEL`, read only by `tests/live/test_learn_injection.py`. No settings change. | Small. A PLAN-00 setting is the alternative. |
| 12 | **CR to PLAN-00 (conftest):** `live`-marked tests keep provider keys and TCP, for example by `pytest-socket`'s `enable_socket` applied to the `live` marker and key stripping skipped for `live` items. `integration` tests get 127.0.0.1 only. | As stated. | Without it, T9 always skips or fails. |
| 13 | `REFIT_MIN_ROWS` (200) counts "training rows" = validation slice + realised rows (literal spec reading). With the 20,000-row synthetic history it rarely triggers outside tests. | Literal reading: total training rows. Alternative: count realised rows only. | Behaviour of S06-AC-14 on real data. |
| 14 | `verifications/EVAL-REPORT.md` is not in P06's owned paths, but BLUEPRINT §10 and SPEC-06 G5 say `relay eval` writes it and it is committed. | The P06 implementer runs `uv run relay eval` once with fakes after the gate is green, generating the file as a run artefact. The orchestrator commits it. The plan-verifier treats this file as an allowed generated output. | Without this, the "No file changed outside the owned paths" DoD item fails. |
| 15 | Learn finds a surfaced opportunity with no stored decision. This should not happen (S04-AC-4 anomaly path), and the spec does not cover it. | Write no learn row for it, log `learn_missing_decision` with `offer_id`, and count it in the run outcome as `dropped_by_rule["learn_missing_decision"]`. | Edge case only. |
| 16 | P8 approval of eval sets: the 60 scout labels (T5) and any decision snapshot are drafted with `frozen=false`. | After T5, the orchestrator asks the user to approve the scout labels. The eval-marker scout test skips until `frozen=true`. Decision snapshots stay unfrozen until the user approves one. | Blocks freezing, not the gate (unit tests use inline data). |
| 17 | Modal facts not confirmed by the researcher: <br>- schedule overlap behaviour and minimum cron granularity <br>- whether `modal run` ignores schedules <br>- what is billed while scaled to zero <br>- private container-to-container networking <br>- digest-pinned `Image.from_registry` <br>- the syntax for attaching a `modal.Proxy` <br>- `debian_slim` on Python 3.13 <br>- whether `uv_sync` honours `ignore` | `docs/deploy-modal.md` states each as "not verified; check before deploying" and designs around them: app-level overlap skip; proxy auth instead of private networking. | Documentation accuracy only (S06-AC-37 non-goal: no deployment). |
| 18 | The SEC-SECRET regex list is needed by the T7 and T10 tests, and P05's masking (S05-AC-23) uses the same list. | If PLAN-00 exports the patterns (e.g. from `domain/text.py`), import them. Otherwise the tests copy the security-skill list into `tests/unit/learn/conftest.py`. | Duplication risk only. |
| 19 | **CR to PLAN-00:** the `FakeChat` scout heuristic must also handle the eval-set items (regex price extraction over `scout-eval.example` items), and `FakeChat` needs a configurable per-call `Usage.cost_usd` for S06-AC-32. | As stated. | T7's budget and scout tests depend on it. |

**Method set for OQ 1 (`LearningStore`):**
- `record_run(learn_rows, run_outcome)`: one transaction, first wins.
- `stored_outcomes(offer_ids) -> dict[offer_id, StoredOutcome]`, with decision, draft-PO
  quantity, `card_posted_at` and `first_seen_at`.
- `sales_candidates() -> list[SaleCandidate]`: approve/edit + draft PO, with offer category,
  brand, condition, quantity and `decided_at`. Never estimates.
- `insert_realised_sales(rows, batch_id, replace) -> InsertResult`.
- `next_batch_seq(date)`.
- `realised_joined(window) -> list[JoinedRow]`: learn row + realised sale.
- `decision_rows(window)`.
- `dropped(window)`.
- `unapproved_gated_actions() -> int`.
- `append_activation(record)` and `latest_activation()`.
- `append_eval_run(row)`.

**P02 functions for OQ 7 (cross-plan contract with PLAN-SPEC-02):**
- `ml/fit_stacker.py`: `fit(rows, min_n)` and `version_id(...)`, which takes `realised_sales_hash`
  and maps `None` to the P02 id.
- `ml/metrics.py`: `mae_ci`, `paired_diff_ci`, `calibration`.
- `ml/eval_valuation.py`: `slice_estimates(slice, ports, allowance)` and
  `evaluate_holdout(...) -> report`.
- `ml/synth_sold_history.py`: `draw_price(category, brand, condition, sold_at, rng) ->
  Decimal`.
- `StackerStore.save` accepts the statuses `fitted` and `rejected`.

**P01 contract for OQ 9 (cross-plan contract with PLAN-SPEC-01):**
- The fixture transport root and host allow-list are constructor parameters, so
  `bootstrap/eval.py` can build an eval-only `SourceConfig` rooted at `eval/scout/items`
  without editing `config/sources.yaml`.
- The scout node factory and `wire_scout` accept an explicit `SourceConfig` list.
- The expected-outcome manifest has a stable path and schema (e.g.
  `fixtures/feeds/demo-deals/manifest.json`) keyed by item URL.

**P04 and P05 contract for OQ 10 (cross-plan contract with PLAN-SPEC-04 and PLAN-SPEC-05):**
- P04 exposes the Slack action handler as a plain async function taking a verified identity
  and a payload, so the e2e can deliver a Slack retry without a socket.
- `bootstrap/resume.py` exposes `record_and_resume(...)`.
- P05's tracing adapter accepts an injected span exporter.
- `OpsState` / `Alerts` fakes and Postgres expose the kill alert's `offer_id` list.

## Definition of done
- [ ] uv run ruff check src/relay_sourcing/graph/nodes/learn.py src/relay_sourcing/adapters/postgres/learn.py src/relay_sourcing/ml/refit.py src/relay_sourcing/ml/eval_sets.py src/relay_sourcing/ml/decision_metrics.py src/relay_sourcing/bootstrap/wire_learn.py src/relay_sourcing/bootstrap/eval.py src/relay_sourcing/bootstrap/refit.py src/relay_sourcing/bootstrap/sales.py tests/unit/learn tests/integration/test_learn_*.py tests/eval tests/e2e tests/live/test_learn_injection.py
- [ ] uv run ruff format --check (same paths)
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live"
- [ ] docker compose up -d --wait && uv run relay db migrate && uv run pytest -q -m integration tests/integration/test_learn_store.py tests/integration/test_learn_resume.py tests/integration/test_learn_sales.py tests/integration/test_learn_refit.py tests/integration/test_learn_eval.py tests/e2e
- [ ] uv run pytest -q -m eval tests/eval (the scout frozen-set test may skip until the user approves the labels, Open question 16)
- [ ] make e2e (BLUEPRINT §10) green
- [ ] uv run pytest --collect-only -q -k "s06_ac" lists a test for every S06-AC-1..38 (with `-m live` for S06-AC-36), and `-k inv_ac10_e2e` lists the e2e anti-join test
- [ ] python-architecture §7 greps print nothing for the P06 files (clock, `hash(`, SQL f-strings, `OpsClient` outside allowed modules)
- [ ] `uv run relay eval` with fakes writes `verifications/EVAL-REPORT.md` and exits 0 (Open question 14)
- [ ] User approval recorded for the scout eval labels before `frozen=true` (Open question 16)
- [ ] No file changed outside the owned paths (plus the generated report, Open question 14)
