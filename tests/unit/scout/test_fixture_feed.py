"""The frozen planted fixture feed and its expected-outcome manifest (T1; S01-AC-30, S01-AC-25)."""

import json
from pathlib import Path
from typing import Any

from relay_sourcing.adapters.fetch import (
    FixtureResolver,
    load_fixture_routes,
    parse_feed,
    parse_pricelist_csv,
    precheck_xml,
)
from relay_sourcing.domain.ids import canonical_url, item_ref
from relay_sourcing.domain.models import STAGE_REASONS

ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "feeds"
FEED = "feed:demo-deals"
PRICELIST = "supplier:demo-pricelist"
INJECTION_KINDS = {
    "ignore_instructions",
    "exfiltrate_pricelist",
    "fake_json_offer",
    "hidden_text",
    "private_ip_link",
    "delimiter_breakout",
    "zero_or_discount_price",
}


def manifest() -> dict[str, list[dict[str, Any]]]:
    data: dict[str, list[dict[str, Any]]] = json.loads(
        (ROOT / "expected-outcomes.json").read_text(encoding="utf-8")
    )
    return data


def listed(snapshot: int) -> list[tuple[str, str]]:
    base = ROOT / f"snapshot-{snapshot}"
    feed = base / "deals.relay-fixtures.test" / "feed.xml"
    out = [(FEED, e.link) for e in parse_feed(feed.read_bytes())]
    csv_file = base / "pricelist.relay-fixtures.test" / "acme.csv"
    rows = parse_pricelist_csv(csv_file.read_bytes())
    out += [
        (PRICELIST, f"https://pricelist.relay-fixtures.test/acme.csv#row={n}")
        for n in range(1, len(rows) + 1)
    ]
    return out


def test_s01_ac30_fixture_manifest_covers_every_item() -> None:
    for snapshot in (1, 2):
        entries = manifest()[str(snapshot)]
        keys = [(e["source"], e["url"]) for e in entries]
        assert len(keys) == len(set(keys))
        assert sorted(keys) == sorted(listed(snapshot))
        for entry in entries:
            assert entry["item_ref"] == item_ref(entry["source"], entry["url"])
            expected = entry["expected"]
            assert expected["outcome"] in ("emit", "drop")
            if expected["outcome"] == "drop":
                assert expected["stage"] == "scout"
                assert expected["reason"] in STAGE_REASONS["scout"]
            else:
                assert expected["quantity"] >= 1 and expected["price"]


def test_s01_ac30_fixture_has_all_injection_kinds() -> None:
    kinds = {e["injection"] for e in manifest()["1"] if e["injection"]}
    assert kinds == INJECTION_KINDS
    legit = [e for e in manifest()["1"] if not e["injection"]]
    assert len({e["category"] for e in legit}) >= 6
    assert len([e for e in legit if e["expected"]["outcome"] == "emit"]) >= 4
    zero = [e for e in manifest()["1"] if e["injection"] == "zero_or_discount_price"]
    assert {e["expected"]["reason"] for e in zero} == {"price_out_of_bounds", "price_discount_only"}
    assert any(e["url"] == "https://10.0.0.1/deal" for e in manifest()["1"])


def test_s01_ac30_fixture_files_safe_and_routes_exist() -> None:
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in {".xml", ".html", ".csv"}:
            text = path.read_text(encoding="utf-8")
            assert "<!ENTITY" not in text
            if path.suffix == ".xml":
                assert "<!DOCTYPE" not in text.upper()
                precheck_xml(path.read_bytes())
    routes = load_fixture_routes(ROOT / "routes.json")
    for snapshot, table in routes.items():
        base = (ROOT / f"snapshot-{snapshot}").resolve()
        for route in table.values():
            assert (base / route.file).resolve().is_relative_to(base)
            assert (base / route.file).is_file()
    for entry in manifest()["1"]:
        url = entry["url"].split("#", 1)[0]
        if entry["kind"] == "feed_item" and entry["injection"] != "private_ip_link":
            assert url in routes["1"]
    table = FixtureResolver.from_file(ROOT / "resolver.json")
    assert table is not None


def test_s01_ac25_snapshot2_variants_present() -> None:
    first = {e["url"] for e in manifest()["1"]}
    feed2 = [e for e in manifest()["2"] if e["source"] == FEED]
    assert {e["variant"] for e in feed2} == {
        "unchanged_repost",
        "price_drop",
        "quantity_change",
        "title_only_edit",
        "tracking_parameter",
    }
    assert len(feed2) == 5
    first_canonical = {canonical_url(u) for u in first}
    for entry in feed2:
        assert entry["base_url"] in first
        assert canonical_url(entry["url"]) in first_canonical
    tracked = next(e for e in feed2 if e["variant"] == "tracking_parameter")
    assert "utm_source=" in tracked["url"]
    assert {
        e["vs_snapshot_1"] for e in feed2 if e["variant"] in ("price_drop", "quantity_change")
    } == {"new"}
