"""GDELT GKG and DOC parsing (S01-20, #139): ports of `backend/tests/gkg.test.ts` and `doc.test.ts`, widened.

Every expected value is what the reference TS returned for the same input, recorded in `fixtures/ts_gdelt.json` by
`tests/ts/gdelt_fixtures.ts` (the command is in its header), but for one catch-up plan (#270). Nothing here is computed by the code under test, and nothing
reaches the network.
"""

import base64
import json
import struct
import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pytest

from tessera.ingestion.doc import doc_request_url, parse_doc_art_list
from tessera.ingestion.gkg import (
    GkgWindow, gkg_window_url, is_gkg_window_stamp, parse_gdelt_stamp, parse_gkg_csv, plan_gkg_catch_up, read_gkg_archive,
    resolve_gkg_window_url,
)
from tessera.lib.encoding import iso_ms

FIXTURES = Path(__file__).parent / "fixtures"
TS = json.loads((FIXTURES / "ts_gdelt.json").read_text(encoding="utf-8"))
MAX_CSV = 32 * 1024 * 1024


def attempt(fn):
    try:
        return {"value": fn()}
    except Exception as err:  # noqa: BLE001 - the recorded shape is {value} or {error: message}
        return {"error": str(err)}


def iso(moment: datetime | None) -> str | None:
    return None if moment is None else iso_ms(moment)


# --- GKG rows -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", list(TS["gkgParse"]))
def test_gkg_csv_parses_as_the_reference_does(name):
    recorded = TS["gkgParse"][name]
    csv = recorded["csv"] if recorded.get("csv") is not None else (FIXTURES / "ingestion" / "gkg" / name).read_text(encoding="utf-8")

    def parsed():
        return [{**vars(row), "publishedAt": iso(row.publishedAt)} for row in parse_gkg_csv(csv)]

    assert attempt(parsed) == recorded["result"]


def test_the_recorded_window_has_four_rows_with_annotations_of_every_kind():
    rows = TS["gkgParse"]["20260830190000.gkg.csv"]["result"]["value"]
    assert len(rows) == 4
    assert {a["kind"] for r in rows for a in r["annotations"]} == {"person", "organization", "theme", "location"}


# --- window arithmetic ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("item", TS["resolved"], ids=lambda c: c["lastUpdate"][:60].replace("\n", " ") + "|" + c["endpoint"][-20:])
def test_lastupdate_resolves_as_the_reference_does(item):
    assert attempt(lambda: vars(resolve_gkg_window_url(item["lastUpdate"], item["endpoint"]))) == item["result"]


@pytest.mark.parametrize("item", TS["catchUp"], ids=lambda c: f"{c['cursor']}->{c['current']}")
def test_catch_up_plan_matches_the_reference_up_to_the_cap(item):
    expected = item["result"]
    if item["cursor"] == "20260830100000":  # #270: the recording skips all 35 missed windows; ours reads the newest 8 of them
        assert expected["value"] == {"stamps": ["20260830190000"], "skippedWindows": 35}
        expected = {"value": {"stamps": [
            "20260830170000", "20260830171500", "20260830173000", "20260830174500", "20260830180000", "20260830181500", "20260830183000",
            "20260830184500", "20260830190000"], "skippedWindows": 27}}
    assert attempt(lambda: vars(plan_gkg_catch_up(item["cursor"], item["current"]))) == expected


@pytest.mark.parametrize(("cursor", "skipped"), [("20260830164500", 0), ("20260830163000", 1), ("20260830161500", 2)])
def test_a_plan_at_the_cap_and_just_past_it_reads_the_same_nine_windows(cursor, skipped):
    plan = plan_gkg_catch_up(cursor, "20260830190000")
    assert (len(plan.stamps), plan.stamps[0], plan.stamps[-1], plan.skippedWindows) == (9, "20260830170000", "20260830190000", skipped)


@pytest.mark.parametrize("item", TS["stampChecks"], ids=lambda c: repr(c["value"]))
def test_window_stamps_match_the_reference(item):
    assert is_gkg_window_stamp(item["value"]) == item["isWindow"]
    assert iso(parse_gdelt_stamp(item["value"])) == item["parsed"]


@pytest.mark.parametrize("item", TS["windowUrls"], ids=lambda c: c["url"][-40:])
def test_missed_window_url_sits_beside_the_one_gdelt_named(item):
    assert attempt(lambda: gkg_window_url(GkgWindow(item["url"], "20260830190000"), item["stamp"])) == item["result"]


# --- archives -------------------------------------------------------------------------------------------------------------

def zip_of(compression: int, size: int, declared: int | None) -> bytes:
    """A zip whose one entry is `size` zero bytes, its central directory declaring `declared`: what the committed
    fixtures cannot hold (tens of MB), rebuilt the way `gdelt_fixtures.ts` builds them."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        archive.writestr("a.csv", bytes(size))
    data = bytearray(buffer.getvalue())
    if declared is not None:
        struct.pack_into("<I", data, data.index(b"PK\x01\x02") + 24, declared)
    return bytes(data)


REBUILT = {
    "stored_lies_small": lambda: zip_of(zipfile.ZIP_STORED, MAX_CSV + 1, 1),
    "deflated_lies_small": lambda: zip_of(zipfile.ZIP_DEFLATED, MAX_CSV + 1, 1),
    "deflated_at_ceiling": lambda: zip_of(zipfile.ZIP_DEFLATED, MAX_CSV, None),
}


@pytest.mark.parametrize("name", list(TS["archives"]))
def test_gkg_archive_reads_as_the_reference_does(name):
    recorded = TS["archives"][name]
    data = base64.b64decode(recorded["zip"]) if recorded.get("zip") is not None else REBUILT[name]()
    assert len(data) == recorded["bytes"] or name in REBUILT  # the committed bytes are the ones the reference read
    result = attempt(lambda: read_gkg_archive(data))
    if "value" in result:
        value = result["value"]
        result = {"length": len(value), "prefix": value[:80], "bom": value.startswith("﻿"), "replaced": value.count("�")}
    assert result == recorded["result"]


def test_an_archive_over_the_ceiling_is_refused_before_it_is_opened():
    with pytest.raises(ValueError, match="GKG archive is 67108865 bytes, over the 67108864-byte ceiling"):
        read_gkg_archive(bytes(64 * 1024 * 1024 + 1))


# --- DOC ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("item", TS["docUrls"], ids=lambda c: c["endpoint"][-50:] or "empty")
def test_doc_request_url_matches_the_reference(item):
    assert attempt(lambda: doc_request_url(item["endpoint"])) == item["result"]


@pytest.mark.parametrize("name", list(TS["docParse"]))
def test_doc_artlist_parses_as_the_reference_does(name):
    recorded = TS["docParse"][name]
    body = recorded["body"] if recorded.get("body") is not None else (FIXTURES / "ingestion" / "doc" / ("artlist-capped" if name == "capped" else "artlist")).with_suffix(".json").read_text(encoding="utf-8")
    assert attempt(lambda: [{**vars(a), "seenAt": iso(a.seenAt)} for a in parse_doc_art_list(body)]) == recorded["result"]
