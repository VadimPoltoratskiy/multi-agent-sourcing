---
name: model-adapters
description: "Model ports, LiteLLM adapters, the adapter-factory pricing specialist, embeddings and their deterministic fakes for relay_sourcing. Use when writing or reviewing ChatModel / Embedder / PriceSpecialist ports, litellm acompletion / aembedding calls, structured output with pydantic, prompts that carry feed or offer text, timeouts and 429 backoff, usage and cost accounting for budgets, the factory-gateway pricing specialist, or the fakes (FakeChat, HashingEmbedder, FakeSpecialist) used by every unit test."
---

# Model adapters (LiteLLM, factory specialist, fakes)

Sources: `docs/research/R-03-litellm-vllm.md`, ADR-009, ADR-015, BLUEPRINT §4 and §7. If they disagree
with this skill, BLUEPRINT wins.

## Rules

- **Ports only.** Graph nodes and `ml` see `ChatModel`, `Embedder`, `PriceSpecialist`. Only
  `adapters/litellm_models.py` imports `litellm`, and lazily
  (inside functions or a cached loader), so unit tests never import it (TEST-01).
- **SDK, not proxy.** Never run or depend on the LiteLLM proxy. At adapter init:
  `litellm.telemetry = False`; env `LITELLM_LOCAL_MODEL_COST_MAP=True`; `num_retries=0`.
- **Version.** P00 pins `litellm==1.114.0` with hashes (never 1.82.7/1.82.8; a test scans `uv.lock`).
- **Keys.** Pass `api_key=` per call from the process's settings (`SecretStr`); never rely on
  ambient provider env vars.
- **Structured output.** Call `acompletion(model=..., messages=..., response_format=<PydanticModel>,
  max_tokens=..., timeout=...)`, then **always** `Schema.model_validate_json(content)` locally.
  Providers do not enforce numeric constraints (Anthropic ignores `gt=0`), so domain ranges are
  re-checked. The port never retries or appends notes (CROSS-PLAN-DECISIONS P3): invalid
  output raises `ModelOutputInvalid`, timeout/429 after backoff raises `ModelTimeout`, a budget
  refusal returns `Completion(value=None, usage.refused=True)` without a provider call. Nodes
  retry with **identical** inputs per their spec, then drop with a logged reason.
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
  `FRONTIER_MODEL` (RAG valuation, critic). Defaults (Gate 1): `anthropic/claude-haiku-5-5`
  small, `anthropic/claude-sonnet-5-5` frontier. Ids are never hard-coded in nodes.
- **Embeddings.** `aembedding(model=EMBED_MODEL, input=[...], dimensions=EMBED_DIMS)` with
  `text-embedding-3-small`, 1536 dims (ADR-008). The index dimension and `EMBED_DIMS` must match;
  refuse to run otherwise.

## Pricing specialist (ADR-015: adapter-factory gateway)

- The LoRA is served by the user's adapter factory, not by this repo. `adapters/factory_specialist.py`
  posts `{"domain_id": "pricing", "fields": {title<=200, category<=120, brand<=60,
  description<=300, details<=300}}` to `FACTORY_GATEWAY_URL` + `/v1/predict` with `Modal-Key` /
  `Modal-Secret` headers from `ValuationSettings` (SecretStr).
- Only `result_kind == "adapter"` is a specialist estimate; anything else is unavailable:
  bounded retries with backoff (cold starts take minutes), then the outage policy (node fails,
  run resumes later). `value` is whole dollars; parse into `Decimal`, range-check.
- `httpx` with `follow_redirects=False`; follow same-origin redirects only (Modal 303s would
  otherwise carry the proxy headers to another host). Timeouts explicit; `trust_env=False`.
- Fields are sanitised with `domain/text.py` and capped before sending; the gateway builds its
  own prompt, so no `<untrusted_content>` wrapper here. Cost is Modal time, not tokens: record
  `Usage` with zero tokens and the configured per-call cost estimate.
- Live test only (`@pytest.mark.live`); unit tests use `FakeSpecialist`.

## Fakes (product code in `adapters/fakes.py`, P00)

| Fake | Behaviour |
|---|---|
| `FakeChat` | Deterministic: per `(model_role, schema)` a handler maps input text to output (scripted responses or a heuristic, e.g. regex price extraction for the scout). Can be scripted to return invalid JSON, extra fields, out-of-range numbers, exceptions and delays. **Adversarial mode** behaves like a compromised model (extra offers, price 0.01, extra fields, URLs to 10.0.0.1, critic evidence with links or comparable data, oversize strings). Records every call (spy). Reports fixed `Usage`. |
| `HashingEmbedder` | sha256-seeded vector of `EMBED_DIMS`, L2-normalised; same text gives same vector; token-overlap similarity is preserved enough for comparables tests. |
| `FakeSpecialist` | Price from a seeded function of category, brand and condition. |

A real adapter and its fake share one contract test (parametrised; real side marked `live`).
