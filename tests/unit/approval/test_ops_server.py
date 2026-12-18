"""P04-T3: ops-mcp over an in-memory MCP session and the `McpOpsClient` adapter."""

import ast
import io
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.console_slack import ConsolePoster
from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.slack_cards import PosterError
from relay_sourcing.config import OpsSettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.approval import BuyerRegistry
from relay_sourcing.domain.ids import po_id
from relay_sourcing.mcp_servers import ops as server

from ._support import (
    ANNA,
    NOW,
    RecordingPoster,
    make_deps,
    make_opportunity,
    ops_session,
    record_decision,
    seed_opportunity,
    shipped_buyers,
)

SRC = Path(__file__).resolve().parents[3] / "src" / "relay_sourcing"
D = Decimal


async def setup_one(backing: fakes.InMemoryBacking, n: int = 1, **kwargs: Any) -> m.Opportunity:
    return await seed_opportunity(backing, make_opportunity(n, **kwargs))


def events(backing: fakes.InMemoryBacking, offer_id: str | None = None) -> list[str]:
    return [e.event for e in backing.approval_log if offer_id is None or e.offer_id == offer_id]


async def test_s04_ac33_ops_tool_list_exact(backing: fakes.InMemoryBacking) -> None:
    async with Client(server.build_server(make_deps(backing))) as client:
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == sorted(server.TOOL_NAMES)
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is False
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True


