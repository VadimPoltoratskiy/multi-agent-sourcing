# SEC-REVIEW (plan mode): PLAN-SPEC-04, -05, -06 — 2026-12-18

Verdict: **ISSUES FOUND: 13 (0 CRITICAL, 7 WARNING, 6 SUGGESTION).** SEC-Q2 / INV-AC10 (three
proofs, DB-enforced draft PO), SEC-SL, expiry, SEC-TRACE, roles in 003-005 and eval/e2e/live
hygiene hold; earlier BLUEPRINT findings #1, #2, #5-#12, #16, #20 are carried.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | SEC-TRACE | PLAN-SPEC-05:746-772 | Only `LANGSMITH_TRACING` overridden; `LANGSMITH_TRACING_V2`/`LANGCHAIN_TRACING_V2` can still enable tracing; env reads cached. | Set/clear all four names; clear the cache or configure before compile; add an S05-AC-25 case. |
| 2 | WARNING | SEC-SECRET (Q11) | PLAN-SPEC-05:1198 | OQ 9 says the pass-through "matches D14"; it is weaker. | Use the PLAN-00 Q11 wording. |
| 3 | WARNING | SEC-SECRET (Q11) | PLAN-SPEC-05:928-996 | No test that the scheduler never connects with the child URLs. | `test_s05_ac30_scheduler_never_connects_with_child_urls`. |
| 4 | WARNING | SEC-SECRET (Q11) | PLAN-00:1416-1417 vs 629-644 | `child_env(..., secrets=None)` loads the whole `ChildSecrets`, so `run`/`demo`/`serve-slack` also hold the decider URL. | Load `ChildSecrets` per kind (only forwarded fields) with a test, or correct the wording. |
| 5 | WARNING | SEC-SECRET | PLAN-SPEC-06:1133-1178; PLAN-SPEC-05:928; PLAN-00:766 | No way to turn the scheduler's sweep off for deployment; doc lacks the deployment rule. | `EXPIRE_SWEEP_S=0` disables it; deploy doc: worker has no decider URL, expire runs as its own function, `relay decide` never against deployed DB, tracing V2 vars unset; required phrases tested. |
| 6 | WARNING | SEC-SECRET/TRACE | PLAN-SPEC-04:657-711, 280-291 | `slack_bolt`/`slack_sdk`/`aiohttp` DEBUG logs may print bodies, `trigger_id`, `response_url`, tokens. | Pin those loggers to >= WARNING; extend S04-AC-32 with a DEBUG capture. |
| 7 | WARNING | SEC-Q2/INV-AC10 | PLAN-SPEC-04:766-776 | No negative grant tests for `relay_app`/`relay_decider` writing `draft_po`, `relay_app` updating cards, DELETE/TRUNCATE on decisions/log. | Add the negative cases to `test_s04_ac21_*`. |
| 8 | SUGG | SEC-SL | PLAN-SPEC-04:111-113, 265, 534-537 | `via=demo` skips `max_po`; ops-mcp cannot tell fake mode. | Pass a fake-mode flag to ops-mcp; refuse `via=demo` otherwise; add a factory-provider case. |
| 9 | SUGG | INV-AC10 | PLAN-SPEC-04:839-857 | Unit spy proof runs with zero decisions. | Mixed approve/reject run with adversarial chat. |
| 10 | SUGG | SEC-SL | PLAN-SPEC-04:707-708 | Identity fields left to a spike. | Pin `user.id` + `user.team_id` (fallback `team.id`); external-org user refused. |
| 11 | SUGG | P2 | PLAN-SPEC-05:297, 309-310 | `relay_app` UPDATE on append-only 004 history tables. | SELECT/INSERT only; test. |
| 12 | SUGG | SEC-TRACE | PLAN-SPEC-06:1028, 1057 | e2e content check scans spans only. | Also scan DEBUG logs and alerts/run_budgets rows. |
| 13 | SUGG | doc | PLAN-SPEC-04:7, 05:17, 06:7 | Cite BLUEPRINT rev 5. | Cite rev 6. |

## Q11 risk assessment (for Gate 2)
If the scheduler process were compromised, an attacker could record approvals as any buyer and
cause draft POs (capped by `max_po`; nothing is sent to suppliers). Likelihood is low (no model
tools, validated outputs, secret-less feeds child, no pickle). Locally the added risk is small
because all processes share `.env`. **Recommendation: accept Q11 for local/compose use after
findings 2-5; for deployment, require a separately scheduled `relay expire` function with the
scheduler's sweep disabled, stated in `docs/deploy-modal.md`.**
