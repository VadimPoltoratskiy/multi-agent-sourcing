# Verification: PLAN-SPEC-04 Human approval, single resume path and draft purchase orders (iteration 1)

**Date:** 2026-12-18   **Plan:** plans/PLAN-SPEC-04.md   **Phase(s):** P04 (wave 2, alone)   **BASE_SHA:** e4d0877 (P04 work uncommitted in the working tree)

## Summary

| Status | Count |
|---|---|
| Implemented | 10 (P04-T1..T10) |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (S04-AC-38 live Slack, collected under `-m live`, not run by instruction) |
| Orphaned changes | 1 (evaluated below: `tests/unit/foundation/test_demo.py`, justified P00 stub-test update) |

Phase-wide: ruff check PASS (all 35 owned files), ruff format --check PASS, mypy src PASS (88 files), lint-imports PASS (14 kept, 0 broken).

Gates (Postgres up, `RELAY_ADMIN_DATABASE_URL=postgresql://relay@127.0.0.1:55432/relay`):
- per-phase subset `tests/unit/approval tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"`: 534 passed.
- full tree `-m "not integration and not eval and not live"`: 1330 passed, 1 skipped (`test_graph_stubs.py:31`, the P05 guard stub was replaced; unrelated to P04), 0 failed.
- P04 integration (store, flow, contract): 23 passed.
- full integration tree `-m integration`: 89 passed, 0 skipped, 0 failed.
- `pytest --collect-only -k "test_ac09_ or ... or test_s04_ac"`: 181 tests collected.

## P05 tests that skipped until 003

Both now run and pass (no skip in `-rs`; 19 passed over `test_ops_state.py` + `test_ops_report.py`):
- `tests/integration/test_ops_state.py` (003 ordering branch at ~line 383, inside `test_s05_ac28_migration_004_applies_out_of_order`): PASSED, `003_approval` applies after 001 and 004.
- `tests/integration/test_ops_report.py` (line ~251, inside `test_s05_ac29_report_over_postgres`): PASSED, approval figures branch runs.
- Also PASSED: `test_s05_ac28_role_grants`, `test_s05_ac29_learn_role_reads_report_rows`.

## Per-task status

### P04-T1: Pure approval rules, buyers file and Slack manifest
- **Status:** Implemented
- **Files:** `src/relay_sourcing/domain/approval.py`, `config/buyers.yaml`, `config/slack-manifest.yaml`, `tests/unit/approval/test_rules.py`, `test_manifest.py`: exist
- **Criteria:** S04-AC-25, 19, 16, 17, 37, 35: PASS (tests)
- **Tests:** plan command: 31 passed, 1 deselected

### P04-T2: Card rendering and console poster
- **Status:** Implemented
- **Files:** `adapters/slack_cards.py`, `adapters/console_slack.py`, `tests/unit/approval/test_cards.py`: exist
- **Criteria:** S04-AC-5, 6, 28 (card part): PASS. `OpsClient` grep over these modules: no hits.
- **Tests:** plan command: 6 passed

### P04-T3: ops-mcp server and ops client adapter
- **Status:** Implemented
- **Files:** `mcp_servers/ops.py` (`build_server`, `OpsServerDeps`, `OpsStore`, `CardPoster`, `make_poster`, `demo_decisions_allowed`, `main`), `adapters/mcp_ops.py`, `tests/unit/approval/conftest.py`, `test_ops_server.py`: exist
- **Criteria:** S04-AC-33, 1, 19, 20, 22, 32, 36, 28 (stderr), AC-10, AC-11: PASS (tests). Note: `make_poster` default is `console_stream: TextIO | None = None` (resolved to stderr) instead of the plan's literal `= sys.stderr`; the stderr test passes.
- **Tests:** plan command: 15 passed, 4 deselected

### P04-T4: Approval node and act helper
- **Status:** Implemented
- **Files:** `graph/nodes/approval.py` (`__all__ = ["ApprovalActFailed", "make_approval"]`), `graph/nodes/act.py`, `test_approval_node.py`: exist
- **Criteria:** AC-9, S04-AC-1/2/3/4/23/24/31, AC-10, AC-11 (both tests): PASS
- **Tests:** plan command: 17 passed

### P04-T5: Decision path, resume path, wiring
- **Status:** Implemented
- **Files:** `bootstrap/resume.py` (`ResumeRuntime`, `make_decision_path`, `decide`, `resume_offer`, `sweep`), `bootstrap/wire_approval.py`, `test_decision_path.py`, `test_resume.py`, `test_wire_approval.py`: exist
- **Criteria:** S04-AC-8/9/10/12/15/16/17/18/26/27/28/32/34/36/39/40/41, AC-11, AC-12, AC-14, wiring test: PASS
- **Tests:** plan command: 47 passed, 3 deselected

