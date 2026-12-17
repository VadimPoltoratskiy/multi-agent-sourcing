# ADR-002: LangGraph for orchestration
Status: accepted (DESIGN §4 ADR-2)

**Context.** We need typed state, fan-out, durable checkpoints and human-approval interrupts.
**Decision.** LangGraph (1.3.x, `docs/research/R-01-langgraph.md`) with `StateGraph`, `Send`, `interrupt()` / `Command(resume=...)` and the Postgres checkpointer with `durability="sync"`.
**Consequences.** Code before an `interrupt()` re-runs on resume and must be idempotent (IDEM-01). Paused interrupts never time out by themselves; expiry is an external sweeper (AC-12). The OpenAI Agents SDK (model-driven handoffs) and plain Python (hand-written checkpoints) were rejected.
