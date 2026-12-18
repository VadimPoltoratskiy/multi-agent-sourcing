"""S00-AC-20: config/categories.yaml and config/sources.yaml."""

from pathlib import Path

import pytest

from relay_sourcing import config as c
from relay_sourcing.domain.models import CATEGORIES

CONFIG = Path(__file__).resolve().parents[3] / "config"


def test_s00_ac20_categories_file_equals_enum() -> None:
    categories = c.load_categories(CONFIG / "categories.yaml")
    assert categories == CATEGORIES
    assert len(categories) == 15
    assert categories[0] == "phones" and categories[-1] == "other"


def test_s00_ac20_sources_file_validates() -> None:
    sources = c.load_sources(CONFIG / "sources.yaml")
    assert list(sources) == [
        "feed:demo-deals",
        "supplier:demo-pricelist",
        "feed:chatty-fixture",
        "feed:dealnews-electronics",
    ]
    for source_id, source in sources.items():
        assert source.id == source_id
        assert source.kind == source_id.split(":")[0]
        assert source.currency == "USD"
        assert source.budget.max_tokens is None
    assert sources["feed:demo-deals"].enabled and sources["supplier:demo-pricelist"].enabled
    assert not sources["feed:chatty-fixture"].enabled
    assert not sources["feed:dealnews-electronics"].enabled
    assert [s.schedule.every_s for s in sources.values()] == [300, 3600, 300, 900]
    assert sources["feed:demo-deals"].transport == "fixture"
    assert sources["feed:dealnews-electronics"].transport == "https"
    assert sources["feed:dealnews-electronics"].min_interval_s == 2
    assert sources["feed:dealnews-electronics"].terms_checked_on is not None
    assert sources["supplier:demo-pricelist"].pricelist_url is not None


def test_s00_ac20_unknown_field_and_duplicate_refused(tmp_path: Path) -> None:
    entry = (
        "  - id: feed:a\n    kind: feed\n    transport: fixture\n    enabled: true\n"
        "    list_url: https://a.test/f.xml\n    allowed_hosts: [a.test]\n    currency: USD\n"
        "    schedule: {every_s: 300}\n"
    )
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text("sources:\n" + entry + "    surprise: 1\n", encoding="utf-8")
    with pytest.raises(c.ConfigFileError, match=r"source feed:a: field surprise"):
        c.load_sources(unknown)
    duplicate = tmp_path / "dup.yaml"
    duplicate.write_text("sources:\n" + entry + entry, encoding="utf-8")
    with pytest.raises(c.ConfigFileError, match=r"source feed:a: duplicate"):
        c.load_sources(duplicate)
    bad_categories = tmp_path / "categories.yaml"
    bad_categories.write_text("categories: [phones, other]\n", encoding="utf-8")
    with pytest.raises(c.ConfigFileError):
        c.load_categories(bad_categories)