### P04-T6: `relay decide` and `relay expire`
- **Status:** Implemented
- **Files:** `bootstrap/decide.py`, `bootstrap/expire.py`, `test_cli_decide.py`, `test_expire.py`: exist
- **Criteria:** S04-AC-28/29/15/9/26 (incl. `expire_never_connects_with_ops_url`)/27/39/41, AC-12: PASS
- **Tests:** plan command: 12 passed, 2 deselected

### P04-T7: Slack app and `relay serve-slack`
- **Status:** Implemented
- **Files:** `adapters/slack_app.py` (`build_app`, `dispatch_http`, `slack_identity`, `quiet_slack_loggers`, five handlers), `bootstrap/slack.py`, `test_slack_app.py`, `test_serve_slack.py`, 5 JSON fixtures under `tests/unit/approval/fixtures/slack/`: exist
- **Criteria:** S04-AC-7/13/14/15/16/30/32 (incl. DEBUG capture), AC-11 redelivery: PASS
- **Tests:** plan command: 20 passed, 3 deselected

### P04-T8: Migration 003, Postgres stores, thread lock
- **Status:** Implemented
- **Files:** `migrations/003_approval.sql` (4 tables, grants to decider/ops/app/learn, REVOKE UPDATE/DELETE/TRUNCATE on decisions and approval_log), `adapters/postgres/approval.py` (`PostgresDecisionStore`, `PostgresOpsStore`, `pg_thread_lock` with `pg_advisory_lock(hashtextextended(...))`), `test_decision_store_contract.py`, `tests/integration/test_approval_store.py`: exist
- **Criteria:** S04-AC-21 (all four tests), S04-AC-20 structural and Postgres, AC-11 Postgres, S04-AC-37 contract, S04-AC-8, S04-AC-32, AC-14: PASS. `INSERT INTO` statements all carry `ON CONFLICT` (multi-line SQL strings).
- **Tests:** unit command (`-m "not integration"`): 4 passed; integration command: 15 passed, 7 deselected

### P04-T9: End-to-end approval integration on Postgres
- **Status:** Implemented
- **Files:** `tests/integration/test_approval_flow.py`: exists
- **Criteria:** AC-9, S04-AC-11, 9, 26, 27 (`sweep_rerun_postgres`), INV-AC10 anti-join, AC-14, S04-AC-8: PASS
- **Tests:** plan command: 7 passed

### P04-T10: INV-AC10 containment and live smoke
- **Status:** Implemented (live part Not checkable by instruction)
- **Files:** `tests/unit/approval/test_inv_ac10.py`, `tests/live/test_approval_slack.py`: exist
- **Criteria:** AC-10, INV-AC10 spy/adversarial/mixed, S04-AC-33: PASS. S04-AC-38: collected under `-m live` (`test_s04_ac38_live_slack_card_approve_one_po`), NOT RUN.
- **Tests:** plan command: 5 passed

### Every AC-table test name
All 80 test names in the plan's "AC coverage" table were grepped as `def <name>` under `tests/`: none missing.

### Definition-of-done greps (python-architecture §6/§7)
- §6 third-party allowlist script: exit 0, no output.
- TEST-01 real-client import in `tests/unit`: no hits.
- SEC-Q2 `OpsClient` outside allowed modules: one hit, `src/relay_sourcing/graph/deps.py` (the P00/A8 cycle-free deps module, unmodified by P04, required by CROSS-PLAN R1; the §7 allowlist predates R1). Not a P04 gap; flagged for the reviewers.
- `bind_tools|tool_choice|tools=`: no hits. Clock/`hash()`/f-string SQL in P04 files: no hits.
- `domain` float grep: one hit, `domain/models.py:696` (P00 file, unchanged since BASE_SHA; JSON serializer, not P04).
- `os.environ` outside bootstrap/config/mcp_servers: `adapters/litellm_models.py:42` (pre-existing, not P04).

## Orphaned changes
- `tests/unit/foundation/test_demo.py` (modified): outside the P04 owned-path block, but it is a P00 stub-test the plan's "P00 stubs whose bodies P04 replaces" section implies. The diff only repoints the spy from the removed `wire_approval.stub_decision_path` to `resume.make_decision_path`, builds the decision path through `runtime.wirings["approval"].decision_path(runtime)` after policy changes (the path now reads providers at build time), and changes the expected refusal for an unidentified `via=slack` request from `mode` to `unknown_buyer`. No assertion was weakened (still checks `demo_not_allowed` for litellm, factory and wrong buyer, and nothing recorded). Justified; recommend the orchestrator record it as an accepted exception.
- No changes to `pyproject.toml`, `uv.lock`, `fixtures/`, `src/relay_sourcing/domain/models.py` or any other P00-only file (`git diff --name-only e4d0877` lists only the five stub replacements plus `test_demo.py`; untracked files are all inside owned paths, including `tests/unit/approval/_support.py` and `_slack.py` which fall under `tests/unit/approval/**`).

## Verdict

**PASS**

Not-checkable items (do not block): S04-AC-38 live Slack smoke (`-m live`, run only on user request). Accepted exception to record: `tests/unit/foundation/test_demo.py` edit.

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| none | | |
