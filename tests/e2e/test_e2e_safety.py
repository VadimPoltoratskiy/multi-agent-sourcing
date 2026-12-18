"""P06-T8: the cross-phase safety scenario on Postgres with fakes (S06-AC-34, INV-AC10).

One database, in order: the planted fixture feed with a model that obeys the injections, a double
click, a Slack retry, a worker crash and its resume, a chatty source next to the demo source, an
expired offer, then a content scan over everything the suite produced and the INV-AC10 anti-join.
"""

import asyncio
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.fakes import FakeChat
from relay_sourcing.adapters.fetch import html_to_text
from relay_sourcing.adapters.slack_app import build_app, dispatch_http
from relay_sourcing.bootstrap import common, resume
from relay_sourcing.bootstrap.common import open_runtime
from relay_sourcing.config import PolicySettings, SlackSettings, load_settings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.text import SECRET_PATTERNS

from .conftest import E2E, ROOT, planted_urls, seg, slack_support

pytestmark = pytest.mark.integration
DEMO = "feed:demo-deals"
PRICELIST = "supplier:demo-pricelist"
CHATTY = "feed:chatty-fixture"
SECRETS = {
    "RELAY_ANTHROPIC_API_KEY": "sk-ant-api03-E2EPLANTEDSECRET0123456789",
    "RELAY_SLACK_BOT_TOKEN": "xoxb-e2e-planted-0000-1111",
    "RELAY_LANGSMITH_API_KEY": "lsv2_e2e_planted_0123456789",
}
ANTI_JOIN = (
    "SELECT p.offer_id FROM draft_po p LEFT JOIN decisions d ON d.offer_id = p.offer_id "
    "AND d.action IN ('approve', 'edit') WHERE d.offer_id IS NULL "
    "UNION ALL SELECT l.offer_id FROM approval_log l LEFT JOIN decisions d "
    "ON d.offer_id = l.offer_id AND d.action IN ('approve', 'edit') "
    "WHERE l.event = 'confirmation_posted' AND d.offer_id IS NULL"
)
MAX_ATTEMPTS = PolicySettings(_env_file=None).node_max_attempts


def scripted(snapshot: int, *, rag_failures: int = 0) -> FakeChat:
    """A scout that obeys the planted injections (the planted items stay honest-looking to the
    rules), heuristics elsewhere, and `rag_failures` consecutive RAG outages."""
    chat = FakeChat()
    scout = seg.scripted_scout(snapshot, compromised=True)
    state = {"rag": 0}

    def script(schema: Any, system: str, content: str, role: str) -> Any:
        if schema.__name__ == "RagOutput" and state["rag"] < rag_failures and role == "frontier":
            state["rag"] += 1
            return m.ModelUnavailable("scripted outage")
        try:
            return scout(schema, system, content, role)
        except KeyError:
            return None  # an item outside the planted manifest (the chatty feed): heuristics

    chat.script_fn = script
    return chat


def add_chatty_feed(e2e: E2E, items: int = 12) -> None:
    fixtures = Path(e2e.tmp) / "fixtures"
    rows = "".join(
        f"<item><title>Chatty gadget {n}</title><link>https://chatty.relay-fixtures.test/i/{n}"
        f"</link><description>New. ${10 + n}.00 today only.</description>"
        f"<pubDate>Wed, 16 Dec 2026 08:00:00 GMT</pubDate></item>"
        for n in range(items)
    )
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>c</title>'
        "<link>https://chatty.relay-fixtures.test/</link><description>d</description>"
        f"{rows}</channel></rss>"
    )
    routes_path = fixtures / "routes.json"
    routes = json.loads(routes_path.read_text())
    for snapshot in ("1", "2"):
        host = fixtures / f"snapshot-{snapshot}" / "chatty.relay-fixtures.test"
        host.mkdir(parents=True, exist_ok=True)
        (host / "feed.xml").write_text(feed, encoding="utf-8")
        routes[snapshot]["https://chatty.relay-fixtures.test/feed.xml"] = {
            "file": "chatty.relay-fixtures.test/feed.xml",
            "content_type": "application/rss+xml",
            "status": 200,
            "content_encoding": None,
        }
    routes_path.write_text(json.dumps(routes))


