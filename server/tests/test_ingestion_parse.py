"""The pure half of `backend/src/ingestion/` ported in S01-19: feed parsing, canonical URLs, entities, dates, leaning, Readability.

Every expected value is what the reference TS returned for the same input, recorded in `fixtures/ts_ingestion.json` by
`cd backend && NODE_ENV=test npx tsx ../server/tests/ts/ingestion_fixtures.ts`. Nothing here is computed by the Python under test.
"""

import json
import time
from pathlib import Path

import pytest

from tessera.ingestion.canonical_url import canonicalize_url, normalize_title, publisher_domain
from tessera.ingestion.decode_entities import decode_entities
from tessera.ingestion.readability import ExtractionError, extract_article_text
from tessera.ingestion.rss import parse_rss_feed
from tessera.lib.encoding import iso_ms
from tessera.lib.list_query import parse_date
from tessera.lib.publisher_leaning import ALLSIDES_RATED_DOMAINS, leaning_for

FIXTURES = Path(__file__).parent / "fixtures"

@pytest.fixture(autouse=True)
def utc_zone(monkeypatch):
    """A date with no zone is read in the local zone by `new Date()` and by `parse_date`; the TS fixtures were recorded under UTC."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()

TS = json.loads((FIXTURES / "ts_ingestion.json").read_text())

# Where the Python scanner deliberately differs (recorded in the stage 01 discrepancy list, D83): fast-xml-parser
# expands the entities a DOCTYPE declares; here none is, so the reference spelling stays literal.
KNOWN_DIFFERENCES = {"rss_doctype_and_comment_and_pi": {"channelTitle": "T &x;"}}


def outcome(xml: str, base: str | None = None) -> dict:
    try:
        feed = parse_rss_feed(xml, base)
    except Exception as err:  # noqa: BLE001 - the reference records the message of whatever it threw
        return {"error": str(err)}
    return {
        "channelTitle": feed.channel_title, "lastBuildDate": feed.last_build_date,
        "items": [
            {"title": i.title, "link": i.link, "publishedAt": iso_ms(i.published_at) if i.published_at else None, "text": i.text}
            for i in feed.items
        ],
    }


@pytest.mark.parametrize("name", sorted(TS["rssFixtures"]))
def test_committed_feeds_parse_as_the_reference_does(name):
    xml = (FIXTURES / "ingestion" / "rss" / name).read_text(encoding="utf-8")
    assert outcome(xml, f"https://feeds.example/{name}") == TS["rssFixtures"][name]


@pytest.mark.parametrize("name", sorted(TS["inline"]))
def test_hand_written_documents_parse_as_the_reference_does(name):
    sample = TS["inline"][name]
    got = outcome(sample["xml"], sample["base"])
    expected = {**sample["result"], **KNOWN_DIFFERENCES.get(name, {})}
    assert got == expected


def test_the_guardian_feed_is_past_fast_xml_parsers_default_entity_cap():
    # #61: 2,024 entity references in one document; the cap that admits it is the reference's, proven offline.
    xml = (FIXTURES / "ingestion" / "rss" / "guardian-world.xml").read_text(encoding="utf-8")
    assert xml.count("&") > 2_000
    assert len(parse_rss_feed(xml).items) == 45


@pytest.mark.parametrize("sample", TS["canonical"], ids=lambda c: repr(c["raw"]))
def test_canonical_urls_equal_the_reference(sample):
    got = canonicalize_url(sample["raw"])
    assert got == sample["canonical"]
    if got is not None:
        assert publisher_domain(got) == sample["domain"]


@pytest.mark.parametrize("sample", TS["normalized"], ids=lambda c: repr(c["title"]))
def test_normalized_titles_equal_the_reference(sample):
    assert normalize_title(sample["title"]) == sample["normalized"]


@pytest.mark.parametrize("sample", TS["entities"], ids=lambda c: repr(c["input"]))
def test_decoded_entities_equal_the_reference(sample):
    assert decode_entities(sample["input"]) == sample["decoded"]


@pytest.mark.parametrize("sample", TS["dates"], ids=lambda c: repr(c["raw"]))
def test_feed_dates_equal_new_date(sample):
    # RFC 822 with named zones (GMT, EST, EDT, ...) and numeric ones, ISO forms and the garbage `new Date` refuses.
    moment = parse_date(sample["raw"])
    assert (iso_ms(moment) if moment else None) == sample["iso"]


def test_the_allsides_table_and_leaning_for_equal_the_reference():
    assert ALLSIDES_RATED_DOMAINS == TS["allsides"]
    for sample in TS["leaning"]:
        assert leaning_for(sample["domain"]) == sample["leaning"], sample["domain"]


@pytest.mark.parametrize("name", sorted(TS["readability"]))
def test_readability_fixtures_extract_as_the_reference_does(name):
    html = (FIXTURES / "ingestion" / "readability" / name).read_text(encoding="utf-8")
    assert {"text": extract_article_text(html, "https://pages.example/" + name)} == TS["readability"][name]


@pytest.mark.parametrize("name", sorted(TS["readabilityInline"]))
def test_readability_inline_pages_extract_as_the_reference_does(name):
    sample = TS["readabilityInline"][name]
    try:
        got = {"text": extract_article_text(sample["html"], "https://pages.example/x")}
    except ExtractionError as err:
        got = {"error": str(err)}
    assert got == sample["result"]
