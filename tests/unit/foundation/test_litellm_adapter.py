"""S00-AC-18: the LiteLLM adapter against a stub module (litellm itself is never imported)."""

import asyncio
import importlib.abc
import importlib.machinery
import logging
import os
import sys
from collections.abc import Callable
from decimal import Decimal
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from relay_sourcing.adapters.litellm_models import LiteLLMChatModel, LiteLLMEmbedder
from relay_sourcing.domain import models as m

from ._helpers import allowance

PRICES = {
    "anthropic/claude-haiku-5-5": m.ModelPrice(
        input_per_mtok=Decimal("0.10"), output_per_mtok=Decimal("0.50")
    ),
    "anthropic/claude-sonnet-5-5": m.ModelPrice(
        input_per_mtok=Decimal("2.00"), output_per_mtok=Decimal("10.00")
    ),
    "text-embedding-3-small": m.ModelPrice(
        input_per_mtok=Decimal("0.02"), output_per_mtok=Decimal(0)
    ),
}
MODELS: dict[m.ModelRole, str] = {
    "small": "anthropic/claude-haiku-5-5",
    "frontier": "anthropic/claude-sonnet-5-5",
}
GOOD = '{"price": "100.00", "cited_ids": ["sh-1"]}'


def response(text: str | None = GOOD, tin: int = 1000, tout: int = 100) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=tin, completion_tokens=tout),
        _hidden_params={"response_cost": 0.999},
    )


class ProviderError(Exception):
    def __init__(self, status_code: int | None = None, headers: dict[str, str] | None = None):
        super().__init__("provider failure")
        self.status_code = status_code
        self.headers = headers or {}


class RateLimitError(ProviderError):
    pass


class Timeout(ProviderError):
    pass


def stub_module(acompletion: Callable[..., Any], **extra: Any) -> ModuleType:
    module = ModuleType("litellm")
    module.acompletion = acompletion  # type: ignore[attr-defined]
    module.supports_response_schema = lambda **kw: True  # type: ignore[attr-defined]
    for key, value in extra.items():
        setattr(module, key, value)
    return module


def adapter(
    acompletion: Callable[..., Any],
    sleeps: list[float] | None = None,
    max_attempts: int = 3,
    keys: dict[str, SecretStr] | None = None,
) -> LiteLLMChatModel:
    async def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return LiteLLMChatModel(
        models=MODELS,
        api_keys=keys or {"anthropic": SecretStr("sk-ant-test-123")},
        prices=PRICES,
        timeout_s=30,
        max_attempts=max_attempts,
        seed=7,
        sleep=sleep,
        loader=lambda: stub_module(acompletion),
    )


async def _call(chat: LiteLLMChatModel, *, tokens: int = 1_000_000, role: m.ModelRole = "frontier"):
    return await chat.complete_structured(
        m.RagOutput, "system text", "x" * 400, role, allowance(tokens=tokens), max_tokens=1024
    )


def test_s00_ac18_litellm_not_imported_in_unit_tests() -> None:
    async def fake(**kwargs: Any) -> SimpleNamespace:
        return response()

    adapter(fake)
    assert "litellm" not in sys.modules


async def test_s00_ac18_allowance_refused_before_call() -> None:
    calls: list[dict[str, Any]] = []

    async def fake(**kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs)
        return response()

    chat = adapter(fake)
    done = await _call(chat, tokens=100)  # worst case: 1024 output + 100 input tokens
    assert done.value is None and done.usage.refused == "tokens" and calls == []
    cheap = await chat.complete_structured(
        m.RagOutput, "s", "x" * 400, "frontier", allowance(cost="0.000001"), max_tokens=1024
    )
    assert cheap.value is None and cheap.usage.refused == "cost" and calls == []


async def test_s00_ac18_call_kwargs() -> None:
    calls: list[dict[str, Any]] = []

    async def fake(**kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs)
        return response()

    chat = adapter(fake)
    await _call(chat, role="small")
    await _call(chat, role="frontier")
    assert len(calls) == 2
    for kwargs in calls:
        for forbidden in ("tools", "tool_choice", "functions", "thinking", "reasoning_effort"):
            assert forbidden not in kwargs
        assert kwargs["num_retries"] == 0
        assert kwargs["api_key"] == "sk-ant-test-123"
        assert kwargs["response_format"] is m.RagOutput
        assert kwargs["max_tokens"] == 1024 and kwargs["timeout"] == 30
        assert [msg["role"] for msg in kwargs["messages"]] == ["system", "user"]
    assert [c["model"] for c in calls] == list(MODELS.values())


async def test_s00_ac18_invalid_output_raises_with_usage() -> None:
    async def fake(**kwargs: Any) -> SimpleNamespace:
        return response('{"price": "abc", "cited_ids": []}', tin=500, tout=20)

    with pytest.raises(m.ModelOutputInvalid) as caught:
        await _call(adapter(fake))
    assert caught.value.usage is not None
    assert (caught.value.usage.input_tokens, caught.value.usage.output_tokens) == (500, 20)
    assert "abc" not in str(caught.value)

    async def empty(**kwargs: Any) -> SimpleNamespace:
        return response(None)

    with pytest.raises(m.ModelOutputInvalid):
        await _call(adapter(empty))