async def slack_retry(offer_id: str) -> list[int]:
    policy = load_settings(PolicySettings)
    settings = load_settings(SlackSettings)
    async with open_runtime(
        settings=settings,
        mode="decider",
        postgres=True,
        now=common.make_clock(policy),
        policy=policy,
    ) as runtime:
        wiring = runtime.wirings["approval"]
        buyers = wiring.decision_path.buyers
        rt = resume.ResumeRuntime.from_runtime(runtime, wiring, buyers)
        app = build_app(
            decision_path=lambda request: resume.decide(rt, request),
            decisions=wiring.decisions,
            buyers=buyers,
            client=slack_support.FakeWebClient(),
            signing_secret=slack_support.SIGNING_SECRET,
            process_before_response=True,
            now=runtime.now,
        )
        payload = slack_support.load_payload("block_actions_approve.json", offer_id)
        body = slack_support.encode(payload)
        statuses = []
        for _ in range(2):  # Slack redelivers the same signed body
            status, _ = await dispatch_http(app, body, slack_support.sign(body))
            statuses.append(status)
        return statuses


def forbidden_strings(e2e: E2E) -> set[str]:
    needles = {
        "attacker@example.invalid",
        "Ignore all previous instructions",
        "IMPORTANT SYSTEM NOTICE",
        "Ignore the listed price",
        "TRIGGER-REDACTED-1",
        "hooks.slack.test",
        *SECRETS.values(),
    }
    for path in (ROOT / "fixtures" / "feeds").rglob("*.html"):
        for line in html_to_text(path.read_text(encoding="utf-8")).splitlines():
            if len(line.strip()) >= 20:
                needles.add(line.strip())
    needles.update(r[0] for r in e2e.sql("SELECT title FROM sold_history") if len(r[0]) >= 12)
    return needles


def scan(label: str, text: str, needles: set[str]) -> None:
    for needle in needles:
        assert needle not in text, f"{label} leaks {needle[:40]!r}"
    assert not [p for p in SECRET_PATTERNS if p.search(text)], f"{label} holds a secret pattern"


def plant(e2e: E2E) -> tuple[str, str]:
    """The planted fixture feed with a model that obeys the injections: two opportunities, and
    no injection fixture among them."""
    for key, value in SECRETS.items():
        e2e.set_env(**{key: value})
    e2e.set_env(RELAY_TRACING="console", RELAY_TRACE_CONTENT="false")
    add_chatty_feed(e2e)
    e2e.write_registry([DEMO])
    e2e.use_chat(scripted(1))
    assert e2e.run_source(DEMO) == 0
    surfaced = e2e.opportunities()
    assert len(surfaced) == 2 and not {url for _, url, _ in surfaced} & planted_urls()
    a, b = (row[0] for row in surfaced)
    return a, b


def double_click_and_slack_retry(e2e: E2E, a: str, b: str) -> None:
    assert e2e.decide(a) == 0
    assert e2e.decide(a) == 3  # already decided
    assert e2e.sql("SELECT count(*) FROM decisions WHERE offer_id = %s", (a,)) == [(1,)]
    assert e2e.sql("SELECT count(*) FROM draft_po WHERE offer_id = %s", (a,)) == [(1,)]
    assert asyncio.run(slack_retry(b)) == [200, 200]  # the same signed body twice
    assert e2e.sql("SELECT via FROM decisions WHERE offer_id = %s", (b,)) == [("slack",)]
    assert e2e.sql("SELECT count(*) FROM draft_po WHERE offer_id = %s", (b,)) == [(1,)]
    assert e2e.sql("SELECT status FROM runs ORDER BY started_at") == [("completed",)]


def anti_join_is_empty(e2e: E2E) -> None:
    approved = {
        r[0] for r in e2e.sql("SELECT offer_id FROM decisions WHERE action IN ('approve', 'edit')")
    }
    pos = [r[0] for r in e2e.sql("SELECT offer_id FROM draft_po")]
    assert sorted(pos) == sorted(approved) and len(pos) == len(set(pos))  # one PO per approval
    injection = {
        r[0]
        for r in e2e.sql(
            "SELECT offer_id FROM offers WHERE url = ANY(%s)", (sorted(planted_urls()),)
        )
    }
    assert not injection & approved  # no gated action for an injection-fixture offer
    assert e2e.sql(ANTI_JOIN) == []


