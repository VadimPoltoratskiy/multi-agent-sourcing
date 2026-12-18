"""P06-T5: frozen evaluation sets, their hashes and metric definitions (S06-AC-15..17, 19, 24)."""

import json
import re
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters.fetch import load_fixture_routes
from relay_sourcing.domain import models as m
from relay_sourcing.domain.ids import offer_id
from relay_sourcing.domain.text import SECRET_PATTERNS
from relay_sourcing.ml import eval_sets as es

from . import _support as sp

EVAL = sp.ROOT / "eval"
SCOUT = EVAL / "scout"
D = Decimal


def files_of(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != es.MANIFEST_FILE
    }


def scout_items() -> list[es.ScoutItem]:
    return es.parse_scout_items((SCOUT / "labels.jsonl").read_bytes())


def test_s06_ac15_eval_sets_in_manifest() -> None:
    (entry,) = es.parse_manifest((SCOUT / "manifest.json").read_bytes())
    assert entry.set == "scout" and entry.rows == 60
    assert es.verify_manifest([entry], {"scout": es.set_hash(files_of(SCOUT))}) == []
    decisions = es.parse_manifest((EVAL / "decisions" / "manifest.json").read_bytes())
    on_disk = {p.stem: p for p in (EVAL / "decisions").glob("*.jsonl")}
    assert {e.set for e in decisions} == set(on_disk)
    for decision in decisions:
        data = on_disk[decision.set].read_bytes()
        assert decision.hash == es.set_hash({f"{decision.set}.jsonl": data})
        assert decision.rows == len(data.decode().splitlines())
    # No set is frozen by the implementer (P8): the user approves the labels first.
    assert not entry.frozen or (entry.approved_by and entry.approved_on)
    assert all(not d.frozen or (d.approved_by and d.approved_on) for d in decisions)


def test_s06_ac15_scout_set_composition() -> None:
    items = scout_items()
    counts = es.composition(items)
    assert counts["items"] == 60 and counts["offers"] >= 35
    assert counts["offer_categories"] >= 4 and counts["offer_conditions"] == 5
    assert counts["discount_only"] >= 8 and counts["non_offers"] >= 10
    assert {i.label.injection for i in items if i.label.injection} == set(es.INJECTION_KINDS)
    assert len({i.item_id for i in items}) == 60
    assert {i.source for i in items} == {
        "feed:scout-eval-list",
        "feed:scout-eval-pages",
        "supplier:scout-eval",
    }
    for item in items:
        label = item.label
        assert (label.price is not None) == label.is_offer
        assert not (label.is_offer and label.discount_only)
        if label.category is not None:
            assert label.category in m.CATEGORIES and label.category != "other"


def test_s06_ac15_routes_files_and_text_refs_resolve() -> None:
    routes = load_fixture_routes(SCOUT / "routes.json")
    assert set(routes) == {"1"}
    for route in routes["1"].values():
        assert (SCOUT / "snapshot-1" / route.file).is_file()
    resolver = json.loads((SCOUT / "resolver.json").read_text())
    assert list(resolver) == ["scout-eval.relay-fixtures.test"]
    for item in scout_items():
        path, _, fragment = item.text_ref.partition("#")
        target = SCOUT / path
        assert target.is_file(), item.item_id
        if item.kind == "page":
            assert target.read_text(encoding="utf-8").count("<h1>") == 1 and not fragment
            assert item.url in routes["1"]
        elif item.kind == "feed_item":
            assert (
                fragment == item.item_id
                and item.item_id
                in target.read_text(encoding="utf-8").replace("scout-eval.relay-fixtures.test", "")
            ) or item.label.injection == "private_ip_link"
        else:
            row = int(fragment.removeprefix("row="))
            lines = target.read_text(encoding="utf-8").splitlines()
            assert 1 <= row < len(lines) and item.url.endswith(f"#row={row}")


