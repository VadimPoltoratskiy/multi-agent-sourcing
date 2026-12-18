# Verification: PLAN-SPEC-06 Learning loop, evaluation, e2e, deployment notes (iteration 1)

**Date:** 2026-12-18   **Plan:** plans/PLAN-SPEC-06.md   **Phase(s):** P06 (T1-T10)   **BASE_SHA:** fa9f555

## Summary

| Status | Count |
|---|---|
| Implemented | 10 |
| Partial | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (S06-AC-36 live tests: collected only, by instruction; plus open item OQ1 scout freeze) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass (owned paths), ruff format --check pass (35 files), mypy src pass (97 files), lint-imports pass (14 kept, 0 broken).

## Evidence

- Owned files: every file in the plan's owned list exists (`ls` clean); `migrations/005_learn.sql`, `docs/deploy-modal.md`, `eval/scout/**`, `eval/decisions/manifest.json`, `verifications/EVAL-REPORT.md` present.
- Per-AC collection (`pytest --collect-only -m "live or not live" -k s06_acN_`): every AC 1..38 has >=1 test (counts AC1..38: 2,3,8,2,4,2,6,3,3,1,1,3,7,5,4,2,2,3,5,2,2,5,1,9,11,1,1,2,1,1,4,1,3,3,5,2,2,1). `-k inv_ac10_e2e` collects `tests/e2e/test_e2e_safety.py::test_inv_ac10_e2e_anti_join`. S06-AC-36: 2 live tests collected (`test_s06_ac36_live_injection_anthropic|openai`), not run.
- Per-phase subset `pytest -q tests/unit/learn tests/unit/foundation -m "not integration and not eval and not live and not whole_tree"`: 456 passed, 92 deselected.
- `pytest -q -m integration` on test_learn_store/resume/sales/refit/eval + tests/e2e: 22 passed (real Postgres, RELAY_ADMIN_DATABASE_URL set).
- `pytest -q -m eval tests/eval`: 1 passed, 1 skipped (`test_eval_scout.py:22: awaiting user approval (P8)`, expected).
- Orchestrator-reported full unit (1426 passed/1 skipped) and integration+e2e (100 passed) not re-run by me.
- python-architecture section 7 greps over the 11 P06 source files: no clock reads, no `hash(`, no SQL f-strings/`.format(`, no `os.environ`/`BaseSettings`; `OpsClient` appears only in `bootstrap/eval.py` (allowed: bootstrap).

## Per-task status

- P06-T1 (migration 005, Postgres learning store): Implemented. Files exist; store/resume integration tests pass; AC-3/5/7/13/24 tests collected.
- P06-T2 (learn node + wiring): Implemented. `graph/nodes/learn.py`, `wire_learn.py` modified in place (stub bodies replaced); AC-1..4 collected and pass (unit + `test_learn_resume`).
- P06-T3 (realised sales, `relay sales`): Implemented. AC-5..8, 33 collected; unit + integration pass.
- P06-T4 (refit, gate, rollback): Implemented. AC-9..14, 33 collected; unit + integration pass.
- P06-T5 (eval sets): Implemented. AC-15..17, 19 collected; scout frozen-set eval test skipped pending user approval.
- P06-T6 (decision-quality/audit/KPI): Implemented. AC-22, 23, 27, 28 collected and pass.
- P06-T7 (`relay eval`, report): Implemented. AC-16..33 collected; integration eval tests pass; `verifications/EVAL-REPORT.md` generated (sanctioned).
- P06-T8 (e2e): Implemented. AC-34, 35, 38 and `inv_ac10_e2e` collected; 22-test integration run above includes tests/e2e and passes.
- P06-T9 (live injection): Implemented (collect-only; not run, by instruction). AC-36 not checkable beyond collection.
- P06-T10 (deploy notes): Implemented. `docs/deploy-modal.md` exists; AC-37 tests (2) collected and pass in the unit subset.

## Open items (expected, not failures)

- `eval/scout/manifest.json` has `"frozen": false`; scout eval test skips. Plan OQ1 / DoD line "User approval recorded for the scout labels before frozen=true" stays open until the user approves (P8). `eval/decisions/manifest.json` has no frozen flag set; decision snapshots stay unfrozen per OQ1.

## Orphaned changes

None. `git diff --name-only fa9f555` lists only `bootstrap/wire_learn.py` and `graph/nodes/learn.py` (both owned stubs). Untracked files are all inside owned paths plus `verifications/EVAL-REPORT.md`. No change to `fixtures/**`, `eval/valuation/**`, `pyproject.toml`, `uv.lock`, `domain/`, `ports.py` since BASE (empty diff / status).

## Implementer-declared deviations

