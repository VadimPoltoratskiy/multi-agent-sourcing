# Skills

Project skills for **Hybrid Lexical + Semantic Contact Search**. Each lives in `.claude/skills/<name>/SKILL.md`
(optional companion files beside it). Agents preload them through the `skills:` frontmatter in
`.claude/agents/<role>.md`, which is authoritative if this table drifts. Skills marked "on demand" are read
with `Read` only when a phase touches that area.

## Catalog

| Skill | Purpose | Preloaded by | On demand |
|---|---|---|---|
| [python-architecture](python-architecture/SKILL.md) | Layer map, rule IDs ARCH-01..08, TEST-01, P1-LEX, ports-and-fakes policy, import-linter contracts, test naming and markers. | spec-creator, implementation-planner, implementer, plan-verifier, architecture-reviewer | — |
| [mongodb-atlas-search](mongodb-atlas-search/SKILL.md) | `$search` / `$vectorSearch` patterns, security filter as Atlas operators in `compound.filter`, index JSON, wait-until-queryable, mongot lag, atlas-local connection. | spec-creator, implementation-planner, implementer, architecture-reviewer | — |
| [langchain-openai-adapters](langchain-openai-adapters/SKILL.md) | `ChatOpenAI` dict-schema structured output, prompts with text as quoted data, `dimensions=`, timeouts and backoff, contract the fakes must match. | implementation-planner, implementer | spec-creator, architecture-reviewer (`adapters/openai_models.py`, `adapters/fake_models.py`, prompts) |
| [security](security/SKILL.md) | OWASP Top 10 for FastAPI + pymongo + LLMs: bearer auth, Mongo operator injection, prompt injection, SEC-P2 / SEC-P3 / SEC-UI, secrets. | spec-creator, implementation-planner, implementer, architecture-reviewer | — |
| [mermaid-diagram](mermaid-diagram/SKILL.md) | Mermaid syntax and patterns for specs, plans and READMEs. | spec-creator | implementation-planner, any agent writing docs |
| [engineering-insights](engineering-insights/SKILL.md) | Append dated learnings to `docs/INSIGHTS.md`, one section per area (foundation, synth, ingestion, store, query-api, ui, eval). | — | main session at S7 or via `/engineering-insights`; nudged by the Stop hook when the tree is dirty |

## Adding a skill

- `SKILL.md` with `name` and a trigger-style `description` in frontmatter; keep it short, move detail to companion files.
- Cite BLUEPRINT rule IDs instead of restating them; never contradict `docs/design/BLUEPRINT.md`.
- Add a row here and to the `skills:` frontmatter of the agents that need it.
