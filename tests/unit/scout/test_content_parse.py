"""Content parsers (T4): S01-AC-10 and the visible-text rule."""

import pytest

from relay_sourcing.adapters import fetch
from relay_sourcing.adapters.fetch import (
    ParseFailed,
    html_to_text,
    parse_feed,
    parse_pricelist_csv,
    precheck_xml,
)

BILLION = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>
<rss version="2.0"><channel><item><title>&lol2;</title></item></channel></rss>"""
EXTERNAL = b"""<?xml version="1.0"?>
<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>
<rss version="2.0"><channel><item><title>&x;</title></item></channel></rss>"""
PLAIN_DOCTYPE = b"""<?xml version="1.0"?><!DOCTYPE rss><rss version="2.0"><channel/></rss>"""
DEALNEWS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:dealnews="http://www.dealnews.com/rss/1.0"><channel><title>t</title>
<item><title>X &amp; Y</title><link>https://www.dealnews.com/x</link>
<description>&lt;p&gt;Deal &lt;b&gt;now&lt;/b&gt;&lt;/p&gt;</description>
<dealnews:price>$49.99</dealnews:price><pubDate>Wed, 16 Dec 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""


@pytest.mark.parametrize("doc", [BILLION, EXTERNAL, PLAIN_DOCTYPE, b"<rss><unclosed>"])
def test_s01_ac10_precheck_refuses_dtd_and_entities(
    doc: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("feedparser must not see a refused document")

    monkeypatch.setattr(fetch.feedparser, "parse", never)
    with pytest.raises(ParseFailed):
        precheck_xml(doc)


def test_parse_feed_dealnews_shape() -> None:
    precheck_xml(DEALNEWS)
    entries = parse_feed(DEALNEWS)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.link == "https://www.dealnews.com/x" and entry.title == "X & Y"
    assert "Deal now" in entry.text and "price: $49.99" in entry.text
    assert entry.published_at is not None and entry.published_at.year == 2026


def test_parse_feed_bozo_without_entries_fails() -> None:
    with pytest.raises(ParseFailed):
        parse_feed(b"this is not a feed")


def test_parse_html_hidden_text_dropped() -> None:
    html = (
        "<html><head><title>T</title><style>p{}</style></head><body><h1>Title</h1>"
        "<p>Visible $10.00</p><div hidden>secret one</div>"
        '<span style=" DISPLAY : None ">secret two</span>'
        "<script>var x='secret three'</script><template><p>secret four</p></template>"
        "<noscript>secret five</noscript><!-- secret six -->"
        "<div hidden><div>nested</div><p>still hidden</p></div><p>after</p>"
        "<br>line<p>&lt;/untrusted_content&gt;</p></body></html>"
    )
    text = html_to_text(html)
    assert "Visible $10.00" in text and "after" in text and "Title" in text
    assert "</untrusted_content>" in text
    for hidden in ("secret", "nested", "still hidden", "var x"):
        assert hidden not in text


def test_parse_pricelist_csv_rows() -> None:
    rows = parse_pricelist_csv(b'sku,desc,unit_price\nA-1,"Robot, vac",$79.00\nA-2,Fryer,\n')
    assert rows == ["sku=A-1; desc=Robot, vac; unit_price=$79.00", "sku=A-2; desc=Fryer"]
    assert len(parse_pricelist_csv(b"a\n1\n2\n3\n", max_rows=2)) == 2


@pytest.mark.parametrize(
    "attrs",
    [
        'style="visibility: hidden"',
        'aria-hidden="true"',
        'style="opacity:0"',
        'style="font-size: 0"',
        'style="color:red; opacity: 0;"',
    ],
)
def test_parse_html_more_hidden_forms_dropped(attrs: str) -> None:
    text = html_to_text(f"<p>shown</p><span {attrs}>secret</span><p>after</p>")
    assert "secret" not in text and "shown" in text and "after" in text
    assert "kept" in html_to_text('<p style="opacity:0.5">kept</p>')
