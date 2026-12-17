---
name: implement
description: Execute one existing plan (plans/PLAN-*.md) — implementer waves by Depends-on, then plan-verifier, architecture-reviewer and security-reviewer in parallel, then one combined fix backlog loop (max 3). Never commits or pushes.
argument-hint: "<path-to-PLAN.md> [mode:multi|single] [extra free text]"
allowed-tools:
  - Read
  - Write
  - Bash
  - Agent
  - AskUserQuestion
  - TodoWrite
---
<objective>
Take one approved plan (`plans/PLAN-00-foundation.md` or `plans/PLAN-SPEC-NN.md`) through
implementation and the quality gate, loop fixes back to the owning implementer, then summarize.
Specs and plans are NOT created here (`spec-creator`, `implementation-planner`). The plan, together
with `docs/BLUEPRINT.md` (phase DAG, owned paths, rule IDs), is ground truth.
</objective>

<context>
Arguments (`$ARGUMENTS`):
1. Required, first token: plan path. Missing or not a file -> ask with `AskUserQuestion`; never guess.
2. Optional `mode:multi` (default) or `mode:single`. Active only if the literal token is present.
   - `multi`: phases of one wave run in parallel, but only if their owned paths are disjoint.
   - `single`: one implementer per phase, strictly sequential in topological order.
3. Optional free text (everything else): passed verbatim to every implementer spawn.

Plan id `<id>`: from the filename, `PLAN-00-foundation.md` -> `00`, `PLAN-SPEC-03.md` -> `SPEC-03`.

Spawning a role: `Agent` with `subagent_type: "<role>"`. If the role is not registered in this
session, use `general-purpose` and start the prompt with
"Read and follow `.claude/agents/<role>.md` exactly."

Caps: fix loop max 3 iterations; stop early on no progress. Never `git commit`, never `git push`.
The only files this command writes are `verifications/ARCH-REVIEW-<id>.md` and
`verifications/SEC-REVIEW-<id>.md`.
</context>

<process>
Step 1 — Load the plan
  - Read the plan in full. Extract per phase: phase id (e.g. `P02`), its `Owned paths:` line,
    `Depends-on phases:`, and tasks `<phase>-T<n>` with their Owned paths, Depends-on,
    Acceptance (AC / S0N-AC ids) and Test command. Missing owned paths or Depends-on -> stop and ask.
  - Dependencies on phases outside this plan are assumed delivered; if their owned paths do not
    exist yet, stop and report.
  - `BASE_SHA=$(git rev-parse HEAD)`. No repo or no commit -> stop and ask (the diff base is required).
  - Build waves by topological order of Depends-on. Inside a wave, any overlap between owned
    paths splits the wave (run the overlapping phases one after another).
  - `TodoWrite`: one item per phase, plus gate and fix iterations.

Step 2 — Implementer waves
  For each wave, spawn one `implementer` per phase (parallel in `multi`, sequential in `single`).
  Each prompt contains:
  - plan path and phase id;
  - the phase's owned paths, and the owned paths of every other phase running concurrently
    (must not be touched);
  - the extra free text, verbatim.
  Wait for the whole wave to return before starting the next. An implementer that reports
  BLOCKED (plan ambiguity, path outside ownership, new dependency needed) -> stop and ask the user.

Step 3 — Gate: verifier and both reviewers IN PARALLEL (one message, three `Agent` calls)
  - `plan-verifier`: plan path, phase id(s), `BASE_SHA`, the union of owned paths of every phase
    run since `BASE_SHA`, output `verifications/VERIFICATION-<id>.md`. It writes that file and
    returns the verdict (PASS | GAPS FOUND), per-task status for tasks `<phase>-T<n>`
    (Implemented / Partial / Missing / No test) and its Gaps table, including orphaned changes.
  - `architecture-reviewer` (code mode): plan path, `BASE_SHA`; scope = `git diff $BASE_SHA`
    plus `git ls-files --others --exclude-standard`. It is read-only and returns its report as
    text. The orchestrator saves that text verbatim to `verifications/ARCH-REVIEW-<id>.md`.
  - `security-reviewer` (code mode): plan path, `BASE_SHA`; same scope. Read-only; the
    orchestrator saves its text verbatim to `verifications/SEC-REVIEW-<id>.md`.

Step 4 — Combined fix backlog (max 3 iterations)
  - Backlog = every row of the verifier's Gaps table (Missing, Partial, No test, orphaned change)
    + CRITICAL and WARNING findings from both reviewers.
    SUGGESTION findings are listed in the summary only.
  - Route each item to the phase whose owned paths contain the file (verifier items: the phase
    owning the task). An item no phase owns is blocking: report it, do not assign it.
  - Re-spawn `implementer` for each affected phase (same parallelism rules as Step 2) with plan
    path, phase id, owned paths, concurrent phases' owned paths, extra free text, and its backlog
    items (file:line, rule ID or AC id, evidence, recommendation). Then re-run Step 3. That is one
    iteration.
  - Stop when the backlog is empty (PASS). Stop early when an iteration does not shrink the
    backlog (no progress). After 3 iterations with items left: stop, do not declare the plan done,
    and report every open item as blocking.

Step 5 — Summary
  Report: plan id, `BASE_SHA`, waves and phases run, mode, iterations used; final verifier verdict
  and both reviewer verdicts with report paths; open blocking items (cap-out, no progress, unowned);
  SUGGESTION findings. State that nothing was committed: the working tree is left for review, and
  the checkpoint commit (after a green wave) is the main session's call.
</process>
