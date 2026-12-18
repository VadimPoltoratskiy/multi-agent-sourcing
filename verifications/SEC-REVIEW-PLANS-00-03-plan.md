# SEC-REVIEW (plan mode): PLAN-00, PLAN-SPEC-01, -02, -03 — 2026-12-18

Verdict: **ISSUES FOUND: 11 (0 CRITICAL, 6 WARNING, 5 SUGGESTION).** Lethal-trifecta split, no-tools,
quarantine, SEC-Q3 containment tests, SEC-NET classes, factory gateway handling, settings/secret
split, SEC-SQL, SEC-DEP pins and the 002 role matrix all hold.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | SEC-Q4/Q3 | PLAN-00:1476; PLAN-SPEC-03:330-333 | `sanitise` keeps invisible format chars (U+00AD, U+200B-D, U+2060-2064, U+FEFF, tag block U+E0000-E007F); they can bypass `restricted_goods` matching and hide instructions. | Drop Unicode category `Cf` in `sanitise` (or in `RestrictedMatcher`); add cases to S00-AC-10 and S03-AC-4. |
| 2 | WARNING | SEC-NET | PLAN-SPEC-01:322-323, 396-400 | No concrete cases for reserved (240.0.0.1), `0.0.0.0`, 255.255.255.255, resolver answers `::1`, `fe80::1`, `fd00::1`, NAT64, Teredo. | Add them to the `address_is_public` table and resolver tests. |
| 3 | WARNING | SEC-DEP | PLAN-00:89-94, 106-107, 619, 1544 | Image digest pin has no test. | `test_s00_ac11_compose_image_pinned_by_digest`. |
| 4 | WARNING | SEC-SECRET | PLAN-00:362-370, 1239-1246 | 001 and checkpoint grants have no privilege test. | `test_s00_ac7_grants_match_a93` (integration, `SET ROLE` negative cases). |
| 5 | WARNING | SEC-SECRET | PLAN-00:728; PLAN-SPEC-02:598-601, 898-899 | `FACTORY_GATEWAY_URL` https not enforced; http would send proxy headers in clear. | Validate https and no userinfo; add an `http://` case to S02-AC-31. |
| 6 | WARNING | SEC-Q4 | PLAN-SPEC-02:205-210, 968-1006 | No RAG test that offer text stays in one escaped `<untrusted_content>` block and out of `<context>`. | `test_s02_ac9_rag_content_untrusted_block`. |
| 7 | SUGG | SEC-DEP | PLAN-00:301-333 | Real LiteLLM loader (cost map env, telemetry, callbacks) and key-in-error leakage untested. | Stub-module loader test; key-leak test. |
| 8 | SUGG | SEC-TRACE | PLAN-00:1365-1372; PLAN-SPEC-05:746-747 | Ambient `LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2` not neutralised before P05; `*_V2` variants may win. | Clear all four variables in P00 `open_runtime` and in P05 `configure_tracing`. |
| 9 | SUGG | SEC-Q3 | PLAN-SPEC-01:278-282 | Quantity not grounded in text; "$500 TV" could become 10 x $50. | Require a quantity phrase when q > 1; add a compromised-script case. |
| 10 | SUGG | SEC-DEP | PLAN-00:89-94, 709-710 | No check for direct `httpx` 1.x or LiteLLM proxy extra; `httpx2` provenance. | Parse `pyproject.toml`; assert `mcp` pulls `httpx2`. |
| 11 | SUGG | SEC-Q4 | PLAN-SPEC-01:649-650; PLAN-SPEC-03:467-468 | Escaped form lost in plan text. | Write `</untrusted_content>`. |

Still open for the user: BLUEPRINT review #22 (Bash deny for `.env` in `.claude/settings.json`).
