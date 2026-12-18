# Engineering insights

Dated, append-only learnings per area (newest first under each heading). Format:
`### YYYY-MM-DD: [PATTERN|MISTAKE|DECISION|CONTEXT] one-line summary` plus 1-3 sentences naming
the file, function, command or rule ID. See `.claude/skills/engineering-insights/SKILL.md`.

## foundation

### 2026-12-18: [MISTAKE] URL hostname is not where libpq connects
`urlsplit(url).hostname` was bypassed by `?host=`, `?hostaddr=`, `PGHOSTADDR` and libpq service entries. `bootstrap/common.is_local_database_url` parses with `psycopg.conninfo.conninfo_to_dict` and refuses those (SEC-REVIEW-00 #1).

### 2026-12-18: [CONTEXT] Interrupt behaviour on AsyncPostgresSaver (ADR-014 confirmed)
Resuming one interrupt id leaves siblings pending with unchanged ids; an unknown or consumed id resumes nothing; a failed sibling re-runs alone on `ainvoke(None)`; `learn` runs once after the last branch. Pending siblings re-run `post_approval_card` on every sibling resume, so count new cards, not calls (`test_foundation_capability.py`).

### 2026-12-18: [CONTEXT] Strict msgpack works for pydantic state
`JsonPlusSerializer(pickle_fallback=False, allowed_msgpack_modules=STATE_TYPES)` round-trips the A4 models; an unregistered model loads as a plain dict with a warning; a non-serialisable object raises `TypeError` at dump time (`adapters/postgres/checkpointer.py`).

### 2026-12-18: [PATTERN] Keep API keys out of exception chains
Raise the domain exception after leaving the `except` block; `from None` still leaves `__context__` set. `test_s00_ac18_api_key_never_leaks` asserts both `__cause__` and `__context__` are None (`adapters/litellm_models.py`).

### 2026-12-18: [CONTEXT] `encode_untrusted` sorts JSON keys
FakeChat heuristics read payload strings in the A11.1 order (`item_ref`, `title`, `text`, `page_text`) explicitly, never dict order (`domain/text.py`, `adapters/fakes.py`).

### 2026-12-18: [CONTEXT] Async fixtures and parametrised store tests
pytest-asyncio cannot `getfixturevalue` an async fixture from an async test; parametrised fake-or-Postgres tests use the sync factory fixture `postgres_database` in `tests/conftest.py`. TEST-01 forbids importing psycopg under `tests/unit`.

### 2026-12-18: [CONTEXT] MCP 2.3 stdio client and child env
`Client(StdioServerParameters(command, args, env, cwd))` works; the child also receives the SDK defaults (HOME, LOGNAME, PATH, SHELL, TERM, USER) and on macOS `LC_CTYPE`, `__CF_USER_TEXT_ENCODING`. `merged_child_env` in `bootstrap/common.py` is what S00-AC-9 asserts on.

### 2026-12-18: [CONTEXT] Local tooling quirks
`relay db migrate` needs `RELAY_ADMIN_DATABASE_URL` (the Makefile exports it for local use). The first pull of `pgvector/pgvector:1.0.0-pg17` takes ~10 min; `docker buildx imagetools inspect` hangs here, use the Docker Hub tags API for digests. The `.env*` Bash deny rules also block `cat .env.example`; use the Read tool.

### 2026-12-18: [CONTEXT] Stub-behaviour tests owned by later phases
`whole_tree` tests in `tests/unit/foundation/test_graph_stubs.py` (`test_s00_ac2_*`, e.g. `test_s00_ac2_stub_scout_drops_and_validates`) and `test_s00_ac3_*` exercise P00 stub bodies; the phase replacing a stub (P01, P03, P04, P05) updates or removes the matching test and deletes `P00_STUB`.

## scout

## valuation

## decision

## approval

## ops

## learn
