"""S00-AC-3: `relay demo` with fakes and the decision path (A12, CROSS-PLAN P24)."""

import re
from typing import Any

import pytest

from relay_sourcing import config as c
from relay_sourcing.bootstrap import common, demo, resume
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import make_run_id

pytestmark = pytest.mark.whole_tree

SUMMARY = re.compile(
    r"^demo run=(?P<run>run:\S+) opportunities=(?P<opps>\d+) approved=(?P<approved>\d+) "
    r"draft_pos=(?P<pos>\d+) status=(?P<status>\w+)(?: pending=(?P<pending>\S+))?$"
)


def _summary(out: str) -> re.Match[str]:
    match = SUMMARY.match(out.strip().splitlines()[-1])
    assert match, out
    return match


async def _runtime_after_run(**policy: Any) -> tuple[Any, Any, list[m.Opportunity], str]:
    runtime_cm = common.open_runtime(
        settings=c.WorkerSettings(_env_file=None),
        mode="demo",
        postgres=False,
        policy=c.PolicySettings(_env_file=None, **policy),
    )
    runtime = await runtime_cm.__aenter__()
    run_id = make_run_id("feed:demo-deals", runtime.now())
    output = await common.run_graph(
        runtime.graph,
        {"run_id": run_id, "source": "feed:demo-deals"},
        runtime.run_config(run_id),
    )
    return runtime_cm, runtime, list(output.value["opportunities"]), run_id


def test_s00_ac3_demo_approve_all_one_po_per_approved_offer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    requests: list[m.DecisionRequest] = []
    real = resume.make_decision_path

    def recording(rt: Any) -> Any:
        path = real(rt)

        async def spy(request: m.DecisionRequest) -> m.DecisionOutcome:
            requests.append(request)
            return await path(request)

        return spy

    monkeypatch.setattr(resume, "make_decision_path", recording)
    assert demo.main(["--approve-all"]) == 0
    match = _summary(capsys.readouterr().out)
    opportunities = int(match["opps"])
    assert opportunities >= 2 and match["approved"] == match["pos"] == str(opportunities)
    assert match["status"] == "completed" and match["pending"] is None
    # One via=demo decision per opportunity, all through the wiring's decision path.
    assert len(requests) == opportunities
    assert {(r.via, r.buyer_id, r.action) for r in requests} == {("demo", "system:demo", "approve")}
    assert len({r.offer_id for r in requests}) == opportunities


async def test_s00_ac3_demo_one_draft_po_and_confirmation_per_offer() -> None:
    cm, runtime, opportunities, _ = await _runtime_after_run()
    try:
        path = runtime.wirings["approval"].decision_path(runtime)
        request = m.DecisionRequest
        for opportunity in opportunities:
            outcome = await path(
                request(
                    offer_id=opportunity.offer.offer_id,
                    action="approve",
                    via="demo",
                    buyer_id="system:demo",
                )
            )
            assert outcome.outcome == "recorded"
            assert outcome.decision is not None and outcome.decision.via == "demo"
        ids = {o.offer.offer_id for o in opportunities}
        backing = runtime.backing
        assert set(backing.draft_pos) == ids and set(backing.confirmations) == ids
        assert all(c_.posted for c_ in backing.confirmations.values())
        assert {d.buyer_id for d in backing.decisions.values()} == {"system:demo"}
        ops = runtime.deps.approval.ops
        # A repeated resume is a no-op: the decision is already recorded, nothing is created twice.
        again = await path(
            request(offer_id=sorted(ids)[0], action="approve", via="demo", buyer_id="system:demo")
        )
        assert again.outcome == "already_decided"
        creates = [offer for method, offer in ops.calls if method == "create_draft_po"]
        assert sorted(creates) == sorted(ids)  # exactly one create per offer
        assert len(backing.draft_pos) == len(ids)
    finally:
        await cm.__aexit__(None, None, None)


def test_s00_ac3_demo_refuses_real_providers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("must not open a runtime or build a provider")

    monkeypatch.setattr(demo, "open_runtime", forbidden)
    monkeypatch.setattr(common, "LiteLLMChatModel", forbidden)
    for name, value in (
        ("RELAY_MODEL_PROVIDER", "litellm"),
        ("RELAY_SPECIALIST_PROVIDER", "factory"),
    ):
        monkeypatch.setenv(name, value)
        assert demo.main(["--approve-all"]) == 2
        monkeypatch.setenv(name, "fake")
    assert "fake providers" in capsys.readouterr().err
    assert demo.main(["--no-such-flag"]) == 2


