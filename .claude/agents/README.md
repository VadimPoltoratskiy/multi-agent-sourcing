# Agents

Subagent roles for the Spec-Driven-Development flow of **Hybrid Lexical + Semantic Contact Search**
(package `contact_search`, CLI `hcs`). Ground truth: `docs/design/DESIGN.md` (what) and
`docs/design/BLUEPRINT.md` (binding how: layout, rule IDs, phase DAG, stages S1-S7, Appendix A).

## Catalog

| Agent | Model | Role | Writes |
|---|---|---|---|
| `spec-creator` | `claude-opus-5-5` | Turns one DESIGN slice into a spec: EARS criteria (design `AC-N` + local `S0N-AC-K`), contracts, untrusted inputs, `[NEEDS CLARIFICATION]` for real ambiguity. | `specs/SPEC-NN-<slug>.md` |
| `implementation-planner` | `claude-opus-5-5` | Turns a spec into phased tasks bound to the BLUEPRINT DAG: owned paths, depends-on, AC-to-test mapping (`test_acNN_*`, `test_s0N_acK_*`). | `plans/PLAN-00-foundation.md`, `plans/PLAN-SPEC-NN.md` |
| `implementer` | `claude-sonnet-5-5` | Executes one phase inside its owned paths; runs ruff, mypy, lint-imports, hermetic pytest; no new deps, no network. | code + tests in owned paths |
| `plan-verifier` | `claude-sonnet-5-5` | Adversarial delivery check per task/AC: `pytest --collect-only -k acNN`, test runs, scope creep via `git diff $BASE_SHA` + untracked files. | `verifications/VERIFICATION-<id>.md` |
| `architecture-reviewer` | `claude-opus-5-5` | Read-only. Runs `lint-imports` first, cites ARCH-01..08, TEST-01, SEC-P2, SEC-P3, SEC-UI, P1-LEX. Owns security review. Two modes: plan review and code review. | nothing (orchestrator saves `verifications/ARCH-REVIEW-<id>.md`) |
| `researcher` | `claude-sonnet-5-5` | Read-only lookup in the repo or on the web (Atlas, pymongo, LangChain, OpenAI docs); cited report. | nothing |

`<id>` is the plan id from its filename: `PLAN-00-foundation.md` -> `00`, `PLAN-SPEC-03.md` -> `SPEC-03`.
Plan-review reports use `ARCH-REVIEW-<id>-plan.md`. Re-runs overwrite; git keeps history.

## Flow

```mermaid
flowchart TD
  D["DESIGN.md + BLUEPRINT.md"] --> SC["spec-creator x6<br/>specs/SPEC-NN-slug.md"]
  SC -->|"NEEDS CLARIFICATION batch, max 2 rounds"| U1{{"user answers"}}
  U1 --> SC
  SC --> IP["implementation-planner x7<br/>plans/PLAN-00, PLAN-SPEC-NN"]
  IP --> PR["plan review:<br/>coverage + disjointness check,<br/>architecture-reviewer plan mode"]
  PR -->|"revise, max 2"| IP
  PR -->|"user approves"| W["implementer wave per DAG<br/>parallel only if owned paths disjoint"]
  W --> PV["plan-verifier<br/>VERIFICATION-id.md"]
  W --> AR["architecture-reviewer code mode<br/>ARCH-REVIEW-id.md"]
  PV --> FB{"combined fix backlog<br/>Missing/Partial + CRITICAL/WARNING"}
  AR --> FB
  FB -->|"items left, iter < 3, progress"| FX["owning phase implementer fixes"]
  FX --> PV
  FX --> AR
  FB -->|"cap-out or no progress"| STOP["stop, report blocking items"]
  FB -->|"empty"| CK["checkpoint commit (main session)"]
  CK -->|"next wave"| W
  CK -->|"all waves done"| IG["integration gate<br/>pytest -m integration, max 2 fixes"]
  IG --> EG["e2e + eval gate<br/>E2E-REPORT.md, EVAL-REPORT.md, max 2"]
  EG --> IN["engineering-insights<br/>docs/INSIGHTS.md"]
```

Waves (BLUEPRINT phase DAG): W0 `P00` -> W1 `P01`, `P02a`, `P03`, `P04a` -> W2 `P02b`, `P04b`, `P06` -> W3 `P05`.
`P03` also waits for the P00 Atlas capability test.

## Stages S1-S7 -> agents

| Stage | Agents | Gate / cap |
|---|---|---|
| S1 specs | 6x `spec-creator` in parallel, `NN` pre-assigned | Clarifications batched into one question set for the user; max 2 rounds. |
| S2 plans | 7x `implementation-planner` (PLAN-00 + 6), given the DAG and owned-path table; then `architecture-reviewer` plan mode | Mechanical check: every AC and `S0N-AC` covered, owned paths disjoint within a wave. User approval. Max 2 revisions. |
| S3 wave 0 | `implementer`(P00), then `plan-verifier` + `architecture-reviewer` in parallel | Fix loop max 3. Capability test fails -> stop and revisit ADR-008. |
| S4 waves 1-3 | Parallel `implementer`s per wave, then verifier + reviewer per plan | One combined backlog per plan, max 3 iterations, stop on no progress. Checkpoint commit after each green wave. |
| S5 integration | `implementer`(s) owning the failing paths | `uv run pytest -m integration` all green; max 2 fix iterations. |
| S6 e2e + eval | Stage script; `implementer` for fixes | Eval gate must pass. Golden set, planted cases and metric definitions change only with user approval (P7). Max 2 iterations. |
| S7 close | main session with `engineering-insights` | Entries in `docs/INSIGHTS.md` (sections: foundation, synth, ingestion, store, query-api, ui, eval); summary + UI walk-through checklist. |

`researcher` is called ad hoc by `spec-creator` or `implementation-planner` for factual sub-questions.
Outside the Workflow, `/implement <plan>` (`.claude/commands/implement.md`) runs S3/S4 for one plan.

## How roles are loaded

- **Interactive session:** `Agent` tool with `subagent_type: "<role>"`; frontmatter sets model, tools and preloaded skills.
- **Workflow scripts:** agents run as `general-purpose` and are told to *read and follow `.claude/agents/<role>.md`*,
  so edits to a role apply without restarting the session. The role file is the single source of truth either way.

## Ground rules shared by all roles

- Artifacts: `specs/`, `plans/`, `verifications/`, `docs/adr/ADR-0NN-<slug>.md`, `docs/constitution.md`, `docs/INSIGHTS.md`.
- Hermetic by default: `HCS_MODEL_PROVIDER=fake`; unit tests have no sockets and never import `openai` (TEST-01).
- Only the main session commits (checkpoint commits after a green wave). No agent pushes. Every commit passes the git pre-commit hook (`.githooks/pre-commit`, enabled by `make hooks` once per clone); never `--no-verify`.
- Skills each role preloads: see `.claude/skills/README.md`.
