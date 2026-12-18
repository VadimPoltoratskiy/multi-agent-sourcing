"""S05-AC-25 (live, opt-in): spans reach LangSmith's OTLP endpoint and carry no content."""

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

from relay_sourcing.adapters.tracing import LANGSMITH_OTLP_ENDPOINT, build_telemetry
from relay_sourcing.config import PolicySettings, WorkerSettings

_PATH = Path(__file__).resolve().parents[1] / "unit" / "ops" / "_support.py"
_SPEC = importlib.util.spec_from_file_location("ops_support_live", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
support = importlib.util.module_from_spec(_SPEC)
sys.modules["ops_support_live"] = support
_SPEC.loader.exec_module(support)


class Reporting(SpanExporter):
    """Forwards to the real exporter and remembers every result and span."""

    def __init__(self, inner: SpanExporter) -> None:
        self.inner = inner
        self.results: list[SpanExportResult] = []
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        result = self.inner.export(spans)
        self.results.append(result)
        return result

    def shutdown(self) -> None:
        self.inner.shutdown()


@pytest.mark.live
async def test_s05_ac25_langsmith_live(
    live_worker_settings: WorkerSettings, live_policy: PolicySettings
) -> None:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    key = live_worker_settings.langsmith_api_key
    if key is None:
        pytest.skip("RELAY_LANGSMITH_API_KEY is not configured")
    reporting = Reporting(
        OTLPSpanExporter(
            endpoint=LANGSMITH_OTLP_ENDPOINT, headers={"x-api-key": key.get_secret_value()}
        )
    )
    telemetry = build_telemetry(
        "langsmith", False, langsmith_api_key=key.get_secret_value(), exporter=reporting
    )
    h = support.build_harness(telemetry=telemetry, script=support.Script(approvals=False))
    run_id = await h.start()
    await h.invoke(run_id)
    telemetry.flush()  # type: ignore[union-attr]
    assert reporting.spans and all(r is SpanExportResult.SUCCESS for r in reporting.results)
    for span in reporting.spans:
        assert not [k for k in (span.attributes or {}) if str(k).startswith("relay.content.")]
    assert live_policy.tracing in ("off", "console", "otlp", "langsmith")
