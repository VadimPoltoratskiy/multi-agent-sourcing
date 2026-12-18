"""S00-AC-12: domain contracts validate the spec examples and enforce their invariants."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from relay_sourcing.domain import models as m

EXAMPLES = Path(__file__).parent / "spec_examples"
FILES = sorted(EXAMPLES.glob("*.json"))
A = "9c1e4b7f0a2d6e8b3c5a7f9e1d0b2c4a6e8f0a1b3c5d7e9f1a2b4c6d8e0f1a2b"


def _example(name: str) -> dict[str, Any]:
    payload = json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
    data: dict[str, Any] = payload["data"]
    return data


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_s00_ac12_spec_examples_validate(path: Path) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    model = getattr(m, payload["model"])
    instance = model.model_validate(payload["data"])
    # JSON round trip keeps the value (money as strings, similarity as a number).
    again = model.model_validate(json.loads(instance.model_dump_json(by_alias=True)))
    assert again == instance


def test_s00_ac12_spec_examples_cover_the_listed_models() -> None:
    covered = {json.loads(p.read_text())["model"] for p in FILES}
    expected = {
        "Offer",
        "DroppedOffer",
        "NormalisedOffer",
        "Comparable",
        "Valuation",
        "MarginBreakdown",
        "RiskReport",
        "CriticVerdict",
        "Opportunity",
        "Decision",
        "Buyer",
        "ApprovalCard",
        "DraftPO",
        "Budget",
        "Usage",
        "Allowance",
        "RunRecord",
        "NodeExecution",
        "AlertRecord",
        "BreakerState",
        "KillSwitch",
        "StackerVersion",
        "LearnRow",
        "RunOutcome",
        "RealisedSale",
        "ActivationRecord",
        "EvalRun",
        "SourceConfig",
    }
    assert expected <= covered


def _bad(name: str, **changes: Any) -> dict[str, Any]:
    return {**_example(name), **changes}


@pytest.mark.parametrize(
    ("model", "data"),
    [
        ("MarginBreakdown", _bad("margin_breakdown", expected_margin="66.71")),
        ("MarginBreakdown", _bad("margin_breakdown", expected_margin_total="200.00")),
        ("MarginBreakdown", _bad("margin_breakdown", landed_cost_total="600.00")),
        ("Valuation", _bad("valuation", blended="500.00")),
        ("Valuation", _bad("valuation", spread="14.00")),
        ("Valuation", _bad("valuation", rag_cited_ids=["sh-9999999"])),
        ("Valuation", _bad("valuation", rag_cited_ids=["sh-0004812", "sh-0004812"])),
        ("Decision", _bad("decision_approve", via="system")),
        ("Decision", _bad("decision_approve", buyer_id="system:foo")),
        ("Decision", _bad("decision_approve", buyer_id="system:demo")),
        ("Decision", _bad("decision_demo", buyer_id="b-anna")),
        ("Decision", _bad("decision_expired", via="slack")),
        ("Decision", _bad("decision_expired", action="approve")),
        ("Decision", _bad("decision_edit", quantity=None)),
        ("Decision", _bad("decision_approve", quantity=3)),
        ("Decision", _bad("decision_reject", reason=None)),
        ("Decision", _bad("decision_approve", reason="because")),
        ("RiskReport", _bad("risk_report", passed=True)),
        (
            "RiskReport",
            _bad("risk_report", checks=list(reversed(_example("risk_report")["checks"]))),
        ),
        ("RiskReport", _bad("risk_report", checks=_example("risk_report")["checks"][:5])),
        ("DroppedOffer", _bad("dropped_offer_scout", item_ref=None)),
        ("DroppedOffer", _bad("dropped_offer_scout", stage="value")),
        ("DroppedOffer", _bad("dropped_offer_scout", reason="min_margin")),
        ("DroppedOffer", _bad("dropped_offer_margin_risk", stage="rank")),
        ("Opportunity", _bad("opportunity", category="tv_video")),
        ("Offer", _bad("offer", price="0.00")),
        ("Offer", _bad("offer", price="1.005")),
        ("Offer", _bad("offer", url="ftp://x.test/a")),
        ("Offer", _bad("offer", expires_at="2026-12-20T23:59:59")),
        ("SourceConfig", _bad("source_config_demo", kind="supplier")),
        ("SourceConfig", _bad("source_config_demo", allowed_hosts=["Deals.Example"])),
        ("StackerVersion", _bad("stacker_version_spec02", weights={})),
    ],
)
def test_s00_ac12_invariants_enforced(model: str, data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        getattr(m, model).model_validate(data)


def test_s00_ac12_opportunity_requires_passed_risk() -> None:
    data = _example("opportunity")
    data["risk"] = _example("risk_report")
    data["margin"] = {**data["margin"]}
    with pytest.raises(ValidationError):
        m.Opportunity.model_validate(data)


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_s00_ac12_extra_fields_forbidden(path: Path) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    model = getattr(m, payload["model"])
    with pytest.raises(ValidationError):
        model.model_validate({**payload["data"], "unexpected_field": 1})


def test_s00_ac12_llm_schemas() -> None:
    offer = {
        "title": "t",
        "description": "",
        "price": "1.00",
        "currency": "USD",
        "quantity": 1,
        "condition": "new",
    }
    assert m.ScoutExtraction.model_validate({"offer": offer}).offer is not None
    assert len(m.ScoutExtraction.model_validate({"offer": [offer] * 5}).offer or []) == 5  # type: ignore[arg-type]
    assert m.ScoutExtraction.model_validate({"offer": None}).offer is None
    for bad in (
        {"offer": [offer] * 6},
        {"offer": {**offer, "extra": 1}},
        {"offer": {**offer, "title": "x" * 201}},
        {"offer": {**offer, "currency": "usd"}},
        {"offer": {**offer, "description": "d" * 2001}},
    ):
        with pytest.raises(ValidationError):
            m.ScoutExtraction.model_validate(bad)
    with pytest.raises(ValidationError):
        m.NormaliseOutput.model_validate(
            {
                "title": "t",
                "category": "drones",
                "brand": "b",
                "condition": "new",
                "summary": "s",
                "details": "",
            }
        )
    with pytest.raises(ValidationError):
        m.RagOutput.model_validate({"price": "1.00", "cited_ids": [str(i) for i in range(11)]})
    with pytest.raises(ValidationError):
        m.RagOutput.model_validate({"price": "1.00", "cited_ids": ["a", "a"]})
    with pytest.raises(ValidationError):
        m.CriticOutput.model_validate({"flags": [{"flag": "approve_now", "quote": "q"}]})
    with pytest.raises(ValidationError):
        m.CriticOutput.model_validate({"flags": [{"flag": "bundle", "quote": "q" * 2001}]})
    assert m.CriticOutput.model_validate({"flags": [{"flag": "bundle", "quote": "q" * 2000}]})
    secret = "SECRET-RAW-TEXT-DO-NOT-ECHO"
    with pytest.raises(m.ModelOutputInvalid) as caught:
        m.parse_model_output(m.RagOutput, '{"price": "' + secret + '"}')
    assert secret not in str(caught.value)
    assert secret not in repr(caught.value.args)
    assert caught.value.schema_name == "RagOutput"
    assert caught.value.error_count >= 1


def test_s00_ac12_extracted_offer_sign_allowed() -> None:
    base = {
        "title": "t",
        "description": "",
        "price": "1.00",
        "currency": "USD",
        "quantity": 1,
        "condition": "new",
    }
    ok = m.ExtractedOffer.model_validate({**base, "price": "-5.00", "shipping": "-0.01"})
    assert ok.price == "-5.00"
    for bad in ("+5", "1e3", "NaN", " 5", "1,000"):
        with pytest.raises(ValidationError):
            m.ExtractedOffer.model_validate({**base, "price": bad})
        with pytest.raises(ValidationError):
            m.ExtractedOffer.model_validate({**base, "shipping": bad})


def test_s00_ac12_rag_price_string_or_number() -> None:
    assert m.RagOutput.model_validate_json('{"price": "412.50", "cited_ids": []}').price == Decimal(
        "412.50"
    )
    assert m.RagOutput.model_validate_json('{"price": 412.5, "cited_ids": []}').price == Decimal(
        "412.50"
    )
    assert m.RagOutput.model_validate_json('{"price": 412, "cited_ids": []}').price == Decimal(412)
    for raw in (
        '{"price": true, "cited_ids": []}',
        '{"price": "abc", "cited_ids": []}',
        '{"price": NaN, "cited_ids": []}',
        '{"price": 1e12, "cited_ids": []}',
    ):
        with pytest.raises(ValidationError):
            m.RagOutput.model_validate_json(raw)
    schema = m.RagOutput.model_json_schema()["properties"]["price"]
    assert [branch["type"] for branch in schema["anyOf"]] == ["string", "number"]


def _allowance(tokens: int, cost: str) -> m.Allowance:
    return m.Allowance(
        run_id="run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
        node="value",
        remaining_tokens=tokens,
        remaining_cost_usd=Decimal(cost),
    )


def test_s00_ac12_allowance_after() -> None:
    usage = m.Usage(input_tokens=60, output_tokens=60, cost_usd=Decimal("0.5"), model="fake/small")
    after = _allowance(100, "0.30").after(usage)
    assert after.remaining_tokens == 0
    assert after.remaining_cost_usd == Decimal(0)
    assert _allowance(100, "1.00").after(usage).remaining_tokens == 0
    allowance = _allowance(100, "0.30")
    assert allowance.permits(101, Decimal("1.00")) == "tokens"  # tokens are checked first
    assert allowance.permits(100, Decimal("0.31")) == "cost"
    assert allowance.permits(100, Decimal("0.30")) is None


def test_s00_ac12_usage_totals_models() -> None:
    a = m.Usage(input_tokens=1, output_tokens=2, cost_usd=Decimal("0.1"), model="fake/small")
    b = m.Usage(input_tokens=3, output_tokens=4, cost_usd=Decimal("0.2"), model="fake/frontier")
    refused = m.Usage.refusal("cost", "fake/frontier")
    totals = m.UsageTotals.of([a, a, b, refused])
    assert totals.models == {"fake/small": 2, "fake/frontier": 1}
    assert totals.refused == "cost"
    assert totals.input_tokens == 5
    merged = totals + m.UsageTotals.of([a, b])
    assert merged.models == {"fake/small": 3, "fake/frontier": 2}
    assert merged.refused == "cost"
    assert merged.input_tokens == 9


def _decision(**changes: Any) -> dict[str, Any]:
    base = {
        "offer_id": A,
        "buyer_id": "system:demo",
        "action": "approve",
        "quantity": None,
        "reason": None,
        "decided_at": "2026-12-17T09:00:00Z",
        "via": "demo",
    }
    return {**base, **changes}


def test_s00_ac12_decision_via_demo_any_action() -> None:
    m.Decision.model_validate(_decision())
    m.Decision.model_validate(_decision(action="reject", reason="no"))
    m.Decision.model_validate(_decision(action="edit", quantity=2))
    m.Decision.model_validate(_decision(action="expired", reason="late"))
    with pytest.raises(ValidationError):
        m.Decision.model_validate(_decision(buyer_id="b-anna"))
    with pytest.raises(ValidationError):
        m.Decision.model_validate(_decision(via="slack"))
    with pytest.raises(ValidationError):
        m.Decision.model_validate(_decision(action="edit"))


def test_s00_ac12_risk_check_observed_cap() -> None:
    base = {"rule": "min_margin", "passed": True, "threshold": None, "reason": "ok"}
    assert m.RiskCheck.model_validate({**base, "observed": "x" * 200})
    with pytest.raises(ValidationError):
        m.RiskCheck.model_validate({**base, "observed": "x" * 201})


def test_s00_ac12_decision_config_error_shape() -> None:
    error = m.DecisionConfigError("fees", "conditions.parts.returns_rate", "must be in [0, 1)")
    assert error.to_dict() == {
        "error": "decision_config_invalid",
        "file": "fees",
        "field": "conditions.parts.returns_rate",
        "detail": "must be in [0, 1)",
    }
    with pytest.raises(ValueError, match="fees or risk"):
        m.DecisionConfigError("buyers", "x", "y")


def test_s00_ac12_guard_retry_scope() -> None:
    assert (
        m.TransientError,
        TimeoutError,
        ConnectionError,
        m.ModelTimeout,
    ) == m.GUARD_RETRYABLE
    policy = m.GuardPolicy(node_timeout_s=Decimal(120), node_max_attempts=3)
    assert policy.retry_exempt == frozenset({"approval"})
    assert policy.deadline_exempt == frozenset({"approval", "learn"})


def test_s00_ac12_node_attempts_exhausted_shape() -> None:
    error = m.NodeAttemptsExhausted("approval", "ApprovalActFailed")
    assert (error.node, error.error_type) == ("approval", "ApprovalActFailed")
    assert not isinstance(error, m.TransientError)
    assert not issubclass(m.NodeAttemptsExhausted, m.GUARD_RETRYABLE)
    assert str(error) == "node approval failed: ApprovalActFailed"
    with pytest.raises(ValueError, match="node"):
        m.NodeAttemptsExhausted("unknown_node", "X")
    for bad in ("", "1Bad", "has space", "x" * 65, "a.b"):
        with pytest.raises(ValueError, match="error_type"):
            m.NodeAttemptsExhausted("value", bad)
