# ADR-009: LiteLLM SDK as the only model gateway, behind ports with fakes
Status: accepted (vLLM part superseded by ADR-015)

**Decision.** All chat, embedding and specialist calls go through ports (`ChatModel`, `Embedder`, `PriceSpecialist`). The real adapters use the LiteLLM **SDK** (never the proxy), pinned to a version >= 1.83 (1.82.7/1.82.8 were malicious), `telemetry=False`, local cost map, `num_retries=0` with our own backoff. The vLLM LoRA specialist is called as `hosted_vllm/<adapter>` with `api_base`. Usage and cost of every call are written to our own ledger, which is the budget's source of truth. Default provider is `fake` (deterministic).
**Consequences.** `litellm` is imported only inside adapter modules (lazily), never in unit tests (TEST-01). Structured output is always re-validated locally (SEC-Q3).
