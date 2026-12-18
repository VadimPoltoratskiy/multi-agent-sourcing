# ARCH-REVIEW (plan mode): PLAN-SPEC-04, -05, -06 — 2026-12-18

Verdict: **ISSUES FOUND: 7 (2 CRITICAL, 3 WARNING, 2 SUGGESTION).** Guard design, single resume
path, idempotency keys, crash resume tests, P06's references to P01-P05 names and the constitution hold.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | CRITICAL | IDEM-01 / P4, P7 | 04:479-480, 373-374, 413-416; 05:647-648, 926; 06:361-363 | A branch failing after its interrupt was answered (e.g. `post_confirmation` after `create_draft_po`, or learn's `record_run`) is never re-run in production: the sweep reconciles only `decided` cards and the scheduler never lists `awaiting_approval` runs. No confirmation, run never completes, learn rows lost. | `resume.sweep` re-runs (`ainvoke(None)`, under the thread lock, bounded attempts, kill-gated) every `awaiting_approval` run with an errored task; AC-11 crash test finishes via the sweep. |
| 2 | CRITICAL | ARCH-04 | 04:642-643 | `adapters/slack_app.build_app(decision_path: DecisionPath)` imports a `bootstrap` type. | Type as `Callable[[DecisionRequest], Awaitable[DecisionOutcome]]` or a local Protocol. |
| 3 | WARNING | A6/A8.6 | 04:413-416 vs 05:513-520 | P04 expects `ApprovalActFailed` through the guard; P05 re-raises `NodeAttemptsExhausted(node, error_type) from None`. | Pin the guard failure surface in A6; assert `error_type == "ApprovalActFailed"` at graph level. |
| 4 | WARNING | Tests | 06:1021-1023 | e2e crash hook on the specialist does not exist and is self-contradictory. | Script FakeChat to raise on the value node's RAG call `NODE_MAX_ATTEMPTS` times; then `relay schedule --once`. |
| 5 | WARNING | Tests | 06:1034-1036 | "exactly one kill alert" ignores the CLI's own alert. | Assert one `kill:<run_id>` alert plus the CLI alert. |
| 6 | SUGG | ARCH-04 | 04:246-250, 744-747 | `OpsStore` Protocol lives in `mcp_servers/ops.py`; the Postgres store must not import it. | Domain-typed signatures; structural match only. |
| 7 | SUGG | Wave ordering | 05:435 | `OpsAlerts(poster: SlackPoster)` names P04's wave-2 class. | Local Protocol in `adapters/alerts.py`. |
