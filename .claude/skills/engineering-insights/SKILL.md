---
name: engineering-insights
description: "Captures session learnings into docs/INSIGHTS.md (one file, one section per area: foundation, scout, valuation, decision, approval, ops, learn) so later sessions start smarter. Use at the end of a non-trivial coding session, when the Stop hook suggests it (dirty working tree), at stage S7 close, or when the user runs /engineering-insights. Extracts patterns, mistakes, decisions and project-specific context and appends dated entries. Skip trivial edits with no discoveries."
allowed-tools: Read, Edit, Write, Bash, Grep, Glob
---

# Engineering Insights: session capture

Appends what this session learned to **`docs/INSIGHTS.md`**, the only insights file. Read the
area section before working in that area.

## Who writes it

- The **main session** (or the S7 close step) writes `docs/INSIGHTS.md`.
- Workflow subagents (implementer, plan-verifier, architecture-reviewer, security-reviewer, researcher) **do not
  edit it**: no phase owns it, and parallel edits collide. They list candidate insights under an
  insights heading in their handback report (the implementer's `Notes for docs/INSIGHTS.md`);
  the main session applies this skill to them.

## Areas: map changed paths to a section

| Section | Paths |
|---|---|
| `## foundation` | `pyproject.toml`, `uv.lock`, `docker-compose.yml`, `Makefile`, `migrations/` (P00 files), `cli.py`, `config.py`, `ports.py`, `config/{sources,categories}.yaml`, `domain/{models,ids,text}`, `graph/{state,build}`, `adapters/{litellm_models,fakes,postgres/**}`, `bootstrap/common`, `tests/conftest.py`, `.claude/` |
| `## scout` | `graph/nodes/{trigger,scout,dedup,normalise}`, `mcp_servers/feeds`, `adapters/feeds*`, `fixtures/feeds/**`, scout tests |
| `## valuation` | `graph/nodes/value`, `mcp_servers/valuation`, `adapters/{vllm_specialist,pgvector_comparables,xgb_pricer}`, `ml/{synth_sold_history,train_xgb,fit_stacker}`, valuation tests |
| `## decision` | `domain/{margin,risk,rank}`, `graph/nodes/{margin_risk,critic,rank}`, decision tests |
| `## approval` | `graph/nodes/{approval,act}`, `mcp_servers/ops`, `adapters/slack*`, `bootstrap/slack`, approval tests, Slack behaviour |
| `## ops` | budgets guard, breakers, kill switch, `adapters/tracing`, `bootstrap/run`, scheduling, observability |
| `## learn` | `graph/nodes/learn`, `domain/metrics`, `ml/{refit,eval}`, `eval/**`, `bootstrap/eval`, eval reports |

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
| `PATTERN` | A technique that worked and will recur | "Posting the Slack card before `interrupt()` re-ran on resume; keying `post_approval_card` by `offer_id` (upsert) in `graph/nodes/approval.py` fixed the duplicate card." |
| `MISTAKE` | An error made, its root cause and the fix | "Hermetic async tests errored under pytest-socket until `--allow-unix-socket` was added: the event loop's self-pipe is a unix socketpair." |
| `DECISION` | A small choice and why (big ones go to an ADR) | "The scout drops offers whose price is below 0.01 instead of clamping, so AC-3 logs the drop." |
| `CONTEXT` | A non-obvious quirk or wiring fact | "`AsyncPostgresSaver` needs a pool with `autocommit=True` and `prepare_threshold=0`; without it `setup()` hangs in `adapters/postgres/checkpointer.py`." |

### 3. Quality bar

| Reject (vague) | Keep (specific) |
|---|---|
| "Be careful with async Postgres" | "The psycopg pool must be closed in `bootstrap/run.py:main` or `relay run` hangs on exit" |
| "Resume can be tricky" | "Resuming with a bare value failed with two pending interrupts; `Command(resume={interrupt_id: decision})` fixed `test_ac11_*`" |
| "Watch the LLM output" | "The fake critic's extra `approve` field was accepted because `CriticVerdict` lacked `extra='forbid'`; fixed in `domain/models.py`" |

Reject an entry if it:
- could apply to any Python project, or lacks a file, function, command or rule ID;
- restates `CLAUDE.md`, a skill, an ADR, a SPEC/PLAN or `DESIGN.md`, `docs/BLUEPRINT.md`;
- is an architectural decision: write or propose an ADR (`docs/adr/ADR-0NN-<slug>.md`) instead
  and, at most, add a one-line `DECISION` entry pointing to it;
- contains secrets, Slack tokens, `.env` contents, API keys or real PII.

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
### 2026-12-20: [MISTAKE] Second draft PO after a Slack double click
`adapters/postgres/po.py:create_draft_po` inserted without a unique key, so two concurrent resumes made
two rows. Added `UNIQUE (offer_id)` and `ON CONFLICT DO NOTHING` (IDEM-01); `test_ac11_double_click_one_po` covers it.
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
