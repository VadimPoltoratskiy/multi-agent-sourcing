"""P04-T2: card rendering (S04-AC-5, S04-AC-6, S04-AC-28 card part)."""

import io
import json
import re
from datetime import timedelta
from decimal import Decimal
from typing import Any

from relay_sourcing.adapters import slack_cards as sc
from relay_sourcing.adapters.console_slack import ConsolePoster
from relay_sourcing.domain import models as m

from ._support import NOW, make_opportunity

EXPIRY = NOW + timedelta(hours=24)
EVIL = "<!channel> <https://evil.example|click> & co"
ESCAPED = "&lt;!channel&gt; &lt;https://evil.example|click&gt; &amp; co"


def all_text(blocks: list[dict[str, Any]]) -> str:
    return "\n".join(sc.block_texts(blocks))


def test_s04_ac5_card_contains_evidence() -> None:
    opp = make_opportunity()
    view = sc.build_card_view(opp, EXPIRY)
    fallback, blocks = sc.to_blocks(view)
    text = all_text(blocks)
    console = "\n".join(sc.to_console_lines(view))
    assert fallback == f"Approval needed: {opp.offer.title}"
    for rendered in (text, console):
        for needle in (
            opp.offer.title,
            "feed:demo-deals",
            "refurbished",
            "laptops_computers",
            "$270.00 \N{MULTIPLICATION SIGN} 12 = $3240.00",
            "landed $3285.00",
            "$455.00",
            "$470.00",
            "$440.00",
            "$456.20",
            "confidence 0.9342",
            "$30.00 (6.6% of blended)",
            "stk-4be1c09a7d22",
            "resale $456.20",
            "price $270.00",
            "shipping $3.75 (offer)",
            "fees ",
            "refurbishment ",
            "returns reserve ",
            "expected margin $",
            "refurb_grade_unclear",
            "grade A",
            "2026-12-18T09:00:00Z",
            "Open offer",
        ):
            assert needle in rendered, needle
        assert rendered.count("• ThinkPad T14 G4") == 5  # up to 5 comparables of the 6 given
        assert "sold $463.00 on 2026-11-21" in rendered
    assert "Critic unavailable" not in text


def test_s04_ac5_button_values_offer_id_only() -> None:
    opp = make_opportunity()
    view = sc.build_card_view(opp, EXPIRY)
    _, blocks = sc.to_blocks(view)
    actions = next(b for b in blocks if b["type"] == "actions")
    buttons = actions["elements"]
    assert [b["text"]["text"] for b in buttons] == ["Approve", "Edit quantity", "Reject"]
    assert [b.get("style") for b in buttons] == ["primary", None, "danger"]
    assert all(b["value"] == opp.offer.offer_id for b in buttons)
    confirm = buttons[0]["confirm"]["text"]["text"]
    assert confirm == (
        "Create a draft PO for 12 units, total $3240.00? Nothing is sent to the supplier."
    )
    section_fields = [f for b in blocks if b["type"] == "section" for f in b.get("fields", [])]
    assert 1 <= len(section_fields) <= 10
    assert len(view.fields) <= 10
    edit = sc.edit_modal(opp.offer.offer_id, 12)
    reject = sc.reject_modal(opp.offer.offer_id)
    for modal in (edit, reject):
        assert json.loads(modal["private_metadata"]) == {"offer_id": opp.offer.offer_id}
        assert len(modal["title"]["text"]) <= 24
        assert opp.offer.title not in json.dumps(modal)
    element = edit["blocks"][0]["element"]
    assert element["type"] == "number_input" and element["is_decimal_allowed"] is False
    assert (element["min_value"], element["max_value"]) == ("1", "12")
    assert reject["blocks"][0]["element"]["multiline"] is True
    assert reject["blocks"][0]["element"]["max_length"] == 500


def test_s04_ac5_critic_unavailable_and_no_flags() -> None:
    down = sc.build_card_view(make_opportunity(critic_status="unavailable", quote=None), EXPIRY)
    assert "Critic unavailable" in down.critic
    clean = sc.build_card_view(make_opportunity(quote=None), EXPIRY)
    assert "No critic flags" in clean.critic
    long_quote = "grade A " + "x" * 190
    opp = make_opportunity(description=long_quote, quote=long_quote)
    view = sc.build_card_view(opp, EXPIRY)
    assert view.critic.rstrip("”").endswith("…") and len(view.critic) < 200
    wide = make_opportunity(description="d" * 1000)
    assert "d" * 301 not in sc.build_card_view(wide, EXPIRY).description
    assert "d" * 300 in sc.build_card_view(wide, EXPIRY).description
    cap = make_opportunity(title="T" * 200)
    assert len(sc.build_card_view(cap, EXPIRY).header) == 150


