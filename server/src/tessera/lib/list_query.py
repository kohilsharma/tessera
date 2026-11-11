"""Port of `backend/src/lib/listQuery.ts`: the filter, sort and pagination contract every reader list shares.

Param names and their 422 messages are the reference's. A repeated param is what Express's query parser makes
an array: `Number()` of it is NaN and `String()` of it joins with commas, which is how it is read here.
"""

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from tessera.lib.errors import ApiError

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 50
JS_WHITESPACE = "\t\n\v\f\r                  　﻿"


def js_trim(value: str) -> str:
    """`String.prototype.trim`."""
    return value.strip(JS_WHITESPACE)
JS_WS = f"[{re.escape(JS_WHITESPACE)}]"  # one JavaScript whitespace character, for patterns
JS_WS_RUN = re.compile(JS_WS + "+")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)  # use with fullmatch: `$` would accept a trailing newline
ISO_DATE = re.compile(
    r"([+-]\d{6}|\d{4})(?:-(\d{2})(?:-(\d{2}))?)?"
    r"(?:[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?"
    r"(?:([Zz])|([+-])(\d{2}):?(\d{2}))?",
    re.ASCII,
)
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
MONTHS = {name: n for n, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DATE_ZONES = {"ut": 0, "utc": 0, "gmt": 0, "z": 0, "est": -5, "edt": -4, "cst": -6, "cdt": -5, "mst": -7, "mdt": -6, "pst": -8, "pdt": -7}


def is_uuid(value: str) -> bool:
    return UUID_RE.fullmatch(value) is not None


def parse_number(raw: str) -> float:
    """JavaScript's `Number(string)`: its whitespace, ASCII decimal grammar and unsigned base prefixes."""
    value = raw.strip(JS_WHITESPACE)
    if not value:
        return 0.0
    if re.fullmatch(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)", value):
        try:
            return float(int(value, 0))
        except OverflowError:
            return math.inf
    if not re.fullmatch(r"[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|Infinity)", value):
        return math.nan
    return float(value)


def _query_entries(params: QueryParams, name: str) -> list[tuple[str, str]]:
    """The named qs subtree, including bracketed keys; Express reads at most 1000 query entries."""
    return [(key[len(name):], value) for key, value in params.multi_items()[:1000] if key.partition("[")[0] == name]


def positive_int(params: QueryParams, fallback: int, errors: list[str], field: str) -> int:
    """`Number(req.query[field])`: a scalar or one-leaf array is numeric; objects and multiple leaves are NaN."""
    raw = _query_entries(params, field)
    if not raw:
        return fallback
    suffix, value = raw[0]
    # Express's qs parser: depth 5, canonical array indices below 1000; other bracket keys construct objects.
    parts = re.findall(r"\[[^\]]*\]", suffix)
    is_array = (
        0 < len(parts) <= 5
        and suffix.count("[") == len(parts)
        and all(re.fullmatch(r"\[(?:|0|[1-9][0-9]{0,2})\]", part) for part in parts)
    )
    n = parse_number(value) if len(raw) == 1 and (not suffix or is_array) else math.nan
    if not math.isfinite(n) or n != int(n) or n < 1:
        errors.append(f"{field} must be a positive integer")
        return fallback
    return int(n)


def joined(params: QueryParams, name: str) -> str | None:
    """`String(req.query[name])`: None when absent, repeated values joined with commas."""
    values = params.getlist(name)
    return ",".join(values) if values else None


def single(params: QueryParams, name: str) -> str | None:
    """`typeof req.query[name] === "string"`: repeated or bracketed values are arrays/objects, not strings."""
    entries = _query_entries(params, name)
    return entries[0][1] if len(entries) == 1 and entries[0][0] == "" else None


def _legacy_date(raw: str) -> tuple[int, int, int, int, int, int, int, int | None] | None:
    """V8's legacy ordering: numeric MDY/YMD, named months, clock, AM/PM and named/numeric zones."""
    # Date's legacy lexer treats Unicode line/paragraph separators as words, unlike Number().
    whitespace = JS_WHITESPACE.replace("\u2028", "").replace("\u2029", "")
    raw = re.sub(f"[{re.escape(whitespace)}]", " ", raw)
    tokens = re.findall(r"[0-9]+|[A-Za-z\u0080-\uffff]+|.", raw, re.DOTALL)
    date, clock = [], []
    month = hour_offset = offset = None
    read_number = False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if token == "(":
            depth = 1
            while i < len(tokens) and depth:
                depth += (tokens[i] == "(") - (tokens[i] == ")")
                i += 1
            continue
        if token.isascii() and token.isdigit():
            n = int(token[:9])  # V8 reads at most nine significant numeral digits.
            read_number = True
            if i < len(tokens) and tokens[i] == ":":
                clock.append(n)
                i += 1
                if i < len(tokens) and tokens[i] == ":":
                    if len(clock) != 1:
                        return None
                    clock.append(0)
                    i += 1
            elif len(clock) in (1, 2) and n < 60:
                clock.append(n)
                if i < len(tokens) and tokens[i] == ".":
                    i += 1
                    if i == len(tokens) or not tokens[i].isascii() or not tokens[i].isdigit():
                        return None
                    clock += [0] * (3 - len(clock)) + [int(tokens[i][:3].ljust(3, "0"))]
                    i += 1
                if i < len(tokens) and tokens[i] not in whitespace and tokens[i].lower() not in ("z", "+", "-"):
                    return None
            else:
                date.append(n)
                if len(date) > 3:
                    return None
                if i < len(tokens) and tokens[i] == "-":
                    i += 1
        elif token[:3].lower() in MONTHS:
            month = MONTHS[token[:3].lower()]
            if i < len(tokens) and tokens[i] == "-":
                i += 1
        elif token.lower() in ("am", "pm") and clock:
            hour_offset = 0 if token.lower() == "am" else 12
        elif token.lower() in DATE_ZONES and read_number:
            offset = DATE_ZONES[token.lower()] * 60
        elif token in ("+", "-") and (offset == 0 or clock):
            if i == len(tokens) or not tokens[i].isascii() or not tokens[i].isdigit():
                return None
            zone = tokens[i]
            i += 1
            if len(zone) > 4:
                return None
            hours, minutes = (int(zone), 0) if len(zone) <= 2 else (int(zone[:-2]), int(zone[-2:]))
            if i < len(tokens) and tokens[i] == ":":
                i += 1
                if i == len(tokens) or not tokens[i].isascii() or not tokens[i].isdigit():
                    return None
                minutes = int(tokens[i][:9])
                i += 1
            offset = (1 if token == "+" else -1) * (hours * 60 + minutes)
        elif token in ("+", "-", ")") and read_number:
            return None
        elif token.isalpha() or (ord(token[0]) >= 128 and token not in whitespace):
            if read_number or (i < len(tokens) and tokens[i].isdigit()):
                return None
        if len(clock) > 4:
            return None
    if not date:
        return None
    if month is None:
        a, b, c = (date + [1, 1])[:3]
        year, month, day = (a, b, c) if not 1 <= a <= 31 else (c, a, b)
    else:
        a, b = (date + [0])[:2]
        year, day = (0, a) if len(date) == 1 else (b, a) if 1 <= a <= 31 else (a, b)
    year += 2000 if 0 <= year <= 49 else 1900 if 50 <= year <= 99 else 0
    h, mi, s, ms = (clock + [0] * 4)[:4]
    if hour_offset is not None:
        if not 0 <= h <= 12:
            return None
        h = h % 12 + hour_offset
    return year, month, day, h, mi, s, ms, offset


def parse_date(raw: str, end_of_day: bool = False) -> datetime | None:
    """Reference ISO/legacy dates; unzoned clocks use the server zone, ISO date-only uses UTC."""
    match = ISO_DATE.fullmatch(raw)
    if not match:
        parts = _legacy_date(raw)
        if parts is None:
            return None
        y, mo, d, h, mi, s, ms, offset = parts
    else:
        year, month, day, hour, minute, second, fraction, zulu, sign, off_h, off_m = match.groups()
        y, mo, d = int(year), int(month or 1), int(day or 1)
        h, mi, s = int(hour or 0), int(minute or 0), int(second or 0)
        ms = int((fraction or "0")[:3].ljust(3, "0"))
        if (off_h and (int(off_h) > 23 or int(off_m) > 59)) or (sign and hour is None):
            return None
        offset = 0 if zulu or hour is None else None
        if sign:
            offset = (1 if sign == "+" else -1) * (int(off_h) * 60 + int(off_m))
    if not (1 <= mo <= 12 and 1 <= d <= 31 and mi <= 59 and s <= 59):
        return None
    if h == 24 and (mi or s or ms or (match and (fraction or "").strip("0"))):
        return None
    if h > 24:
        return None
    try:
        # shortcut: datetime's civil-year range is 1..9999; widen only if a reader needs dates outside it.
        moment = datetime(y, mo, 1) + timedelta(days=d - 1, hours=h, minutes=mi, seconds=s, milliseconds=ms)
        moment = moment.astimezone(UTC) if offset is None else moment.replace(tzinfo=UTC) - timedelta(minutes=offset)
    except (ValueError, OverflowError, OSError):
        return None
    if end_of_day and DATE_ONLY.fullmatch(raw):  # <input type="date"> sends midnight; "to 4 Jan" must keep that whole day
        moment = moment.replace(hour=23, minute=59, second=59, microsecond=999000)
    return moment


@dataclass(frozen=True)
class ListQuery:
    page: int
    page_size: int
    sort_by: str
    sort_dir: str
    category: str | None
    date_from: datetime | None
    date_to: datetime | None


def parse_list_query(
    params: QueryParams,
    *,
    allowed_sort_by: Sequence[str],
    default_sort_by: str,
    allowed_categories: Sequence[str] | None = None,
    max_page_size: int | None = None,
) -> ListQuery:
    """Raises 422 with every problem joined by "; ", in the reference's order."""
    errors: list[str] = []
    page = positive_int(params, 1, errors, "page")
    page_size = positive_int(params, DEFAULT_PAGE_SIZE, errors, "pageSize")
    max_page_size = max_page_size or MAX_PAGE_SIZE
    if page_size > max_page_size:
        errors.append(f"pageSize must be at most {max_page_size}")

    raw_sort = joined(params, "sort")
    parts = (default_sort_by if raw_sort is None else raw_sort).split(":")
    if len(parts) > 2:
        errors.append("sort must be 'field' or 'field:asc|desc'")
    sort_by = parts[0]
    if sort_by not in allowed_sort_by:
        errors.append(f"sort field must be one of: {', '.join(allowed_sort_by)}")
    sort_dir = "desc"
    raw_dir = parts[1] if len(parts) > 1 else "desc"
    if raw_dir not in ("asc", "desc"):
        errors.append("sort direction must be 'asc' or 'desc'")
    else:
        sort_dir = raw_dir

    category = None
    if "category" in params:
        value = single(params, "category")
        if value is None or value not in (allowed_categories or ()):
            errors.append(f"category must be one of: {', '.join(allowed_categories) if allowed_categories else '(none configured)'}")
        else:
            category = value

    date_from = date_to = None
    for name, end_of_day in (("dateFrom", False), ("dateTo", True)):
        raw = joined(params, name)
        if raw is None:
            continue
        moment = parse_date(raw, end_of_day)
        if moment is None:
            errors.append(f"{name} must be a valid date")
        elif end_of_day:
            date_to = moment
        else:
            date_from = moment
    if date_from and date_to and date_from > date_to:
        errors.append("dateFrom must not be after dateTo")

    if errors:
        raise ApiError(422, "; ".join(errors))
    return ListQuery(page, page_size, sort_by, sort_dir, category, date_from, date_to)


def parse_reader_filters(params: QueryParams) -> tuple[str | None, uuid.UUID | None]:
    """The filters /stories and /articles share: `leaning` (a band) and `publisher` (an id). Returns (band, publisher id)."""
    errors: list[str] = []
    leaning = None
    if "leaning" in params:
        value = single(params, "leaning")
        if value in ("left", "centre", "right"):
            leaning = value
        else:
            errors.append("leaning must be one of: left, centre, right")
    publisher_id = None
    raw = joined(params, "publisher")
    if raw is not None:
        if is_uuid(raw):
            publisher_id = uuid.UUID(raw)
        else:
            errors.append("publisher must be a publisher id")
    if errors:
        raise ApiError(422, "; ".join(errors))
    return leaning, publisher_id


def paginate(session: Session, stmt: Select[Any], id_column: ColumnElement[Any], page: int, page_size: int) -> tuple[list[Any], int]:
    """The rows of one page and the total. The primary key breaks ties after the caller's sort, so a tie cannot repeat or drop a row across pages."""
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = session.execute(stmt.order_by(id_column.asc()).offset((page - 1) * page_size).limit(page_size)).all()
    return rows, total


def to_envelope(items: list[Any], page: int, page_size: int, total: int) -> dict[str, Any]:
    return {"items": items, "page": page, "pageSize": page_size, "total": total, "totalPages": max(1, math.ceil(total / page_size))}
