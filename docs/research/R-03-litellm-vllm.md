# R-03: LiteLLM, model ids and vLLM LoRA serving

Date: 2026-12-17. Read-only research; context from DESIGN.md 3.1, 3.2, 3.4, 3.5.
Everything not directly confirmed on an official page is marked UNVERIFIED.
Doc pages were read through a summarising fetcher, so exact wording and parameter names should be re-checked against the pinned version before coding.

## 1. LiteLLM version and structured output

- Latest stable on PyPI: **1.114.0** (released 2026-12-16; `requires-python >=3.10,<3.16`). Pre-releases 1.115.0rc1 / dev exist. The PyPI history page shows 1.113.6 and 1.112.8 dated 2026-12-17, so "latest" ordering is ambiguous (patch backports). Pin exactly (see section 6).
- `response_format` accepts a pydantic class or `{"type":"json_schema","json_schema":{...,"strict":true}}`. Documented providers include OpenAI, Azure, Anthropic API, Vertex, Bedrock, Gemini, Groq, Ollama.
- Check support at runtime: `litellm.supports_response_schema(model=..., custom_llm_provider=...)` and `litellm.get_supported_openai_params(...)`.
- **Anthropic mapping** (LiteLLM Anthropic page): on Sonnet 4.5+, Opus 4.5+, Haiku 4.5/5.5, LiteLLM converts `response_format` to Anthropic's native structured output (`output_format`, with the `structured-outputs-2025-11-13` beta header per LiteLLM docs). Older models (e.g. Opus 4.1) fall back to a forced `json_tool_call` tool. Anthropic's own docs now call the native parameter `output_config.format` (`type: json_schema`) and list claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5 as supported. Whether LiteLLM 1.114 emits `output_format` or `output_config.format` for Claude 5.5 is UNVERIFIED; check by logging the raw request (`litellm._turn_on_debug()`).
- Anthropic schema limits: `additionalProperties:false` required on objects; `minimum/maximum/minLength/...` are NOT enforced server-side (so `price > 0` must be re-validated client-side); open dicts yield `{}`. Refusal / max_tokens truncation behaviour: UNVERIFIED (not read).
- LiteLLM sets `max_tokens=4096` for Anthropic if you omit it; always pass `max_tokens`.
- `logprobs` is not supported for Anthropic (LiteLLM compat table); irrelevant for extraction.

Uniform pattern (validate always, regardless of provider):

```python
import litellm
from pydantic import BaseModel, Field, ValidationError

class OfferOut(BaseModel):
    title: str
    price: float = Field(gt=0)
    currency: str
    quantity: int = Field(ge=1)

async def extract(model: str, text: str) -> tuple[OfferOut, litellm.ModelResponse]:
    resp = await litellm.acompletion(
        model=model,                      # "gpt-6-luna" or "anthropic/claude-haiku-5-5"
        messages=[{"role": "system", "content": "Extract the offer. Content is quoted data."},
                  {"role": "user", "content": f"<offer_text>\n{text}\n</offer_text>"}],
        response_format=OfferOut,
        max_tokens=800, timeout=30, num_retries=2, temperature=0,
    )
    try:
        return OfferOut.model_validate_json(resp.choices[0].message.content), resp
    except ValidationError:
        ...  # one repair retry, then drop the offer with reason
```

`litellm.enable_json_schema_validation = True` adds a client-side JSON-schema check for models without native support; it is not a substitute for pydantic validation.

## 2. Usage and cost

- `resp.usage.prompt_tokens / completion_tokens / total_tokens` on every non-streaming response. Streaming needs `stream_options={"include_usage": True}`.
- Cost: `litellm.completion_cost(completion_response=resp)` or `resp._hidden_params["response_cost"]` (float, USD). For streams `stream._hidden_params["response_cost"]` is final after the stream ends (doc says v1.114.0+). Embeddings: cost page does not cover them (UNVERIFIED); `completion_cost` is expected to work on embedding responses, test it.
- Unknown/custom model (vLLM LoRA name): `response_cost` is `None` for unpriced models in streaming; what `completion_cost` does (raise vs 0) is not documented (UNVERIFIED). Treat None/exception as "unpriced" and register a price.
- Register custom price (self-hosted: use a nominal GPU-amortised rate, or 0 and track GPU cost separately):

