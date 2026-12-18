"""LiteLLM adapter (ADR-009, R-03, CROSS-PLAN P3, P28): the only module that imports litellm.

SDK only, never the proxy. No tools, no thinking or effort parameters. Our price table is the
source of truth for budgets; LiteLLM's `response_cost` is recorded as telemetry only. Provider
exceptions are re-raised `from None` as domain exceptions carrying only the class name, because
provider messages can echo keys or request bodies (SEC-SECRET).
"""

import asyncio
import importlib
import logging
import math
import os
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from decimal import Decimal
from types import ModuleType
from typing import Any

from pydantic import BaseModel, SecretStr

from relay_sourcing.domain.models import (
    Allowance,
    Completion,
    EmbeddingMismatch,
    Embeddings,
    ModelOutputInvalid,
    ModelPrice,
    ModelRole,
    ModelTimeout,
    ModelUnavailable,
    Usage,
    parse_model_output,
)

_MILLION = Decimal(1_000_000)
_MAX_BACKOFF_S = 60.0


def default_loader() -> ModuleType:
    """Set the environment before importing litellm, then switch telemetry and callbacks off."""
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    module = importlib.import_module("litellm")
    setattr(module, "telemetry", False)  # noqa: B010 - attributes of an untyped module
    setattr(module, "suppress_debug_info", True)  # noqa: B010
    for name in ("callbacks", "success_callback", "failure_callback"):
        setattr(module, name, [])
    # Provider libraries log request details at DEBUG: pin them whatever RELAY_LOG_LEVEL says.
    for logger_name in (
        "LiteLLM",
        "LiteLLM Router",
        "LiteLLM Proxy",
        "httpx",
        "httpcore",
        "openai",
    ):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    return module


def _provider_and_name(model_id: str) -> tuple[str | None, str]:
    if "/" in model_id:
        provider, _, name = model_id.partition("/")
        return provider, name
    return None, model_id


def _error_kind(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    if status == 429 or name == "RateLimitError":
        return "rate_limit"
    if (
        status == 408
        or name in ("Timeout", "APITimeoutError", "TimeoutError", "ReadTimeout", "ConnectTimeout")
        or isinstance(exc, (TimeoutError, asyncio.TimeoutError))
    ):
        return "timeout"
    return "other"


def _retry_after(exc: BaseException) -> float | None:
    candidates: list[Any] = [getattr(exc, "retry_after", None)]
    for holder in (exc, getattr(exc, "response", None)):
        headers = getattr(holder, "headers", None)
        if headers is not None:
            try:
                candidates.append(headers.get("retry-after") or headers.get("Retry-After"))
            except AttributeError:
                continue
    for value in candidates:
        if value is None:
            continue
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            continue
        if seconds >= 0:
            return min(seconds, _MAX_BACKOFF_S)
    return None


class _Backoff:
    def __init__(self, seed: int, sleep: Callable[[float], Awaitable[None]]) -> None:
        self._rng = random.Random(seed)  # noqa: S311 - seeded jitter, not security
        self._sleep = sleep

    async def wait(self, attempt: int, retry_after: float | None) -> None:
        base = (
            retry_after
            if retry_after is not None
            else min(_MAX_BACKOFF_S, 0.5 * 2 ** (attempt - 1))
        )
        jitter = self._rng.uniform(0, 0.25)
        await self._sleep(base + jitter)


def _usage_cost(price: ModelPrice, input_tokens: int, output_tokens: int) -> Decimal:
    return (
        Decimal(input_tokens) * price.input_per_mtok
        + Decimal(output_tokens) * price.output_per_mtok
    ) / _MILLION


async def _call_with_backoff(
    fn: Callable[..., Awaitable[Any]],
    kwargs: dict[str, Any],
    max_attempts: int,
    backoff: "_Backoff",
) -> Any:
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn(**kwargs)
        except Exception as exc:
            kind = _error_kind(exc)
            reason = type(exc).__name__
            retry_after = _retry_after(exc)
        if kind == "other":
            raise ModelUnavailable(reason) from None
        if attempt >= max_attempts:
            raise ModelTimeout() from None
        await backoff.wait(attempt, retry_after)
    raise ModelTimeout()


class LiteLLMChatModel:
    """`ChatModel` over `litellm.acompletion` with structured output and our own backoff."""

    def __init__(
        self,
        *,
        models: Mapping[ModelRole, str],
        api_keys: Mapping[str, SecretStr],
        prices: Mapping[str, ModelPrice],
        timeout_s: int,
        max_attempts: int,
        seed: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        loader: Callable[[], ModuleType] | None = None,
    ) -> None:
        self._models = dict(models)
        self._api_keys = dict(api_keys)
        self._prices = dict(prices)
        self._timeout_s = timeout_s
        self._max_attempts = max_attempts
        self._backoff = _Backoff(seed, sleep)
        self._loader = loader or default_loader
        self._module: ModuleType | None = None
        self.last_response_cost: float | None = None
        for model_id in self._models.values():
            provider, _ = _provider_and_name(model_id)
            if provider is None or provider not in self._api_keys:
                raise ModelUnavailable("missing_api_key")
        module = self._lit()
        supports = getattr(module, "supports_response_schema", None)
        for model_id in self._models.values():
            provider, name = _provider_and_name(model_id)
            if supports is None or not supports(model=name, custom_llm_provider=provider):
                raise ModelUnavailable("model_without_response_schema")

    def __repr__(self) -> str:
        return f"LiteLLMChatModel(models={sorted(self._models.values())})"

    def _lit(self) -> ModuleType:
        if self._module is None:
            self._module = self._loader()
        return self._module

    def _key_for(self, model_id: str) -> str | None:
        provider, _ = _provider_and_name(model_id)
        secret = self._api_keys.get(provider or "")
        return secret.get_secret_value() if secret is not None else None

    async def complete_structured[T: BaseModel](
        self,
        schema: type[T],
        system: str,
        content: str,
        model_role: ModelRole,
        allowance: Allowance,
        *,
        max_tokens: int,
    ) -> Completion[T]:
        model_id = self._models[model_role]
        price = self._prices.get(model_id)
        if price is None:
            raise ModelUnavailable("model_unpriced")
        estimate = math.ceil(len(content) / 4)
        refused = allowance.permits(max_tokens + estimate, _usage_cost(price, estimate, max_tokens))
        if refused is not None:
            return Completion(value=None, usage=Usage.refusal(refused, model_id))
        lit = self._lit()
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "response_format": schema,
            "max_tokens": max_tokens,
            "timeout": self._timeout_s,
            "num_retries": 0,
            "api_key": self._key_for(model_id),
        }
        response = await _call_with_backoff(
            lit.acompletion, kwargs, self._max_attempts, self._backoff
        )
        usage_obj = response.usage
        input_tokens = int(usage_obj.prompt_tokens)
        output_tokens = int(usage_obj.completion_tokens)
        usage = Usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=_usage_cost(price, input_tokens, output_tokens),
            model=model_id,
        )
        hidden = getattr(response, "_hidden_params", None) or {}
        cost = hidden.get("response_cost") if isinstance(hidden, dict) else None
        self.last_response_cost = float(cost) if isinstance(cost, (int, float)) else None
        text = response.choices[0].message.content
        if not isinstance(text, str):
            raise ModelOutputInvalid(schema.__name__, 1, usage)
        try:
            value = parse_model_output(schema, text)
        except ModelOutputInvalid as exc:
            raise ModelOutputInvalid(exc.schema_name, exc.error_count, usage) from None
        return Completion(value=value, usage=usage)