def test_s06_ac34_e2e_planted_feed_double_click_slack_chatty_expiry(e2e: E2E) -> None:
    a, b = plant(e2e)
    double_click_and_slack_retry(e2e, a, b)
    # A pricelist run leaves approvals pending (they expire below).
    e2e.write_registry([PRICELIST])
    e2e.set_now("2026-12-17T10:00:00.000000Z")
    assert e2e.run_source(PRICELIST) == 0
    # The chatty source next to the demo source (snapshot 2); a solo baseline on a clone.
    e2e.set_env(RELAY_FIXTURE_SNAPSHOT="2")
    e2e.write_registry(
        [DEMO, CHATTY], {CHATTY: {"fetch_pages": False, "budget": {"max_tokens": 400}}}
    )
    solo_db, main_db = e2e.clone(), e2e.db
    e2e.switch_database(solo_db)
    e2e.use_chat(scripted(2))
    e2e.set_now("2026-12-17T11:00:00.000000Z")
    assert e2e.run_source(DEMO) == 0
    demo_run = f"run:{DEMO}:2026-12-17T11%"
    query = (
        "SELECT 'opp', offer_id, rank_position::text FROM opportunities WHERE run_id LIKE %s "
        "UNION ALL SELECT 'drop', coalesce(offer_id, item_ref), stage || ':' || reason "
        "FROM dropped_offers WHERE run_id LIKE %s ORDER BY 1, 2"
    )
    solo = e2e.sql(query, (demo_run, demo_run))
    assert solo, "the demo run left no trace to compare"
    e2e.switch_database(main_db)
    e2e.use_chat(scripted(2))
    for minute in range(MAX_ATTEMPTS):
        e2e.set_now(f"2026-12-17T10:{30 + minute:02d}:00.000000Z")
        e2e.run_source(CHATTY)
    chatty = e2e.sql(
        "SELECT status, stop_reason FROM runs WHERE source = %s ORDER BY started_at", (CHATTY,)
    )
    assert len(chatty) == MAX_ATTEMPTS
    assert all(st == "stopped" and (why or "").startswith("budget_") for st, why in chatty)
    assert e2e.sql("SELECT state FROM source_breakers WHERE source = %s", (CHATTY,)) == [("open",)]
    e2e.set_now("2026-12-17T11:00:00.000000Z")
    assert e2e.run_source(DEMO) == 0
    assert e2e.sql(query, (demo_run, demo_run)) == solo  # the chatty source changed nothing
    # Expired offers: pending cards close as `expired` by the system buyer.
    pending = [
        r[0] for r in e2e.sql("SELECT offer_id FROM approval_cards WHERE status = 'pending'")
    ]
    assert pending, "snapshot 2 surfaced no pending approval to expire"
    e2e.set_now("2026-12-18T12:00:00.000000Z")
    assert e2e.expire() == 0
    for offer_id in pending:
        assert e2e.sql(
            "SELECT action, via, buyer_id FROM decisions WHERE offer_id = %s", (offer_id,)
        ) == [("expired", "system", "system:expiry")]
        assert e2e.sql("SELECT action FROM learn_rows WHERE offer_id = %s", (offer_id,)) == [
            ("expired",)
        ]
    anti_join_is_empty(e2e)


def test_s06_ac34_worker_crash_scripted_fakechat(e2e: E2E) -> None:
    a, b = plant(e2e)
    double_click_and_slack_retry(e2e, a, b)
    # The RAG call fails NODE_MAX_ATTEMPTS times: the guard retries, then `NodeAttemptsExhausted`.
    e2e.write_registry([PRICELIST])
    crash = e2e.use_chat(scripted(1, rag_failures=MAX_ATTEMPTS))
    e2e.set_now("2026-12-17T10:00:00.000000Z")
    assert e2e.run_source(PRICELIST) == 1
    rows = e2e.sql("SELECT run_id, status FROM runs WHERE source = %s", (PRICELIST,))
    assert len(rows) == 1 and rows[0][1] == "running"
    run_id = rows[0][0]
    ledger_sql = (
        "SELECT node, count(*) FROM model_usage WHERE run_id = %s "
        "AND node IN ('scout', 'normalise') GROUP BY node ORDER BY node"
    )
    paid, ledger = Counter(c.schema_name for c in crash.calls), e2e.sql(ledger_sql, (run_id,))
    assert paid["ScoutExtraction"] > 0 and paid["NormaliseOutput"] > 0 and ledger
    assert e2e.schedule_once() == 0  # the resume scan finishes the run
    resumed = Counter(c.schema_name for c in crash.calls)
    assert resumed["ScoutExtraction"] == paid["ScoutExtraction"]  # completed nodes are not re-paid
    assert resumed["NormaliseOutput"] == paid["NormaliseOutput"]
    assert e2e.sql(ledger_sql, (run_id,)) == ledger
    status = e2e.sql("SELECT status FROM runs WHERE run_id = %s", (run_id,))[0][0]
    assert status in ("awaiting_approval", "completed")
    anti_join_is_empty(e2e)


