# Skills

Project skills for **Relay multi-agent inventory sourcing** (package `relay_sourcing`, CLI
`relay`). Each lives in `.claude/skills/<name>/SKILL.md`. Agents preload them through the
`skills:` frontmatter in `.claude/agents/<role>.md`, which is authoritative if this table drifts.

## Catalog

| Skill | Purpose | Preloaded by | On demand |
|---|---|---|---|
| [python-architecture](python-architecture/SKILL.md) | Ring model, where code goes, ports and fakes, import-linter contracts ARCH-01..08 and SEC-Q2, TEST-01, IDEM-01, pytest markers. | spec-creator, implementation-planner, implementer, plan-verifier, architecture-reviewer, security-reviewer | — |
| [security](security/SKILL.md) | Lethal-trifecta invariant, SEC-Q1/Q2/Q3, Slack, SSRF, SQL, secrets, supply chain; `checklists.md`. | spec-creator, implementation-planner, implementer, security-reviewer | architecture-reviewer |
| [model-adapters](model-adapters/SKILL.md) | LiteLLM SDK adapters, structured output re-validation, usage and cost ledger, backoff, vLLM LoRA specialist, deterministic fakes. | implementation-planner, implementer | spec-creator, reviewers |
| [valuation-ml](valuation-ml/SKILL.md) | Synthetic sold history, pgvector comparables, XGBoost, NNLS stacker with versioning, spread, MAE CI and calibration. | implementation-planner, implementer | spec-creator |
| [mcp-builder](mcp-builder/SKILL.md) | **Vendored** from `anthropics/skills` @ `c82f95b` (trimmed): MCP tool design. Python examples are SDK v1; use `docs/research/R-02-mcp.md` for v2. | implementation-planner, implementer | — |
| [mermaid-diagram](mermaid-diagram/SKILL.md) | Mermaid syntax for specs, plans and READMEs. | spec-creator | any agent writing docs |
| [engineering-insights](engineering-insights/SKILL.md) | Append dated learnings to `docs/INSIGHTS.md` (foundation, scout, valuation, decision, approval, ops, learn). | — | main session at close or via `/engineering-insights` |

## Third-party skills: what was checked

- `anthropics/skills` → `mcp-builder`: read in full; trimmed to SKILL.md, LICENSE and the two
  references relevant to Python; no scripts kept.
- `langchain-ai/langchain-skills` @ `0bcf6ca`: **not installed.** The LangGraph-specific skills
  (`langgraph-fundamentals`, `langgraph-persistence`, `langgraph-human-in-the-loop`) are retired
  upstream and redirect to `langchain-build-agent`, which sets Deep Agents (model-driven tool
  loops) as the default architecture. That contradicts ADR-001 / P1, so the cited
  `docs/research/R-01-langgraph.md` is the LangGraph reference instead.

## Adding a skill

- `SKILL.md` with `name` and a trigger-style `description` in frontmatter; keep it short.
- Cite BLUEPRINT rule IDs instead of restating them; never contradict `docs/BLUEPRINT.md`.
- Third-party skills: pin a commit, read every file, keep only what is needed, note it here.
- Add a row here and to the `skills:` frontmatter of the agents that need it.
