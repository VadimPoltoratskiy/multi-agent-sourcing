"""P04-T7: the Slack adapter (poster, handlers, Bolt HTTP path) without any network."""

import ast
import inspect
import json
import logging
import typing
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes, slack_app
from relay_sourcing.adapters.slack_app import (
    HandlerDeps,
    SlackPoster,
    build_app,
    dispatch_http,
    slack_identity,
)
from relay_sourcing.domain import models as m
from relay_sourcing.domain.approval import BuyerRegistry

from ._slack import BOT_TOKEN, SIGNING_SECRET, FakeWebClient, encode, load_payload, sign
from ._support import (
    NOW,
    RecordingPoster,
    make_deps,
    ops_session,
    shipped_buyers,
)
from .test_decision_path import Env, log_events, start_env

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
OFFER = "a1" * 32


class Spies:
    """Records the order of ack, store and decision-path calls."""

    def __init__(self, outcome: m.DecisionOutcome | None = None) -> None:
        self.order: list[str] = []
        self.requests: list[m.DecisionRequest] = []
        self.acks: list[dict[str, Any]] = []
        self.outcome = outcome or m.DecisionOutcome(
            outcome="recorded", message="Decision recorded: approve."
        )
        self.backing = fakes.InMemoryBacking()
        self.client = FakeWebClient(self.order)
        spies = self

        class Store(fakes.InMemoryDecisionStore):
            async def card(self, offer_id: str) -> Any:
                spies.order.append("decisions.card")
                return await super().card(offer_id)

            async def log_event(self, entry: m.ApprovalLogEntry) -> None:
                spies.order.append("decisions.log_event")
                await super().log_event(entry)

        self.store = Store(self.backing)

    async def ack(self, **kwargs: Any) -> None:
        self.order.append("ack")
        self.acks.append(kwargs)

    async def path(self, request: m.DecisionRequest) -> m.DecisionOutcome:
        self.order.append("decision_path")
        self.requests.append(request)
        return self.outcome

    def deps(self, buyers: BuyerRegistry | None = None) -> HandlerDeps:
        return HandlerDeps(
            decision_path=self.path,
            decisions=self.store,
            buyers=buyers if buyers is not None else shipped_buyers(),
            client=self.client,
            now=lambda: NOW,
        )

    async def card(
        self, category: m.Category = "laptops_computers", qty: int = 12
    ) -> m.ApprovalCard:
        card = m.ApprovalCard(
            offer_id=OFFER, run_id="run:feed:demo-deals:2026-12-17T09:00:00.000000Z",
            thread_id="run:feed:demo-deals:2026-12-17T09:00:00.000000Z", category=category,
            channel="C0000APPR", message_ts="1766000001.000100", posted_at=NOW,
            effective_expires_at=NOW, status="pending", offer_quantity=qty,
            unit_price="10.00", unit_shipping="1.00",
        )  # fmt: skip
        self.backing.cards[OFFER] = card
        return card


# ---------------------------------------------------------------------------
# Poster
# ---------------------------------------------------------------------------


async def test_s04_ac7_unfurl_off_on_post_and_update() -> None:
    from relay_sourcing.adapters.slack_cards import build_card_view, final_view

    from ._support import make_opportunity

    client = FakeWebClient()
    poster = SlackPoster(client, "C0000APPR")
    opp = make_opportunity(1)
    view = build_card_view(opp, NOW)
    channel, ts = await poster.post(view)
    await poster.update(channel, ts, final_view(opp, NOW, state="expired"))
    posts, updates = client.of("chat_postMessage"), client.of("chat_update")
    assert len(posts) == len(updates) == 1
    for call in (*posts, *updates):
        assert call["unfurl_links"] is False and call["unfurl_media"] is False
        assert call["text"] and call["blocks"]
    assert (channel, ts) == ("C0000APPR", "1766000001.000100")
    assert posts[0]["channel"] == "C0000APPR"
    assert all(b["type"] != "actions" for b in updates[0]["blocks"])


async def test_poster_errors_are_closed_codes() -> None:
    from relay_sourcing.adapters.slack_cards import PosterError, build_card_view

    from ._support import make_opportunity

    client = FakeWebClient()
    poster = SlackPoster(client, "C1")
    view = build_card_view(make_opportunity(1), NOW)
    client.fail_post = RuntimeError(f"token {BOT_TOKEN} leaked?")
    with pytest.raises(PosterError) as caught:
        await poster.post(view)
    assert caught.value.code == "slack_unavailable" and BOT_TOKEN not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None


# ---------------------------------------------------------------------------
# Identity (SEC-SL)
# ---------------------------------------------------------------------------