async def test_s00_ac18_timeout_and_429_backoff() -> None:
    outcomes: list[Exception | SimpleNamespace] = [
        RateLimitError(429, {"retry-after": "3"}),
        Timeout(),
        response(),
    ]

    async def fake(**kwargs: Any) -> SimpleNamespace:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    sleeps: list[float] = []
    done = await _call(adapter(fake, sleeps))
    assert done.value is not None
    assert len(sleeps) == 2
    assert 3.0 <= sleeps[0] < 3.25  # Retry-After honoured, plus seeded jitter
    assert 1.0 <= sleeps[1] < 1.25  # exponential: 0.5 * 2 ** (attempt - 1)
    # Attempts are capped, then ModelTimeout.
    always = []

    async def slow(**kwargs: Any) -> SimpleNamespace:
        always.append(1)
        raise Timeout()

    sleeps2: list[float] = []
    with pytest.raises(m.ModelTimeout):
        await _call(adapter(slow, sleeps2, max_attempts=3))
    assert len(always) == 3 and len(sleeps2) == 2
    # The seeded jitter is deterministic.
    again: list[float] = []
    with pytest.raises(m.ModelTimeout):
        await _call(adapter(slow, again, max_attempts=3))
    assert again == sleeps2


async def test_s00_ac18_provider_error_unavailable() -> None:
    calls = []

    async def fake(**kwargs: Any) -> SimpleNamespace:
        calls.append(1)
        raise ProviderError(500)

    with pytest.raises(m.ModelUnavailable) as caught:
        await _call(adapter(fake))
    assert caught.value.reason_code == "ProviderError" and len(calls) == 1
    assert isinstance(caught.value, m.TransientError)


async def test_s00_ac18_cost_from_price_table() -> None:
    async def fake(**kwargs: Any) -> SimpleNamespace:
        return response(tin=1_000_000, tout=500_000)

    chat = adapter(fake)
    done = await _call(chat, role="frontier")
    # 1M input at $2/M + 0.5M output at $10/M, never the provider's 0.999.
    assert done.usage.cost_usd == Decimal("7.000000")
    assert done.usage.model == "anthropic/claude-sonnet-5-5"
    assert chat.last_response_cost == 0.999  # telemetry only


def test_s00_ac18_requires_response_schema_support() -> None:
    async def fake(**kwargs: Any) -> SimpleNamespace:
        return response()

    with pytest.raises(m.ModelUnavailable) as caught:
        LiteLLMChatModel(
            models=MODELS,
            api_keys={"anthropic": SecretStr("sk-ant-x")},
            prices=PRICES,
            timeout_s=1,
            max_attempts=1,
            seed=1,
            loader=lambda: stub_module(fake, supports_response_schema=lambda **kw: False),
        )
    assert caught.value.reason_code == "model_without_response_schema"


async def test_s00_ac18_embed_width_mismatch_raises() -> None:
    async def aembedding(**kwargs: Any) -> SimpleNamespace:
        assert kwargs["dimensions"] == 4 and kwargs["model"] == "text-embedding-3-small"
        return SimpleNamespace(
            data=[{"embedding": [0.1, 0.2, 0.3]}], usage=SimpleNamespace(prompt_tokens=3)
        )

    embedder = LiteLLMEmbedder(
        model="text-embedding-3-small",
        dims=4,
        api_key=SecretStr("sk-test-1"),
        prices=PRICES,
        timeout_s=5,
        max_attempts=1,
        seed=1,
        loader=lambda: stub_module(lambda **kw: None, aembedding=aembedding),
    )
    with pytest.raises(m.EmbeddingMismatch):
        await embedder.embed(["a"], allowance())

    async def good(**kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(
            data=[{"embedding": [0.1, 0.2, 0.3, 0.4]}],
            usage=SimpleNamespace(prompt_tokens=1_000_000),
        )

    ok = LiteLLMEmbedder(
        model="text-embedding-3-small",
        dims=4,
        api_key=None,
        prices=PRICES,
        timeout_s=5,
        max_attempts=1,
        seed=1,
        loader=lambda: stub_module(lambda **kw: None, aembedding=good),
    )
    result = await ok.embed(["a"], allowance())
    assert result.vectors == ((0.1, 0.2, 0.3, 0.4),)
    assert result.usage.cost_usd == Decimal("0.020000")
    refused = await ok.embed(["a" * 400], allowance(tokens=5))
    assert refused.vectors is None and refused.usage.refused == "tokens"


class _StubFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self) -> None:
        self.executions = 0
        self.env_at_exec: str | None = None

    def find_spec(self, name: str, path: Any, target: Any = None) -> Any:
        if name == "litellm":
            return importlib.machinery.ModuleSpec("litellm", self)
        return None

    def create_module(self, spec: Any) -> None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        self.executions += 1
        self.env_at_exec = os.environ.get("LITELLM_LOCAL_MODEL_COST_MAP")
        module.telemetry = True  # type: ignore[attr-defined]
        module.callbacks = ["cb"]  # type: ignore[attr-defined]
        module.success_callback = ["ok"]  # type: ignore[attr-defined]
        module.failure_callback = ["bad"]  # type: ignore[attr-defined]

        async def acompletion(**kwargs: Any) -> SimpleNamespace:
            return response()

        module.acompletion = acompletion  # type: ignore[attr-defined]
        module.supports_response_schema = lambda **kw: True  # type: ignore[attr-defined]


