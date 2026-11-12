"""Port of `backend/src/ingestion/doc.ts` (ADR-0018): GDELT DOC 2.0, on-demand keyword and `theme:` search.

One request per run, `mode=artlist&format=json`. An artlist record carries no body and no snippet, so a DOC row sits on the same
weakest rung as a GKG row (`metadata_only`, genuinely null text). Error messages are the reference's, byte for byte.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ada_url import URLSearchParams

from tessera.ingestion.canonical_url import parse_url
from tessera.ingestion.gkg import parse_gdelt_stamp
from tessera.lib.encoding import utf16_len, utf16_prefix
from tessera.lib.list_query import JS_WS_RUN, js_trim

# GDELT's own ceiling: a query returns at most 250 records and there is no paging cursor to walk past it. Asking for the maximum
# is what makes "we received exactly this many" a reliable signal that there were more.
DOC_MAX_RECORDS = 250
# Enough of a rejected body to recognise a throttle notice or a block page, not enough to turn errorSummary into a log file.
MAX_REPORTED_BODY = 200


@dataclass
class DocArticle:
    url: str | None  # raw, not canonicalized: that happens in one place, in the run
    title: str | None
    seenAt: datetime | None  # when GDELT saw the document; DOC reports no publication time of its own


def _snippet(body: str) -> str:
    collapsed = js_trim(JS_WS_RUN.sub(" ", body))
    return f"{utf16_prefix(collapsed, MAX_REPORTED_BODY)}…" if utf16_len(collapsed) > MAX_REPORTED_BODY else collapsed


def _text_of(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    trimmed = js_trim(value)
    return trimmed or None


def doc_request_url(endpoint: str) -> str:
    """The endpoint carries `query`, `timespan`, `sort` and the rest; the output shape and record cap are connector-owned because
    the parser only reads one shape and the truncation check only means something at the maximum."""
    url = parse_url(endpoint)
    if url is None:
        raise ValueError("Invalid URL")
    params = URLSearchParams(url.search)
    if not _text_of(params.get("query")):
        raise ValueError(f'DOC connector endpoint carries no "query" parameter: {endpoint}')
    params.set("mode", "artlist")
    params.set("format", "json")
    params.set("maxrecords", str(DOC_MAX_RECORDS))
    url.search = str(params)
    return url.href


def _reject_constant(name: str) -> Any:
    raise ValueError(name)  # `JSON.parse` has no NaN or Infinity literals; Python's would accept them


def _to_doc_article(raw: Any) -> DocArticle:
    record = raw if isinstance(raw, dict) else {}
    title = _text_of(record.get("title"))
    seendate = _text_of(record.get("seendate"))
    return DocArticle(
        url=_text_of(record.get("url")),
        # GDELT tokenizes titles, so `Not Nvidia . Not AMD .` is the real surface form: only the whitespace left behind is collapsed.
        title=None if title is None else JS_WS_RUN.sub(" ", title),
        # `20260830T211500Z`: the same 14 UTC digits GKG stamps, with separators.
        seenAt=parse_gdelt_stamp(None if seendate is None else re.sub(r"[^0-9]", "", seendate)),
    )


def parse_doc_art_list(body: str) -> list[DocArticle]:
    """Throws for a body that is not JSON at all, which is how a throttled or blocked caller finds out: GDELT answers with a 200
    and its own plain-text notice. A missing `articles` key means nothing matched (not a block), so it is an empty list."""
    if js_trim(body) == "":
        raise ValueError("GDELT DOC API returned an empty body")
    try:
        payload = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ValueError(f"GDELT DOC API returned a non-JSON body: {_snippet(body)}") from None
    if not isinstance(payload, dict):
        raise ValueError(f"GDELT DOC API returned no artlist object: {_snippet(body)}")
    if "articles" not in payload:
        return []
    articles = payload["articles"]
    if not isinstance(articles, list):
        raise ValueError(f'GDELT DOC API returned a non-array "articles": {_snippet(body)}')
    return [_to_doc_article(article) for article in articles]
