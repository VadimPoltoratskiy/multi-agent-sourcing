"""T3: the OpenTelemetry adapter (S05-AC-22 allow-list, 23 masking, 24 trace identity, 26)."""

import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from relay_sourcing.adapters.tracing import (
    ATTRIBUTE_KEYS,
    CONTENT_KEYS,
    NoopTelemetry,
    OtelTelemetry,
    SafeExporter,
    build_telemetry,
    trace_id_for,
)

RUN = "run:feed:demo-deals:2026-12-17T09:00:00.000000Z"
SECRETS = (
    "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUV",
    "xoxb-123-456-abcdef",
    "lsv2_pt_abcdef123456",
    "postgres://u:p@h/db",
)


def make(trace_content: bool, **kwargs: Any) -> tuple[OtelTelemetry, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    telemetry = build_telemetry("console", trace_content, exporter=exporter, **kwargs)
    assert isinstance(telemetry, OtelTelemetry)
    return telemetry, exporter


def test_s05_ac23_trace_content_masked() -> None:
    telemetry, exporter = make(True)
    prompt = " ".join(SECRETS) + " response_url=https://hooks.slack.test/abc " + "x" * 6000
    with telemetry.span("scout", RUN, source="feed:demo-deals", step=1, attempt=1):
        telemetry.record_content(prompt, "answer " + SECRETS[0])
    (span,) = exporter.get_finished_spans()
    attrs = dict(span.attributes or {})
    text = str(attrs["relay.content.prompt"])
    assert len(text) <= 4000 and len(str(attrs["relay.content.response"])) <= 4000
    for secret in SECRETS:
        assert secret not in text and secret not in str(attrs["relay.content.response"])
    assert "hooks.slack.test" not in text and "[REDACTED]" in text
    off, off_exporter = make(False)
    with off.span("scout", RUN, source="feed:demo-deals", step=1, attempt=1):
        off.record_content(prompt, "answer")
    (plain,) = off_exporter.get_finished_spans()
    assert not set(plain.attributes or {}) & CONTENT_KEYS


def test_s05_ac24_trace_id_derived_from_run_id_across_segments() -> None:
    first, first_exporter = make(False)
    second, second_exporter = make(False)
    for telemetry in (first, second):
        with telemetry.span("scout", RUN, source="feed:demo-deals", step=1, attempt=1):
            pass
    (a,) = first_exporter.get_finished_spans()
    (b,) = second_exporter.get_finished_spans()
    assert a.context is not None and b.context is not None
    assert a.context.trace_id == b.context.trace_id == trace_id_for(RUN)
    assert a.parent is not None and b.parent is not None
    assert a.parent.span_id != b.parent.span_id  # each segment is its own root
    assert a.name == "node.scout"
    other = RUN.replace("09:00:00", "09:30:00")
    assert trace_id_for(other) != trace_id_for(RUN)


def test_s05_ac22_attribute_allow_list_enforced() -> None:
    telemetry, exporter = make(False)
    with telemetry.span("value", RUN, source="feed:demo-deals", step=2, attempt=1) as span:
        span.set("relay.cost_usd", Decimal("0.0153"))
        span.set("relay.offer_title", "Planted Title With Spaces")  # not allow-listed
        span.set("relay.reason_code", "Free text with spaces and CANARY")
        span.set("relay.rule", "min_margin")
        span.set("relay.stop_reason", "free text canary")
        span.set("gen_ai.request.model", "fake/small")
        span.set("relay.step", 3)
        span.outcome("ok")
        span.error("ValueError", "node_error")
    (finished,) = exporter.get_finished_spans()
    attrs = dict(finished.attributes or {})
    assert set(attrs) <= ATTRIBUTE_KEYS
    assert attrs["relay.cost_usd"] == "0.0153" and attrs["relay.rule"] == "min_margin"
    assert "relay.offer_title" not in attrs
    assert (
        attrs["relay.reason_code"] == "node_error"
    )  # the free-text one was dropped, then replaced
    assert "relay.stop_reason" not in attrs
    assert telemetry.dropped_attributes == 3
    assert not finished.events and finished.status.description is None


def test_exception_text_never_recorded_on_span() -> None:
    telemetry, exporter = make(False)
    with (
        pytest.raises(ValueError),
        telemetry.span("scout", RUN, source="feed:demo-deals", step=0, attempt=1),
    ):
        raise ValueError("CANARY-SECRET-MESSAGE")
    (span,) = exporter.get_finished_spans()
    assert not span.events and "CANARY" not in repr(span.status.description)


class Raising(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        raise RuntimeError("SECRET-PAYLOAD " + spans[0].name)

    def shutdown(self) -> None:
        return None


class Failing(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        return None


def test_s05_ac26_exporter_failure_logged_without_payload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    SafeExporter._warned = False
    caplog.set_level(logging.DEBUG)
    for exporter in (Raising(), Failing()):
        telemetry = build_telemetry("console", True, exporter=exporter)
        for _ in range(3):
            with telemetry.span("scout", RUN, source="feed:demo-deals", step=1, attempt=1) as span:
                span.set("relay.cost_usd", Decimal("9.99"))
    warnings = [
        r for r in caplog.records if r.name.endswith("tracing") and r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1  # one warning per process
    assert "SECRET-PAYLOAD" not in caplog.text and "9.99" not in caplog.text
    assert "RuntimeError" in warnings[0].getMessage()
    SafeExporter._warned = False


def test_off_mode_builds_no_provider_and_missing_key_is_noop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert isinstance(build_telemetry("off", False), NoopTelemetry)
    with build_telemetry("off", True).span(
        "scout", RUN, source="feed:demo-deals", step=1, attempt=1
    ) as span:
        span.set("anything", 1)
        span.outcome("ok")
    assert isinstance(build_telemetry("langsmith", False), NoopTelemetry)
    assert "without an API key" in caplog.text


def test_otlp_and_langsmith_exporters_are_constructed_not_called() -> None:
    langsmith = build_telemetry("langsmith", False, langsmith_api_key="lsv2_pt_testkey")
    assert isinstance(langsmith, OtelTelemetry)
    exporter: Any = langsmith.exporter
    assert exporter._endpoint == "https://api.smith.langchain.com/otel/v1/traces"
    assert exporter._client._headers["x-api-key"] == "lsv2_pt_testkey"
    assert not {"langsmith-project", "x-langsmith-project"} & set(exporter._client._headers)
    otlp = build_telemetry(
        "otlp", False, otlp_endpoint="http://127.0.0.1:4318/v1/traces", otlp_headers={"a": "b"}
    )
    assert isinstance(otlp, OtelTelemetry)
    assert otlp.exporter._endpoint == "http://127.0.0.1:4318/v1/traces"  # type: ignore[attr-defined]