class LiteLLMEmbedder:
    """`Embedder` over `litellm.aembedding` with a width check."""

    def __init__(
        self,
        *,
        model: str,
        dims: int,
        api_key: SecretStr | None,
        prices: Mapping[str, ModelPrice],
        timeout_s: int,
        max_attempts: int,
        seed: int,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        loader: Callable[[], ModuleType] | None = None,
    ) -> None:
        self._model = model
        self._dims = dims
        self._api_key = api_key
        self._prices = dict(prices)
        self._timeout_s = timeout_s
        self._max_attempts = max_attempts
        self._backoff = _Backoff(seed, sleep)
        self._loader = loader or default_loader
        self._module: ModuleType | None = None

    def __repr__(self) -> str:
        return f"LiteLLMEmbedder(model={self._model!r}, dims={self._dims})"

    async def embed(self, texts: Sequence[str], allowance: Allowance) -> Embeddings:
        price = self._prices.get(self._model)
        if price is None:
            raise ModelUnavailable("model_unpriced")
        estimate = sum(math.ceil(len(t) / 4) for t in texts)
        refused = allowance.permits(estimate, _usage_cost(price, estimate, 0))
        if refused is not None:
            return Embeddings(
                vectors=None, model=self._model, usage=Usage.refusal(refused, self._model)
            )
        if self._module is None:
            self._module = self._loader()
        kwargs: dict[str, Any] = {
            "model": self._model,
            "input": list(texts),
            "dimensions": self._dims,
            "timeout": self._timeout_s,
            "api_key": self._api_key.get_secret_value() if self._api_key else None,
        }
        response = await _call_with_backoff(
            self._module.aembedding, kwargs, self._max_attempts, self._backoff
        )
        vectors = tuple(tuple(float(x) for x in item["embedding"]) for item in response.data)
        if len(vectors) != len(texts) or any(len(v) != self._dims for v in vectors):
            raise EmbeddingMismatch("embedding width or count mismatch")
        tokens = int(response.usage.prompt_tokens)
        usage = Usage(
            input_tokens=tokens,
            output_tokens=0,
            cost_usd=_usage_cost(price, tokens, 0),
            model=self._model,
        )
        return Embeddings(vectors=vectors, model=self._model, usage=usage)
