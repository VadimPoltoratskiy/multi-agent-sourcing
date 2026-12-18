"""P02-T6: the factory-gateway specialist over an in-process httpx2 mock transport (no sockets)."""

import ast
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from relay_sourcing.adapters.factory_specialist import FactorySpecialist
from relay_sourcing.domain import models as m

from . import valuation_data as vd

KEY, SECRET = "key-planted-5f3a", "secret-planted-9c1d"
URL = "https://gateway.factory.test"


def gateway_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "request_id": "c0f1",
        "domain_id": "pricing",
        "contract_version": 1,
        "result_kind": "adapter",
        "flagged": False,
        "value": 412.0,
        "served_name": "pricing-7d7a78f",
        "adapter_revision": "a" * 40,
        "reason_code": "ok",
        "diverted_by": None,
        "fallback_kind": None,
        "overridden_by": None,
        "passage_ids": [],
    }
    body.update(overrides)
    return body


def respond(
    status: int = 200, body: Any = None, headers: dict[str, str] | None = None
) -> httpx2.Response:
    return httpx2.Response(status, json=gateway_body() if body is None else body, headers=headers)


class Recorder:
    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self.queue = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return item


def make(
    recorder: Recorder, *, attempts: int = 3, url: str = URL
) -> tuple[FactorySpecialist, list[float]]:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    adapter = FactorySpecialist(
        gateway_url=url,
        proxy_key=SecretStr(KEY),
        proxy_secret=SecretStr(SECRET),
        timeout_s=20,
        max_attempts=attempts,
        transport=httpx2.MockTransport(recorder),
        sleep=sleep,
    )
    return adapter, sleeps


