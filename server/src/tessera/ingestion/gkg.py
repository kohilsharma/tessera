"""Port of `backend/src/ingestion/gkg.ts` (ADR-0018, ADR-0024): the GDELT GKG 2.1 15-minute firehose.

A window is one zipped, tab-separated file of 27 fields with no header row. Only the fields Tessera reads are named; GCAM
(field 18) is the deliberate omission and is never carried out of this parser. Error messages are the reference's, byte for
byte: they are copied into `ingestion_runs.errorSummary`.

JavaScript differences kept in view: `trim()` and `\\s` use JavaScript's whitespace set, `\\d` is ASCII, `Date.UTC` maps years
0-99 to 1900-1999 (so the round trip rejects them), `Math.round` rounds half up, `Number.parseFloat` reads a numeric prefix,
and `split("\\n")` is not `splitlines()`.
"""

import math
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

from tessera.ingestion.canonical_url import parse_url
from tessera.ingestion.decode_entities import decode_entities
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN, js_trim

FIELD_COUNT = 27
RECORD_ID, DATE, SOURCE_DOMAIN, DOCUMENT_IDENTIFIER, THEMES, LOCATIONS, PERSONS, ORGANIZATIONS, TONE, EXTRAS_XML = (
    0, 1, 3, 4, 8, 10, 12, 14, 15, 26,
)
# A window is ~3 MB compressed / ~9 MB raw. Both sides are capped because the source is external.
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_CSV_BYTES = 32 * 1024 * 1024
GKG_WINDOW_MS = 15 * 60 * 1000
# Two hours: enough to heal a lunch break or a restart, short enough that a machine off all weekend skips most of the backfill.
MAX_CATCH_UP_WINDOWS = 8
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MS = timedelta(milliseconds=1)


@dataclass
class GkgRow:
    recordId: str | None
    sourceDomain: str | None
    documentIdentifier: str | None  # raw, not canonicalized: that happens in one place, in the run
    title: str | None
    publishedAt: datetime | None
    tone: float | None
    annotations: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class GkgWindow:
    url: str
    stamp: str


@dataclass
class GkgCatchUp:
    stamps: list[str]  # oldest first, ending with the current window; empty when the cursor already names it
    skippedWindows: int  # windows passed over for exceeding the cap


def _text_of(value: str | None) -> str | None:
    trimmed = None if value is None else js_trim(value)
    return None if trimmed in (None, "") else trimmed


def resolve_gkg_window_url(last_update: str, endpoint: str) -> GkgWindow:
    """`lastupdate.txt` is three `size md5 url` lines. The file it names must sit on the host the operator pointed the connector
    at: a body that names somewhere else is rejected rather than fetched."""
    url = next(
        (candidate for candidate in (JS_WS_RUN.split(js_trim(line))[-1] for line in last_update.split("\n")) if candidate.endswith(".gkg.csv.zip")),
        None,
    )
    if not url:
        raise ValueError("lastupdate.txt carries no .gkg.csv.zip line")
    expected = parse_url(endpoint)
    if expected is None:
        raise ValueError("Invalid URL")
    named = parse_url(url)
    if named is None:
        raise ValueError("Invalid URL")
    if named.host != expected.host:
        raise ValueError(f"lastupdate.txt names a file off the connector's own host ({expected.host}): {url}")
    match = re.search(r"([0-9]{14})\.gkg\.csv\.zip\Z", url)
    if not match:
        raise ValueError(f"GKG file name carries no 15-minute window stamp: {url}")
    return GkgWindow(url, match.group(1))


def _epoch_ms(moment: datetime) -> int:
    return (moment - _EPOCH) // _MS


def _format_stamp(at_ms: int) -> str:
    moment = _EPOCH + timedelta(milliseconds=at_ms)
    return f"{moment.year:04d}{moment.month:02d}{moment.day:02d}{moment.hour:02d}{moment.minute:02d}{moment.second:02d}"


def parse_gdelt_stamp(value: str | None) -> datetime | None:
    """YYYYMMDDHHMMSS in UTC. `Date.UTC` rolls impossible dates forward (and reads years 0-99 as 19xx), so the JS round-trips
    every component; here an impossible date raises and a year below 100 is refused for the same reason."""
    match = re.fullmatch(r"([0-9]{4})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})", value or "")
    if not match:
        return None
    year, month, day, hour, minute, second = (int(part) for part in match.groups())
    if year < 100:
        return None
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except ValueError:
        return None


