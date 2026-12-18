# ARCH-REVIEW wave 1 (code mode: P01, P02, P03, P05) — 2026-12-18

Verdict: **ISSUES FOUND: 2 (1 CRITICAL, 1 WARNING).** lint-imports 14 kept, 0 broken. Clean:
domain purity, node bodies via deps/policy/ctx, fixed topology, guard behaviour (except #1),
IDEM-01 keys, resume scan, determinism, TEST-01, ports vs adapters.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | CRITICAL | P5 / S05-AC-14 | graph/guard.py:232-236 | Allowance computed once before the retry loop; a failed attempt's metered spend is not charged to the next attempt, so retries can spend up to `node_max_attempts` × remaining budget. | Re-read the ledger and recompute `spent`/`allowance_for` before every retry (read failure → `StoreUnavailable`); test spend-then-`TransientError` keeps the ledger within limits. (P05) |
| 2 | WARNING | P5 / S05-AC-33 | bootstrap/run.py:132-134 | A run with no checkpoint (empty snapshot) is classified `completed`: never resumed, breaker outcome neutral. | Treat an empty snapshot as `running` (or `failed`), never `completed`; test. (P05) |

Notes: P00-owned tests edited by wave-1 phases: `tests/unit/foundation/test_child_env.py:359` (P05),
`tests/unit/foundation/test_toolchain.py:104` (P02), `test_graph_stubs.py` (P03, sanctioned).
For security: `tests/unit/ops/test_wire_ops.py:146` spawns a subprocess inheriting the parent env.

## Iteration 2 (after fix iteration 1)

Verdict: **PASS.** #1 fixed (guard re-reads the ledger and re-gates before every retry;
`test_s05_ac14_retry_sees_spend_of_failed_attempt`); #2 fixed (empty snapshot → `running`;
`test_s05_ac33_no_checkpoint_is_running_not_completed`). No new violations; lint-imports 14 kept.
SUGGESTION (P8): W1-1 selects fallback categories on the holdout and then reports holdout MAE on the
pruned weights, so the stacker's holdout numbers are slightly optimistic; the code follows the
approved amendment. Option: label it in the report, or move fallback selection to the validation slice.
