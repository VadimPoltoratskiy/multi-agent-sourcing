"""T5: no untrusted text, prices or secrets in spans, logs or alerts (S05-AC-22, 24, 26)."""

import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from relay_sourcing.adapters.alerts import OpsAlerts
from relay_sourcing.adapters.fakes import FakeChat, InMemoryBacking, InMemoryOpsState
from relay_sourcing.adapters.tracing import (
    ATTRIBUTE_KEYS,
    SafeExporter,
    build_telemetry,
    trace_id_for,
)
from relay_sourcing.bootstrap.common import metered_chat

from ._support import (
    CANARIES,
    CANARY_EXCEPTION,
    CANARY_SECRET,
    SOURCE,
    T0,
    Script,
    build_harness,
    usage,
)


def exported(exporter: InMemorySpanExporter) -> str:
    parts: list[str] = []
    for span in exporter.get_finished_spans():
        parts.append(repr(dict(span.attributes or {})))
        parts.append(repr([(e.name, dict(e.attributes or {})) for e in span.events]))
        parts.append(repr(span.status.description))
        parts.append(span.name)
    return "\n".join(parts)


def metered(h: Any, chat: FakeChat) -> None:
    h.chat = metered_chat(
        chat, ops_state=h.ops, telemetry=h.telemetry, now=h.clock, trace_content=False
    )


async def test_s05_ac22_no_content_in_spans_logs_alerts(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(0)
    monkeypatch.setenv("RELAY_FAKE_PROVIDER_SECRET", CANARY_SECRET)
    exporter = InMemorySpanExporter()
    telemetry = build_telemetry("console", False, exporter=exporter)
    backing = InMemoryBacking()
    # Run 1: the full flow with canary content, one failing body (canary exception), a resume.
    chat = FakeChat(mode="scripted", seed=7, cost_per_call=Decimal("0.01"))
    h = build_harness(
        backing=backing,
        telemetry=telemetry,
        chat=chat,
        script=Script(
            canary=True,
            spend_calls=2,
            fail_once={"critic": ValueError(CANARY_EXCEPTION)},
            node_usage={"value": usage(tokens=30, cost="0.02")},
        ),
    )
    metered(h, chat)
    run_id = await h.start()
    with pytest.raises(Exception, match="critic"):
        await h.invoke(run_id)
    await h.resume_none(run_id)
    assert len(h.backing.node_executions) > 8
    # Run 2: a budget stop (alert) with the same canary content.
    chat2 = FakeChat(mode="scripted", seed=7, cost_per_call=Decimal("0.10"))
    h2 = build_harness(
        backing=InMemoryBacking(),
        telemetry=telemetry,
        chat=chat2,
        policy_values={"run_max_cost_usd": "0.25"},
        script=Script(canary=True, spend_calls=5),
    )
    metered(h2, chat2)
    run2 = await h2.start()
    await h2.invoke(run2)
    assert [a[0] for a in h2.alerts.alerts] == ["budget"]
    # Alerts through the real adapter, too.
    store = InMemoryOpsState(backing)
    adapter = OpsAlerts(store, now=h.clock, poster=None, channel=None)
    await adapter.alert(
        "budget",
        f"budget:{run_id}",
        run_id,
        SOURCE,
        {"stop_reason": "budget_cost", "node": "scout"},
    )
    telemetry.flush()
    blob = "\n".join(
        [
            exported(exporter),
            caplog.text,
            repr(h.alerts.alerts),
            repr(h2.alerts.alerts),
            repr([a.model_dump() for a in backing.alerts.values()]),
        ]
    )
    for canary in CANARIES:
        assert canary not in blob, canary
    assert "9.99" not in blob and "7777.77" not in blob
    keys = {key for span in exporter.get_finished_spans() for key in (span.attributes or {})}
    assert keys and keys <= ATTRIBUTE_KEYS
    assert "relay.content.prompt" not in keys


async def test_s05_ac24_one_span_per_node_shared_trace_id() -> None:
    exporter = InMemorySpanExporter()
    script = Script(
        approvals=False,
        fail_once={"value": ValueError("crash")},
        node_usage={"scout": usage(tokens=7)},
    )
    first = build_harness(
        telemetry=build_telemetry("console", False, exporter=exporter), script=script
    )
    run_id = await first.start()
    with pytest.raises(Exception, match="value"):
        await first.invoke(run_id)
    # A second process segment: a new graph and telemetry instance over the same checkpoints.
    second = build_harness(
        telemetry=build_telemetry("console", False, exporter=exporter),
        script=script,
        backing=first.backing,
        saver=first.saver,
    )
    await second.resume_none(run_id)
    assert (await second.state(run_id)).next == ()
    spans = exporter.get_finished_spans()
    rows = first.backing.node_executions
    assert len(spans) == len(rows) and len(rows) >= 9
    assert {span.context.trace_id for span in spans if span.context} == {trace_id_for(run_id)}
    roots = {span.parent.span_id for span in spans if span.parent}
    assert len(roots) == 2  # two process segments, two roots
    scout = next(s for s in spans if s.name == "node.scout")
    attrs = dict(scout.attributes or {})
    assert attrs["relay.run_id"] == run_id and attrs["relay.source"] == SOURCE
    assert (attrs["relay.node"], attrs["relay.step"], attrs["relay.attempt"]) == ("scout", 1, 1)
    assert attrs["relay.outcome"] == "ok" and attrs["gen_ai.usage.input_tokens"] == 7
    assert attrs["gen_ai.request.model"] == "fake/small" and attrs["relay.cost_usd"] == "0.00"
    assert attrs["relay.offer_count_out"] == 2
    failed = [s for s in spans if (s.attributes or {}).get("relay.outcome") == "error"]
    assert len(failed) == 1 and dict(failed[0].attributes or {})["error.type"] == "ValueError"


class Raising(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        raise RuntimeError("boom " + spans[0].name)

    def shutdown(self) -> None:
        return None


class FailingPoster:
    async def post_text(self, channel: str, text: str) -> None:
        raise ConnectionError("slack unreachable " + text[:5])


async def test_s05_ac26_exporter_and_slack_failure_do_not_change_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    SafeExporter._warned = False
    values = {"run_max_tokens": 100}
    script = Script(node_usage={"scout": usage(tokens=150)})
    baseline = build_harness(policy_values=values, script=script)
    base_run = await baseline.start()
    await baseline.invoke(base_run)
    backing = InMemoryBacking()
    alerts = OpsAlerts(
        InMemoryOpsState(backing), now=baseline.clock, poster=FailingPoster(), channel="C-OPS"
    )
    degraded = build_harness(
        policy_values=values,
        script=Script(node_usage={"scout": usage(tokens=150)}),
        backing=backing,
        alerts=alerts,
        telemetry=build_telemetry("console", False, exporter=Raising()),
    )
    run_id = await degraded.start()
    await degraded.invoke(run_id)
    assert (await degraded.state(run_id)).values == (await baseline.state(base_run)).values
    assert len(backing.alerts) == 1
    channels = {r.name.rsplit(".", 1)[-1] for r in caplog.records if r.levelno == logging.WARNING}
    assert {"tracing", "alerts"} <= channels
    tracing_warnings = [r for r in caplog.records if r.name.endswith("tracing")]
    alert_warnings = [r for r in caplog.records if r.name.endswith("alerts") and r.levelno >= 30]
    assert len(tracing_warnings) == 1 and len(alert_warnings) == 1
    assert "boom" not in caplog.text and "slack unreachable" not in caplog.text
    SafeExporter._warned = False
    _ = T0
