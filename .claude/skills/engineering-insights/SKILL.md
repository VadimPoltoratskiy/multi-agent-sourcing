---
name: engineering-insights
description: "Captures session learnings into docs/INSIGHTS.md (one file, one section per area: foundation, synth, ingestion, store, query-api, ui, eval) so later sessions start smarter. Use at the end of a non-trivial coding session, when the Stop hook suggests it (dirty working tree), at stage S7 close, or when the user runs /engineering-insights. Extracts patterns, mistakes, decisions and project-specific context and appends dated entries. Skip trivial edits with no discoveries."
allowed-tools: Read, Edit, Write, Bash, Grep, Glob
---

# Engineering Insights: session capture

Appends what this session learned to **`docs/INSIGHTS.md`**, the only insights file. Read the
area section before working in that area.

## Who writes it

- The **main session** (or the S7 close step) writes `docs/INSIGHTS.md`.
- Workflow subagents (implementer, plan-verifier, architecture-reviewer, researcher) **do not
  edit it**: no phase owns it, and parallel edits collide. They list candidate insights under an
  insights heading in their handback report (the implementer's `Notes for docs/INSIGHTS.md`);
  the main session applies this skill to them.

## Areas: map changed paths to a section

| Section | Paths |
|---|---|
| `## foundation` | `pyproject.toml`, `uv.lock`, `docker-compose.yml`, `Makefile`, `cli.py`, `config.py`, `ports.py`, `domain/{models,contracts,vocab,geohash,normalize}`, `adapters/{openai_models,fake_models,gazetteer}`, `adapters/mongo/client`, `bootstrap/common`, `tests/conftest.py`, `.claude/` |
| `## synth` | `synth/**`, `bootstrap/synth`, `tests/unit/synth` |
| `## ingestion` | `domain/{hashing,rules,extraction,entity_resolution}`, `ingestion/**`, `bootstrap/ingest`, `tests/fakes/ingest`, ingestion tests |
| `## store` | `adapters/mongo/**` (except `client`), `indexes/*.json`, `bootstrap/indexes`, Atlas/mongot behaviour, integration fixtures |
| `## query-api` | `domain/{filters,router,security,fusion,relaxation}`, `query/**`, `api/{app,auth,schemas,routes}`, `bootstrap/api`, `tests/fakes/search` |
| `## ui` | `api/static/**`, `tests/unit/api/test_static.py` |
| `## eval` | `domain/metrics`, `src/contact_search/eval/**`, `eval/golden_hand.jsonl`, `bootstrap/eval`, eval reports |

An entry that spans areas goes in the area where a future reader would look first. Never add a
new section or file.

## Workflow

```
- [ ] 1. List changed paths and map them to areas
- [ ] 2. Extract candidate learnings (four categories)
- [ ] 3. Quality-check each candidate; drop the weak ones
- [ ] 4. Read the target sections of docs/INSIGHTS.md and check for duplicates
- [ ] 5. Insert entries with Edit (append-only)
- [ ] 6. Final check
```

### 1. Changed paths

```bash
git status --short
git diff --name-only HEAD 2>/dev/null
```

Also include candidate insights from subagent handback reports of this session.

### 2. Categories

| Tag | What | Example (format illustration) |
|---|---|---|
| `PATTERN` | A technique that worked and will recur | "`wait_until_searchable(coll, n)` in integration fixtures removed the flaky first query after `bulk_write`; never `sleep`." |
| `MISTAKE` | An error made, its root cause and the fix | "Hermetic async tests errored under pytest-socket until `--allow-unix-socket` was added: the event loop's self-pipe is a unix socketpair." |
| `DECISION` | A small choice and why (big ones go to an ADR) | "`validate_parsed_query` drops `beds` outside 0-12 instead of clamping, so AC-4 logs the drop." |
| `CONTEXT` | A non-obvious quirk or wiring fact | "atlas-local returns `queryable: false` for several seconds after `create_search_index`; `hcs indexes apply --wait` polls `list_search_indexes`." |

### 3. Quality bar

| Reject (vague) | Keep (specific) |
|---|---|
| "Be careful with async Mongo" | "`AsyncMongoClient` must be closed in `bootstrap/ingest.py:main` or `hcs ingest` hangs on exit" |
| "Vector search can be flaky" | "`$vectorSearch` returned 0 hits right after seeding; `wait_until_searchable` on `contact_chunks` fixed `test_ac05_*`" |
| "Watch the LLM output" | "The scripted fake's extra `tenant_id` field reached `ParsedQuery` because `FIELD_RULES` used `.get` with a default; fixed in `domain/filters.py`" |

Reject an entry if it:
- could apply to any Python project, or lacks a file, function, command or rule ID;
- restates `CLAUDE.md`, a skill, an ADR, a SPEC/PLAN or `docs/design/*`;
- is an architectural decision: write or propose an ADR (`docs/adr/ADR-0NN-<slug>.md`) instead
  and, at most, add a one-line `DECISION` entry pointing to it;
- contains secrets, tokens from `data/users.json`, `.env` contents, API keys or real PII.

### 4. Read before writing

```bash
sed -n '/^## <area>$/,/^## /p' docs/INSIGHTS.md
```

If an existing entry already covers the point, skip it. If an existing entry is wrong, add a
new dated entry that corrects it and names the old entry's date and summary.

### 5. Insert (append-only)

- **Never use Write on `docs/INSIGHTS.md`** and never rewrite or delete an entry.
- Use **Edit** to insert the entry directly below the area heading (`## <area>`), newest first.
- Format (must match the file header):

```
### YYYY-MM-DD: [PATTERN|MISTAKE|DECISION|CONTEXT] one-line summary
One to three sentences. Name the file, function, command or rule ID.
```

Example:

```
### 2026-12-02: [MISTAKE] $match after $search hid restricted-agent results
`adapters/mongo/pipelines.py:lexical_stage` filtered scope after `$limit`, so a restricted agent got
fewer than 10 hits. Moved scope into `compound.filter` (SEC-P2); `test_ac03_lexical_restricted_agent` covers it.
```

If `docs/INSIGHTS.md` is missing (it should not be), stop and report it rather than recreating it.

### 6. Final check

- [ ] Every entry is in the right area section and uses the exact heading format
- [ ] Every entry names a file, function, command or rule ID
- [ ] No duplicates of existing entries, `CLAUDE.md`, skills or ADRs
- [ ] Each body is 1-3 sentences; no secrets or PII
- [ ] `git diff docs/INSIGHTS.md` shows only added lines

## Cadence

| Session | Action |
|---|---|
| Non-trivial session with discoveries | Run |
| Stop hook nudge (dirty tree) | Run, or skip if nothing was learned |
| S7 close | Run over all handback `Insights` from the workflow |
| Non-obvious root cause | Always add a `MISTAKE` |
| Trivial edit, no surprises | Skip |

## Maintenance

When an area passes about 15 entries, propose (do not perform) a consolidation to the user:
promote stable rules to `CLAUDE.md` or the relevant skill, and mark superseded entries with a new
dated correction entry. History is never deleted without the user's approval.
