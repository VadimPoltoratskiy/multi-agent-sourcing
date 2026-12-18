# ARCH-REVIEW (plan mode): PLAN-00, PLAN-SPEC-01, -02, -03 — 2026-12-18

Verdict: **ISSUES FOUND: 9 (1 CRITICAL, 6 WARNING, 2 SUGGESTION).** Layer placement, Appendix A
use (except #1), ARCH-08, IDEM-01, the ADR-014 capability tests, constitution coverage and markers are clean.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | CRITICAL | A4.5 contract | PLAN-SPEC-02:698, 705 | `build_version` builds `rows` as train/validation/holdout counts; A4.5 pins `{validation_slice, realised, per_category}` (`extra="forbid"`), so validation fails. | `rows = {validation_slice: row_counts["validation"], realised: realised_rows, per_category: fit.per_category_n}`; other counts into `metrics`. |
| 2 | WARNING | ARCH-04 | PLAN-SPEC-02:554-571 | `adapters/xgb_pricer.save_artifact` typed on `ml.ClassicalModel` makes adapters import `ml`. | Primitives (`version, ubj, metadata`) or move the record into `domain/valuation.py`. |
| 3 | WARNING | ARCH-03 / A8.6 | PLAN-00:1158-1180; 01:698-699; 02:1009; 03:121-122 | Deps dataclasses in `graph/build.py`, which imports every node factory: import cycle; pattern not pinned. | Pin one pattern in A8.6 (e.g. deps/policies in a cycle-free `graph/deps.py` owned by P00). |
| 4 | WARNING | IDEM-01 / tests | PLAN-SPEC-01:881, 904-908, 931 | Segment runner reuses one `run_id`, so AC-5 and S01-AC-25 runs share a thread; dedup treats them as the same run. | Distinct timestamp (run id, thread) per run; assert they differ. |
| 5 | WARNING | TEST-01 | PLAN-SPEC-01:925-926; 02:247-248, 529-530 | Integration tests rely on helpers in `tests/unit/.../conftest.py`, unreachable from `tests/integration`. | Put helpers in the integration files or a path-loaded helper in an owned location. |
| 6 | WARNING | Wave ordering | PLAN-SPEC-02:1148-1151 | `test_ac06_wired_demo_values` runs `open_runtime(mode="demo")`, depending on P01/P03 wiring in flight. | Test `wire_valuation.provide` + `make_value` directly; move `open_runtime` to post-wave DoD. |
| 7 | WARNING | Wave ordering | 01:1033-1036; 02:1277-1280, 395; 03:718-720 | Wave-1 DoD runs whole-tree gates in a shared tree; `pg_db` applies half-written sibling migrations. | Scope per-phase gates to own tests + `tests/unit/foundation`; `pg_db_factory(only=[...])`; full-tree gate post-wave. |
| 8 | SUGG | ARCH-01 floats | PLAN-SPEC-02:199-200 | `classical_features` emits `math.nan` in domain. | Return `None`; map to NaN in `ml`/adapters. |
| 9 | SUGG | Test commands | PLAN-00:85-88, 97 | T1 selects `test_s00_ac8_env_file_ignored`, which needs T4. | Move it to T4. |
