# ADR-008: pgvector in the same Postgres for comparables
Status: proposed

**Context.** Comparables need vector search over 100k-1M sold items, filtered by category and sale date.
**Decision.** pgvector (image `pgvector/pgvector:1.0.0-pg17`), HNSW index with `vector_cosine_ops`, embeddings at 1536 dims (`text-embedding-3-small`; the fake embedder uses the same width). No separate vector database.
**Consequences.** One store, one backup, transactional writes; the checkpointer needs no extension and shares the image. Over 2000 dims would need `halfvec`.
