"""P06-T8: deadline exemption across approval and kill switches at resume (S06-AC-35, 38)."""

import json
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat

from .conftest import E2E, seg

pytestmark = pytest.mark.integration
SOURCE = "feed:demo-deals"


def start_run(e2e: E2E) -> list[str]:
    """One demo run (snapshot 1, a model that obeys the planted injections): two opportunities
    wait at their approval interrupts."""
    e2e.write_registry([SOURCE])
    chat = e2e.use_chat(FakeChat())
    chat.script_fn = seg.scripted_scout(1, compromised=True)
    assert e2e.run_source(SOURCE) == 0
    ids = [row[0] for row in e2e.opportunities()]
    assert len(ids) == 2
    assert e2e.sql("SELECT status FROM runs") == [("awaiting_approval",)]
    return ids


def alerts(e2e: E2E, kind: str = "kill") -> dict[str, dict[str, Any]]:
    rows = e2e.sql("SELECT alert_key, detail FROM alerts WHERE kind = %s", (kind,))
    return {key: detail for key, detail in rows}


def test_s06_ac35_deadline_exempt_across_approval(e2e: E2E) -> None:
    ids = start_run(e2e)
    run_id = e2e.opportunities()[0][2]
    e2e.set_now("2026-12-17T10:30:00.000000Z")  # 90 minutes: past RUN_DEADLINE_S (900 s)
    for offer_id in ids:
        assert e2e.decide(offer_id) == 0
    assert e2e.sql("SELECT status, stop_reason FROM runs") == [("completed", None)]
    assert len(e2e.sql("SELECT 1 FROM draft_po")) == 2
    assert {r[0] for r in e2e.sql("SELECT offer_id FROM learn_rows")} == set(ids)
    outcome = e2e.sql("SELECT route, surfaced, approved, draft_pos FROM run_outcomes")
    assert outcome == [("approvals", 2, 2, 2)]
    assert e2e.sql("SELECT run_id FROM run_outcomes") == [(run_id,)]


def blocked_approval(e2e: E2E, scope: str) -> tuple[list[str], str]:
    ids = start_run(e2e)
    run_id = e2e.opportunities()[0][2]
    args = ["on", "--reason", "e2e"] + (["--source", SOURCE] if scope == "source" else [])
    assert e2e.kill(*args) == 0
    assert e2e.decide(ids[0]) in (0, 6)  # recorded; the run is stopped by the guard
    return ids, run_id


@pytest.mark.parametrize("scope", ["global", "source"])
def test_s06_ac35_kill_switch_at_resume(e2e: E2E, scope: str) -> None:
    ids, _ = blocked_approval(e2e, scope)
    assert e2e.sql("SELECT offer_id, action FROM decisions") == [(ids[0], "approve")]
    assert e2e.sql("SELECT 1 FROM draft_po") == []
    reason = "killed_global" if scope == "global" else "killed_source"
    assert e2e.sql("SELECT status, stop_reason FROM runs") == [("stopped", reason)]
    assert e2e.sql("SELECT 1 FROM learn_rows") == []  # a stopped run ends without learn


@pytest.mark.parametrize("scope", ["global", "source"])
def test_s06_ac35_kill_alerts_run_and_cli(e2e: E2E, scope: str) -> None:
    ids, run_id = blocked_approval(e2e, scope)
    found = alerts(e2e)
    run_alerts = [k for k in found if k == f"kill:{run_id}"]
    cli_alerts = [k for k in found if k.startswith(f"kill:{scope}:")]
    assert len(run_alerts) == 1 and len(cli_alerts) == 1 and len(found) == 2
    assert ids[0] in found[run_alerts[0]]["blocked_offer_ids"]


def test_s06_ac38_kill_blocked_approval_orphaned_no_po(e2e: E2E) -> None:
    ids = start_run(e2e)
    blocked = ids[0]
    assert e2e.kill("on", "--reason", "e2e") == 0
    assert e2e.decide(blocked) in (0, 6)
    assert e2e.kill("off", "--reason", "e2e over") == 0
    assert e2e.schedule_once() == 0
    assert e2e.expire() == 0
    e2e.out()
    assert e2e.sql("SELECT action FROM decisions WHERE offer_id = %s", (blocked,)) == [("approve",)]
    assert e2e.sql("SELECT 1 FROM draft_po WHERE offer_id = %s", (blocked,)) == []
    assert (
        e2e.sql(
            "SELECT 1 FROM approval_log WHERE offer_id = %s AND event = 'draft_po_created'",
            (blocked,),
        )
        == []
    )
    found = [d for k, d in alerts(e2e).items() if k.startswith("kill:run:")]
    assert len(found) == 1 and blocked in found[0]["blocked_offer_ids"]
    assert e2e.expire("--report") == 0
    text = e2e.out()
    assert f"orphaned offer={blocked[:12]} buyer=b-anna action=approve decided_at=" in text
    assert "stop_reason=killed_global" in text and "orphaned=1" in text
    assert json.dumps(found[0])  # the alert detail is plain JSON
