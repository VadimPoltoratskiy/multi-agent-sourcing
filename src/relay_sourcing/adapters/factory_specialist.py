"""Pricing specialist through the adapter-factory gateway (ADR-015, SPEC-02 S02-AC-25..32).

SEC-Q3: the response is parsed with a strict schema and only `result_kind == "adapter"` with a
whole-dollar value in range is an estimate; the gateway's fallback value is never used.
SEC-SECRET: the proxy key and secret are sent only as headers to the configured origin (manual,
same-origin redirects; never `follow_redirects`) and appear in no log, error or attribute.
ARCH-04: values arrive as constructor arguments; this is the only module that imports httpx2
in the P02 source.
"""

import asyncio
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit

import httpx2
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator

from relay_sourcing.domain.models import (
    Allowance,
    EstimatorUnavailable,
    NormalisedOffer,
    SpecialistEstimate,
    SpecialistRejected,
    Usage,
)
from relay_sourcing.domain.valuation import factory_fields

log = logging.getLogger("relay_sourcing.factory_specialist")

MAX_RESPONSE_BYTES = 64 * 1024
MAX_HOPS = 3
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_KEEP_METHOD = frozenset({307, 308})
_DEFAULT_PORTS = {"https": 443, "http": 80}
_URL_MESSAGE = "RELAY_FACTORY_GATEWAY_URL must be an https URL without userinfo"
_VALIDATOR_REASONS = frozenset(
    {
        "parse_error",
        "out_of_bounds",
        "not_in_label_set",
        "schema_invalid",
        "too_long",
        "truncated",
        "missing_citation",
        "bad_citation",
        "pii_echo",
        "template_echo",
        "low_confidence",
    }
)
_ENGINE_REASONS = frozenset(
    {
        "adapter_not_served",
        "engine_unavailable",
        "engine_misconfigured",
        "engine_bad_request",
        "engine_bad_response",
    }
)
_DIVERT_REASONS = frozenset({"no_champion", "pointer_unavailable", "champion_report_invalid"})
_TERMINAL_REASONS = frozenset(
    {
        "no_fallback_model",
        "fallback_model_unavailable",
        "frontier_capped",
        "high_pii_requires_ner",
        "frontier_unavailable",
        "frontier_error",
    }
)
_CLOSED = _VALIDATOR_REASONS | _ENGINE_REASONS | _DIVERT_REASONS | _TERMINAL_REASONS | {"ok"}
_SERVED = re.compile(r"[^A-Za-z0-9._-]")


def _in_vocabulary(code: str) -> bool:
    if code in _CLOSED:
        return True
    if code.startswith("deny_overlay:"):
        return len(code) > len("deny_overlay:")
    if code.startswith("fallback_invalid:"):
        return code.removeprefix("fallback_invalid:") in _VALIDATOR_REASONS
    return False


class GatewayResponse(BaseModel):
    """The 200 body of `POST /v1/predict`, contract version 1: all 13 fields, nothing else."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    request_id: str
    domain_id: str
    contract_version: int
    result_kind: Literal["adapter", "fallback", "needs_review"]
    flagged: bool
    value: Any
    served_name: str | None
    adapter_revision: str | None
    reason_code: str
    diverted_by: str | None
    fallback_kind: str | None
    overridden_by: str | None
    passage_ids: list[str]

    @field_validator("reason_code")
    @classmethod
    def _closed(cls, value: str) -> str:
        if not _in_vocabulary(value):
            raise ValueError("reason_code outside the closed vocabulary")
        return value


class _ErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    code: str
    keys: list[str]


class _ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    error: _ErrorDetail


@dataclass(frozen=True)
class _Estimate:
    price: Decimal
    served_name: str


@dataclass(frozen=True)
class _Rejected:
    code: str


@dataclass(frozen=True)
class _Unavailable:
    reason: str


_Outcome = _Estimate | _Rejected | _Unavailable


class _Failed(Exception):
    """Internal: one attempt failed with a closed reason (never carries text from outside)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    return scheme, host, port if port is not None else _DEFAULT_PORTS.get(scheme)


def _validated_base(gateway_url: str) -> str:
    """Strict parse: https, a host, no userinfo, no query, fragment, whitespace or controls."""
    if not isinstance(gateway_url, str) or any(
        ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in gateway_url
    ):
        raise ValueError(_URL_MESSAGE)
    try:
        parts = urlsplit(gateway_url)
        _ = parts.port
    except ValueError:
        raise ValueError(_URL_MESSAGE) from None
    if (
        parts.scheme != "https"
        or not parts.hostname
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
        or "?" in gateway_url
        or "#" in gateway_url
    ):
        raise ValueError(_URL_MESSAGE)
    return gateway_url.rstrip("/")


def validate_gateway_url(gateway_url: str) -> str:
    """Raise `ValueError` (naming the setting, never the value) unless the URL is acceptable."""
    return _validated_base(gateway_url)


