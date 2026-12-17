# Constitution: Relay sourcing

Source: `DESIGN.md` §1. These principles bind every spec, plan, review and line of code. A
narrower rule ID in `docs/BLUEPRINT.md` refines a principle; it never overrides it.

| # | Principle | Consequence | Enforced by |
|---|---|---|---|
| P1 | **Workflow over autonomy.** | The control flow is a fixed graph. Models work *inside* nodes (extract, normalise, value, critique); they never decide which step runs next. | ARCH-03, ARCH-08, topology snapshot test |
| P2 | **A human approves every action.** | No purchase order, supplier message or external call with side effects happens without a recorded buyer approval. | SEC-Q2, INV-AC10, AC-10 |
| P3 | **Untrusted content is quarantined.** | The node that reads scraped or supplier content has read-only tools, no private data and no outbound tools; its output is a validated schema, never free text passed onward. | SEC-Q1, SEC-Q3, SEC-NET |
| P4 | **Every action is idempotent.** | Actions are keyed by `offer_id`; a retry or a resumed run can never create a second PO or a second alert. | IDEM-01, AC-5, AC-11 |
| P5 | **Cost and steps are bounded.** | Each run has token, cost, step and time budgets; each source has a circuit breaker; there is a global kill switch. | AC-2, AC-13, budget guard |
| P6 | **Evidence with every recommendation.** | A buyer sees comparables, each model's estimate, the margin breakdown and the critic's notes, not just a number. | AC-7, AC-9 card contract |
| P7 | **Decisions become data.** | Approvals, rejections with reasons and realised resale prices feed evaluation and retraining. | AC-14, SPEC-06 |
| P8 | **No invented metrics.** | Outcomes are measured, not claimed. Eval sets, planted fixtures and metric definitions change only with user approval. | plan-verifier scope check, eval gate |
