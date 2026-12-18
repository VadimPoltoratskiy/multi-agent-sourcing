# ARCH-REVIEW-00 (code mode, P00) — 2026-12-18

Verdict: **ISSUES FOUND: 3 (0 CRITICAL, 1 WARNING, 2 SUGGESTION).** lint-imports: 14 kept, 0
broken. Clean: fixed topology and stop routers (ARCH-08), `graph/deps.py` leaf, reducers, guard stub
failure surface, approval node (only idempotent work before interrupt), checkpointer (sync, strict
msgpack, no pickle), migration runner, OfferStore idempotency, fakes, determinism, TEST-01.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | IDEM-01 / P4 | adapters/fakes.py:1477-1484, 1505, 1532-1534 | `SpyOpsClient.create_draft_po` reads a per-instance dict; a second client on the same backing (graph rebuilt to resume) refuses an approved offer. | Fall back to the shared backing's opportunities (or store on card post); add a two-client test. |
| 2 | SUGG | A9.1 checksums | adapters/postgres/migrate.py:59-64, 75-78 | With `only`, edited applied files outside `only` skip checksum validation. | Validate checksums over all files, then filter. |
| 3 | SUGG | ADR-009 contract | pyproject.toml | ADR-009 contract sources omit `adapters.mcp_ops` and future adapters. | Use `relay_sourcing.adapters` as the source module. |

## Iteration 2 (after fix iteration 1)

Verdict: **PASS.** All three findings fixed with tests (`InMemoryBacking.card_opportunities`
fallback; checksums validated over all files before `only`; ADR-009 contract source
`relay_sourcing.adapters`). No new violations; lint-imports 14 kept, 0 broken.
