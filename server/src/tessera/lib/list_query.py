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
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)  # use with fullmatch: `$` would accept a trailing newline
ISO_DATE = re.compile(
    r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?"
    r"(?:[Tt](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?"
    r"(?:([Zz])|([+-])(\d{2}):(\d{2}))?"
)
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_uuid(value: str) -> bool:
    return UUID_RE.fullmatch(value) is not None


def positive_int(raw: list[str], fallback: int, errors: list[str], field: str) -> int:
    """`parsePositiveInt`: JavaScript's `Number(value)` must be a whole number of at least 1. A repeated param is NaN."""
    if not raw:
        return fallback
    # Python float() accepts non-ASCII digits that JavaScript Number() refuses, so trim JavaScript's whitespace set, then require ASCII.
    text = raw[0].strip(JS_WHITESPACE) if len(raw) == 1 else "x"
    if not text.isascii() or any(c.isspace() for c in text):  # float() also trims \x1c-\x1f, which JavaScript does not
        text = "x"
    try:
        n = 0.0 if text == "" else float(text) if "_" not in text else math.nan
    except ValueError:
        n = math.nan
    if math.isnan(n) or math.isinf(n) or n != int(n) or n < 1:  # shortcut: no 0x/0o/0b literals, which JS Number() accepts
        errors.append(f"{field} must be a positive integer")
        return fallback
    return int(n)


def joined(params: QueryParams, name: str) -> str | None:
    """`String(req.query[name])`: None when absent, repeated values joined with commas."""
    values = params.getlist(name)
    return ",".join(values) if values else None


def single(params: QueryParams, name: str) -> str | None:
    """The value when the param was sent once; Express's `typeof x === "string"` is false for a repeated one."""
    values = params.getlist(name)
    return values[0] if len(values) == 1 else None


def parse_date(raw: str, end_of_day: bool = False) -> datetime | None:
    """`new Date(raw)` for the ISO forms a date input or an API client sends; None where JavaScript gives Invalid Date.

    shortcut: no legacy forms ("Jan 4 2026", "12/31/2026"), no +/-YYYYYY years, offsets only as Z or +hh:mm,
    and a time without an offset is read as UTC (the reference reads it in the server's time zone). Upgrade if
    a client ever sends those. A day past the month's end rolls over, as V8 does ("2026-02-30" is 2 March).
    """
    match = ISO_DATE.fullmatch(raw)
    if not match:
        return None
    year, month, day, hour, minute, second, fraction, zulu, sign, off_h, off_m = match.groups()
    y, mo, d = int(year), int(month or 1), int(day or 1)
    h, mi, s = int(hour or 0), int(minute or 0), int(second or 0)
    if not (1 <= mo <= 12 and 1 <= d <= 31 and mi <= 59 and s <= 59 and y >= 1):
        return None
    if h == 24 and not (mi == 0 and s == 0 and not (fraction or "").strip("0")):
        return None
    if h > 24 or (off_h and (int(off_h) > 23 or int(off_m) > 59)):
        return None
    try:
        moment = datetime(y, mo, 1, tzinfo=UTC) + timedelta(days=d - 1, hours=h, minutes=mi, seconds=s, milliseconds=int((fraction or "0")[:3].ljust(3, "0")))
    except OverflowError:
        return None
    if sign:
        moment -= (1 if sign == "+" else -1) * timedelta(hours=int(off_h), minutes=int(off_m))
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
) -> ListQuery:
    """Raises 422 with every problem joined by "; ", in the reference's order."""
    errors: list[str] = []
    page = positive_int(params.getlist("page"), 1, errors, "page")
    page_size = positive_int(params.getlist("pageSize"), DEFAULT_PAGE_SIZE, errors, "pageSize")
    if page_size > MAX_PAGE_SIZE:
        errors.append(f"pageSize must be at most {MAX_PAGE_SIZE}")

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
