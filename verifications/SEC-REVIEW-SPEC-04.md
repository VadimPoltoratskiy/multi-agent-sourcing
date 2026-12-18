# SEC-REVIEW P04 (code mode) — 2026-12-18

Verdict: **ISSUES FOUND: 2 (0 CRITICAL, 1 WARNING, 1 SUGGESTION).** INV-AC10 tests 57 passed;
approval integration 18 passed (negative grant matrix, FK refusal, anti-join zero rows);
lint-imports 14 kept. Clean: SEC-Q2/INV-AC10 (three proofs), `create_draft_po` (advisory xact lock
replacing FOR UPDATE is sound: immutable decisions + PK + ON CONFLICT + composite FK/CHECK),
migration 003 grants, SEC-SL (signature + 5-min window on, custom authorizer only injects the bot
token, buyer from verified ids and stored category, bounds, first-wins, escaping, unfurl off,
console-only `decide`, demo rules, `SLACK_API_URL` refused), expire child, ops-mcp settings,
redacted fixtures, SEC-SQL.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | SEC-SECRET/TRACE | mcp_servers/ops.py:371-385, 431-433 | ops-mcp never calls `quiet_slack_loggers()`; at DEBUG, `slack_sdk` logs card bodies (feed text) to stderr. | Call it in ops-mcp `main()`/`make_poster`; DEBUG log test for ops-mcp post + update. |
| 2 | SUGG | SEC-Q2 least privilege | migrations/003_approval.sql:108 | `relay_ops` has UPDATE on all `draft_po` columns; only `confirmation_claimed_at` is needed. | Column-level `GRANT UPDATE (confirmation_claimed_at)`; negative test; BLUEPRINT §8 row. |

## Iteration 2 (after fix iteration 1)

Verdict: **PASS.** #1 fixed (`make_poster` calls `quiet_slack_loggers()`;
`test_s04_ac32_ops_mcp_debug_logs_carry_no_card_text`); #2 fixed (column-level
`UPDATE (confirmation_claimed_at)`; negative test). Dedicated lock connection reuses the pool's
role URL, logs no credentials, releases on close; holders capped. Approval integration 20 passed,
unit 174 passed, INV-AC10 57 passed.
