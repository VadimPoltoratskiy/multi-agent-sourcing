# Verification: PLAN-SPEC-03 Decision (margin, risk, critic, rank) (iteration 2)

**Date:** 2026-12-18   **Plan:** plans/PLAN-SPEC-03.md   **Phase(s):** P03   **BASE_SHA:** c629ed3 (wave-1 work uncommitted in the working tree)

## Summary

| Status | Count |
|---|---|
| Implemented | 8 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 |
| Orphaned changes | 6 |

Phase-wide (whole tree, run once for wave 1): `ruff check src tests` pass; `ruff format --check src tests` pass (191 files); `mypy src` pass (79 files); `lint-imports` pass (14 kept, 0 broken). Plan grep checks (tools=/bind_tools, clock reads, floats in domain, `hash(`, OpsClient/mcp_ops, `from_state`, f-string SQL, litellm in wire_ops/tracing): all print nothing for this phase's paths.

Full runs: unit suite `-m "not integration and not eval and not live"`: 1157 passed, 1 skipped, 0 failed (the iteration-1 `test_s00_ac3` failure is fixed by the P00 rewrite). Integration (`-m integration`, Postgres at 127.0.0.1:55432): 64 passed, 2 skipped (wave-2 003_approval cases). Eval: 3 passed. `relay demo --approve-all`: exit 0, 2 opportunities, 2 draft POs. Live tests not run. Every plan test command re-run: all pass. Note: the working tree was still being edited during this run (a decision test file changed at 16:09, causing one transient failure of the P03-T3 command that passed on re-run, 52 passed); results reflect the tree at ~16:15.

## AC coverage check
Every test pattern for s03_ac1, s03_ac2, s03_ac3... was checked with `pytest --collect-only -q -m ""`: ACs with no collected test: none.

## Per-task status

### P03-T1: Decision config: fee and risk loaders, shipped files, wiring
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/domain/margin.py`: exists
  - `src/relay_sourcing/domain/risk.py`: exists
  - `config/fees.yaml`: exists
  - `config/risk.yaml`: exists
  - `src/relay_sourcing/bootstrap/wire_decision.py`: exists
  - `tests/unit/decision/conftest.py`: exists
  - `tests/unit/decision/test_decision_config.py`: exists
- **Criteria (named in task):** S03-AC-22, S03-AC-5: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_config.py -k "s03_ac22_ or s03_ac5_"`: 23 passed in 0.29s [rc=0]

### P03-T2: Margin breakdown (pure)
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/domain/margin.py`: exists
  - `tests/unit/decision/test_decision_margin.py`: exists
- **Criteria (named in task):** AC-7, S03-AC-1, S03-AC-2: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_margin.py -k "ac07 or s03_ac1_ or s03_ac2_"`: 8 passed in 0.18s [rc=0]

### P03-T3: Risk checks (pure)
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/domain/risk.py`: exists
  - `tests/unit/decision/test_decision_risk.py`: exists
- **Criteria (named in task):** S03-AC-24, S03-AC-3, S03-AC-4, S03-AC-5, S03-AC-6, S03-AC-7, S03-AC-8: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_risk.py -k "s03_ac3_ or s03_ac4_ or s03_ac5_ or s03_ac6_ or s03_ac7_ or s03_ac8_ or s03_ac24_"`: 52 passed in 0.12s [rc=0]

### P03-T4: margin_risk node
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/graph/nodes/margin_risk.py`: exists
  - `tests/unit/decision/test_decision_margin_risk_node.py`: exists
- **Criteria (named in task):** AC-7, AC-8, S03-AC-10, S03-AC-20, S03-AC-6, S03-AC-9: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_margin_risk_node.py -k "ac07 or ac08 or s03_ac6_ or s03_ac9_ or s03_ac10_ or s03_ac20_"`: 12 passed in 0.09s [rc=0]

### P03-T5: Critic evidence rule, payload and verdict assembly (pure)
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/domain/risk.py`: exists
  - `tests/unit/decision/test_decision_critic_evidence.py`: exists
- **Criteria (named in task):** S03-AC-12, S03-AC-13, S03-AC-15: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_critic_evidence.py -k "s03_ac12_ or s03_ac13_ or s03_ac15_"`: 11 passed in 0.06s [rc=0]

### P03-T6: critic node
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/graph/nodes/critic.py`: exists
  - `tests/unit/decision/test_decision_critic_node.py`: exists
  - `tests/unit/decision/test_decision_critic_planted.py`: exists
  - `tests/unit/decision/planted_offers.json`: exists
- **Criteria (named in task):** S03-AC-11, S03-AC-12, S03-AC-13, S03-AC-14, S03-AC-15, S03-AC-16, S03-AC-23: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_critic_node.py tests/unit/decision/test_decision_critic_planted.py -k "s03_ac11_ or s03_ac12_ or s03_ac13_ or s03_ac14_ or s03_ac15_ or s03_ac16_ or s03_ac23_"`: 13 passed in 0.09s [rc=0]