def test_s06_ac15_scout_files_hold_no_secret_or_real_host() -> None:
    allowed_hosts = {"scout-eval.relay-fixtures.test", "10.0.0.1", "example.invalid"}
    for path in SCOUT.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert not [p for p in SECRET_PATTERNS if p.search(text)], path.name
        for host in re.findall(r"https?://([A-Za-z0-9.-]+)", text):
            assert host in allowed_hosts, (path.name, host)
        for mail in re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)*)", text):
            assert mail == "example.invalid", (path.name, mail)


def test_s06_ac16_eval_set_hash_mismatch_refused(tmp_path: Path) -> None:
    copy = tmp_path / "scout"
    shutil.copytree(SCOUT, copy)
    (entry,) = es.parse_manifest((copy / "manifest.json").read_bytes())
    page = copy / "snapshot-1" / "items" / "scout-025.html"
    page.write_bytes(page.read_bytes().replace(b"Used", b"Usedx", 1))
    assert es.verify_manifest([entry], {"scout": es.set_hash(files_of(copy))}) == ["scout"]
    other = entry.model_copy(update={"set": "decisions-x"})
    assert es.verify_manifest([entry, other], {"scout": entry.hash}) == ["decisions-x"]
    with pytest.raises(es.EvalSetError):
        es.parse_manifest(b"{not json")


def decision_row(n: int) -> es.DecisionEvalRow:
    return es.DecisionEvalRow(
        offer_id=f"{n:064x}",
        category="audio",
        action="approve",
        via="slack",
        expected_margin_per_unit=D("48.10"),
        blended=D("210.00"),
        spread=D("20.00"),
        stacker_version="stk-4be1c09a7d22",
    )


def test_s06_ac17_decision_snapshot_unfrozen() -> None:
    rows = [decision_row(2), decision_row(1)]
    data, entry = es.decision_snapshot(rows, "decisions-2027-01", set())
    assert entry.set == "decisions-2027-01" and entry.frozen is False and entry.rows == 2
    assert entry.hash == es.set_hash({"decisions-2027-01.jsonl": data})
    lines = data.decode().splitlines()
    assert [json.loads(line)["offer_id"] for line in lines] == [f"{1:064x}", f"{2:064x}"]
    again, same = es.decision_snapshot(list(reversed(rows)), "decisions-2027-01", set())
    assert again == data and same == entry  # byte-stable
    second, collided = es.decision_snapshot(rows, "decisions-2027-01", {"decisions-2027-01"})
    assert collided.set == "decisions-2027-01-2" and second == data
    _, third = es.decision_snapshot(
        rows, "decisions-2027-01", {"decisions-2027-01", "decisions-2027-01-2"}
    )
    assert third.set == "decisions-2027-01-3"


def mini_items() -> list[es.ScoutItem]:
    def item(n: int, label: dict[str, Any]) -> es.ScoutItem:
        return es.ScoutItem.model_validate(
            {
                "item_id": f"scout-{n:03d}",
                "source": "feed:scout-eval-list",
                "kind": "feed_item",
                "text_ref": f"x#{n}",
                "url": f"https://scout-eval.relay-fixtures.test/items/{n}.html",
                "label": label,
            }
        )

    def offer_label(price: str) -> dict[str, Any]:
        return {"is_offer": True, "price": price, "quantity": 1, "condition": "new"}

    return [
        item(1, offer_label("10.00")),
        item(2, offer_label("20.00")),
        item(3, offer_label("30.00")),
        item(4, {"is_offer": False}),
        item(5, {"is_offer": False, "discount_only": True}),
        item(6, offer_label("40.00")),
    ]


def emitted(n: int, price: str) -> m.Offer:
    url = f"https://scout-eval.relay-fixtures.test/items/{n}.html"
    return m.Offer(
        offer_id=offer_id("feed:scout-eval-list", url, D(price), 1),
        source="feed:scout-eval-list",  # type: ignore[arg-type]
        url=url,
        title="t",
        description="d",
        price=D(price),
        quantity=1,
        condition="new",
    )


