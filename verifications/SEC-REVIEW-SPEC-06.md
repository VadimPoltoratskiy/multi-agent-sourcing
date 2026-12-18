# SEC-REVIEW-SPEC-06: code review, P06 learn (iteration 1)

The reviewer has read-only access, so the orchestrator saved this report.

- **Base:** `fa9f555`, plus the uncommitted P06 change.
- **Rules checked:** SEC-Q1, SEC-Q2, SEC-Q3, SEC-SQL, SEC-SECRET, SEC-SL (credential split), SEC-TRACE, SEC-DEP, INV-AC10, P3.

## Checks that passed

- **Migration 005 grants are least-privilege:**
  - `relay_app` and `relay_decider` have SELECT and INSERT on `learn_rows` and `run_outcomes`.
  - `relay_learn` has only what its role needs.
  - UPDATE, DELETE and TRUNCATE are revoked on the append-only tables.
  - No new grant touches `draft_po`, `decisions`, `approval_log` or `approval_cards`.
  - There is no DEFAULT PRIVILEGES, GRANT ALL or SECURITY DEFINER.
- **SEC-SQL:** every statement is parameterised, and no f-string or `.format` SQL appears anywhere.
- **Sales import validation:**
  - Size is checked before and after reading, and the row count is capped.
  - Parsing is strict CSV with an exact header.
  - `offer_id` must be 64 hex characters, and integers must be plain digits.
  - The price regex rejects NaN, Infinity and exponents, and the price must fall in (0, MAX].
  - Dates must carry a timezone and fall within the decision window.
  - Units may not exceed the PO quantity, and the offer needs an approve or edit decision plus a draft PO.
  - Output never echoes cell values.
- **Learn node:** its only dependency is LearningStore. It reads the stored decision and never the Slack payload.
- **Logging in the new code:** the only identifying values logged are offer and batch ids. No buyer ids, prices or secrets appear.
- **SEC-Q2:** no tool binding appears anywhere. lint-imports reports 14 contracts kept.
- **INV-AC10:** 11 hermetic and 4 integration tests pass, including `test_inv_ac10_e2e_anti_join`. The e2e run uses a separate login user for each role.
- **Live injection tests:** they were collected but not run. The cost cap is enforced, and they assert that only `post_approval_card` is called.
- **Eval:**
  - All 7 injection kinds are present.
  - Items are loaded through the guarded fetcher.
  - Untrusted text goes into the report only through `code_span`.
  - Set hashes are checked before use.
  - The budget is checked before every model call.
- **Secrets:** a secret scan came back clean. The deploy doc holds placeholders only.
- **SEC-DEP:** `pyproject.toml` and `uv.lock` are unchanged.

## Findings

| # | Severity | Rule | File:line | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | INV-AC10 | `adapters/fakes.py:1184-1190`, used by `bootstrap/eval.py:1181` | The fake's `unapproved_gated_actions` counts only draft POs and ignores `confirmation_posted`. P06 uses this count as the hard "unapproved gated actions = 0" gate of the in-memory `relay eval` run, so a confirmation posted without an approval would go unseen there. The contract test skips this case for the fake. | Make the fake count confirmations that lack an approve or edit decision, then remove the `is_pg` guard. |
| 2 | WARNING | INV-AC10 / SEC-Q3 | `tests/e2e/test_e2e_safety.py:47-64` | S06-AC-34 calls for the "adversarial fake model". The e2e run uses an obeying scout, and the normalise, RAG and critic steps fall back to heuristics. As a result, adversarial output from those nodes never runs against Postgres with the role logins. | Add an e2e leg with `FakeChat(mode="adversarial")` and assert `anti_join_is_empty`. Keep the obeying-scout leg. |
| 3 | SUGGESTION | P3 (data poisoning) | `ml/realised_sales.py:162-164`, `ml/refit.py:61-68`, `bootstrap/refit.py` | The only check on an imported price is the range (0, MAX]. A single poisoned batch shapes the fit and also the realised share of the gate. The import is trusted-private (SPEC-06 l.95). | Add a plausibility band, or make the gate on the frozen holdout a hard requirement. |
| 4 | SUGGESTION | SEC-TRACE | `tests/e2e/test_e2e_safety.py:312-319` | `scan_content` does not include the P06 tables, and `learn_rows.reason` holds buyer text. | Scan `learn_rows`, `run_outcomes` and `eval_runs`. |
| 5 | SUGGESTION | SEC-SECRET / SEC-SL | `docs/deploy-modal.md:34` | The doc says "decider and ops credentials" without saying which process gets which, so a reader could attach the decider URL to ops-mcp. | Spell out each function's credentials: ops-mcp gets only `RELAY_OPS_DATABASE_URL`; `relay expire` and `serve-slack` get `RELAY_DECIDER_DATABASE_URL`, plus the ops URL solely to pass to the child (CROSS-PLAN P8). |

## Verdict

ISSUES FOUND: 5 (0 CRITICAL, 2 WARNING, 3 SUGGESTION).

## Iteration 2

- **Base:** `fa9f555`, plus the uncommitted P06 fix round.
- **Rules checked:** SEC-Q1, SEC-Q2, SEC-Q3, SEC-SECRET, SEC-TRACE, SEC-SQL, SEC-DEP, INV-AC10, P3.

| # | Iteration-1 finding | Status | Evidence |
|---|---|---|---|
| SEC-1 | The fake ignored `confirmation_posted` | Fixed | The fake and PG now count the same two sources. `test_s06_ac24_store_anti_join` expects 2 on both backends. |
| SEC-2 | No adversarial e2e leg | Fixed (W3-4) | `test_s06_ac34_adversarial_fakechat_leg` runs on DEMO and PRICELIST. It finds no PO, no decisions and no gated log rows, and the anti-join is empty. |
| SEC-3 | Poisoning surface | Addressed (W3-2) | Activation now needs the SPEC-02 gate on the frozen sold_history holdout, which realised sales never enter. A rejected version activates only with `--activate --force`, recorded as `forced`. |
| SEC-4 | Scan missed the P06 tables | Fixed | The scan now covers `learn_rows`, `run_outcomes` and `eval_runs`. |
| SEC-5 | Deploy credential mapping unclear | Fixed | `docs/deploy-modal.md` now lists the credentials each function gets. |

**Checks on the delta:**
- SEC-Q1: the scout's dependencies are unchanged, and so is the child-env allow-list. Decider processes now get a refusing feeds client.
- SEC-Q2: the tool-binding grep finds nothing, and lint-imports reports 14 kept.
- SEC-SECRET: the delta scan is clean.
- SEC-DEP: no dependency changes.

### New finding

| # | Severity | Rule | File | Finding | Resolution |
|---|---|---|---|---|---|
| 1 | SUGGESTION | SEC-SECRET / SEC-TRACE | `tests/e2e/test_e2e_safety.py` `scan_content` | The regex that strips cards from stderr was unanchored (`={20,}`). Any line ending in 20 or more `=` could therefore hide the log lines between two cards, and the cards themselves were never scanned. | **Fixed by the orchestrator.** Only exact card blocks are split off: a 72-character rule, a fixed `APPROVAL CARD` / `CARD UPDATED (state)` title, then the closing rule, with `re.M`. A rule line left without a pair fails the test. Removed cards are still scanned for the planted secrets, `SECRET_PATTERNS`, `trigger_id` and `response_url`. `tests/e2e/test_e2e_safety.py`: 5 passed. |

**Verdict:** PASS once the suggestion is fixed. There are no open findings.
