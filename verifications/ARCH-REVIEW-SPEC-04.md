# ARCH-REVIEW P04 (code mode) — 2026-12-18

Verdict: **ISSUES FOUND: 2 (0 CRITICAL, 1 WARNING, 1 SUGGESTION).** lint-imports 14 kept. Clean:
single resume path, lock key shared with P05 run_lease, R2 sweep (bounded, kill-gated), approval
node, `create_draft_po` advisory xact lock (correct under READ COMMITTED with ON CONFLICT and the
composite FK), idempotency, layers, expiry, TEST-01.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | P4 / IDEM-01 liveness | bootstrap/wire_approval.py:142-148; adapters/postgres/approval.py:437-468 | `pg_thread_lock` holds a connection from the same 5-connection pool the resumed graph needs; ≥5 concurrent resumes starve it (PoolTimeout), branches error and wait for the sweep. | Take the advisory lock on a dedicated lock pool/connection, or cap concurrent resumes with a semaphore below `max_size - 1`; test with `max_size` < concurrent decisions. (P04) |
| 2 | SUGG | P4 single resume path | bootstrap/common.py:862-920 | Dead `stub_decision_path` remains a second resume entry point. | Delete it (P00 file; orchestrator). |

## Iteration 2 (after fix iteration 1)

Verdict: **PASS.** #1 fixed (`pg_thread_lock` on its own connection outside the working pool,
`bounded_pg_lock` semaphore max_size-1, same key as P05 run_lease, released on close; starvation
tests with max_size=2). #2 fixed (`stub_decision_path` deleted by the orchestrator). No new issues.