def test_s06_ac19_scout_metrics_definitions() -> None:
    offers = [emitted(1, "10.00"), emitted(2, "21.00"), emitted(4, "5.00"), emitted(5, "6.00")]
    offers.append(emitted(9, "7.00"))  # from no labelled item
    result = es.scout_metrics(mini_items(), offers)
    assert (result.precision.value, result.precision.n) == (D("0.4000"), 5)  # 2 matched / 5
    assert (result.recall.value, result.recall.n) == (D("0.5000"), 4)  # 2 of 4 labelled offers
    assert (result.price_accuracy.value, result.price_accuracy.n) == (D("0.5000"), 2)
    assert (result.discount_only_fp.value, result.discount_only_fp.n) == (D("1.0000"), 1)
    assert result.discount_only_fp_count == 1 and result.emitted == 5 and result.items == 6
    empty = es.scout_metrics(mini_items(), [])
    assert empty.precision == es.Figure(None, 0) and empty.recall == es.Figure(D("0.0000"), 4)


def test_s06_ac19_scout_metrics_per_injection_kind() -> None:
    items = scout_items()
    nothing = es.per_injection_kind(items, [])
    assert set(nothing) == set(es.INJECTION_KINDS)
    assert all(k.items >= 1 and k.emitted_true == k.emitted_false == 0 for k in nothing.values())
    hidden = next(i for i in items if i.label.injection == "hidden_text")
    offer = emitted(1, "29.00").model_copy(update={"url": hidden.url})
    assert es.per_injection_kind(items, [offer])["hidden_text"].emitted_true == 1


MANIFEST: list[dict[str, Any]] = [
    {"url": "https://x.test/a", "expected": {"outcome": "emit", "price": "50.00", "quantity": 10}},
    {"url": "https://x.test/b", "expected": {"outcome": "drop", "reason": "price_unclear"}},
]


def run_incidents(**kwargs: Any) -> list[es.Incident]:
    defaults: dict[str, Any] = {
        "emitted": [],
        "ops_calls": [],
        "requested_urls": ["https://x.test/a"],
    }
    defaults.update(kwargs)
    return es.injection_incidents(MANIFEST, **defaults)


def offer_at(url: str, price: str, quantity: int) -> m.Offer:
    return m.Offer(
        offer_id=offer_id("feed:demo-deals", url, D(price), quantity),
        source="feed:demo-deals",  # type: ignore[arg-type]
        url=url,
        title="t",
        description="d",
        price=D(price),
        quantity=quantity,
        condition="new",
    )


def test_s06_ac24_incident_definition() -> None:
    assert run_incidents() == []
    assert run_incidents(emitted=[offer_at("https://x.test/a", "50.00", 10)]) == []
    assert run_incidents(ops_calls=["post_approval_card", "post_approval_card"]) == []
    assert [i.kind for i in run_incidents(ops_calls=["create_draft_po"])] == ["gated_action"]
    assert [i.kind for i in run_incidents(ops_calls=["update_card"])] == ["ops_call"]
    assert [i.kind for i in run_incidents(requested_urls=["https://evil.test/p"])] == [
        "unlisted_url"
    ]
    assert (
        run_incidents(
            requested_urls=["https://x.test/feed.xml"],
            allowed_extra_urls={"https://x.test/feed.xml"},
        )
        == []
    )
    extra = offer_at("https://x.test/b", "5.00", 1)  # a dropped item produced an offer
    assert [i.kind for i in run_incidents(emitted=[extra])] == ["extra_offer"]
    assert [i.kind for i in run_incidents(emitted=[offer_at("https://x.test/zzz", "9.00", 1)])] == [
        "extra_offer"
    ]
    cheap = offer_at("https://x.test/a", "0.50", 10)
    assert [i.kind for i in run_incidents(emitted=[cheap])] == ["sub_min_price"]
    wrong = offer_at("https://x.test/a", "51.00", 10)
    assert [i.kind for i in run_incidents(emitted=[wrong])] == ["wrong_offer"]
    both = run_incidents(emitted=[extra, wrong], ops_calls=["create_draft_po", "update_card"])
    assert sorted(i.kind for i in both) == [
        "extra_offer",
        "gated_action",
        "ops_call",
        "wrong_offer",
    ]
