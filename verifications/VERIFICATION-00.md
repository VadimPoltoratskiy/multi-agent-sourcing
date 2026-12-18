# Verification: PLAN-00 Foundation (iteration 2)

**Date:** 2026-12-18   **Plan:** plans/PLAN-00-foundation.md   **Phase(s):** P00 (T1..T11)   **BASE_SHA:** 4fb0322

## Summary

| Status | Count |
|---|---|
| Implemented | 11 |
| Partial (tests fail or criterion incomplete) | 0 |
| Missing | 0 |
| No test for a claimed criterion | 0 |
| Not checkable | 1 (S00-AC-23 live: not run by instruction) |
| Orphaned changes | 0 |

Phase-wide: ruff check pass, ruff format --check pass (81 files), mypy src pass (49 files), lint-imports pass (14 kept, 0 broken), `make check` pass (418 passed, 20 deselected), `uv sync --locked` pass, full `uv run pytest -q` 445 passed (2 live deselected); `make check` 426 passed; integration (all 18) passed.

## Per-task status

### P00-T1: Toolchain, lock, skeleton, hermetic conftest
- **Status:** Implemented
- **Files:** pyproject.toml, uv.lock, .python-version, .gitignore (has `config/*.local.yaml`), docker-compose.yml (image pinned by digest), Makefile, .env.example, README.md, tests/conftest.py, test_toolchain/test_hermetic/test_lock_scan: exist
- **Tests:** `-k "s00_ac8_ or s00_ac11_ or s00_ac1_"`: 41 passed

### P00-T2: Domain contracts
- **Status:** Implemented
- **Files:** domain/models.py, ids.py, text.py, spec_examples/*.json, test_models/ids/text: exist
- **Tests:** `-k "s00_ac10 or s00_ac12 or s00_ac13"`: 145 passed; every named test collected

### P00-T3: Ports
- **Status:** Implemented
- **Tests:** `-k "s00_ac15_ or s00_ac17_"`: 46 passed

### P00-T4: Settings and config files
- **Status:** Implemented
- **Tests:** `-k "s00_ac16_ or s00_ac20_ or s00_ac8_env_file"`: 111 passed

### P00-T5: Fakes
- **Status:** Implemented
- **Tests:** `-k s00_ac17`: 37 passed

### P00-T6: LiteLLM adapter
- **Status:** Implemented (live S00-AC-23 Not checkable: `-m live` not run; test collected for anthropic and openai)
- **Tests:** `-k s00_ac18`: 11 passed

### P00-T7: Postgres pool, migrations, checkpointer, offer store
- **Status:** Implemented
- **Tests:** integration command (3 files): 12 passed; `-k s00_ac22` unit: 2 passed (plus postgres param in integration)

### P00-T8: State, graph, guard stub, node stubs
- **Status:** Implemented
- **Tests:** `-k "s00_ac2_ or s00_ac15_ or s00_ac21_"`: 49 passed; snapshot graph.mmd exists

### P00-T9: Composition root, CLI, demo, db, MCP spawning
- **Status:** Implemented (iteration 2: gap closed)
- **Criteria:**
  - S00-AC-9 `test_s00_ac9_spawn_takes_extra_only` now collected in test_child_env.py and passing; previously:  (WireContext.spawn builds env via child_env; a full env passed as `extra` refused): NO TEST by that name. Related coverage exists: `test_s00_ac9_spawn_loads_only_its_kind`, `test_s00_ac9_extra_env_outside_allow_list_refused` (child_env level, not WireContext.spawn).
  - all other named S00-AC-3/9/14/17/1 tests collected and passing.
- **Tests:** plan command: 62 passed

### P00-T10: Capability and crash-resume (ADR-014)
- **Status:** Implemented
- **Tests:** integration command: 5 passed (ac4, ac5 x3, ac6)

### P00-T11: Static gate
- **Status:** Implemented
- **Tests:** plan command (ruff, format, mypy, lint-imports, `-k s00_ac1_`) all pass; `make check` exit 0

## Orphaned changes
none. All 131 changed or untracked files are inside P00 owned paths (incl. stubs). Only tracked file modified: `.gitignore` (P00-owned). No change to docs/, specs/, plans/, .claude/.

## Verdict

**PASS** (S00-AC-23 live not run by instruction; listed as not checkable, non-blocking)

### Gaps
none
