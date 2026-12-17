# Security Checklists: quick reference

Self-review lists for contact_search. The architecture-reviewer uses the same lists and cites
SEC-P2 / SEC-P3 / SEC-UI.

---

## Before every commit touching `src/` or `tests/`

- [ ] No secrets in code, fixtures or reports; no `.env` staged (`git ls-files | grep -E '(^|/)\.env$'` is empty)
- [ ] No request, warehouse or LLM dict passed into a Mongo filter, projection or stage
- [ ] Every `SearchStore` call passes the caller's `SecurityScope` (SEC-P2)
- [ ] LLM output is consumed only via a `domain` `validate_*` function (SEC-P3)
- [ ] Static UI uses `textContent` only (SEC-UI grep is empty)
- [ ] Error responses are generic; details only in server logs
- [ ] No `eval`/`exec`/`pickle`/`shell=True`/`yaml.load` on input
- [ ] Logs carry no API key, bearer token, prompt with warehouse text, or full PII row
- [ ] Hermetic tests pass with sockets disabled and `OPENAI_API_KEY` unset

---

## New or changed API route (`api/routes.py`)

### Authentication and authorization
- [ ] Route depends on the auth dependency (only `GET /`, static, `/healthz` are public)
- [ ] Missing/unknown token raises 401; no default `AuthContext`
- [ ] `SecurityScope` built from `AuthContext` via `domain/security.py`, nowhere else
- [ ] Path ids (`search_id`) checked against the caller's `user_id`/`tenant_id`
- [ ] Out-of-scope and missing resources both return the same 404

### Input
- [ ] Request model in `api/schemas.py` with `extra="forbid"` and strict types
- [ ] Query text capped at `HCS_QUERY_MAX_LEN`; `chunk_ids` list capped (3)
- [ ] No client-sent passage text, scores or tenant/agent fields accepted

### Output
- [ ] Explicit response model; no `tenant_id`, `agent_ids`, `embedding`, `links`, raw documents
- [ ] Exceptions mapped to generic messages; degraded responses flagged, not 500s

---

## New or changed retriever / pipeline (`adapters/mongo/`)

- [ ] Builder is a pure function in `pipelines.py` with a hermetic unit test
- [ ] Scope inside the index stage: `$search` `compound.filter` (`equals`/`in` on token fields), `$vectorSearch` `filter.$and`
- [ ] No `$match` after `$search`/`$vectorSearch` used as the security filter
- [ ] Field paths are constants; only validated values come from parsed input
- [ ] No `$where`, `$function`, `$accumulator`, or `$expr`/`$regex` from input
- [ ] `limit`, `numCandidates`, `$in` sizes bounded by constants
- [ ] Hydration (contacts, chunks, evidence, explain, possible new leads) also takes the scope
- [ ] Integration test covers tenant B and a restricted agent (`test_ac03_*`)

---

## New or changed LLM call (`adapters/openai_models.py`, `domain/filters.py`, `domain/extraction.py`)

- [ ] Fixed instructions; untrusted text JSON-encoded inside labelled delimiters
- [ ] `with_structured_output(<json-schema dict>, method="function_calling")`; adapter returns a raw dict
- [ ] Schema is closed: enums for type/intent, bounded arrays, no free-form filter object
- [ ] `validate_*` drops unknown fields and invalid values one by one and logs each drop (AC-4)
- [ ] Parsed `tenant_id` / `agent_ids` / index or field names are dropped, never used
- [ ] Location re-geocoded server-side; dates clamped
- [ ] Explanation citations are a subset of the provided `chunk_ids`
- [ ] Timeout and error fall back to lexical with `degraded=true` and the same scope (AC-9)
- [ ] Scripted-fake tests: injected fields, bad enum, malformed JSON, exception, delay

---

## Static UI change (`api/static/`)

- [ ] Text written with `textContent` / `createTextNode` only
- [ ] No inline handlers, inline `<script>` or `javascript:` URLs in `index.html`
- [ ] No data in `href`, `src` or `style`
- [ ] Token kept in memory or `sessionStorage`, never in the URL
- [ ] CSP and `nosniff` headers still served
- [ ] `tests/unit/api/test_static.py` passes

---

## Dependency change (P00 only)

- [ ] Needed? stdlib or an existing dependency cannot do it
- [ ] Exact name checked (no typosquat), maintained, permissive licence
- [ ] Does not download at runtime (the reason tiktoken is excluded) or open network at import
- [ ] Pinned in `pyproject.toml`; `uv lock` run; `uv.lock` committed with it
- [ ] Optional: `uvx pip-audit` clean

---

## Local run (`docker compose up`, `hcs serve`)

- [ ] atlas-local published on `127.0.0.1` only, image tag pinned
- [ ] `hcs serve` bound to `127.0.0.1`
- [ ] `.env` created from `.env.example` by the user, never by an agent
- [ ] Live OpenAI runs use `HCS_DB=hcs_openai` and never gate a check

---

## If a vulnerability is found

- [ ] Record it in the relevant `verifications/ARCH-REVIEW-<id>.md` as CRITICAL (confidence HIGH) with file, line, exploit, fix
- [ ] If a key was exposed: tell the user to rotate it; never paste it anywhere
- [ ] Add a failing test that reproduces it before fixing (`test_ac03_*` for scope leaks)
- [ ] Grep for the same pattern elsewhere (`python-architecture` grep recipes)
- [ ] Capture the lesson in `docs/INSIGHTS.md` via `/engineering-insights`