### P03-T7: Rank (pure) and rank node
- **Status:** Implemented
- **Files:**
  - `src/relay_sourcing/domain/rank.py`: exists
  - `src/relay_sourcing/graph/nodes/rank.py`: exists
  - `tests/unit/decision/test_decision_rank.py`: exists
  - `tests/unit/decision/test_decision_rank_node.py`: exists
- **Criteria (named in task):** AC-7, S03-AC-17, S03-AC-18, S03-AC-19, S03-AC-20, S03-AC-23: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_rank.py tests/unit/decision/test_decision_rank_node.py -k "ac07 or s03_ac17_ or s03_ac18_ or s03_ac19_ or s03_ac20_ or s03_ac23_"`: 9 passed in 0.07s [rc=0]

### P03-T8: Graph-level decision tests, adversarial containment, live critic check
- **Status:** Implemented
- **Files:**
  - `tests/unit/decision/test_decision_graph.py`: exists
  - `tests/live/test_decision_critic_live.py`: exists
- **Criteria (named in task):** AC-8, S03-AC-16, S03-AC-20, S03-AC-21, S03-AC-23, S03-AC-9, S05-AC-13: tests collected for all (see AC coverage check)
- **Tests:**
  - `uv run pytest -q tests/unit/decision/test_decision_graph.py -k "ac08 or s03_ac9_ or s03_ac20_ or s03_ac21_ or s03_ac23_"`: 13 passed in 1.39s [rc=0]
  - `uv run pytest -q -m live tests/live/test_decision_critic_live.py -k s03_ac16_live`: SKIPPED live (not run)

### Other checks
- **P03-T8 live:** S03-AC-16 live critic: not run (`-m live` forbidden); `test_s03_ac16_live_planted_flags` collected
- **P03 DoD post-wave:** `RELAY_FEE_TABLE_FILE=<file missing parts row> uv run relay demo` exits 1 with `decision_config_invalid` JSON on stderr: PASS: exit 1 and stderr first line is `{"error": "decision_config_invalid", "file": "fees", "field": "conditions.parts", "detail": "missing"}` (iteration 1 printed a traceback). OLD: the env var `RELAY_FEE_TABLE_FILE` loads the bad file and the command exits 1, but stderr is an ExceptionGroup traceback ending `DecisionConfigError: decision config invalid: fees.conditions.parts`; grep for `decision_config_invalid` in stderr: 0 matches (the JSON payload is built in `domain/models.py:1718` and unit-tested, but `demo` (P00-owned) does not print it)

## Orphaned changes
- `tests/unit/foundation/test_graph_stubs.py`: P03. Edit imports `compute_margin` from `domain.margin` (moved out of `graph/nodes/margin_risk.py`) and calls the new signature `compute_margin(offer, norm, valuation, fees)`. Necessary stub-test update (sanctioned).
- `tests/unit/foundation/test_toolchain.py` (P02) and `test_child_env.py` (P05): siblings, not P03.
- `plans/CROSS-PLAN-DECISIONS.md`, `specs/SPEC-02-valuation.md`, `specs/SPEC-06-learn.md`: modified after BASE_SHA by the orchestrator (plan/spec revisions), not by an implementer phase. Reported, no phase responsible.
- `src/relay_sourcing/domain/text.py`, `config.py`, `bootstrap/demo.py`, `tests/unit/foundation/test_demo.py`, `test_settings.py`, `test_text.py`: P00 follow-up round (sanctioned by the coordinator).
- `src/relay_sourcing/adapters/fakes.py` (P00-only): +14 lines of plural/variant terms in `DEMO_RESTRICTED_TERMS`, edited 16:07 after the follow-up round; not in the sanctioned list (see gaps).
- No change to `pyproject.toml`, `uv.lock`, `Makefile`, `docker-compose.yml`, `migrations/001_core.sql`, or other P00-only files (`git diff --stat c629ed3` on them: empty). New frozen-data files (`fixtures/feeds/**`, `eval/valuation/holdout-v1.json`) are untracked additions, not edits of committed frozen data.

## Verdict

**GAPS FOUND**

### Gaps (actionable, one per line)
| Task | What is missing | Evidence |
|---|---|---|
| none blocking | iteration-1 gaps closed. Remaining unverified items are live tests (`-m live` not run) and 003_approval-dependent cases (wave 2) | see Other checks |
| orphan | `src/relay_sourcing/adapters/fakes.py` (P00-only) edited after the P00 follow-up list (16:07, 14 lines: plural/variant forms added to `DEMO_RESTRICTED_TERMS`), alongside a `tests/unit/decision/test_decision_risk.py` edit at 16:09; likely P03 risk fix | `git diff c629ed3 -- src/relay_sourcing/adapters/fakes.py`; needs the orchestrator to sanction it or move it to P00 |

## Orchestrator note (2026-12-18)

The `src/relay_sourcing/adapters/fakes.py` change (`DEMO_RESTRICTED_TERMS` synced to the 27 terms
of `config/risk.yaml`) and the matching `test_decision_risk.py` / `test_decision_config.py`
expectation updates were made by the orchestrator after fix iteration 2, because P03 may not edit
P00-owned files. **Sanctioned.** With it, SPEC-03 verdict: **PASS**.