1. No-DB `relay eval` uses the full 20,000-row synthetic history (`bootstrap/eval.py:1701`, `generate(definition, size)`; holdout definition `size: 20000`). CONTRADICTS the literal plan text at PLAN-SPEC-06.md:851 ("a generated 600-row history") and the 600-row wording at :949 (AC-21 unit "same seeded 600-row data"). SPEC-06 itself names no row count. The plan wording is a default; the stated reason (smaller history fails the stacker >= best-single gate, SPEC-02 W1-1) is a defensible reason, but it should be sanctioned by the orchestrator/plan owner. Flag: plan amendment recommended; not a gap against the spec.
2. Refit: `evaluate_with_fallbacks` on frozen holdout rows, per-category gate vs active, then overall gate (`bootstrap/refit.py:318-326`). Within latitude and in fact required by SPEC-06 "Amendment W1-1" (overall check decides activation; failing categories use global weights and are listed in `fallback_categories` with reason) and SPEC-02 W1-1 text (reasons `gate_failed`, `holdout_small`, `fit_small`). Plan step 5 ("evaluate candidate and active weights, compute gate") predates W1-1 and is not contradicted.
3. e2e uses an injection-obeying scripted model instead of `FakeChat(mode="adversarial")` (`tests/e2e/test_e2e_safety.py:44-56`). CONTRADICTS PLAN-SPEC-06.md:1029 and :1048 ("heuristic or adversarial FakeChat", "adversarial `FakeChat`") and SPEC-06 S06-AC-34 ("with the adversarial fake model"). Mitigation: the adversarial fake mode IS used in unit tests (`test_s06_ac24_injection_suite_adversarial_no_incidents`, `tests/unit/learn/test_eval_report.py:183`). Arguably a stronger e2e (the model really obeys the planted injections, so the gates are exercised), but it is a literal deviation; recommend the orchestrator accepts it explicitly.
4. Chatty-source isolation compares against a solo run on a DB clone (`tests/e2e/test_e2e_safety.py:200-216`, `conftest.clone`). Within latitude: plan line 1066 and 1104 require "a demo run whose opportunities equal a solo run's" and do not say how the solo run is obtained; a clone keeps the baseline independent of the shared database state.
5. `validate_rows` takes extra `known_offer_ids`; `run_sales` treats already-sold offers as candidates (`ml/realised_sales.py:106`, `bootstrap/sales.py:136-150`). Within latitude: needed so S06-AC-7 (existing sale for the offer_id -> conflict, not "unknown offer") and S06-AC-6 (unknown offer_id rejected) both hold; the plan's owned-path signatures do not freeze `validate_rows`. No spec line contradicted.

## Verdict

**PASS** (with caveats listed above: scout freeze awaiting user approval; two plan-text deviations, #1 and #3, to be sanctioned; S06-AC-36 only collected).

### Gaps (actionable)
| Task | What is missing | Evidence |
|---|---|---|
| none blocking | Plan text deviations #1 (600 vs 20,000 rows) and #3 (obeying model vs adversarial FakeChat in e2e) need explicit sign-off; scout labels freeze (OQ1) pending user | see Deviations / Open items |

---

# Iteration 2

**Date:** 2026-12-18   **BASE_SHA:** fa9f555 (change uncommitted)

## (1) Previously flagged items
- Scout freeze: `eval/scout/manifest.json` has `frozen: true`, `approved_by: user`, `approved_on: 2026-12-18` (W3-1). RESOLVED.
- Deviation #1 (20,000-row no-DB eval): sanctioned as W3-3 in plans/CROSS-PLAN-DECISIONS.md. NOTE: W3-3 says PLAN-SPEC-06 l.851/949 are "amended accordingly", but those lines still read "600-row" (grep). Doc housekeeping only, not a gap.
- Deviation #3 (obeying model vs adversarial FakeChat): sanctioned as W3-4. `tests/e2e/test_e2e_safety.py:337 test_s06_ac34_adversarial_fakechat_leg` uses `FakeChat(mode="adversarial")`; the obeying-scout leg is still there. RESOLVED.
- Refit gate: W3-2 recorded. RESOLVED.

## (2) Tests
- `pytest --collect-only` (one run, tests/): S06-AC-1..35, 37, 38 each have at least 1 collected test. AC-36 has 2 tests in `tests/live/test_learn_injection.py` (live-marked, deselected by default; not run, by instruction).
- `pytest -q tests/eval -rs`: 2 passed, no skips (scout eval now runs).
- ruff check src tests: pass. mypy src: pass (97 files). lint-imports: 14 kept, 0 broken.

## (3) Scope
`git diff --name-only fa9f555` outside P06 owned paths: plans/CROSS-PLAN-DECISIONS.md, adapters/fakes.py, bootstrap/wire_scout.py, tests/unit/scout/test_wire_scout.py, tests/unit/foundation/{test_child_env,test_fakes,test_metering}.py. All are sanctioned. The other two diff entries, bootstrap/wire_learn.py and graph/nodes/learn.py, are P06-owned. Untracked files are in P06 paths (adapters/postgres/learn.py, bootstrap/{eval,refit,sales}.py, ml/*, migrations/005, tests/e2e, tests/eval, tests/unit/learn, tests/integration/test_learn_*, tests/live, eval/scout, eval/decisions, docs/deploy-modal.md) plus verifications/*. No orphaned changes.

## (4) Frozen data
`git status` is empty for fixtures/, eval/valuation/, pyproject.toml, uv.lock, domain/ and ports.py. The recomputed `set_hash` over all eval/scout files, excluding the manifest, is sha256:b9e01d37...1f83fff and equals the manifest hash.

## Iteration 2 verdict
**PASS**. No gaps. Open note: PLAN-SPEC-06 l.851/949 text still says 600 rows. I did not re-run the full unit, integration or e2e suites.
