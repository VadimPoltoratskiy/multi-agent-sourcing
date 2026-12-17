# Agents

Subagent roles for the Spec-Driven-Development flow of **Relay multi-agent inventory sourcing**
(package `relay_sourcing`, CLI `relay`). Ground truth: `DESIGN.md` (repo root, what) and
`docs/BLUEPRINT.md` (binding how: layout, owners, rule IDs, phase DAG). Also binding:
`docs/constitution.md`, `docs/adr/`. Cited facts: `docs/research/`.

## Catalog

| Agent | Model | Role | Writes |
|---|---|---|---|
| `researcher` | `claude-sonnet-5-5` | Read-only lookup in the repo or on the web; cited report. | nothing |
| `spec-creator` | `claude-opus-5-5` | One DESIGN slice to a spec: EARS criteria (design `AC-N` + local `S0N-AC-K`), contracts, untrusted inputs, `[NEEDS CLARIFICATION]` with defaults. | `specs/SPEC-NN-<slug>.md` |
| `implementation-planner` | `claude-opus-5-5` | Spec to phased tasks bound to the BLUEPRINT DAG: owned paths, depends-on, AC-to-test mapping. | `plans/PLAN-00-foundation.md`, `plans/PLAN-SPEC-NN.md` |
| `implementer` | `claude-sonnet-5-5` | Executes one phase inside its owned paths; ruff, mypy, lint-imports, hermetic pytest; no new deps after P00. | code + tests in owned paths |
| `plan-verifier` | `claude-sonnet-5-5` | Adversarial delivery check per task/AC; scope creep via `git diff $BASE_SHA`. | `verifications/VERIFICATION-<id>.md` |
| `architecture-reviewer` | `claude-opus-5-5` | Read-only. Layer contracts ARCH-01..08, TEST-01, IDEM-01, fixed graph, resume, budgets. Plan and code modes. | nothing (orchestrator saves `verifications/ARCH-REVIEW-<id>.md`) |
| `security-reviewer` | `claude-opus-5-5` | Read-only. Lethal-trifecta split (SEC-Q1/Q2, INV-AC10), model output (SEC-Q3), Slack, SSRF, SQL, secrets, deps. Plan and code modes. | nothing (orchestrator saves `verifications/SEC-REVIEW-<id>.md`) |

`<id>`: `PLAN-00-foundation.md` -> `00`, `PLAN-SPEC-03.md` -> `SPEC-03`; BLUEPRINT review -> `BLUEPRINT`.
Plan-review reports add `-plan`. Re-runs overwrite; git keeps history.

## Flow

```mermaid
flowchart TD
  R["researcher x5<br/>docs/research/R-0N"] --> BP["main session:<br/>constitution, ADRs, BLUEPRINT"]
  BP --> BR["architecture + security review<br/>of BLUEPRINT (plan mode)"]
  BR --> SC["spec-creator x6<br/>specs/SPEC-NN-slug.md"]
  SC -->|"NEEDS CLARIFICATION batch, max 2 rounds"| U1{{"Gate 1: user answers"}}
  U1 --> SC
  SC --> IP["implementation-planner x7<br/>PLAN-00, PLAN-SPEC-01..06"]
  IP --> PR["coverage + disjointness check;<br/>architecture + security review, plan mode"]
  PR -->|"revise, max 2"| IP
  PR --> U2{{"Gate 2: user approves plans"}}
  U2 --> W["implementer wave per DAG<br/>parallel only if owned paths disjoint"]
  W --> PV["plan-verifier"]
  W --> AR["architecture-reviewer (code)"]
  W --> SR["security-reviewer (code)"]
  PV & AR & SR --> FB{"combined fix backlog"}
  FB -->|"items left, iter < 3, progress"| FX["owning phase implementer fixes"]
  FX --> PV & AR & SR
  FB -->|"cap-out or no progress"| STOP["stop, report blocking items"]
  FB -->|"empty"| CK["checkpoint commit + report"]
  CK -->|"next wave"| W
  CK -->|"all waves done"| IG["integration + e2e + eval gates"]
  IG --> IN["engineering-insights"]
```

Waves (BLUEPRINT §6): W0 `P00` -> W1 `P01`, `P02`, `P03`, `P05` -> W2 `P04` -> W3 `P06`.

## How roles are loaded

- **Interactive session:** `Agent` tool with `subagent_type: "<role>"`. Roles edited during a
  session keep their old registered description until restart, so in that case spawn
  `general-purpose` and start the prompt with "Read and follow `.claude/agents/<role>.md` exactly."
- The role file is the single source of truth either way.

## Ground rules shared by all roles

- Artifacts: `specs/`, `plans/`, `verifications/`, `docs/adr/ADR-0NN-<slug>.md`,
  `docs/constitution.md`, `docs/BLUEPRINT.md`, `docs/research/`, `docs/INSIGHTS.md`.
- Hermetic by default: `RELAY_MODEL_PROVIDER=fake`, `RELAY_SLACK_MODE=console`; unit tests have
  no sockets and never import `litellm` (TEST-01). `live` tests run only on user request.
- `.env` is never read or committed.
- Only the main session commits (checkpoint commits after a green wave). No agent pushes.
- Skills each role preloads: see `.claude/skills/README.md`.
