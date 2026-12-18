# ARCH-REVIEW-SPEC-06: code review, P06 learn (iteration 1)

The reviewer works read-only, so the orchestrator saved this report.

- **Base:** `fa9f555`, plus the uncommitted P06 change.
- **Mode:** code review.
- **Rules checked:** ARCH-01..08, TEST-01, IDEM-01, P1, P4, P5 (eval cost cap), P7, P8, owned paths, and checkpoint/resume of the learn node.

## Checks that passed

- **Import contracts:** `lint-imports --no-cache` reports 14 kept, 0 broken.
- **Owned paths:** every changed or new path is a P06 path in BLUEPRINT §2. The files owned by P00 have no diff.
- **P8:** `git diff --stat fa9f555 -- fixtures eval/valuation` is empty.
- **ARCH-08 / P1:** the graph topology is unchanged. `learn.route_of` uses only the shared predicates and makes no model call.
- **IDEM-01:**
  - `learn_rows` and `run_outcomes` both insert with `ON CONFLICT DO NOTHING`, in one transaction.
  - `realised_sales` uses `ON CONFLICT DO NOTHING`, and `--replace` performs an explicit upsert.
  - `stacker_activations` and `eval_runs` are append-only: migration 005 revokes UPDATE and DELETE on them.
- **Checkpoint/resume:** `test_s06_ac3_crash_resume_pg` exhausts the attempts on the PG checkpointer, then resumes. It ends with one row per offer and `snapshot.next == ()`.
- **Budget (S06-AC-32):** `EvalBudget` is charged after each section. An exhausted budget marks the section incomplete and sets exit code 1.
- **AC coverage:** S06-AC-1..38 are covered, with AC-36 only in `tests/live`.
- **TEST-01:** clean.
- **Determinism:** the code uses only seeded RNGs, with no wall clock and no `hash()`.

## Findings

| # | Severity | Rule | File:line | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | CRITICAL | IDEM-01 / P4 (S06-AC-9, AC-12) | `bootstrap/refit.py:319-331` | Per-category pruning compares against the *active* version, so the content-derived version id depends on which version is active. Run 1 prunes category c and activates F1. Run 2, on unchanged data, does not prune c because F1 now holds the global weights, so it activates a new F2 ≠ F1. | Take fallbacks only from the frozen-holdout check (`evaluate_with_fallbacks`). The vs-active gate stays overall pass/fail only. Add a test: a prune in run 1 is followed by `no change` in run 2. |
| 2 | WARNING | SPEC-02/06 Amendment W1-1 | `bootstrap/refit.py:318` | The `evaluate_with_fallbacks` report is discarded, so the SPEC-02 overall gate (stacker ≥ best single) is never checked before activation. The next `relay eval` could then exit 1. | Require `report.overall.gate.passed` before activation. |
| 3 | WARNING | P7 / IDEM-01 | `adapters/postgres/learn.py:338-350` | `next_batch_seq` uses `count(DISTINCT batch_id) + 1`. If batch `-01` is fully replaced by `-02`, the next import is numbered `-02` again. | Use the maximum parsed suffix + 1. |
| 4 | WARNING | Port contract parity (BLUEPRINT §4); pre-existing, P00 | `adapters/fakes.py` `InMemoryLearningStore` | The fake diverges from PG in four ways: `unapproved_gated_actions` ignores `confirmation_posted`; `record_run` keeps the last write where PG keeps the first; `insert_realised_sales` accepts unknown offer ids and logs no replacements; `next_batch_seq` increments on every call. The contract test hides these behind `if backend.is_pg`. | Make the fake match PG, then remove the `is_pg` guards. |
| 5 | WARNING | P5; pre-existing, P01 | `bootstrap/wire_scout.py:129-134` | In worker mode the feeds-mcp child is spawned lazily inside the scout node task, while the exit stack closes in the runtime task. That is an anyio cancel-scope violation (`schedule --once` runs each source in `ensure_future`). The e2e suite hides it with `warm_factory`. | Run `await ctx.spawn("feeds", {})` in `provide()` (the runtime task), as `wire_valuation` and `wire_approval` already do. Decider mode gets a refusing client. Drop `warm_factory`. |
| 6 | SUGGESTION | Port discipline | `bootstrap/sales.py:163`, `adapters/postgres/learn.py:143` | `getattr(store, "logs_replacements", False)` duck-types an attribute that the port does not declare. | Remove it once finding 4 is fixed. |

## Verdict

ISSUES FOUND: 6 (1 CRITICAL, 4 WARNING, 1 SUGGESTION). Findings 4 and 5 predate P06.

## Iteration 2

- **Base:** `fa9f555`, plus the uncommitted P06 fix round.
- **Checks run:** `lint-imports --no-cache` (14 kept, 0 broken); `--collect-only` over the touched modules (563 collected, no errors).

| # | Iteration-1 finding | Status | Evidence |
|---|---|---|---|
| 1 | CRITICAL: version id depended on the active version | Resolved | `refit.py:322` takes fallbacks from `evaluate_with_fallbacks` on the frozen holdout only, and `ml.prune` is removed. The comparison with the active version is now only an overall pass/fail. Test: `test_s06_ac12_prune_is_stable_across_runs`. |
| 2 | WARNING: SPEC-02 overall gate discarded | Resolved | `refit.py:326-327` sets `passed = report.gate_passed and gate.passed`. Test: `test_s06_ac11_spec02_overall_gate_failure_rejects`. |
| 3 | WARNING: `next_batch_seq` used a count | Resolved | The sequence is now `max(numeric suffix) + 1`. Test: `test_s06_ac7_batch_sequence_survives_a_full_replacement`, on both backends. |
| 4 | WARNING: fake and PG diverged | Resolved | All four divergences are fixed. No `is_pg` guards are left in `tests/`. |
| 5 | WARNING: `wire_scout` spawned lazily | Resolved | The worker now spawns in `provide()`, and the decider gets `_ClosedFeeds`. `warm_factory` is removed. New test: `tests/e2e/test_e2e_worker_teardown.py`. |
| 6 | SUGGESTION: `logs_replacements` duck-typing | Resolved | Removed. The store now logs each replacement unconditionally. |

**Sanctioned out-of-phase edits.** The changes to `test_fakes.py`, `test_child_env.py`, `test_metering.py` and `fakes.py` (InMemoryLearningStore) each follow the changed behaviour. None of them weakens a test.

**Test-only stacker tolerance.** The tolerance is relaxed only in a derived copy under tmp, and the frozen holdout is untouched. The 0.02 path is still tested: by the SPEC-02 rejection test at 0.02, and by the paired gate against the active version, which stays at 0.02 in every refit test.

**Verdict:** PASS. All six iteration-1 findings are resolved, and the delta raises no new issues.
