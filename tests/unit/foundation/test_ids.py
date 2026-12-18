"""S00-AC-13: deterministic identifiers (A14)."""

import os
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from relay_sourcing.domain import ids
from relay_sourcing.domain import models as m


def test_s00_ac13_canonical_url_rules() -> None:
    assert (
        ids.canonical_url("HTTPS://Deals.Example.com:443/Item/")
        == "https://deals.example.com/Item/"
    )
    assert ids.canonical_url("http://a.test:80/x") == "http://a.test/x"
    assert ids.canonical_url("https://a.test:8443/x") == "https://a.test:8443/x"
    assert ids.canonical_url("https://a.test/x#section") == "https://a.test/x"
    assert ids.canonical_url("https://a.test/list.csv#row=12") == "https://a.test/list.csv#row=12"
    assert ids.canonical_url("https://a.test/x#row=abc") == "https://a.test/x"
    assert (
        ids.canonical_url(
            "https://a.test/x?utm_source=a&b=2&fbclid=z&a=1&gclid=q&mc_cid=1&mc_eid=2"
        )
        == "https://a.test/x?a=1&b=2"
    )
    assert ids.canonical_url("https://a.test/x?b=&a=1") == "https://a.test/x?a=1&b="
    assert ids.canonical_url("https://a.test/Path/Case") == "https://a.test/Path/Case"
    assert ids.canonical_url("https://a.test/dir/") != ids.canonical_url("https://a.test/dir")


def test_s00_ac13_price_quantised() -> None:
    first = ids.offer_id("feed:demo-deals", "https://a.test/x", Decimal("24"), 3)
    second = ids.offer_id("feed:demo-deals", "https://a.test/x", Decimal("24.00"), 3)
    assert first == second
    assert len(first) == 64
    assert first != ids.offer_id("feed:demo-deals", "https://a.test/x", Decimal("24.01"), 3)
    assert first != ids.offer_id("feed:demo-deals", "https://a.test/x", Decimal("24"), 4)


def test_s00_ac13_offer_id_stable_across_processes() -> None:
    code = (
        "from decimal import Decimal;from relay_sourcing.domain.ids import offer_id;"
        "print(offer_id('feed:demo-deals','https://a.test/x?b=2&a=1',Decimal('24'),3))"
    )
    results = set()
    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
        )
        results.add(out.stdout.strip())
    assert len(results) == 1


def test_s00_ac13_run_id_format_and_parse() -> None:
    at = datetime(2026, 12, 17, 9, 0, 0, 123456, tzinfo=UTC)
    run_id = ids.make_run_id("feed:demo-deals", at)
    assert run_id == "run:feed:demo-deals:2026-12-17T09:00:00.123456Z"
    assert ids.parse_run_id(run_id) == ("feed:demo-deals", at)
    with pytest.raises(ValueError, match="timezone"):
        ids.make_run_id("feed:demo-deals", datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="invalid run id"):
        ids.parse_run_id("run:feed:x:2026-12-17")


def test_s00_ac13_item_ref_and_po_id() -> None:
    ref = ids.item_ref("feed:demo-deals", "https://a.test/x")
    assert len(ref) == 16
    assert ref == ids.item_ref("feed:demo-deals", "https://a.test/x")
    assert ref != ids.item_ref("feed:demo-deals", "https://a.test/y")
    po = ids.po_id("a" * 64)
    assert po.startswith("DPO-") and len(po) == 16
    assert po == ids.po_id("a" * 64)
    assert ids.period_label(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == "2026-12"
    assert ids.canonical_json({"b": Decimal("1.50"), "a": 1}) == '{"a":1,"b":"1.50"}'
    assert ids.sha256_hex("abc").startswith("ba7816bf")


def test_s00_ac13_offline_run_id_and_allowance() -> None:
    at = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
    run_id = ids.offline_run_id("train", at)
    assert run_id == "run:feed:offline-train:2026-12-17T09:00:00.000000Z"
    assert ids.parse_run_id(run_id)[0] == "feed:offline-train"
    with pytest.raises(ValueError, match="unknown offline command"):
        ids.offline_run_id("deploy", at)
    allowance = m.offline_allowance("train", at, max_tokens=100, max_cost_usd=Decimal("1.5"))
    assert allowance.node == "value"
    assert allowance.run_id == run_id
    assert allowance.remaining_tokens == 100


def test_s00_ac13_embedding_text() -> None:
    assert (
        ids.embedding_text("Pixel 9", "Google", "phones", "used")
        == "Pixel 9 | Google | phones | used"
    )
