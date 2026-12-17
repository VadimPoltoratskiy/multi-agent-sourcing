# ADR-005: Postgres for memory and checkpoints
Status: accepted (DESIGN §4 ADR-5)

**Decision.** One Postgres (with pgvector, ADR-008) holds offers, valuations, decisions, the approval log, draft POs, ops state and LangGraph checkpoints. psycopg 3 async with `psycopg_pool`; the checkpointer gets its own pool (`autocommit=True`, `row_factory=dict_row`, `prepare_threshold=0`). Schema changes are plain SQL migrations (ADR-013).
**Consequences.** Idempotent upserts (`ON CONFLICT (offer_id)`), durable interrupts and audits come from one store.