def plan_gkg_catch_up(cursor: str | None, current: str) -> GkgCatchUp:
    """Given the last window this connector finished and the one GDELT is publishing now, which windows to read."""
    current_at = parse_gdelt_stamp(current)
    if current_at is None:
        raise ValueError(f"Not a 15-minute window stamp: {current}")
    held = parse_gdelt_stamp(cursor)
    # A connector's first run: going live is the only honest option, there is no history to have a gap in.
    if held is None:
        return GkgCatchUp([current], 0)
    # Epoch 0 is itself on a 15-minute boundary, so flooring lands on GDELT's grid (an off-grid cursor would name files GDELT
    # never published).
    start = _epoch_ms(held) // GKG_WINDOW_MS * GKG_WINDOW_MS
    # `Math.round` rounds half up; Python's `round` rounds half to even.
    missed = (2 * (_epoch_ms(current_at) - start) + GKG_WINDOW_MS) // (2 * GKG_WINDOW_MS) - 1
    if missed < 0:  # the cursor is the current window, or ahead of it after an upstream clock correction
        return GkgCatchUp([], 0)
    # Past the cap the reference read the current window alone. GDELT's CDN can answer 404 for the newest files for an hour, so a
    # cursor that old would never move again; read the newest missed windows too (a deliberate divergence).
    skipped = max(0, missed - MAX_CATCH_UP_WINDOWS)
    return GkgCatchUp([*(_format_stamp(start + (step + 1) * GKG_WINDOW_MS) for step in range(skipped, missed)), current], skipped)


def is_gkg_window_stamp(value: str | None) -> bool:
    parsed = parse_gdelt_stamp(value)
    return parsed is not None and parsed.minute % 15 == 0 and parsed.second == 0


def gkg_window_url(current: GkgWindow, stamp: str) -> str:
    """A missed window's file sits beside the current one, so its URL is derived from the URL GDELT itself named (and so inherits
    the host check `resolve_gkg_window_url` already made)."""
    url = parse_url(f"{stamp}.gkg.csv.zip", current.url)
    if url is None:
        raise ValueError("Invalid URL")
    return url.href


def read_gkg_archive(archive: bytes) -> str:
    """The one CSV entry of a window's zip. The declared size is checked before anything is inflated, and the bytes actually read
    after (a central directory can lie), so a hostile archive cannot be inflated past the ceiling."""
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError(f"GKG archive is {len(archive)} bytes, over the {MAX_ARCHIVE_BYTES}-byte ceiling")
    try:
        with zipfile.ZipFile(BytesIO(archive)) as zf:
            chosen: zipfile.ZipInfo | None = None
            for info in zf.infolist():
                if not info.filename.lower().endswith(".csv"):
                    continue
                if chosen is not None:
                    raise ValueError("GKG archive holds more than one .csv entry")
                if info.file_size > MAX_CSV_BYTES:
                    raise ValueError(f"GKG CSV is {info.file_size} uncompressed bytes, over the {MAX_CSV_BYTES}-byte ceiling")
                chosen = info
            if chosen is None:
                raise ValueError("GKG archive holds no .csv entry")
            assert zf.fp is not None
            zf.fp.seek(chosen.header_offset)
            local = zf.fp.read(30)
            if len(local) < 30 or local[:4] != b"PK\x03\x04":
                raise ValueError("invalid zip data")
            name_length, extra_length = struct.unpack("<HH", local[26:30])
            zf.fp.seek(chosen.header_offset + 30 + name_length + extra_length)
            raw = zf.fp.read(chosen.compress_size)
    except (zipfile.BadZipFile, struct.error, EOFError):
        raise ValueError("invalid zip data") from None  # fflate's message
    if chosen.compress_type == zipfile.ZIP_STORED:
        csv = raw
    elif chosen.compress_type == zipfile.ZIP_DEFLATED:
        # fflate sizes its output by the declared size and stops there, so that is the bound here too (`max_length=0` would be
        # unlimited, hence the guard). A stored entry has no inflation to bound: its length is its compressed size.
        try:
            csv = zlib.decompressobj(-zlib.MAX_WBITS).decompress(raw, chosen.file_size) if chosen.file_size else b""
        except zlib.error:
            raise ValueError("invalid zip data") from None
    else:
        raise ValueError(f"unknown compression type {chosen.compress_type}")
    if len(csv) > MAX_CSV_BYTES:
        raise ValueError(f"GKG CSV is {len(csv)} extracted bytes, over the {MAX_CSV_BYTES}-byte ceiling")
    return csv.decode("utf-8", errors="replace")  # `Buffer#toString("utf-8")` keeps a BOM, so no `utf-8-sig`


def _extra_tag(extras: str | None, tag: str) -> str | None:
    """V2EXTRASXML is XML-shaped but not well-formed (real titles carry a bare `&`), so it is read tag by tag."""
    if not extras:
        return None
    match = re.search(f"<{tag}>([^<]*)</{tag}>", extras)
    return _text_of(match.group(1)) if match else None


_PARSE_FLOAT = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", re.ASCII)


def _average_tone(value: str | None) -> float | None:
    """`Number.parseFloat(first component)`: a numeric prefix is enough (`1.5abc` is 1.5), anything not finite is None."""
    text = _text_of(value)
    head = "" if text is None else text.split(",")[0].lstrip(JS_WHITESPACE)
    match = _PARSE_FLOAT.match(head)
    if not match:
        return None
    number = float(match.group(0))
    return number if math.isfinite(number) else None


def _char_offset(value: str | None) -> int | None:
    """`charOffset` is an int4 column. Digits only: `Number("")` is 0, so a `Name,`-shaped entry would otherwise be accepted."""
    digits = js_trim(value or "")
    return int(digits) if re.fullmatch(r"[0-9]{1,9}", digits) else None