def test_s00_ac3_demo_without_approve_all(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main([]) == 0
    match = _summary(capsys.readouterr().out)
    assert match["status"] == "awaiting_approval" and match["approved"] == match["pos"] == "0"
    assert len(match["pending"].split(",")) == int(match["opps"])
    assert all(len(short) == 8 for short in match["pending"].split(","))


async def _first_offer_path() -> tuple[Any, Any, Any, str]:
    cm, runtime, opportunities, _ = await _runtime_after_run()
    assert opportunities
    return (
        cm,
        runtime,
        runtime.wirings["approval"].decision_path(runtime),
        (opportunities[0].offer.offer_id),
    )


async def test_s00_ac3_demo_path_accepts_any_demo_action() -> None:
    # One fresh demo run per action: no dependence on how many opportunities a run yields.
    cm, runtime, path, offer_id = await _first_offer_path()
    try:
        rejected = await path(
            m.DecisionRequest(
                offer_id=offer_id,
                action="reject",
                via="demo",
                buyer_id="system:demo",
                reason="too risky",
            )
        )
        assert rejected.outcome == "recorded"
        assert offer_id not in runtime.backing.draft_pos
        assert runtime.backing.cards[offer_id].status == "rejected"
    finally:
        await cm.__aexit__(None, None, None)
    cm, runtime, path, offer_id = await _first_offer_path()
    try:
        edited = await path(
            m.DecisionRequest(
                offer_id=offer_id, action="edit", via="demo", buyer_id="system:demo", quantity="1"
            )
        )
        assert edited.outcome == "recorded"
        assert runtime.backing.draft_pos[offer_id].quantity == 1
    finally:
        await cm.__aexit__(None, None, None)
    cm, runtime, path, offer_id = await _first_offer_path()
    try:
        # Refused when a provider is not fake, or the buyer is not system:demo.
        approve = m.DecisionRequest(
            offer_id=offer_id, action="approve", via="demo", buyer_id="system:demo"
        )
        # The path reads the providers when it is built (`ResumeRuntime.from_runtime`).
        factory = runtime.wirings["approval"].decision_path
        runtime.policy = c.PolicySettings(_env_file=None, model_provider="litellm")
        no_fake = await factory(runtime)(approve)
        assert (no_fake.outcome, no_fake.refusal) == ("refused", "demo_not_allowed")
        runtime.policy = c.PolicySettings(_env_file=None, specialist_provider="factory")
        assert (await factory(runtime)(approve)).refusal == "demo_not_allowed"
        runtime.policy = c.PolicySettings(_env_file=None)
        path = factory(runtime)
        other_buyer = await path(approve.model_copy(update={"buyer_id": "b-anna"}))
        assert other_buyer.refusal == "demo_not_allowed"
        assert offer_id not in runtime.backing.decisions  # nothing recorded by a refusal
        slack = await path(m.DecisionRequest(offer_id=offer_id, action="approve", via="slack"))
        assert slack.refusal == "unknown_buyer"  # no verified Slack identity
    finally:
        await cm.__aexit__(None, None, None)


def test_s00_ac3_demo_decision_config_error_one_json_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    import shutil
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    fees = yaml.safe_load((root / "config" / "fees.yaml").read_text())
    del fees["conditions"]["parts"]
    broken = tmp_path / "fees.yaml"
    broken.write_text(yaml.safe_dump(fees))
    shutil.copy(root / "config" / "risk.yaml", tmp_path / "risk.yaml")
    monkeypatch.setenv("RELAY_FEE_TABLE_FILE", str(broken))
    monkeypatch.setenv("RELAY_RISK_FILE", str(tmp_path / "risk.yaml"))
    assert demo.main(["--approve-all"]) == 1
    err = capsys.readouterr().err.strip().splitlines()
    payload = json.loads(err[-1])
    assert payload["error"] == "decision_config_invalid" and payload["file"] == "fees"
    assert "parts" in payload["field"]
    assert not any(line.startswith("Traceback") for line in err)


def test_s00_ac3_demo_postgres_decider_url_checks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_pool(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("no pool may open before the URL checks pass")

    monkeypatch.setattr(common, "open_pool", no_pool)
    app = "postgresql://app-user@127.0.0.1:55432/relay"
    # Missing decider URL.
    monkeypatch.setenv("RELAY_DATABASE_URL", app)
    assert demo.main(["--postgres"]) == 2
    err = capsys.readouterr().err
    assert "RELAY_DECIDER_DATABASE_URL" in err and "app-user" not in err
    # A non-local host in the decider URL.
    monkeypatch.setenv(
        "RELAY_DECIDER_DATABASE_URL", "postgresql://decider-user@db.example.com:5432/relay"
    )
    assert demo.main(["--postgres"]) == 2
    err = capsys.readouterr().err
    assert (
        "RELAY_DECIDER_DATABASE_URL" in err
        and "db.example.com" not in err
        and "decider-user" not in err
    )
    # A missing worker URL is named too.
    monkeypatch.delenv("RELAY_DATABASE_URL")
    assert demo.main(["--postgres"]) == 2
    assert "RELAY_DATABASE_URL" in capsys.readouterr().err


@pytest.mark.parametrize(
    "decider",
    [
        "postgresql://d@127.0.0.1:5432/relay?host=db.example.com",
        "postgresql://d@127.0.0.1:5432/relay?hostaddr=10.1.2.3",
        "postgresql://d@127.0.0.1,db.example.com:5432/relay",
        "postgresql://d@/relay",
    ],
)
def test_s00_ac3_demo_postgres_decider_url_conninfo_tricks(
    decider: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RELAY_DATABASE_URL", "postgresql://app@127.0.0.1:55432/relay")
    monkeypatch.setenv("RELAY_DECIDER_DATABASE_URL", decider)
    assert demo.main(["--postgres"]) == 2
    assert "RELAY_DECIDER_DATABASE_URL" in capsys.readouterr().err
    assert common.is_local_database_url("postgresql://d@localhost:5432/relay")
    assert common.is_local_database_url("postgresql://d@[::1]:5432/relay")
    assert not common.is_local_database_url("postgresql://d@127.0.0.1/relay?service=prod")
    monkeypatch.setenv("PGSERVICE", "prod")
    assert not common.is_local_database_url("postgresql://d@127.0.0.1:5432/relay")
    monkeypatch.delenv("PGSERVICE")
    monkeypatch.setenv("PGSERVICEFILE", "/tmp/pg_service.conf")
    assert not common.is_local_database_url("postgresql://d@127.0.0.1:5432/relay")
    monkeypatch.delenv("PGSERVICEFILE")
    monkeypatch.setenv("PGHOSTADDR", "10.1.2.3")
    assert not common.is_local_database_url("postgresql://d@127.0.0.1:5432/relay")
