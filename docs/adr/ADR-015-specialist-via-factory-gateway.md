# ADR-015: The pricing specialist is called through the adapter-factory gateway
Status: accepted (Gate 1, 2026-12-17; amended after SPEC-02 #35: input rejections drop the offer)

**Context.** The user's adapter factory (`/Users/vpolto/Public/ML/multi-domain-fine-tuning`) serves
the pricing LoRA (Llama-3.2-3B base, vLLM on a Modal L4) behind a gateway, `POST /v1/predict`,
with Modal proxy auth (`Modal-Key` / `Modal-Secret`). The gateway fixes the adapter and decoding,
builds the prompt from fixed fields, validates the number and diverts to its own XGBoost fallback
when the adapter is unavailable (cold starts take 138-403 s). Its pricing contract takes
`title` (200), `category` (120), `brand` (60), `description` (300), `details` (300) and returns a
whole-dollar `value` with `result_kind` (`adapter` or a fallback) and a closed `reason_code`.
The adapter was trained on Amazon Appliances crawl-time (~2023) list prices, not Relay's resale
prices.

**Decision.** The real `PriceSpecialist` (`adapters/factory_specialist.py`, P02, called inside
valuation-mcp) posts sanitised, capped `NormalisedOffer` fields to the gateway with
`domain_id=pricing`. Only `result_kind == "adapter"` counts as a specialist estimate. Other
results are split by the gateway's closed `reason_code`: **input rejections** (the gateway's
request-schema or field validation refused this offer's fields, a property of the offer itself)
and **validator diverts** (a non-`adapter` result whose `diverted_by` is a gateway validator
reason, deterministic for that offer under fixed decoding) drop only that offer as
`specialist_rejected`, so a crafted feed item cannot stop the run;
**engine and infrastructure reasons** (engine unavailable or misconfigured, timeouts, HTTP 5xx,
schema failure of the response) are an outage: bounded retries with backoff (cold start), then
the outage policy (node fails, run stops with its checkpoint, resumes later; offers are not
dropped). The gateway's fallback value is never used. The
HTTP client uses `follow_redirects=False` and follows same-origin redirects only (the factory's
insight on Modal 303s leaking proxy headers). Settings: `RELAY_SPECIALIST_PROVIDER=fake|factory`,
`RELAY_FACTORY_GATEWAY_URL`, `RELAY_FACTORY_PROXY_KEY`, `RELAY_FACTORY_PROXY_SECRET` (SecretStr,
valuation-mcp only). The gateway builds its own prompt, so SEC-Q4 delimiters do not apply on our
side; our `domain/text.py` sanitising and caps do.

**Consequences.** No direct vLLM access, no LoRA serving in this repo, no `hosted_vllm` path.
The stacker learns the specialist's weight per category from Relay's own history, so a domain
mismatch shows up as a low weight rather than a bad blend. Supersedes the vLLM part of ADR-009.