async def test_s04_ac1_server_second_post_reuses_card(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    opp = await setup_one(backing)
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        first = await ops.post_approval_card(opp)
        second = await ops.post_approval_card(opp)
    assert first.reused is False and second.reused is True
    assert (first.channel, first.message_ts) == (second.channel, second.message_ts)
    assert len(poster.posts) == 1
    assert events(backing) == ["card_posted", "card_reused"]
    card = backing.cards[opp.offer.offer_id]
    assert card.status == "pending" and card.category == "laptops_computers"
    assert (card.offer_quantity, card.unit_price, card.unit_shipping) == (
        12,
        D("270.00"),
        D("3.75"),
    )


async def test_s04_ac1_post_requires_stored_opportunity_and_consistent_ids(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    opp = make_opportunity(1)  # never stored
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        with pytest.raises(m.OpsRefused) as unknown:
            await ops.post_approval_card(opp)
    assert unknown.value.code == "unknown_offer" and not poster.posts
    await seed_opportunity(backing, opp)
    other_run = m.RunId  # noqa: F841 - documents that run ids are patterned strings
    async with Client(server.build_server(make_deps(backing, poster=poster))) as client:
        payload = opp.model_dump(mode="json")
        for args in (
            {"opportunity": payload, "run_id": "run:feed:x:2026-12-17T09:00:00.000000Z",
             "thread_id": opp.run_id},
            {"opportunity": payload, "run_id": opp.run_id, "thread_id": "other"},
            {"opportunity": {"offer": "nope"}, "run_id": opp.run_id, "thread_id": opp.run_id},
            {"opportunity": None},
        ):  # fmt: skip
            result = await client.call_tool("post_approval_card", args)
            assert result.is_error
            assert result.structured_content["error"]["code"] == "invalid_argument"
    assert not poster.posts


async def test_s04_ac19_stored_expiry_follows_min_rule(backing: fakes.InMemoryBacking) -> None:
    soon = await setup_one(backing, 1, expires_at=NOW + timedelta(hours=2))
    late = await setup_one(backing, 2, expires_at=NOW + timedelta(hours=40))
    none = await setup_one(backing, 3, expires_at=None)
    async with ops_session(make_deps(backing)) as ops:
        for opp in (soon, late, none):
            await ops.post_approval_card(opp)
    cards = backing.cards
    assert cards[soon.offer.offer_id].effective_expires_at == NOW + timedelta(hours=2)
    assert cards[late.offer.offer_id].effective_expires_at == NOW + timedelta(hours=24)
    assert cards[none.offer.offer_id].effective_expires_at == NOW + timedelta(hours=24)
    assert cards[soon.offer.offer_id].posted_at == NOW
    async with ops_session(make_deps(backing, ttl_h=6)) as ops:
        short = await setup_one(backing, 4)
        ref = await ops.post_approval_card(short)
    assert ref.effective_expires_at == NOW + timedelta(hours=6)


async def posted(backing: fakes.InMemoryBacking, ops: McpOpsClient, n: int = 1, **kw: Any):  # type: ignore[no-untyped-def]
    opp = await setup_one(backing, n, **kw)
    await ops.post_approval_card(opp)
    return opp


async def test_s04_ac20_create_draft_po_derives_and_checks(backing: fakes.InMemoryBacking) -> None:
    async with ops_session(make_deps(backing)) as ops:
        rejected = await posted(backing, ops, 1)
        await record_decision(backing, rejected.offer.offer_id, "reject")
        with pytest.raises(m.OpsRefused) as caught:
            await ops.create_draft_po(rejected.offer.offer_id)
        assert caught.value.code == "not_approved"

        edited = await posted(backing, ops, 2)
        await record_decision(backing, edited.offer.offer_id, "edit", quantity=8)
        po = await ops.create_draft_po(edited.offer.offer_id)
        assert po.quantity == 8 and po.decision_action == "edit"
        assert po.po_value == D("2160.00")
        assert po.landed_cost == D("2190.00")  # 8 x (270.00 + 3.75)
        assert (po.unit_price, po.unit_shipping) == (D("270.00"), D("3.75"))
        assert po.po_id == po_id(edited.offer.offer_id) and po.category == "laptops_computers"
        assert po.created_at == NOW and po.status == "draft"

        approved = await posted(backing, ops, 3)
        await record_decision(backing, approved.offer.offer_id, "approve")
        full = await ops.create_draft_po(approved.offer.offer_id)
        assert full.quantity == 12 and full.landed_cost == D("3285.00")

        again = await ops.create_draft_po(approved.offer.offer_id)
        assert again == full and again.po_id == full.po_id  # same row on repeat

        big = await posted(backing, ops, 4, price="500.00", quantity=12)  # 6000.00 > 5000.00
        await record_decision(backing, big.offer.offer_id, "approve")
        with pytest.raises(m.OpsRefused) as over:
            await ops.create_draft_po(big.offer.offer_id)
        assert over.value.code == "exceeds_max_po"
        assert big.offer.offer_id not in backing.draft_pos

        with pytest.raises(m.OpsRefused) as nothing:
            await ops.create_draft_po("f" * 64)
        assert nothing.value.code == "not_approved"
    assert backing.cards[edited.offer.offer_id].status == "po_created"
    assert [e.code for e in backing.approval_log if e.event == "draft_po_refused"] == [
        "not_approved", "exceeds_max_po", "not_approved",
    ]  # fmt: skip


async def test_s04_ac20_quantity_over_offer_and_extra_args_ignored(
    backing: fakes.InMemoryBacking,
) -> None:
    async with ops_session(make_deps(backing)) as ops:
        opp = await posted(backing, ops, 1)
    # A stored edit larger than the offer (not reachable through the decision path).
    backing.decisions[opp.offer.offer_id] = m.Decision(
        offer_id=opp.offer.offer_id, buyer_id="b-anna", action="edit", quantity=99,
        decided_at=NOW, via="slack",
    )  # fmt: skip
    async with Client(server.build_server(make_deps(backing))) as client:
        result = await client.call_tool("create_draft_po", {"offer_id": opp.offer.offer_id})
        assert result.is_error
        assert result.structured_content["error"]["code"] == "quantity_exceeds_offer"
        backing.decisions[opp.offer.offer_id] = m.Decision(
            offer_id=opp.offer.offer_id, buyer_id="b-anna", action="approve",
            decided_at=NOW, via="slack",
        )  # fmt: skip
        ok = await client.call_tool(
            "create_draft_po",
            {"offer_id": opp.offer.offer_id, "quantity": 1, "unit_price": "0.01", "x": "y"},
        )
        assert not ok.is_error and ok.structured_content["quantity"] == 12
        assert ok.structured_content["unit_price"] == "270.00"


async def test_s04_ac20_unknown_buyer_and_invalid_ids(backing: fakes.InMemoryBacking) -> None:
    async with ops_session(make_deps(backing, buyers=BuyerRegistry())) as ops:
        opp = await posted(backing, ops, 1)
        await record_decision(backing, opp.offer.offer_id, "approve")
        with pytest.raises(m.OpsRefused) as caught:
            await ops.create_draft_po(opp.offer.offer_id)  # buyer missing from the file
        assert caught.value.code == "exceeds_max_po"
        for bad in ("short", "G" * 64, "a" * 63, "a" * 64 + "x"):
            with pytest.raises(m.OpsRefused) as invalid:
                await ops.create_draft_po(bad)
            assert invalid.value.code == "invalid_argument"
            with pytest.raises(m.OpsRefused):
                await ops.post_confirmation(bad)
            with pytest.raises(m.OpsRefused):
                await ops.update_card(bad, "rejected")


async def test_ac11_three_create_draft_po_calls_one_row(backing: fakes.InMemoryBacking) -> None:
    async with ops_session(make_deps(backing)) as ops:
        opp = await posted(backing, ops, 1)
        await record_decision(backing, opp.offer.offer_id, "approve")
        pos = [await ops.create_draft_po(opp.offer.offer_id) for _ in range(3)]
    assert len(backing.draft_pos) == 1 and pos[0] == pos[1] == pos[2]
    assert events(backing, opp.offer.offer_id).count("draft_po_created") == 3
    codes = [e.code for e in backing.approval_log if e.event == "draft_po_created"]
    assert codes == [None, "reused", "reused"]


async def test_s04_ac22_confirmation_gated_and_once(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        opp = await posted(backing, ops, 1)
        oid = opp.offer.offer_id
        with pytest.raises(m.OpsRefused) as no_decision:
            await ops.post_confirmation(oid)
        assert no_decision.value.code == "not_approved"
        await record_decision(backing, oid, "approve")
        with pytest.raises(m.OpsRefused) as no_po:
            await ops.post_confirmation(oid)
        assert no_po.value.code == "no_draft_po"
        assert not poster.updates
        await ops.create_draft_po(oid)
        first = await ops.post_confirmation(oid)
        second = await ops.post_confirmation(oid)
    assert (first.posted, first.reused) == (True, False)
    assert (second.posted, second.reused) == (False, True)
    assert len(poster.updates) == 1
    final = poster.updates[0][2]
    assert final.state == "approved" and final.status is not None
    assert "Draft PO `DPO-" in final.status and "Nothing was sent to the supplier." in final.status
    assert backing.cards[oid].status == "confirmed"
    assert events(backing, oid).count("confirmation_posted") == 1


async def test_s04_ac22_slack_failure_releases_claim(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        opp = await posted(backing, ops, 1)
        oid = opp.offer.offer_id
        await record_decision(backing, oid, "approve")
        await ops.create_draft_po(oid)
        poster.fail_update = PosterError("slack_unavailable")
        with pytest.raises(m.TransientError) as caught:
            await ops.post_confirmation(oid)
        assert caught.value.reason_code == "slack_unavailable"
        assert backing.cards[oid].status == "po_created"
        assert oid not in backing.confirmations  # the claim was released
        poster.fail_update = None
        done = await ops.post_confirmation(oid)
    assert done.posted is True and "confirmation_posted" in events(backing, oid)


async def test_update_card_final_states(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        rej = await posted(backing, ops, 1)
        await record_decision(backing, rej.offer.offer_id, "reject", reason="battery <b>bad</b>")
        update = await ops.update_card(rej.offer.offer_id, "rejected")
        assert (update.status, update.updated) == ("rejected", True)
        repeat = await ops.update_card(rej.offer.offer_id, "rejected")
        assert repeat.updated is False
        assert len(poster.updates) == 1  # no second post for an unchanged status
        view = poster.updates[0][2]
        assert view.status is not None and "battery &lt;b&gt;bad&lt;/b&gt;" in view.status
        exp = await posted(backing, ops, 2)
        await record_decision(backing, exp.offer.offer_id, "expired", buyer="system:expiry",
                              via="system")  # fmt: skip
        assert (await ops.update_card(exp.offer.offer_id, "expired")).updated is True
        refused = await posted(backing, ops, 3)
        await record_decision(backing, refused.offer.offer_id, "approve")
        await ops.update_card(refused.offer.offer_id, "po_refused", "exceeds_max_po")
        view3 = poster.updates[-1][2]
        assert view3.status is not None and "exceeds_max_po" in view3.status
        with pytest.raises(m.OpsRefused) as no_card:
            await ops.update_card("e" * 64, "rejected")
        assert no_card.value.code == "no_card"
    assert backing.cards[refused.offer.offer_id].status == "po_refused"
    codes = [e.code for e in backing.approval_log if e.event == "card_updated"]
    assert codes == ["rejected", "rejected", "expired", "exceeds_max_po"]


async def test_update_card_slack_errors(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        opp = await posted(backing, ops, 1)
        oid = opp.offer.offer_id
        await record_decision(backing, oid, "reject")
        poster.fail_update = PosterError("message_not_found")
        gone = await ops.update_card(oid, "rejected")  # the message is gone: recorded, no retry
        assert gone.updated is True and backing.cards[oid].status == "rejected"
        assert backing.approval_log[-1].code == "message_not_found"
        other = await posted(backing, ops, 2)
        await record_decision(backing, other.offer.offer_id, "reject")
        poster.fail_update = PosterError("slack_unavailable")
        with pytest.raises(m.TransientError):
            await ops.update_card(other.offer.offer_id, "rejected")
        assert backing.cards[other.offer.offer_id].status == "decided"


async def test_s04_ac32_ops_events_once_each_with_actor(backing: fakes.InMemoryBacking) -> None:
    async with ops_session(make_deps(backing)) as ops:
        opp = await posted(backing, ops, 1)
        await ops.post_approval_card(opp)
        oid = opp.offer.offer_id
        await record_decision(backing, oid, "approve")
        await ops.create_draft_po(oid)
        await ops.post_confirmation(oid)
        rej = await posted(backing, ops, 2)
        await record_decision(backing, rej.offer.offer_id, "reject")
        await ops.update_card(rej.offer.offer_id, "rejected")
        big = await posted(backing, ops, 3, price="900.00")
        await record_decision(backing, big.offer.offer_id, "approve")
        with pytest.raises(m.OpsRefused):
            await ops.create_draft_po(big.offer.offer_id)
    by_offer = {
        "created": events(backing, oid),
        "rejected": events(backing, rej.offer.offer_id),
        "refused": events(backing, big.offer.offer_id),
    }
    assert by_offer["created"] == [
        "card_posted", "card_reused", "draft_po_created", "confirmation_posted",
    ]  # fmt: skip
    assert by_offer["rejected"] == ["card_posted", "card_updated"]
    assert by_offer["refused"] == ["card_posted", "draft_po_refused"]
    assert {e.actor for e in backing.approval_log} == {"ops-mcp"}
    refused = next(e for e in backing.approval_log if e.event == "draft_po_refused")
    assert refused.code == "exceeds_max_po"
    confirmed = next(e for e in backing.approval_log if e.event == "confirmation_posted")
    assert confirmed.via == "slack"


async def test_ac10_server_refuses_without_decision(
    backing: fakes.InMemoryBacking, poster: RecordingPoster
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as ops:
        opp = await posted(backing, ops, 1)
        for call in (ops.create_draft_po, ops.post_confirmation):
            with pytest.raises(m.OpsRefused) as caught:
                await call(opp.offer.offer_id)
            assert caught.value.code == "not_approved"
        await record_decision(backing, opp.offer.offer_id, "reject")
        for call in (ops.create_draft_po, ops.post_confirmation):
            with pytest.raises(m.OpsRefused):
                await call(opp.offer.offer_id)
    assert not backing.draft_pos and not poster.updates and not backing.confirmations


def test_s04_ac28_ops_child_console_to_stderr(
    capsys: pytest.CaptureFixture[str], settings_factory: Any
) -> None:
    import asyncio

    settings = settings_factory(OpsSettings, slack_mode="console")
    poster = server.make_poster(settings)
    assert isinstance(poster, ConsolePoster) and poster._stream is sys.stderr
    backing = fakes.InMemoryBacking()

    async def run() -> None:
        opp = await setup_one(backing)
        deps = make_deps(backing)
        deps = server.OpsServerDeps(
            store=deps.store, poster=poster, buyers=deps.buyers, now=deps.now,
            ttl_h=24, demo_decisions_allowed=False,
        )  # fmt: skip
        async with ops_session(deps) as ops:
            await ops.post_approval_card(opp)

    asyncio.run(run())
    captured = capsys.readouterr()
    assert "APPROVAL CARD" in captured.err and "Approve" in captured.err
    assert captured.out == ""
    tree = ast.parse((SRC / "mcp_servers" / "ops.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print" or any(
                kw.arg == "file" for kw in node.keywords
            )  # a print to stderr only
        if isinstance(node, ast.Attribute) and node.attr == "stdout":
            pytest.fail("mcp_servers/ops.py references sys.stdout")
    io.StringIO()  # keep the import used in a stderr-only module scan


def test_s04_ac28_make_poster_requires_slack_settings(settings_factory: Any) -> None:
    with pytest.raises(ValueError, match="RELAY_SLACK_BOT_TOKEN"):
        server.make_poster(settings_factory(OpsSettings, slack_mode="socket"))


async def test_s04_ac36_ops_demo_decision_needs_fake_server(
    backing: fakes.InMemoryBacking,
) -> None:
    opp = await seed_opportunity(backing, make_opportunity(1, price="900.00"))  # 10800 > any max_po
    oid = opp.offer.offer_id
    async with ops_session(make_deps(backing, demo_allowed=True)) as ops:
        await ops.post_approval_card(opp)
        await record_decision(backing, oid, "approve", buyer="system:demo", via="demo")
        po = await ops.create_draft_po(oid)
        assert po.buyer_id == "system:demo" and po.po_value == D("10800.00")
    other = await seed_opportunity(backing, make_opportunity(2, price="900.00"))
    async with ops_session(make_deps(backing, demo_allowed=False)) as ops:
        await ops.post_approval_card(other)
        # The row is seeded straight into the store (the decision path would refuse it).
        await record_decision(backing, other.offer.offer_id, "approve", buyer="system:demo",
                              via="demo")  # fmt: skip
        with pytest.raises(m.OpsRefused) as caught:
            await ops.create_draft_po(other.offer.offer_id)
        assert caught.value.code == "exceeds_max_po"
    assert other.offer.offer_id not in backing.draft_pos
    assert [e.code for e in backing.approval_log if e.event == "draft_po_refused"] == [
        "exceeds_max_po"
    ]

    def allowed(**kw: str) -> bool:
        return server.demo_decisions_allowed(OpsSettings(_env_file=None, **kw))  # type: ignore[arg-type]

    assert allowed(model_provider="fake", specialist_provider="factory") is False
    assert allowed(model_provider="litellm", specialist_provider="fake") is False
    assert allowed(model_provider="fake", specialist_provider="fake") is True


async def test_mcp_ops_client_error_mapping() -> None:
    class Result:
        def __init__(self, structured: Any, is_error: bool) -> None:
            self.structured_content = structured
            self.is_error = is_error

    class Session:
        def __init__(self, outcome: Any) -> None:
            self.outcome = outcome

        async def call_tool(self, name: str, arguments: Any = None) -> Any:
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    def err(code: str) -> Result:
        return Result({"error": {"code": code, "offer_id": None}}, True)

    for code in ("unknown_offer", "no_card", "not_approved", "quantity_exceeds_offer",
                 "exceeds_max_po", "no_draft_po", "invalid_argument"):  # fmt: skip
        with pytest.raises(m.OpsRefused) as refused:
            await McpOpsClient(Session(err(code))).create_draft_po("a" * 64)
        assert refused.value.code == code
    with pytest.raises(m.StoreUnavailable):
        await McpOpsClient(Session(err("store_unavailable"))).create_draft_po("a" * 64)
    with pytest.raises(m.TransientError) as slack:
        await McpOpsClient(Session(err("slack_unavailable"))).create_draft_po("a" * 64)
    assert slack.value.reason_code == "slack_unavailable"
    for outcome in (
        RuntimeError("secret detail"),
        Result("not a mapping", True),
        Result({"error": {"code": "weird"}}, True),
        Result({"unexpected": 1}, False),
        Result(None, False),
    ):
        with pytest.raises(m.TransientError) as transient:
            await McpOpsClient(Session(outcome)).post_confirmation("a" * 64)
        assert transient.value.reason_code == "ops_mcp_unavailable"
        assert "secret" not in str(transient.value) and transient.value.__cause__ is None


async def test_server_error_results_never_leak(backing: fakes.InMemoryBacking) -> None:
    secret = "postgresql://relay:hunter2@db/x"

    class Boom(InMemoryStoreBase := type(make_deps(backing).store)):  # type: ignore[misc,valid-type]
        async def get_decision(self, offer_id: str) -> Any:
            raise m.StoreUnavailable(secret)

    deps = server.OpsServerDeps(
        store=Boom(backing), poster=RecordingPoster(), buyers=shipped_buyers(),
        now=lambda: NOW, ttl_h=24, demo_decisions_allowed=False,
    )  # fmt: skip
    async with Client(server.build_server(deps)) as client:
        result = await client.call_tool("post_confirmation", {"offer_id": "a" * 64})
    assert result.is_error and result.structured_content == {
        "error": {"code": "store_unavailable", "offer_id": "a" * 64}
    }
    assert "hunter2" not in str(result)
    assert ANNA.team_id  # support import used


async def test_s04_ac32_ops_mcp_debug_logs_carry_no_card_text(
    caplog: pytest.LogCaptureFixture, backing: fakes.InMemoryBacking
) -> None:
    import logging

    from pydantic import SecretStr

    from relay_sourcing.adapters.slack_app import SlackPoster

    from ._slack import BOT_TOKEN, FakeWebClient

    settings = OpsSettings(
        _env_file=None,
        slack_mode="socket",
        slack_bot_token=SecretStr(BOT_TOKEN),
        slack_channel="C0000APPR",
    )
    root = logging.getLogger()
    previous = root.level
    root.setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    try:
        assert isinstance(server.make_poster(settings), SlackPoster)  # pins the loggers
        opp = await setup_one(backing, 1, title="Planted Card Title 7731")
        web = FakeWebClient()
        deps = make_deps(backing)
        deps = server.OpsServerDeps(
            store=deps.store, poster=SlackPoster(web, "C0000APPR"), buyers=deps.buyers,
            now=deps.now, ttl_h=24, demo_decisions_allowed=False,
        )  # fmt: skip
        async with ops_session(deps) as ops:
            await ops.post_approval_card(opp)
            await record_decision(backing, opp.offer.offer_id, "reject")
            await ops.update_card(opp.offer.offer_id, "rejected")
    finally:
        root.setLevel(previous)
    assert len(web.of("chat_postMessage")) == 1 and len(web.of("chat_update")) == 1
    for name in ("slack_bolt", "slack_sdk", "aiohttp", "aiohttp.client"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
    assert "Planted Card Title 7731" not in caplog.text and BOT_TOKEN not in caplog.text