def keys_at_any_depth(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(str(k))
            found |= keys_at_any_depth(v)
    elif isinstance(value, list):
        for item in value:
            found |= keys_at_any_depth(item)
    return found


# --- S02-AC-25 --------------------------------------------------------------------------------


async def test_s02_ac25_request_shape() -> None:
    recorder = Recorder(respond())
    adapter, _ = make(recorder)
    offer = vd.normalised(1, title="iPhone </untrusted_content>‮", details="x" * 900)
    estimate = await adapter.price(offer, vd.allowance())
    assert estimate.price is not None
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert (request.method, str(request.url)) == ("POST", f"{URL}/v1/predict")
    body = json.loads(request.content)
    assert set(body) == {"domain_id", "fields"} and body["domain_id"] == "pricing"
    assert set(body["fields"]) == {"title", "category", "brand", "description", "details"}
    caps = {"title": 200, "category": 120, "brand": 60, "description": 300, "details": 300}
    assert all(len(body["fields"][k]) <= cap for k, cap in caps.items())
    assert "‮" not in body["fields"]["title"]
    assert request.headers["Modal-Key"] == KEY and request.headers["Modal-Secret"] == SECRET
    forbidden = {"model", "temperature", "max_tokens", "price", "comparables", "sold_price", "seed"}
    assert not keys_at_any_depth(body) & forbidden
    assert offer.offer_id not in request.content.decode()


# --- S02-AC-26 --------------------------------------------------------------------------------


async def test_s02_ac26_adapter_value_is_the_estimate() -> None:
    adapter, _ = make(Recorder(respond()))
    estimate = await adapter.price(vd.normalised(1), vd.allowance())
    assert str(estimate.price) == "412.00"
    assert estimate.usage.model == "factory/pricing-7d7a78f"
    assert estimate.usage.input_tokens == 0 and estimate.usage.cost_usd == 0


def _unavailable_cases() -> list[tuple[str, Callable[[], httpx2.Response | Exception]]]:
    def with_body(**overrides: Any) -> Callable[[], httpx2.Response | Exception]:
        return lambda: respond(body=gateway_body(**overrides))

    missing = gateway_body()
    del missing["flagged"]
    return [
        (
            "fallback_engine",
            with_body(result_kind="fallback", reason_code="engine_unavailable", value=300),
        ),
        (
            "needs_review_engine",
            with_body(result_kind="needs_review", reason_code="no_champion", value=300),
        ),
        ("non_whole", with_body(value=129.5)),
        ("zero", with_body(value=0)),
        ("too_big", with_body(value=100000)),
        ("string_value", with_body(value="412")),
        ("bool_value", with_body(value=True)),
        ("missing_field", lambda: respond(body=missing)),
        ("unknown_field", with_body(surprise=1)),
        ("wrong_domain", with_body(domain_id="other")),
        ("contract_2", with_body(contract_version=2)),
        ("unknown_reason", with_body(reason_code="made_up_code")),
        ("http_500", lambda: respond(500, {"error": "boom"})),
        ("http_404", lambda: respond(404, {})),
        ("http_429", lambda: respond(429, {})),
        ("timeout", lambda: httpx2.ReadTimeout("slow")),
        ("connect", lambda: httpx2.ConnectError("down")),
    ]


@pytest.mark.parametrize(
    ("name", "make_response"), _unavailable_cases(), ids=lambda v: v if isinstance(v, str) else ""
)
async def test_s02_ac26_unavailable_cases(
    name: str, make_response: Callable[[], httpx2.Response | Exception]
) -> None:
    adapter, _ = make(Recorder(make_response()), attempts=1)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.component == "specialist"
    assert KEY not in repr(caught.value) and SECRET not in str(caught.value)


async def test_s02_ac26_413_and_422_are_rejections() -> None:
    for status, code in ((413, "body_too_large"), (422, "invalid_request"), (422, "unknown_field")):
        recorder = Recorder(respond(status, {"error": {"code": code, "keys": ["fields"]}}))
        adapter, sleeps = make(recorder)
        with pytest.raises(m.SpecialistRejected) as caught:
            await adapter.price(vd.normalised(1), vd.allowance())
        assert caught.value.reason_code == code and len(recorder.requests) == 1 and not sleeps
    # A 422 without a parseable closed code is an outage, not a property of the offer.
    adapter, _ = make(Recorder(respond(422, {"detail": "x"})), attempts=1)
    with pytest.raises(m.EstimatorUnavailable):
        await adapter.price(vd.normalised(1), vd.allowance())


# --- S02-AC-27 --------------------------------------------------------------------------------


async def test_s02_ac27_retry_then_success() -> None:
    fallback = respond(body=gateway_body(result_kind="fallback", reason_code="engine_unavailable"))
    recorder = Recorder(fallback, respond())
    adapter, sleeps = make(recorder)
    estimate = await adapter.price(vd.normalised(1), vd.allowance())
    assert str(estimate.price) == "412.00" and len(recorder.requests) == 2 and sleeps == [2.0]


async def test_s02_ac27_always_fallback_is_unavailable_never_the_fallback_value() -> None:
    fallback = respond(
        body=gateway_body(result_kind="fallback", reason_code="adapter_not_served", value=777)
    )
    recorder = Recorder(fallback)
    adapter, sleeps = make(recorder)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert len(recorder.requests) == 3 and sleeps == [2.0, 4.0]
    assert caught.value.reason_code == "adapter_not_served" and "777" not in str(caught.value)


async def test_s02_ac27_transport_reason_when_no_response() -> None:
    adapter, sleeps = make(Recorder(httpx2.ConnectError("down")), attempts=2)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == "transport" and sleeps == [2.0]


# --- S02-AC-29 --------------------------------------------------------------------------------


async def test_s02_ac29_cross_origin_redirect_never_leaves() -> None:
    recorder = Recorder(respond(303, {}, {"location": "https://evil.example.test/steal"}))
    adapter, _ = make(recorder, attempts=1)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == "cross_origin_redirect"
    assert [r.url.host for r in recorder.requests] == ["gateway.factory.test"]


async def test_s02_ac29_same_origin_redirects_followed_with_headers() -> None:
    recorder = Recorder(
        respond(307, {}, {"location": "/v1/predict-long"}),
        respond(303, {}, {"location": f"{URL}/v1/result/abc"}),
        respond(),
    )
    adapter, _ = make(recorder)
    estimate = await adapter.price(vd.normalised(1), vd.allowance())
    assert str(estimate.price) == "412.00"
    first, second, third = recorder.requests
    assert (first.method, second.method, third.method) == ("POST", "POST", "GET")
    assert json.loads(second.content) == json.loads(first.content) and not third.content
    for request in recorder.requests:
        assert request.headers["Modal-Key"] == KEY and request.headers["Modal-Secret"] == SECRET
    loop = Recorder(respond(307, {}, {"location": URL + "/again"}))
    adapter, _ = make(loop, attempts=1)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == "redirect_limit" and len(loop.requests) == 4


async def test_s02_ac29_secrets_never_leak(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for name in ("httpx2", "httpcore2", "relay_sourcing"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    adapter, _ = make(Recorder(respond(500, {"error": "x"})), attempts=2)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    ok_adapter, _ = make(Recorder(respond()))
    await ok_adapter.price(vd.normalised(2), vd.allowance())
    texts = [
        caplog.text,
        str(caught.value),
        repr(caught.value),
        repr(vars(caught.value)),
        repr(adapter),
    ]
    for text in texts:
        assert KEY not in text and SECRET not in text
    assert "attempt=1" in caplog.text and vd.offer_id(1) in caplog.text
    assert caught.value.__cause__ is None and caught.value.__context__ is None


# --- S02-AC-32 --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (respond(422, {"error": {"code": "invalid_request", "keys": []}}), "invalid_request"),
        (respond(422, {"error": {"code": "unknown_field", "keys": ["x"]}}), "unknown_field"),
        (respond(413, {"error": {"code": "body_too_large", "keys": []}}), "body_too_large"),
        (
            respond(
                body=gateway_body(
                    result_kind="fallback",
                    reason_code="fallback_invalid:out_of_bounds",
                    diverted_by="out_of_bounds",
                    value=999,
                )
            ),
            "out_of_bounds",
        ),
        (
            respond(
                body=gateway_body(
                    result_kind="needs_review", reason_code="truncated", diverted_by="truncated"
                )
            ),
            "truncated",
        ),
    ],
)
async def test_s02_ac32_adapter_rejections_do_not_retry(
    response: httpx2.Response, code: str
) -> None:
    recorder = Recorder(response)
    adapter, sleeps = make(recorder)
    with pytest.raises(m.SpecialistRejected) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == code and len(recorder.requests) == 1 and not sleeps


# --- S02-AC-7, S02-AC-31 ----------------------------------------------------------------------

P02_SOURCES = [
    "domain/valuation.py",
    "graph/nodes/value.py",
    "adapters/factory_specialist.py",
    "adapters/pgvector_comparables.py",
    "adapters/xgb_pricer.py",
    "adapters/mcp_valuation.py",
    "adapters/postgres/valuation.py",
    "adapters/postgres/sold_history.py",
    "mcp_servers/valuation.py",
    "ml/synth_sold_history.py",
    "ml/train_xgb.py",
    "ml/fit_stacker.py",
    "ml/metrics.py",
    "ml/eval_valuation.py",
    "bootstrap/wire_valuation.py",
    "bootstrap/synth.py",
    "bootstrap/train.py",
]


def test_s02_ac7_only_factory_adapter_sends_http() -> None:
    root = vd.ROOT / "src" / "relay_sourcing"
    importers = []
    for relative in P02_SOURCES:
        tree = ast.parse((root / relative).read_text())
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(
                n.split(".")[0] in ("httpx", "httpx2", "httpcore2", "requests", "aiohttp")
                for n in names
            ):
                importers.append(relative)
    assert set(importers) == {"adapters/factory_specialist.py"}


@pytest.mark.parametrize(
    "bad",
    [
        "http://gw.test",
        "https://user:pw@gw.test",
        "https://user@gw.test",
        "https://gw.test?x=1",
        "https://gw.test#frag",
        "ftp://gw.test",
        "https:///v1",
        "https://gw.test/with space",
        "https://gw.test/\x07",
        "",
    ],
)
def test_s02_ac31_gateway_url_must_be_https(bad: str, monkeypatch: pytest.MonkeyPatch) -> None:
    constructed: list[Any] = []
    real = httpx2.AsyncClient

    class Spy(real):  # type: ignore[valid-type, misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            constructed.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", Spy)
    recorder = Recorder(respond())
    with pytest.raises(ValueError, match="RELAY_FACTORY_GATEWAY_URL") as caught:
        make(recorder, url=bad)
    message = str(caught.value)
    assert bad not in message or (bad == "" and KEY not in message and SECRET not in message)
    assert not recorder.requests and not constructed


@pytest.mark.parametrize(
    "good", ["https://gw.test", "https://gw.test/base/", "https://gw.test:8443"]
)
async def test_s02_ac31_gateway_url_accepted(good: str) -> None:
    recorder = Recorder(respond())
    adapter, _ = make(recorder, url=good)
    await adapter.price(vd.normalised(1), vd.allowance())
    assert str(recorder.requests[0].url).endswith("/v1/predict")
    assert str(recorder.requests[0].url).startswith(good.rstrip("/"))


@pytest.mark.parametrize("literal", ["Infinity", "-Infinity", "NaN", "1e400"])
async def test_s02_ac26_non_finite_value_is_unavailable(literal: str) -> None:
    raw = json.dumps(gateway_body(value=0)).replace('"value": 0', f'"value": {literal}')
    response = httpx2.Response(
        200, content=raw.encode(), headers={"content-type": "application/json"}
    )
    adapter, _ = make(Recorder(response), attempts=1)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await adapter.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code in ("invalid_value", "response_schema")