def test_s04_ac15_identity_fields_pinned() -> None:
    base = load_payload("block_actions_approve.json", OFFER)
    assert slack_identity(base) == ("T0000ANNA", "U0000ANNA")
    only_team = {**base, "user": {"id": "U0000ANNA"}}
    assert slack_identity(only_team) == ("T0000ANNA", "U0000ANNA")  # fallback to team.id
    external = {**base, "user": {**base["user"], "team_id": "T0EXTERNAL"}}
    assert slack_identity(external) is None  # an external-org user in a shared channel
    assert slack_identity({**base, "user": {"name": "anna.example"}}) is None
    assert slack_identity({**base, "user": {"id": 123, "team_id": "T1"}}) is None
    assert slack_identity({**base, "user": "U0000ANNA"}) is None
    assert slack_identity({"user": {"id": "U1"}}) is None
    assert slack_identity({**base, "user": {"id": "U1<script>", "team_id": "T0000ANNA"}}) is None
    # Names that equal a buyer id never identify; only the id pair does.
    impostor = {**base, "user": {"id": "U9999", "team_id": "T0000ANNA", "username": "b-anna"}}
    assert slack_identity(impostor) == ("T0000ANNA", "U9999")
    assert shipped_buyers().by_slack(*slack_identity(impostor) or ("", "")) is None


async def test_s04_ac15_identity_through_handlers() -> None:
    spies = Spies()
    external = load_payload("block_actions_approve.json", OFFER)
    external["user"]["team_id"] = "T0EXTERNAL"
    await slack_app.on_approve(spies.deps(), spies.ack, external)
    (request,) = spies.requests
    assert (request.slack_team_id, request.slack_user_id) == (None, None)
    # The decision path refuses a request without a verified team (nothing recorded there).


# ---------------------------------------------------------------------------
# Handlers: ack first, modals, refusals, submits
# ---------------------------------------------------------------------------


async def test_s04_ac14_ack_before_work_modal_opened() -> None:
    spies = Spies()
    await spies.card()
    await slack_app.on_approve(
        spies.deps(), spies.ack, load_payload("block_actions_approve.json", OFFER)
    )
    assert spies.order[:2] == ["ack", "decision_path"]
    for name, kind in (
        ("block_actions_edit.json", "edit"),
        ("block_actions_reject.json", "reject"),
    ):
        spies.order.clear()
        handler = slack_app.on_edit_click if kind == "edit" else slack_app.on_reject_click
        await handler(spies.deps(), spies.ack, load_payload(name, OFFER))
        assert spies.order == ["ack", "decisions.card", "views_open"]
        view = spies.client.of("views_open")[-1]["view"]
        assert spies.client.of("views_open")[-1]["trigger_id"] == "TRIGGER-REDACTED-1"
        assert json.loads(view["private_metadata"]) == {"offer_id": OFFER}
        assert view["callback_id"] == f"{kind}_submit"
    assert spies.client.of("views_open")[0]["view"]["blocks"][0]["element"]["max_value"] == "12"
    for name, handler in (
        ("view_submission_edit.json", slack_app.on_edit_submit),
        ("view_submission_reject.json", slack_app.on_reject_submit),
    ):
        spies.order.clear()
        await handler(spies.deps(), spies.ack, load_payload(name, OFFER))
        assert spies.order[0] == "ack"


async def test_s04_ac15_unknown_buyer_refused_click_and_submit() -> None:
    spies = Spies()
    await spies.card()
    stranger = load_payload("block_actions_edit.json", OFFER)
    stranger["user"]["id"] = "U0STRANGER"
    await slack_app.on_edit_click(spies.deps(), spies.ack, stranger)
    assert not spies.client.of("views_open")  # no modal for a refused actor
    (refusal,) = spies.client.of("chat_postEphemeral")
    assert refusal["user"] == "U0STRANGER" and refusal["channel"] == "C0000APPR"
    assert refusal["text"] == "You are not registered as a Relay buyer."
    logged = log_events(spies.backing, "decision_refused", OFFER)
    assert [(e.code, e.via, e.actor) for e in logged] == [
        ("unknown_buyer", "slack", "slack:T0000ANNA:U0STRANGER")
    ]
    # The buyer is removed from the file between click and submit: the path refuses.
    real_buyers = BuyerRegistry()
    spies2 = Spies(
        m.DecisionOutcome(
            outcome="refused",
            refusal="unknown_buyer",
            message="You are not registered as a Relay buyer.",
        )
    )
    await spies2.card()
    await slack_app.on_edit_click(
        spies2.deps(), spies2.ack, load_payload("block_actions_edit.json", OFFER)
    )
    assert len(spies2.client.of("views_open")) == 1  # authorised at click time
    await slack_app.on_edit_submit(
        spies2.deps(real_buyers), spies2.ack, load_payload("view_submission_edit.json", OFFER)
    )
    assert spies2.client.of("chat_postEphemeral")[-1]["text"] == (
        "You are not registered as a Relay buyer."
    )


