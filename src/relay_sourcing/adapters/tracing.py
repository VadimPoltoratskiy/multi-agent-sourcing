"""OpenTelemetry `Telemetry` adapter (A7, SPEC-05 span table, SEC-TRACE). No `config` import.

One `TracerProvider` per adapter instance, never the global one (no state leaks across tests).
Every span of a run shares one trace id derived from the `run_id`; each process segment is its
own root. Only allow-listed attribute keys with closed-shape values leave the process; prompt
and response content only with `trace_content` (masked, capped).
"""

import contextlib
import hashlib
import logging
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Literal

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from relay_sourcing.domain.models import LedgerOutcome
from relay_sourcing.domain.text import mask_secrets

_log = logging.getLogger(__name__)

LANGSMITH_OTLP_ENDPOINT = "https://api.smith.langchain.com/otel/v1/traces"
CONTENT_CAP = 4000

# The one attribute table (SPEC-05). Anything else is dropped and counted.
ATTRIBUTE_KEYS: frozenset[str] = frozenset(
    {
        "relay.run_id",
        "relay.source",
        "relay.node",
        "relay.step",
        "relay.attempt",
        "relay.outcome",
        "relay.stop_reason",
        "relay.offer_id",
        "relay.offer_count_in",
        "relay.offer_count_out",
        "relay.dropped_count",
        "relay.rule",
        "relay.reason_code",
        "relay.stacker_version",
        "relay.cost_usd",
        "relay.budget.remaining_tokens",
        "relay.budget.remaining_cost_usd",
        "gen_ai.request.model",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "error.type",
    }
)
CONTENT_KEYS: frozenset[str] = frozenset({"relay.content.prompt", "relay.content.response"})
_CODE_KEYS = frozenset({"relay.rule", "relay.reason_code"})
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_.:/=,+@-]{0,200}$")
_SLACK_KEYS = re.compile(
    r"""(?i)(["']?(?:response_url|trigger_id|token)["']?\s*[:=]\s*["']?)[^\s"',}]+"""
)


def _hash_int(text: str, nbytes: int) -> int:
    value = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:nbytes], "big")
    return value or 1


def trace_id_for(run_id: str) -> int:
    """The trace id of a run: the first 16 bytes of `sha256(run_id)`, never zero (S05-AC-24)."""
    return _hash_int(run_id, 16)


def _clean_content(text: str) -> str:
    return _SLACK_KEYS.sub(r"\1[REDACTED]", mask_secrets(text))[:CONTENT_CAP]


class SafeExporter(SpanExporter):
    """An export failure logs one payload-free warning per process and never raises (S05-AC-26)."""

    _warned = False

    def __init__(self, inner: SpanExporter) -> None:
        self.inner = inner

    def _warn(self, reason: str) -> None:
        if not SafeExporter._warned:
            SafeExporter._warned = True
            _log.warning("trace export failed: %s", reason)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            result = self.inner.export(spans)
        except Exception as exc:
            self._warn(type(exc).__name__)
            return SpanExportResult.FAILURE
        if result is not SpanExportResult.SUCCESS:
            self._warn("export_failure")
        return result

    def shutdown(self) -> None:
        try:
            self.inner.shutdown()
        except Exception as exc:
            self._warn(type(exc).__name__)

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        try:
            return self.inner.force_flush(timeout_millis)
        except Exception as exc:
            self._warn(type(exc).__name__)
            return False


class _Handle:
    def __init__(self, span: trace.Span, telemetry: "OtelTelemetry") -> None:
        self._span = span
        self._telemetry = telemetry

    def set(self, key: str, value: str | int | bool | Decimal) -> None:
        if key not in ATTRIBUTE_KEYS and key not in CONTENT_KEYS:
            self._telemetry.dropped_attributes += 1
            return
        clean: str | int | bool
        if isinstance(value, Decimal):
            clean = format(value, "f")
        elif isinstance(value, (bool, int)):
            clean = value
        elif key in CONTENT_KEYS:
            clean = _clean_content(value)
        elif key in _CODE_KEYS:
            if not _CODE.match(value):
                self._telemetry.dropped_attributes += 1
                return
            clean = value
        elif _TOKEN.match(value):
            clean = value
        else:
            self._telemetry.dropped_attributes += 1
            return
        self._span.set_attribute(key, clean)

    def outcome(self, value: LedgerOutcome) -> None:
        self.set("relay.outcome", value)

    def error(self, type_name: str, reason_code: str) -> None:
        self.set("error.type", type_name)
        self.set("relay.reason_code", reason_code)


