---
name: model-adapters
description: "Model ports, LiteLLM and vLLM adapters, embeddings and their deterministic fakes for relay_sourcing. Use when writing or reviewing ChatModel / Embedder / PriceSpecialist ports, litellm acompletion / aembedding calls, structured output with pydantic, prompts that carry feed or offer text, timeouts and 429 backoff, usage and cost accounting for budgets, the vLLM LoRA specialist, or the fakes (FakeChat, HashingEmbedder, FakeSpecialist) used by every unit test."
---

# Model adapters (LiteLLM, vLLM, fakes)

Sources: `docs/research/R-03-litellm-vllm.md`, ADR-009, BLUEPRINT §4 and §7. If they disagree
with this skill, BLUEPRINT wins.

## Rules

- **Ports only.** Graph nodes and `ml` see `ChatModel`, `Embedder`, `PriceSpecialist`. Only
  `adapters/litellm_models.py`, `adapters/vllm_specialist.py` import `litellm`, and lazily
  (inside functions or a cached loader), so unit tests never import it (TEST-01).
- **SDK, not proxy.** Never run or depend on the LiteLLM proxy. At adapter init:
  `litellm.telemetry = False`; env `LITELLM_LOCAL_MODEL_COST_MAP=True`; `num_retries=0`.
- **Version.** P00 pins `litellm==1.114.0` with hashes (never 1.82.7/1.82.8; a test scans `uv.lock`).
- **Keys.** Pass `api_key=` per call from the process's settings (`SecretStr`); never rely on
  ambient provider env vars.
- **Structured output.** Call `acompletion(model=..., messages=..., response_format=<PydanticModel>,
  max_tokens=..., timeout=...)`, then **always** `Schema.model_validate_json(content)` locally.
  Providers do not enforce numeric constraints (Anthropic ignores `gt=0`), so domain ranges are
  re-checked. On failure: one retry with the same inputs plus a short neutral note naming the
  failed field (never the raw invalid output as instructions); then drop with a logged reason.
- **Schemas.** `extra="forbid"`, `max_length` on strings, numeric bounds, enums as `Literal`.
  Prices arrive as strings or numbers and become `Decimal` only after range checks.
- **Prompts with untrusted text.** Use the `domain/text.py` helpers (SEC-Q4): sanitise, cap,
  JSON-encode with `<`, `>`, `&` escaped, wrap in `<untrusted_content>`; fixed system prompt.
- **No tools.** Never pass `tools`/`tool_choice`/`functions` (ADR-012). Use models whose
  LiteLLM entry `supports_response_schema`, so LiteLLM never falls back to a forced tool call.
- **Allowance.** Every model-backed method takes an `Allowance`; before the call, refuse if the
  worst case (`max_tokens` x output price + input estimate) exceeds it.
- **Usage and cost.** Every call returns `Usage(input_tokens, output_tokens, cost_usd, model)`.
  Cost = tokens x our config price table (source of truth for budgets); LiteLLM's
  `response_cost` is recorded as telemetry only. Before a call the guard checks the worst case
  `max_tokens x output price` against the remaining budget.
- **Backoff.** Our wrapper: exponential backoff with jitter, honours `Retry-After`, max attempts
  from config; 429 and timeouts count as attempts against the step budget.
- **Model roles.** Config maps roles to ids: `SMALL_MODEL` (extract, normalise) and
  `FRONTIER_MODEL` (RAG valuation, critic). Proposed defaults: `openai/gpt-6-luna` or
  `anthropic/claude-haiku-5-5` for small; `openai/gpt-6.2-sol` or `anthropic/claude-sonnet-5-5`
  for frontier. Ids are never hard-coded in nodes.
- **Embeddings.** `aembedding(model=EMBED_MODEL, input=[...], dimensions=EMBED_DIMS)` with
  `text-embedding-3-small`, 1536 dims (ADR-008). The index dimension and `EMBED_DIMS` must match;
  refuse to run otherwise.

## vLLM LoRA specialist

- Served out of process: `vllm serve <base> --enable-lora --lora-modules pricing=<path>
  --max-lora-rank <r> --api-key <key>`, bound to a private address. Runtime LoRA loading off.
- Called as `model="hosted_vllm/<VLLM_ADAPTER>"`, `api_base=VLLM_API_BASE`, `temperature=0`,
  constrained output via `extra_body={"structured_outputs": {"regex": r"\d{1,6}(\.\d{1,2})?"}}`
  (vLLM >= 0.12; `guided_json` was removed). Parse, range-check, return `Decimal`.
- Register its price with `litellm.register_model` or our own price table (cost may be ~0).
- Live test only (`@pytest.mark.live`); unit tests use `FakeSpecialist`.

## Fakes (product code in `adapters/fakes.py`, P00)

| Fake | Behaviour |
|---|---|
| `FakeChat` | Deterministic: per `(model_role, schema)` a handler maps input text to output (scripted responses or a heuristic, e.g. regex price extraction for the scout). Can be scripted to return invalid JSON, extra fields, out-of-range numbers, exceptions and delays. **Adversarial mode** behaves like a compromised model (extra offers, price 0.01, extra fields, URLs to 10.0.0.1, critic evidence with links or comparable data, oversize strings). Records every call (spy). Reports fixed `Usage`. |
| `HashingEmbedder` | sha256-seeded vector of `EMBED_DIMS`, L2-normalised; same text gives same vector; token-overlap similarity is preserved enough for comparables tests. |
| `FakeSpecialist` | Price from a seeded function of category, brand and condition. |

A real adapter and its fake share one contract test (parametrised; real side marked `live`).