async def test_s04_ac15_out_of_category_refused() -> None:
    spies = Spies()
    await spies.card(category="kitchen")  # anna holds no kitchen category
    await slack_app.on_reject_click(
        spies.deps(), spies.ack, load_payload("block_actions_reject.json", OFFER)
    )
    assert not spies.client.of("views_open")
    assert spies.client.of("chat_postEphemeral")[0]["text"] == (
        "You are not authorised for category kitchen."
    )
    assert log_events(spies.backing, "decision_refused", OFFER)[0].code == "category"
    spies.client.calls.clear()
    spies.backing.cards[OFFER] = spies.backing.cards[OFFER].model_copy(update={"status": "decided"})
    await slack_app.on_edit_click(
        spies.deps(), spies.ack, load_payload("block_actions_edit.json", OFFER)
    )
    assert not spies.client.of("views_open")


async def test_s04_ac16_modal_field_errors_inside_the_ack() -> None:
    spies = Spies()
    await spies.card()
    for bad in ("0", "2.5", "abc", "-3", ""):
        payload = load_payload("view_submission_edit.json", OFFER)
        payload["view"]["state"]["values"]["quantity_block"]["quantity"]["value"] = bad
        spies.acks.clear()
        await slack_app.on_edit_submit(spies.deps(), spies.ack, payload)
        assert spies.acks == [
            {
                "response_action": "errors",
                "errors": {"quantity_block": "Enter a whole number from 1 to 12."},
            }
        ]
    for bad in ("   ", "", "x" * 501):
        payload = load_payload("view_submission_reject.json", OFFER)
        payload["view"]["state"]["values"]["reason_block"]["reason"]["value"] = bad
        spies.acks.clear()
        await slack_app.on_reject_submit(spies.deps(), spies.ack, payload)
        assert spies.acks == [
            {
                "response_action": "errors",
                "errors": {"reason_block": "Give a reason (up to 500 characters)."},
            }
        ]
    assert not spies.requests  # nothing reached the decision path


async def test_submit_passes_text_to_the_decision_path() -> None:
    spies = Spies()
    await spies.card()
    await slack_app.on_edit_submit(
        spies.deps(), spies.ack, load_payload("view_submission_edit.json", OFFER)
    )
    await slack_app.on_reject_submit(
        spies.deps(), spies.ack, load_payload("view_submission_reject.json", OFFER)
    )
    edit, reject = spies.requests
    assert (edit.action, edit.quantity, edit.via, edit.offer_id) == ("edit", "8", "slack", OFFER)
    assert (reject.action, reject.reason) == ("reject", "Battery health not stated")
    assert (edit.slack_team_id, edit.slack_user_id) == ("T0000ANNA", "U0000ANNA")
    assert spies.acks == [{}, {}]
    for call in spies.client.of("chat_postEphemeral"):
        assert call["channel"] == "C0000APPR" and call["user"] == "U0000ANNA"
    # A tampered private_metadata / button value never reaches the path.
    bad = load_payload("view_submission_edit.json", OFFER)
    bad["view"]["private_metadata"] = json.dumps({"offer_id": "not-an-offer"})
    spies.requests.clear()
    await slack_app.on_edit_submit(spies.deps(), spies.ack, bad)
    assert not spies.requests
    click = load_payload("block_actions_approve.json", "x'; DROP TABLE decisions")
    await slack_app.on_approve(spies.deps(), spies.ack, click)
    assert not spies.requests


async def test_ephemeral_text_is_escaped() -> None:
    spies = Spies(m.DecisionOutcome(outcome="recorded", message="<!channel> & done"))
    await spies.card()
    await slack_app.on_approve(
        spies.deps(), spies.ack, load_payload("block_actions_approve.json", OFFER)
    )
    assert spies.client.of("chat_postEphemeral")[0]["text"] == "&lt;!channel&gt; &amp; done"


# ---------------------------------------------------------------------------
# Bolt HTTP path: signatures (S04-AC-13), redelivery (AC-11)
# ---------------------------------------------------------------------------


def make_app(spies: Spies) -> Any:
    return build_app(
        decision_path=spies.path,
        decisions=spies.store,
        buyers=shipped_buyers(),
        client=spies.client,
        signing_secret=SIGNING_SECRET,
        process_before_response=True,
        now=lambda: NOW,
    )