class _NoopHandle:
    def set(self, key: str, value: str | int | bool | Decimal) -> None:
        return None

    def outcome(self, value: LedgerOutcome) -> None:
        return None

    def error(self, type_name: str, reason_code: str) -> None:
        return None


_CURRENT: ContextVar[_Handle | None] = ContextVar("relay_current_span", default=None)


class NoopTelemetry:
    dropped_attributes = 0

    @contextmanager
    def span(
        self, node: str, run_id: str, *, source: str, step: int, attempt: int
    ) -> Iterator[_NoopHandle]:
        yield _NoopHandle()

    def record_content(self, prompt: str | None, response: str | None) -> None:
        return None

    def flush(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


class OtelTelemetry:
    def __init__(
        self,
        exporter: SpanExporter,
        *,
        trace_content: bool,
        simple: bool,
        segment: str | None = None,
    ) -> None:
        self.exporter = exporter
        self.trace_content = trace_content
        self.dropped_attributes = 0
        self._segment = segment or os.urandom(8).hex()
        safe = SafeExporter(exporter)
        self._provider = TracerProvider(resource=Resource.create({"service.name": "relay"}))
        self._provider.add_span_processor(
            SimpleSpanProcessor(safe) if simple else BatchSpanProcessor(safe)
        )
        self._tracer = self._provider.get_tracer("relay_sourcing")

    @contextmanager
    def span(
        self, node: str, run_id: str, *, source: str, step: int, attempt: int
    ) -> Iterator[_Handle]:
        parent = NonRecordingSpan(
            SpanContext(
                trace_id=trace_id_for(run_id),
                span_id=_hash_int(f"{run_id}|{self._segment}", 8),
                is_remote=True,
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
            )
        )
        context = trace.set_span_in_context(parent)
        # No exception text may reach a span: record_exception and the status description off.
        with self._tracer.start_as_current_span(
            f"node.{node}", context=context, record_exception=False, set_status_on_exception=False
        ) as otel_span:
            handle = _Handle(otel_span, self)
            handle.set("relay.run_id", run_id)
            handle.set("relay.source", source)
            handle.set("relay.node", node)
            handle.set("relay.step", step)
            handle.set("relay.attempt", attempt)
            token = _CURRENT.set(handle)
            try:
                yield handle
            finally:
                with contextlib.suppress(ValueError):
                    _CURRENT.reset(token)

    def record_content(self, prompt: str | None, response: str | None) -> None:
        handle = _CURRENT.get()
        if not self.trace_content or handle is None:
            return
        if prompt is not None:
            handle.set("relay.content.prompt", prompt)
        if response is not None:
            handle.set("relay.content.response", response)

    def flush(self) -> None:
        self._provider.force_flush()

    def shutdown(self) -> None:
        self._provider.shutdown()


TracingMode = Literal["off", "console", "otlp", "langsmith"]


def build_telemetry(
    mode: TracingMode,
    trace_content: bool,
    *,
    langsmith_api_key: str | None = None,
    exporter: SpanExporter | None = None,
    otlp_endpoint: str | None = None,
    otlp_headers: Mapping[str, str] | None = None,
) -> OtelTelemetry | NoopTelemetry:
    """Build the telemetry for a mode. A missing LangSmith key disables tracing, not the run."""
    if mode == "off":
        return NoopTelemetry()
    if mode == "console":
        return OtelTelemetry(
            exporter or ConsoleSpanExporter(), trace_content=trace_content, simple=True
        )
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    if mode == "otlp":
        built = exporter or OTLPSpanExporter(
            endpoint=otlp_endpoint, headers=dict(otlp_headers) if otlp_headers else None
        )
        return OtelTelemetry(built, trace_content=trace_content, simple=exporter is not None)
    if not langsmith_api_key:
        _log.warning("langsmith tracing requested without an API key: tracing is off")
        return NoopTelemetry()
    built = exporter or OTLPSpanExporter(
        endpoint=LANGSMITH_OTLP_ENDPOINT, headers={"x-api-key": langsmith_api_key}
    )
    return OtelTelemetry(built, trace_content=trace_content, simple=exporter is not None)