async def test_s00_ac18_default_loader_configures_stub_litellm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LITELLM_LOCAL_MODEL_COST_MAP", raising=False)
    sys.modules.pop("litellm", None)
    finder = _StubFinder()
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])
    try:
        chat = LiteLLMChatModel(
            models=MODELS,
            api_keys={"anthropic": SecretStr("sk-ant-x")},
            prices=PRICES,
            timeout_s=5,
            max_attempts=1,
            seed=1,
        )
        await _call(chat)
        await _call(chat)
        stub = sys.modules["litellm"]
        assert finder.env_at_exec == "True"
        assert stub.telemetry is False and stub.suppress_debug_info is True  # type: ignore[attr-defined]
        for name in ("callbacks", "success_callback", "failure_callback"):
            assert getattr(stub, name) == []
        assert not hasattr(stub, "api_key")  # never a module-level key
        assert finder.executions == 1
    finally:
        sys.modules.pop("litellm", None)


async def test_s00_ac18_api_key_never_leaks(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    leak = "sk-ant-test-LEAK"
    leak2 = "sk-test-LEAK"

    class Leaky(Exception):
        def __init__(self, kwargs: dict[str, Any]) -> None:
            super().__init__(f"auth failed {kwargs['api_key']} body={kwargs.get('messages')}")
            self.request = kwargs
            self.response = SimpleNamespace(headers={}, text=f"echo {kwargs['api_key']}")

    async def acompletion(**kwargs: Any) -> SimpleNamespace:
        raise Leaky(kwargs)

    async def aembedding(**kwargs: Any) -> SimpleNamespace:
        raise Leaky(kwargs)

    chat = LiteLLMChatModel(
        models=MODELS,
        api_keys={"anthropic": SecretStr(leak), "openai": SecretStr(leak2)},
        prices=PRICES,
        timeout_s=5,
        max_attempts=2,
        seed=1,
        loader=lambda: stub_module(acompletion, aembedding=aembedding),
    )
    embedder = LiteLLMEmbedder(
        model="text-embedding-3-small",
        dims=4,
        api_key=SecretStr(leak2),
        prices=PRICES,
        timeout_s=5,
        max_attempts=2,
        seed=1,
        loader=lambda: stub_module(acompletion, aembedding=aembedding),
    )
    caught: list[BaseException] = []
    for coroutine in (_call(chat), embedder.embed(["a"], allowance())):
        try:
            await coroutine
        except m.ModelUnavailable as exc:
            caught.append(exc)
    assert len(caught) == 2
    for exc in caught:
        chain: list[BaseException | None] = [exc, exc.__cause__, exc.__context__]
        for link in chain:
            if link is None:
                continue
            for text in (str(link), repr(link), repr(link.args)):
                assert "LEAK" not in text and leak not in text and leak2 not in text
        assert exc.__cause__ is None and exc.__context__ is None
        assert exc.reason_code == "Leaky"  # the class name only
    assert "LEAK" not in caplog.text
    assert "LEAK" not in repr(chat) and "LEAK" not in repr(embedder)
    assert asyncio.get_running_loop() is not None


def test_s00_ac18_fails_closed_without_provider_key() -> None:
    def build(models: dict[m.ModelRole, str], keys: dict[str, SecretStr]) -> None:
        LiteLLMChatModel(
            models=models,
            api_keys=keys,
            prices=PRICES,
            timeout_s=1,
            max_attempts=1,
            seed=1,
            loader=lambda: stub_module(lambda **kw: None),
        )

    key = {"anthropic": SecretStr("sk-ant-x")}
    build(MODELS, key)
    for models, keys in (
        (MODELS, {}),
        ({"small": "claude-haiku-5-5", "frontier": MODELS["frontier"]}, key),
        ({"small": "mystery/model", "frontier": MODELS["frontier"]}, key),
        ({"small": MODELS["small"], "frontier": "openai/gpt-x"}, key),
    ):
        with pytest.raises(m.ModelUnavailable) as caught:
            build(models, keys)
        assert caught.value.reason_code == "missing_api_key"


def test_s00_ac18_default_loader_pins_provider_loggers(monkeypatch: pytest.MonkeyPatch) -> None:
    from relay_sourcing.adapters import litellm_models

    names = ("LiteLLM", "LiteLLM Router", "httpx", "httpcore", "openai")
    for name in names:
        logging.getLogger(name).setLevel(logging.DEBUG)
    monkeypatch.setitem(sys.modules, "litellm", ModuleType("litellm"))
    litellm_models.default_loader()
    assert all(logging.getLogger(n).level == logging.WARNING for n in names)