async def test_s04_ac13_bad_signature_401() -> None:
    spies = Spies()
    await spies.card()
    app = make_app(spies)
    payload = load_payload("block_actions_approve.json", OFFER)
    body = encode(payload)
    headers = sign(body)
    status, _ = await dispatch_http(app, body, headers)
    assert status == 200 and len(spies.requests) == 1
    spies.requests.clear()
    spies.order.clear()
    tampered = encode({**payload, "user": {**payload["user"], "id": "U0000EVIL"}})
    assert (await dispatch_http(app, tampered, headers))[0] == 401
    wrong_secret = sign(body, secret="another-secret")
    assert (await dispatch_http(app, body, wrong_secret))[0] == 401
    unsigned = {"content-type": headers["content-type"]}
    assert (await dispatch_http(app, body, unsigned))[0] == 401
    assert (await dispatch_http(app, b"not a payload \xff", headers))[0] == 400
    assert spies.requests == [] and spies.order == [] and not spies.backing.decisions


async def test_s04_ac13_stale_timestamp_401() -> None:
    spies = Spies()
    await spies.card()
    app = make_app(spies)
    body = encode(load_payload("block_actions_approve.json", OFFER))
    stale = sign(body, age_s=360)  # properly signed, but 6 minutes old
    assert (await dispatch_http(app, body, stale))[0] == 401
    assert spies.requests == [] and spies.order == []
    fresh = sign(body, age_s=240)
    assert (await dispatch_http(app, body, fresh))[0] == 200


async def test_s04_ac32_slack_debug_logs_carry_no_secrets(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RELAY_LOG_LEVEL", "DEBUG")
    root = logging.getLogger()
    previous = root.level
    root.setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    try:
        spies = Spies()
        await spies.card()
        app = make_app(spies)
        for name in (
            "block_actions_approve.json",
            "block_actions_edit.json",
            "view_submission_edit.json",
        ):
            body = encode(load_payload(name, OFFER))
            await dispatch_http(app, body, sign(body))
        await spies.client.chat_postMessage(channel="C1", text="x")
    finally:
        root.setLevel(previous)
    for name in ("slack_bolt", "slack_sdk", "aiohttp", "aiohttp.access", "aiohttp.client",
                 "aiohttp.server", "aiohttp.web"):  # fmt: skip
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING, name
    captured = caplog.text
    for secret in (BOT_TOKEN, SIGNING_SECRET, "TRIGGER-REDACTED", "hooks.slack.test", "REDACTED"):
        assert secret not in captured
    assert '"payload"' not in captured and "block_actions" not in captured
    assert spies.client.of("views_open")  # the edit click really ran


async def test_ac11_slack_redelivery_one_po(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env: Env = await start_env(backing, client, poster, count=1)
        offer_id = env.ids[0]
        web = FakeWebClient()
        app = build_app(
            decision_path=env.path,
            decisions=env.h.decisions,
            buyers=shipped_buyers(),
            client=web,
            signing_secret=SIGNING_SECRET,
            process_before_response=True,
            now=env.clock,
        )
        body = encode(load_payload("block_actions_approve.json", offer_id))
        headers = sign(body)
        assert (await dispatch_http(app, body, headers))[0] == 200
        assert (await dispatch_http(app, body, headers))[0] == 200  # Slack redelivery
        assert len(backing.decisions) == 1 and len(backing.draft_pos) == 1
        assert len(backing.confirmations) == 1
        assert len([i for i in env.graph.invocations if hasattr(i[0], "resume")]) == 1
        texts = [c["text"] for c in web.of("chat_postEphemeral")]
        assert texts[0] == "Decision recorded: approve."
        assert texts[1].startswith("Already decided: approve by b-anna at ")
        assert env.ops.of("create_draft_po") == [offer_id]


def test_s04_ac30_slack_app_imports_no_bootstrap() -> None:
    tree = ast.parse((SRC / "adapters" / "slack_app.py").read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert not [
        i for i in imported if i.startswith(("relay_sourcing.bootstrap", "relay_sourcing.config"))
    ]
    hints = typing.get_type_hints(build_app)
    path_hint = hints["decision_path"]
    assert typing.get_origin(path_hint) is not None
    arguments = typing.get_args(path_hint)
    assert arguments[0] == [m.DecisionRequest]
    ret = typing.get_args(arguments[1])[-1]
    assert ret is m.DecisionOutcome
    assert inspect.signature(build_app).parameters["signing_secret"].annotation == (str | None)