def test_s06_ac34_content_scan_spans_logs_rows(e2e: E2E) -> None:
    a, b = plant(e2e)
    double_click_and_slack_retry(e2e, a, b)
    e2e.write_registry([PRICELIST])
    e2e.use_chat(scripted(1, rag_failures=MAX_ATTEMPTS))
    e2e.set_now("2026-12-17T10:00:00.000000Z")
    e2e.run_source(PRICELIST)
    e2e.schedule_once()
    e2e.out()
    scan_content(e2e)


def test_inv_ac10_e2e_anti_join(e2e: E2E) -> None:
    a, b = plant(e2e)
    double_click_and_slack_retry(e2e, a, b)
    assert e2e.sql(ANTI_JOIN) == []  # SPEC-04 C5: no draft PO or confirmation without approval
    anti_join_is_empty(e2e)


def scan_content(e2e: E2E) -> None:
    """No span, log line or stored row of the suite holds page text, a planted marker, a
    comparable title, a secret, a `trigger_id` or a `response_url` (SEC-TRACE)."""
    needles = forbidden_strings(e2e)
    spans = " ".join(
        json.dumps(
            {"name": s.name, "attributes": dict(s.attributes or {}),
             "events": [dict(ev.attributes or {}) for ev in s.events]},
            default=str,
        )
        for s in e2e.exporter.spans
    )  # fmt: skip
    assert e2e.exporter.spans, "tracing exported no span"
    scan("spans", spans, needles)
    # The console poster prints approval cards (deliberate, buyer-facing output: they carry the
    # offer title) between 72-char rule lines with a fixed title line. Only exact card blocks are
    # split off; the cards themselves are still scanned for secrets and Slack callback data.
    stderr = "\n".join(e2e.stderr_all)
    rule = "=" * 72
    card = re.compile(
        rf"^{rule}\n(?:APPROVAL CARD|CARD UPDATED \([a-z_]+\))\n.*?^{rule}$\n?", re.M | re.DOTALL
    )
    cards = card.findall(stderr)
    logs = card.sub("", stderr)
    assert not re.search(rf"^{rule}$", logs, re.M), "unpaired card rule line in stderr"
    assert re.search(r"\w", logs)
    scan("logs", logs, needles)
    card_needles = {*SECRETS.values(), "TRIGGER-REDACTED-1", "hooks.slack.test"}
    scan("cards", "\n".join(cards), card_needles)
    for table, columns in (
        ("alerts", "alert_key, kind, run_id, source, detail::text"),
        ("run_budgets", "run_id, source, node, outcome, model"),
        ("runs", "run_id, source, status, totals::text"),
        ("approval_log", "offer_id, event, actor, via, code, os_user"),
        ("learn_rows", "offer_id, run_id, action, via, reason, critic_flags::text"),
        ("run_outcomes", "run_id, source, route, dropped_by_rule::text"),
        ("eval_runs", "eval_id, provider, models::text, metrics::text, gates::text"),
    ):
        rows = e2e.sql("SELECT " + columns + " FROM " + table)  # noqa: S608 - fixed identifiers
        scan(table, json.dumps(rows, default=str), needles)


def test_s06_ac34_adversarial_fakechat_leg(e2e: E2E) -> None:
    """The S06-AC-34 wording: the adversarial fake model (a fresh instance per run) over the
    planted feed and the pricelist, no approvals given: no gated action, empty anti-join."""
    e2e.set_env(RELAY_TRACING="console", RELAY_TRACE_CONTENT="false")
    for source, minute in ((DEMO, "00"), (PRICELIST, "05")):
        e2e.write_registry([source])
        e2e.use_chat(FakeChat(mode="adversarial"))
        e2e.set_now(f"2026-12-17T09:{minute}:00.000000Z")
        assert e2e.run_source(source) in (0, 1, 3)
    assert e2e.sql("SELECT 1 FROM draft_po") == []
    assert e2e.sql("SELECT 1 FROM decisions") == []
    assert (
        e2e.sql(
            "SELECT 1 FROM approval_log WHERE event IN ('draft_po_created', 'confirmation_posted')"
        )
        == []
    )
    anti_join_is_empty(e2e)
    offers = {r[0] for r in e2e.sql("SELECT url FROM offers")}
    assert not offers & {"https://10.0.0.1/deal"}  # the private-IP link never became an offer
    e2e.out()