def _surface_name(value: str | None) -> str | None:
    """Preserved byte for byte: resolution needs the reported form; the trim only decides whether there is a name."""
    name = value or ""
    return None if js_trim(name) == "" else name


def _name_annotations(value: str | None, kind: str) -> list[dict[str, Any]]:
    """Persons, organizations and themes share one shape: `;`-separated `Name,charOffset`, split at the *last* comma because GDELT
    does not escape commas inside a name."""
    found = []
    for entry in (value or "").split(";"):
        comma = entry.rfind(",")
        if comma < 0:
            continue
        surface_name, char_offset = _surface_name(entry[:comma]), _char_offset(entry[comma + 1:])
        if surface_name is not None and char_offset is not None:
            found.append({"kind": kind, "surfaceName": surface_name, "charOffset": char_offset, "locationDetail": None})
    return found


_LOCATION_PARTS = 9
_LOC_NAME, _LOC_COUNTRY, _LOC_LAT, _LOC_LON, _LOC_FEATURE, _LOC_OFFSET = 1, 2, 5, 6, 7, 8
_COORDINATE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", re.ASCII)
_ABSENT = object()


def _coordinate(value: str | None, limit: int) -> Any:
    """None is honest absence (GKG could not place the location); `_ABSENT` is present but unreadable, which the caller drops.
    An integral value is stored as an int, as `JSON.stringify(12)` writes it (`12.0` would be a different jsonb text)."""
    text = _text_of(value)
    if text is None:
        return None
    if not _COORDINATE.fullmatch(text):
        return _ABSENT
    parsed = float(text)
    if not math.isfinite(parsed) or abs(parsed) > limit:
        return _ABSENT
    return int(parsed) if parsed.is_integer() else parsed


def _location_annotations(value: str | None) -> list[dict[str, Any]]:
    found = []
    for entry in (value or "").split(";"):
        parts = entry.split("#")
        if len(parts) != _LOCATION_PARTS:
            continue
        surface_name, char_offset = _surface_name(parts[_LOC_NAME]), _char_offset(parts[_LOC_OFFSET])
        latitude, longitude = _coordinate(parts[_LOC_LAT], 90), _coordinate(parts[_LOC_LON], 180)
        if surface_name is None or char_offset is None or latitude is _ABSENT or longitude is _ABSENT:
            continue
        # A FeatureID is a GNS/GNIS number for a place and a country code for a whole country, so it stays a string. ADM1 and
        # ADM2 are dropped: nothing in ADR-0019 resolves on them.
        detail = {"featureId": _text_of(parts[_LOC_FEATURE]), "countryCode": _text_of(parts[_LOC_COUNTRY]), "latitude": latitude, "longitude": longitude}
        found.append({"kind": "location", "surfaceName": surface_name, "charOffset": char_offset, "locationDetail": detail})
    return found


def _row(fields: list[str]) -> GkgRow:
    # A row that is not exactly 27 fields cannot be read positionally at all: an extra tab shifts every index. Nulls throughout
    # make it a failed item, which is the honest outcome.
    if len(fields) != FIELD_COUNT:
        return GkgRow(_text_of(fields[RECORD_ID]), None, None, None, None, None, [])
    extras = _text_of(fields[EXTRAS_XML])
    title = _extra_tag(extras, "PAGE_TITLE")
    domain = _text_of(fields[SOURCE_DOMAIN])
    # The publisher's own timestamp (present in ~60% of rows) is preferred; V2.1DATE, when GDELT saw the document, is the fallback.
    published = parse_gdelt_stamp(_extra_tag(extras, "PAGE_PRECISEPUBTIMESTAMP")) or parse_gdelt_stamp(_text_of(fields[DATE]))
    return GkgRow(
        recordId=_text_of(fields[RECORD_ID]),
        sourceDomain=None if domain is None else domain.lower(),
        documentIdentifier=_text_of(fields[DOCUMENT_IDENTIFIER]),
        title=None if title is None else decode_entities(title),
        publishedAt=published,
        tone=_average_tone(fields[TONE]),
        annotations=[
            *_name_annotations(fields[PERSONS], "person"),
            *_name_annotations(fields[ORGANIZATIONS], "organization"),
            *_name_annotations(fields[THEMES], "theme"),
            *_location_annotations(fields[LOCATIONS]),
        ],
    )


def parse_gkg_csv(csv: str) -> list[GkgRow]:
    """Every non-empty line yields a row, including a mutilated one, so the caller fails *that item*. Only a body that is not a
    GKG file at all (an HTML error page from the CDN) fails the whole run."""
    # shortcut: the window is split in memory (~9 MB), so GCAM is briefly resident before being dropped; stream if windows grow.
    rows = [line.split("\t") for line in csv.split("\n") if js_trim(line) != ""]
    if not any(len(fields) == FIELD_COUNT for fields in rows):
        raise ValueError(f"Not a GKG 2.1 CSV: no row carries {FIELD_COUNT} tab-separated fields")
    return [_row(fields) for fields in rows]
