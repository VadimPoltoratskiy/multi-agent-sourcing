# SEC-REVIEW-00 (code mode, P00) — 2026-12-18

Verdict: **ISSUES FOUND: 4 (0 CRITICAL, 1 WARNING, 3 SUGGESTION).** Checked: SEC-Q1/Q2/Q3/Q4,
LiteLLM adapter, settings and secrets per process, child_env, open_runtime tracing env, conftest,
SEC-SQL, SEC-SECRET, SEC-DEP pins (litellm 1.114.0, hashes, image digest), migration 001 grants
(integration test run). 178 unit + 7 integration tests passed; lint-imports 14 kept.

| # | Sev | Rule | Where | Finding | Recommendation |
|---|---|---|---|---|---|
| 1 | WARNING | SEC-SECRET (Q28 guard), P2 | bootstrap/demo.py:45-59; bootstrap/db.py:27-31, 36-37 | "Local-only" decided from `urlsplit(url).hostname`; libpq honours `?host=`/`?hostaddr=` and ambient `PGHOST`/`PGHOSTADDR`, so `demo --postgres` and `db provision-local` can reach a remote host. | Parse with `conninfo_to_dict`; require host/hostaddr in {127.0.0.1, localhost, ::1}; refuse multi-host and ambient `PGHOSTADDR` (and `PGHOST` when the URL has none); add `?host=`/`?hostaddr=` test cases. |
| 2 | SUGG | SEC-TRACE | bootstrap/common.py:128-138; adapters/litellm_models.py:39-47 | LiteLLM/httpx/openai loggers inherit DEBUG and log request bodies (feed text, comparables). | Pin those loggers to WARNING. |
| 3 | SUGG | SEC-SECRET | adapters/litellm_models.py:174-177, 208; bootstrap/common.py:913-919 | Unprefixed/unknown provider ids pass `api_key=None`, falling back to ambient env keys. | Fail closed when a configured model's provider has no key. |
| 4 | SUGG | SEC-Q4 | domain/text.py:9, 39 | Source-label regex `$` accepts a trailing newline. | `fullmatch`; add a `"feed:x\n"` test case. |

## Iteration 2 (after fix iteration 1)

Verdict: **PASS** after one follow-up. All four findings fixed with tests. The re-review's one
SUGGESTION (libpq service entries `?service=` / `PGSERVICE` / `PGSERVICEFILE` can redirect the
local-only guard) was applied by the orchestrator in `bootstrap/common.is_local_database_url` with
test cases in `test_s00_ac3_demo_postgres_decider_url_conninfo_tricks`.