class FactorySpecialist:
    """`PriceSpecialist` over the factory gateway."""

    def __init__(
        self,
        *,
        gateway_url: str,
        proxy_key: SecretStr,
        proxy_secret: SecretStr,
        timeout_s: float,
        max_attempts: int,
        backoff_s: tuple[float, ...] = (2.0, 4.0),
        transport: httpx2.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        base = _validated_base(gateway_url)
        self._url = f"{base}/v1/predict"
        self._origin = _origin(self._url)
        self._key = proxy_key
        self._secret = proxy_secret
        self._timeout_s = float(timeout_s)
        self._max_attempts = max_attempts
        self._backoff = backoff_s or (0.0,)
        self._sleep = sleep
        self._client = httpx2.AsyncClient(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx2.Timeout(self._timeout_s),
        )

    def __repr__(self) -> str:
        return "FactorySpecialist(gateway=<configured>)"

    async def aclose(self) -> None:
        await self._client.aclose()

    def _headers(self, with_body: bool) -> dict[str, str]:
        headers = {
            "Modal-Key": self._key.get_secret_value(),
            "Modal-Secret": self._secret.get_secret_value(),
            "Accept": "application/json",
        }
        if with_body:
            headers["Content-Type"] = "application/json"
        return headers

    async def _read_capped(self, response: httpx2.Response) -> bytes:
        data = b""
        async for chunk in response.aiter_bytes():
            data += chunk
            if len(data) > MAX_RESPONSE_BYTES:
                raise _Failed("response_too_large")
        return data

    async def _exchange(self, body: bytes) -> tuple[int, bytes]:
        method, url = "POST", self._url
        content: bytes | None = body
        for hop in range(MAX_HOPS + 1):
            request = self._client.build_request(
                method, url, content=content, headers=self._headers(content is not None)
            )
            response = await self._client.send(request, stream=True)
            try:
                location = response.headers.get("location")
                if response.status_code in _REDIRECTS and location:
                    target = urljoin(str(request.url), location)
                    if _origin(target) != self._origin:
                        raise _Failed("cross_origin_redirect")
                    if hop == MAX_HOPS:
                        raise _Failed("redirect_limit")
                    if response.status_code not in _KEEP_METHOD:
                        method, content = "GET", None
                    url = target
                    continue
                return response.status_code, await self._read_capped(response)
            finally:
                await response.aclose()
        raise _Failed("redirect_limit")

    @staticmethod
    def _error_code(data: bytes) -> str | None:
        try:
            return _ErrorBody.model_validate_json(data).error.code
        except ValidationError:
            return None

    def _classify(self, status: int, data: bytes) -> _Outcome:
        if status == 413:
            code = self._error_code(data)
            return (
                _Rejected("body_too_large")
                if code == "body_too_large"
                else _Unavailable("http_413")
            )
        if status == 422:
            code = self._error_code(data)
            if code in ("invalid_request", "unknown_field"):
                return _Rejected(code)
            return _Unavailable("http_422")
        if status != 200:
            return _Unavailable(f"http_{status}")
        try:
            response = GatewayResponse.model_validate_json(data)
        except ValidationError:
            return _Unavailable("response_schema")
        if response.domain_id != "pricing" or response.contract_version != 1:
            return _Unavailable("contract_mismatch")
        if response.result_kind != "adapter":
            if response.diverted_by in _VALIDATOR_REASONS:
                return _Rejected(str(response.diverted_by))
            return _Unavailable(response.reason_code)
        value = response.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or value != int(value)
            or not 1 <= int(value) <= 99999
        ):
            return _Unavailable("invalid_value")
        served = _SERVED.sub("", response.served_name or "pricing")[:80] or "pricing"
        return _Estimate(Decimal(int(value)).quantize(Decimal("0.01")), served)

    async def _attempt(self, body: bytes, offer_id: str, attempt: int) -> _Outcome:
        try:
            async with asyncio.timeout(self._timeout_s):
                status, data = await self._exchange(body)
        except _Failed as failure:
            outcome: _Outcome = _Unavailable(failure.reason)
            status = 0
        except (httpx2.HTTPError, TimeoutError, OSError):
            outcome = _Unavailable("transport")
            status = 0
        else:
            outcome = self._classify(status, data)
        log.info(
            "factory specialist attempt offer_id=%s attempt=%d status=%d outcome=%s",
            offer_id,
            attempt,
            status,
            type(outcome).__name__.lstrip("_").lower(),
        )
        return outcome

    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> SpecialistEstimate:
        body = _json_body(offer)
        last = "transport"
        for attempt in range(1, self._max_attempts + 1):
            outcome = await self._attempt(body, offer.offer_id, attempt)
            if isinstance(outcome, _Estimate):
                return SpecialistEstimate(
                    price=outcome.price, usage=Usage.zero(f"factory/{outcome.served_name}")
                )
            if isinstance(outcome, _Rejected):
                raise SpecialistRejected(outcome.code)
            last = outcome.reason
            if attempt < self._max_attempts:
                await self._sleep(self._backoff[min(attempt - 1, len(self._backoff) - 1)])
        raise EstimatorUnavailable("specialist", last)


def _json_body(offer: NormalisedOffer) -> bytes:
    return json.dumps(
        {"domain_id": "pricing", "fields": factory_fields(offer)}, separators=(",", ":")
    ).encode("utf-8")