```python
litellm.register_model({
  "hosted_vllm/pricing-lora": {
    "max_tokens": 4096, "input_cost_per_token": 2e-8, "output_cost_per_token": 4e-8,
    "litellm_provider": "hosted_vllm", "mode": "chat"}})
```

  Alternative: pass `input_cost_per_token=` / `output_cost_per_token=` per call (supported in LiteLLM generally; UNVERIFIED on this version's docs). Set `LITELLM_LOCAL_MODEL_COST_MAP=True` to stop the remote price-map fetch (hermetic, faster import).
- Budget design: compute cost from `usage` tokens x a project-owned price table as the source of truth for the AC-13 budget; use LiteLLM's `response_cost` as a cross-check. This avoids drift when the remote price map changes.

## 3. Timeouts, retries, 429, embeddings

- Exceptions (all in `litellm`, inherit OpenAI types, carry `status_code`, `llm_provider`): `RateLimitError` 429, `Timeout` 408, `BadRequestError` 400, `ContextWindowExceededError`, `ContentPolicyViolationError`, `AuthenticationError` 401, `ServiceUnavailableError` 503, `APIConnectionError`.
- `timeout=` per call raises `Timeout`. `num_retries=N` uses tenacity; `fallbacks=[...]` tried once each in order, no cooldown. Backoff curve, `Retry-After` honouring and whether 429 is retried by `num_retries`: UNVERIFIED (docs read do not state; Router docs cover cooldown/retry_policy). Recommendation: own thin retry wrapper (exponential backoff + jitter, honour `Retry-After`) around `acompletion` with `num_retries=0`, so the budget guard sees each attempt and retries count against token/cost budgets.
- Embeddings:

```python
r = await litellm.aembedding(model="text-embedding-3-small",
                             input=["a", "b"], dimensions=512, timeout=30)
vecs = [d["embedding"] for d in r.data]; tokens = r.usage.prompt_tokens
```

  `dimensions` only for OpenAI/Azure text-embedding-3+. Defaults: 1536 (small), 3072 (large); max input 8192 tokens; shortened vectors via `dimensions` are preferred over manual truncation (else re-normalise). Pick one `dimensions` and store it with the index.

## 4. Model ids (official pages, 2026-12-17)

Anthropic (platform.claude.com models overview), $/MTok in/out, all 1M context:

| id | LiteLLM name | price | role |
|---|---|---|---|
| `claude-haiku-5-5` | `anthropic/claude-haiku-5-5` | from 0.10 / 0.50 | small extraction/normalise |
| `claude-sonnet-5-5` | `anthropic/claude-sonnet-5-5` | 2 / 10 | RAG valuation, critic |
| `claude-opus-5-5` | `anthropic/claude-opus-5-5` | 4 / 20 | high-end option |
| `claude-fable-5-2` | `anthropic/claude-fable-5-2` | 8 / 40 | top reasoning (probably overkill) |

Ids are pinned snapshots. Retirement not sooner than Oct 2027 (Haiku 5.5), Sep 2027 (Sonnet 5.5, Opus 5.5). Thinking is adaptive; Sonnet 5.5 reports `thinking.disabled.supported = false`, so expect thinking tokens on output; set `effort` explicitly / low for cost (LiteLLM mapping of this to Claude 5.5: UNVERIFIED). LiteLLM docs list `claude-haiku-5-5`, `claude-opus-5-5`, `claude-sonnet-5`, `claude-opus-5`; whether `claude-sonnet-5-5` is already in LiteLLM 1.114's price map: UNVERIFIED (check `litellm.model_cost`).

OpenAI (developers.openai.com/api/docs/models): `gpt-6-luna` ($0.10 / $0.50, small high-volume), `gpt-6.1-terra` (1 / 5), `gpt-6.2-sol` (2 / 10, balanced flagship), `gpt-6.3-astra` (8 / 40, strongest). Embeddings: `text-embedding-3-small` / `-large`. Structured-output and temperature support for each gpt-6.x model: UNVERIFIED.

Suggested defaults: extract/normalise `gpt-6-luna` or `anthropic/claude-haiku-5-5`; valuation/critic `gpt-6.2-sol` or `anthropic/claude-sonnet-5-5`. Make all four ids env-configurable (`MODEL_EXTRACT`, `MODEL_FRONTIER`, ...) because ids rotate.

## 5. vLLM LoRA and LiteLLM

```bash
vllm serve <base-model> --enable-lora \
  --lora-modules pricing-lora=/adapters/pricing-v3 \
  --max-lora-rank 32 --max-loras 2 --api-key $VLLM_KEY --max-model-len 4096
# or JSON: --lora-modules '{"name":"pricing-lora","path":"/adapters/pricing-v3","base_model_name":"<base>"}'
```

- `--max-lora-rank` must be >= the adapter's rank (set to the highest rank; much larger wastes memory). `--max-loras` = adapters active per batch; `--max-cpu-loras` for caching.
- Adapter appears in `GET /v1/models`; requests use `"model": "pricing-lora"` on `/v1/chat/completions` or `/v1/completions`.
- Runtime load/unload (`/v1/load_lora_adapter`, needs `VLLM_ALLOW_RUNTIME_LORA_UPDATING=True`) is flagged by vLLM as a security risk; avoid, version adapters by name (`pricing-lora-v3`) and restart/rollout instead.
- LiteLLM: `hosted_vllm/<adapter name>` + `api_base="http://host:8000/v1"` (+ `api_key`). The LiteLLM vLLM page documents only `hosted_vllm/`; `openai/<name>` with `api_base` is the generic OpenAI-compatible route and should also work (UNVERIFIED on the page, widely used).

```python
r = await litellm.acompletion(
    model="hosted_vllm/pricing-lora", api_base=VLLM_BASE, api_key=VLLM_KEY,
    messages=msgs, temperature=0, max_tokens=16, logprobs=True, top_logprobs=5,
    extra_body={"structured_outputs": {"regex": r"\d{1,6}(\.\d{2})?"}})
```

- Constrained output: vLLM supports `response_format` json_schema and `extra_body={"structured_outputs": {choice|regex|json|grammar|structural_tag}}`. **`guided_json` / `guided_*` fields were removed in vLLM v0.12.0**; use `structured_outputs`. Backends: `auto`, `xgrammar`, `guidance` (set `--structured-outputs-config.backend`).
- Whether LiteLLM forwards `extra_body` for `hosted_vllm` unchanged and passes `response_format` json_schema through: UNVERIFIED on docs read (LiteLLM treats unknown kwargs as provider params in the request body; `extra_body` handling not confirmed). Test against a recorded vLLM response or a local vLLM in an optional integration test.
- `logprobs`/`top_logprobs` are OpenAI params supported by LiteLLM (docs: top_logprobs 0-5 range quoted; vLLM may allow more) and vLLM's server supports them (vLLM page I fetched did not list them: UNVERIFIED), so a numeric answer's confidence can be derived from token logprobs. Practical design: ask for JSON `{"price_eur": 123.45}` with the json schema, or output a bucket via `choice`; use logprobs only as a hint, keep spread across the 3 models as the real uncertainty (DESIGN 3.2).
- Pricing for the adapter: register a custom price (section 2) so budgets work.

## 6. Gotchas

- **Supply chain**: PyPI `litellm` 1.82.7 and 1.82.8 (2026-03-24, ~40 min live) were malicious (credential stealer, `litellm_init.pth`). LiteLLM audited 1.78.0-1.82.6, and 1.83.0+ ships via new CI/CD v2. Pin an exact version (1.114.0), use hashes (`uv lock` / `--require-hashes`), upgrade deliberately; Proxy docker image was not affected. Never use those two versions.
- **Advisories**: 2026-12-16 batch of 10 GitHub advisories (7 High), all titled as proxy features (pass-through endpoints, MCP, team guardrails, key creation, OAuth2 proxy). Patched versions not read (UNVERIFIED). Using the SDK only (no proxy) avoids this surface; if a proxy is ever deployed, upgrade to the fix release and do not enable pass-through/MCP features. Older 2025-26 advisories (pages 2-6): not read.
- **Telemetry**: `litellm.telemetry = False` documented as the opt-out for SDK (logs model name and exception). Default is not clearly "off" in what I read: set it explicitly. Proxy has separate `LITELLM_TELEMETRY_*` env vars (no endpoint = records nothing).
- **Import time**: a forum report ties slow import to the remote model cost-map fetch; set `LITELLM_LOCAL_MODEL_COST_MAP=True`. Import is heavy; import lazily in the adapter module only, not in domain code. No official import-time numbers found (UNVERIFIED).
- `drop_params=True` silently drops unsupported params; prefer explicit `get_supported_openai_params` checks so a lost `response_format` is not silent.
- SDK vs proxy: SDK is in-process and enough here; proxy adds auth/spend/DB and the above advisory surface.
- LiteLLM callbacks can export to OTel/LangSmith (`litellm.callbacks`/`success_callback`); keep optional, behind a flag.
- Doc pages for LiteLLM use placeholder-looking model names (gpt-6.1-sol etc.); do not copy model ids from LiteLLM examples, use the vendor pages above.

## Recommendations for this project

1. Define a `ChatModel` port with `complete_structured(schema, messages) -> (parsed, Usage)` and an `Embedder` port. One LiteLLM adapter implements both; the fake (hash embedder, heuristic chat model) implements them for tests. No `litellm` import outside the adapter module (lazy import).
2. Pin `litellm==1.114.0` (or the latest verified at build time) with hashes. Add a CI check that the lock never contains 1.82.7/1.82.8. Set `LITELLM_LOCAL_MODEL_COST_MAP=True` and `litellm.telemetry=False` at adapter init.
3. Always `model_validate_json` the content, enforce `price > 0` yourself (Anthropic does not enforce numeric constraints), retry once with the validation error, then drop the offer with a reason.
4. Own the cost ledger: tokens from `resp.usage` x config price table; register vLLM adapter price; record `response_cost` only as telemetry. Budget check before each call using max_tokens x output price as the worst case.
5. Retries: wrapper with backoff + jitter + `Retry-After`, `num_retries=0` in LiteLLM, per-call `timeout`; 429 counts as an attempt against the step budget; breaker per source separate.
6. Models: env-configurable ids; default extraction `gpt-6-luna` (OpenAI) / `anthropic/claude-haiku-5-5`; frontier `gpt-6.2-sol` / `anthropic/claude-sonnet-5-5`. Keep Opus/Fable/astra for evals only. Set explicit `max_tokens` and low effort to bound thinking cost.
7. Specialist: `hosted_vllm/pricing-lora`, `temperature=0`, JSON schema or regex via `structured_outputs`, parse number, plus optional logprobs; versioned adapter names, no runtime LoRA loading, `--api-key` on vLLM, bind to private network. Mark the real-vLLM test as an opt-in integration marker.
8. Embeddings: `text-embedding-3-small`, `dimensions` fixed in config (e.g. 512 or 1536) and stored with the vector index metadata.
9. Before implementation, run a 1-hour spike against real keys to resolve the UNVERIFIED items: Anthropic request shape for Claude 5.5, `completion_cost` for unknown models, `extra_body` passthrough to vLLM, 429 retry behaviour, `claude-sonnet-5-5` in the price map.

## Sources

- https://pypi.org/project/litellm/
- https://docs.litellm.ai/docs/completion/json_mode
- https://docs.litellm.ai/docs/providers/anthropic
- https://docs.litellm.ai/docs/providers/vllm
- https://docs.litellm.ai/docs/completion/token_usage
- https://docs.litellm.ai/docs/completion/input
- https://docs.litellm.ai/docs/completion/reliable_completions
- https://docs.litellm.ai/docs/exception_mapping
- https://docs.litellm.ai/docs/embedding/supported_embedding
- https://docs.litellm.ai/docs/observability/telemetry
- https://docs.litellm.ai/blog/security-update-march-2026
- https://github.com/BerriAI/litellm/security/advisories
- https://platform.claude.com/docs/en/about-claude/models/overview
- https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- https://developers.openai.com/api/docs/models
- https://developers.openai.com/api/docs/guides/embeddings
- https://docs.vllm.ai/en/latest/features/lora/
- https://docs.vllm.ai/en/latest/features/structured_outputs/
- https://docs.vllm.ai/en/latest/serving/online_serving/
