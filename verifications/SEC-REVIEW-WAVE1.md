# SEC-REVIEW wave 1 (code mode: P01, P02, P03, P05) — 2026-12-18

Verdict: **ISSUES FOUND: 6 (0 CRITICAL, 3 WARNING, 3 SUGGESTION).** Clean: SEC-Q1 scout isolation,
SEC-Q2, SEC-Q4 (scout, RAG, critic), SEC-Q3 containment, SEC-NET in `fetch.py`, factory gateway
client, feeds child env, SEC-SQL, 002/004 grants (integration run), SEC-TRACE, planted fixtures
(all 7 kinds), secret scan. INV-AC10 recipe 35 passed.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | SEC-Q4 | graph/nodes/normalise.py:81-82; graph/nodes/scout.py:133-134 | `Offer.title`/`description` are the scout model's text and are not sanitised; normalise sends them raw. | Sanitise in scout `_build_offer` (caps 200/2000); optionally again in the normalise payload. (P01) |
| 2 | WARNING | SEC-SECRET | mcp_servers/valuation.py:364 | `load_settings(ChildValuationSettings)` passes `_env_file=".env"`, overriding the child's `env_file=None`. | `ChildValuationSettings(_env_file=None)`; test that a `.env` in cwd is ignored. (P02) |
| 3 | WARNING | SEC-Q3 / S03-AC-4 | domain/risk.py:164-176 (+ domain/text.py sanitise) | Default-ignorable code points outside `Cf` (variation selectors, CGJ, combining marks, Hangul fillers) still hide restricted terms. | Strip the Default_Ignorable_Code_Point set in matcher views (P03) and in `sanitise` (P00 follow-up); NFKD + strip `Mn` view; tests. |
| 4 | SUGG | SEC-Q3 | adapters/factory_specialist.py:314 | Non-finite values raise outside the closed `invalid_value` path (fails closed via catch-all). | `math.isfinite` check or catch inside `_classify`. (P02) |
| 5 | SUGG | SEC-NET | adapters/fetch.py:494-501 | Crawl-delay uncapped; rate-limit sleep outside the timeout. | Cap Crawl-delay (e.g. 60 s, else source unavailable); one total timeout around `_fetch`. (P01) |
| 6 | SUGG | P3 | adapters/fetch.py:647-655 | `_hidden` misses `visibility:hidden`, `aria-hidden`, `opacity:0`, `font-size:0`. | Extend `_hidden` with unit tests (no fixture change without approval). (P01) |

## Iteration 2 (after fix iteration 1)

All six findings resolved (verified by code reading and probes). Remaining:

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 7 | WARNING | SEC-Q3 / S03-AC-4 | config/risk.yaml:4-17; domain/risk.py | Terms are singular and matching is whole-word, so plurals ("vapes", "replicas", "counterfeits", "firearms", "e-cigarettes") miss. | Add plural/spelling forms to `config/risk.yaml` (trusted config); regression cases. (P03, fix iteration 2) |
| 8 | SUGG | SEC-Q3 | domain/risk.py `_fold` | Dash variants (`e‑cigarette`) and Cyrillic look-alikes (`tаser`) miss. | Fold Pd dashes to `-`; Latin look-alike view. (P03, fix iteration 2) |

## Iteration 3 (after fix iteration 2)

Verdict: **PASS.** Items 7 and 8 resolved (27 terms incl. plurals and spelling forms, demo table
synced; Pd dashes and U+2212 folded; Cyrillic/Greek look-alike view). Controls show no false
positives beyond the whole-word rule's fail-closed cases. Not raised: hyphenated phrase variants
(`pepper-spray`) can be added to `config/risk.yaml` if wanted.