def test_s04_ac6_mrkdwn_escaped_mentions_links_literal() -> None:
    opp = make_opportunity(
        title=EVIL,
        description=EVIL,
        quote="grade A",
        comparable_title=EVIL,
        url="https://deals.relay-fixtures.test/item/1?a=1&b=2",
    )
    flagged = opp.model_copy(
        update={
            "critic": m.CriticVerdict(
                status="ok",
                flags=(m.FlagEvidence(flag="bundle", quote=EVIL, field="description"),),
                model="frontier",
                attempts=1,
            )
        }
    )
    reason = "<@U123> see <#C123> & " + EVIL
    po = m.DraftPO(
        offer_id=opp.offer.offer_id,
        po_id="DPO-" + opp.offer.offer_id[:12],
        buyer_id="b-anna",
        decision_action="approve",
        quantity=12,
        unit_price=opp.offer.price,
        unit_shipping=Decimal("3.75"),
        po_value=Decimal("3240.00"),
        landed_cost=Decimal("3285.00"),
        category="laptops_computers",
        source=opp.offer.source,
        url=opp.offer.url,
        status="draft",
        created_at=NOW,
    )
    views = [
        sc.build_card_view(flagged, EXPIRY),
        sc.final_view(flagged, EXPIRY, state="approved", buyer_id="b-anna", po=po),
        sc.final_view(flagged, EXPIRY, state="rejected", buyer_id="b-anna", reason=reason),
        sc.final_view(flagged, EXPIRY, state="expired"),
        sc.final_view(
            flagged, EXPIRY, state="po_refused", buyer_id="b-anna", code="exceeds_max_po"
        ),
    ]
    for view in views:
        fallback, blocks = sc.to_blocks(view)
        rendered = fallback + "\n" + all_text(blocks) + "\n" + "\n".join(sc.to_console_lines(view))
        assert ESCAPED in rendered
        assert EVIL not in rendered
        # The only `<` sequences are the fixed link (offer URL, escaped `&`) and nothing else.
        angles = re.findall(r"<[^>]*>", rendered)
        assert set(angles) <= {"<https://deals.relay-fixtures.test/item/1?a=1&amp;b=2|Open offer>"}
        for banned in ("<!", "<@", "<#"):
            assert banned not in rendered
        assert "&amp;lt;" not in rendered  # never escaped twice
    rejected = all_text(sc.to_blocks(views[2])[1])
    assert "&lt;@U123&gt; see &lt;#C123&gt; &amp; " in rejected
    # A non-https or markup-bearing URL is shown as escaped text, never as a link.
    for url in ("http://deals.relay-fixtures.test/x", "https://x.test/a|b", "https://x.test/<a>"):
        view = sc.build_card_view(make_opportunity(url=url), EXPIRY)
        assert "|Open offer>" not in view.link and view.link.startswith("Open offer: ")
        assert "<" not in view.link


def test_s04_ac6_control_and_bidi_characters_stripped() -> None:
    opp = make_opportunity(title="Phone\x07 ‮gnirts‬ ok")
    view = sc.build_card_view(opp, EXPIRY)
    assert view.header == "Phone gnirts ok"


def test_final_views_have_no_actions() -> None:
    opp = make_opportunity()
    view = sc.final_view(opp, EXPIRY, state="expired")
    _, blocks = sc.to_blocks(view)
    assert all(b["type"] != "actions" for b in blocks)
    assert view.status == "Expired at `2026-12-18T09:00:00Z` (no decision)"
    rejected = sc.final_view(opp, EXPIRY, state="rejected", buyer_id="b-anna", reason="bad")
    assert rejected.status == "Rejected by `b-anna`: `bad`"
    refused = sc.final_view(opp, EXPIRY, state="po_refused", buyer_id="b-anna", code="x_y")
    assert refused.status == "Approved by `b-anna`, draft PO refused: `x_y`"


async def test_s04_ac28_console_lines_equal_block_text() -> None:
    opp = make_opportunity()
    for view in (
        sc.build_card_view(opp, EXPIRY),
        sc.final_view(opp, EXPIRY, state="rejected", buyer_id="b-anna", reason="why"),
    ):
        _, blocks = sc.to_blocks(view)
        texts = sc.block_texts(blocks)
        lines = sc.to_console_lines(view)
        assert lines[: len(texts)] == texts  # item by item
        assert len(lines) == len(texts) + (1 if view.actions else 0)
    stream = io.StringIO()
    poster = ConsolePoster(stream)
    view = sc.build_card_view(opp, EXPIRY)
    channel, ts = await poster.post(view)
    assert channel == "console" and re.fullmatch(r"\d{10}\.\d{6}", ts)
    assert (channel, ts) == await ConsolePoster(io.StringIO()).post(view)  # deterministic
    printed = stream.getvalue()
    for line in sc.to_console_lines(view):
        assert line in printed
    await poster.update(channel, ts, sc.final_view(opp, EXPIRY, state="expired"))
    assert "CARD UPDATED (expired)" in stream.getvalue()
