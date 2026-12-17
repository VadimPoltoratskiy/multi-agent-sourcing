# BLUEPRINT review resolution (plan mode, 2026-12-17)

Reviews: architecture-reviewer (ISSUES FOUND: 19 — 2 CRITICAL, 12 WARNING, 5 SUGGESTION) and
security-reviewer (ISSUES FOUND: 22 — 1 CRITICAL, 17 WARNING, 4 SUGGESTION) on BLUEPRINT rev 1.
All findings were applied in BLUEPRINT rev 2 except where noted.

## Architecture

| # | Sev | Finding | Resolution (BLUEPRINT rev 2) |
|---|---|---|---|
| 1 | CRIT | SEC-Q2 contract names modules that do not exist until P01/P02/P04; lint-imports errors | §2: P00 stubs all `mcp_servers/*`, `adapters/mcp_ops.py`, node modules, `wire_*` |
| 2 | CRIT | sources/fees/buyers/risk files unowned | §2 `config/` with owners; §7 settings |
| 3 | WARN | valuation metrics owned by P06, scipy in domain | `ml/metrics.py` [P02], holdout `eval/valuation/**` [P02]; P06 `ml/decision_metrics.py` |
| 4 | WARN | no stop edge for kill/budget | §5 `stop_reason` + routers to END; guard sets it |
| 5 | WARN | act after superstep waits for siblings; learn twice | §5.1 PO created inside the approval branch; single learn join; capability test asserts timing |
| 6 | WARN | concurrent resumes, card posting placement | §5.4 single resume path with per-thread advisory lock; card before interrupt, PK on offer_id |
| 7 | WARN | reducers for parallel writes | §5.2 reducers; budget single-writer |
| 8 | WARN | deadline kills approved runs | §5.3 deadline covers automated segment only |
| 9 | WARN | missing Alerts/Learning/SoldHistory ports | §4 added |
| 10 | WARN | opportunities/dropped tables; split valuation store | 001 tables; `ValuationStore` port [P02] |
| 11 | WARN | NormalisedOffer and other contracts undefined | §4.1 list; PLAN-00 fixes fields |
| 12 | WARN | fakes in tests/ unusable from src | `adapters/fakes.py` [P00] for every port |
| 13 | WARN | planted inputs for P03/P05 owned by P01 | built in `tests/unit/decision`, `tests/unit/ops` |
| 14 | WARN | production resume of unfinished runs unowned | §5.5 `relay schedule` [P05] |
| 15 | SUGG | approval_cards key | `approval_cards (offer_id PK)` |
| 16 | SUGG | out-of-order migrations | P00 acceptance: 001, 004, then 003 |
| 17 | SUGG | demo interactivity, hermetic checks | `relay demo --approve-all`, named hermetic assertions |
| 18 | SUGG | CLI dispatch table | §2.1 |
| 19 | SUGG | shared feature builder | `domain/valuation.py` (stdlib lists) |

## Security

| # | Sev | Finding | Resolution |
|---|---|---|---|
| 1 | CRIT | one Settings loads `.env` into feeds-mcp | §8 per-process settings classes; explicit child env + cwd; child `env_file=None`; P00 test on feeds child env; ADR-010 softened |
| 2 | WARN | Offer text reaches other model nodes | SEC-Q4 for every prompt; SEC-Q3 closed critic enum + verbatim evidence, RAG ids subset, normalise cross-checks, estimate bounds; mrkdwn escaping + unfurl off (SEC-SL) |
| 3 | WARN | delimiter break-out, control chars | SEC-Q4 escaping of `<`,`>`,`&`; `domain/text.py` sanitising; P00 test |
| 4 | WARN | injection test trivial with scripted fake | §9 fixture list + adversarial FakeChat mode; live injection eval in P06 |
| 5 | WARN | draft PO re-check must check action and quantity | §5.4 transaction, derived quantity, max_po, FK/CHECK, ops role cannot write decisions |
| 6 | WARN | resume trust and crash windows | §5.4 stored decision read after resume; winner-only resume; lock; expire reconciles; P04 tests |
| 7 | WARN | expiry relies on untrusted expires_at | `APPROVAL_TTL_H`, min rule, system buyer id |
| 8 | WARN | `relay decide` bypass | SEC-SL: console mode only, buyers file, logged via + OS user |
| 9 | WARN | permission category from model | closed enum `config/categories.yaml`, stored category used |
| 10 | WARN | Slack test list | P04 acceptance list |
| 11 | WARN | INV-AC10 wording | gated set defined; three proofs; P06 depends on P01 |
| 12 | WARN | alert path vs SEC-Q2 | `Alerts` port; SEC-Q2 enforcement tests |
| 13 | WARN | SEC-NET incomplete | full rule + P01 test list |
| 14 | WARN | fixture source bypassing guards | fixture transport under the same guarded fetcher |
| 15 | WARN | per-process secrets, provider keys | §7 keys as SecretStr, §8 table, Slack base_url |
| 16 | WARN | private data in traces | SEC-TRACE; P05 exporter test |
| 17 | WARN | numeric bounds missing | §7 Bounds; buyer `max_po` |
| 18 | WARN | in-node budget overrun | `Allowance` on model ports; per-source item/fetch caps |
| 19 | SUGG | exact pins, cost map, image digest, vLLM hardening | SEC-DEP; vLLM hardening in model-adapters skill |
| 20 | SUGG | valuation-mcp external exposure, DB roles | §8 roles; deploy doc caveat (P06) |
| 21 | SUGG | checkpoint serializer CVE | SEC-DEP |
| 22 | SUGG | Bash deny for `.env` in `.claude/settings.json` | **Not applied by the agent** (permission settings change); surfaced to the user |
