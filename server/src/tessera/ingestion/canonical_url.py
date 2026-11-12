"""Port of `backend/src/ingestion/canonicalUrl.ts` (ADR-0024): the canonical URL is the identity key of an Article.

Parsing is WHATWG, through Ada (the library Node's own `URL` is built on), so hosts, dot segments, ports and the form-urlencoded
re-serialization of a sorted query come out as the reference's do. `urllib.parse` does not.
"""

import unicodedata

from ada_url import URL, URLSearchParams

from tessera.lib.list_query import js_trim

# shortcut: a hand-maintained denylist (as in the reference), so a new tracker splits one document into two Articles until it is added; extend it when one shows up in a feed.
TRACKING_PARAM_PREFIXES = ("utm_", "at_")
TRACKING_PARAMS = frozenset({"fbclid", "gclid", "igshid", "mc_cid", "mc_eid", "cmpid", "ncid", "ito", "sh", "smid"})


def _is_tracking_param(name: str) -> bool:
    lower = name.lower()
    return lower in TRACKING_PARAMS or lower.startswith(TRACKING_PARAM_PREFIXES)


def parse_url(raw: str, base: str | None = None) -> URL | None:
    """`new URL(raw, base)`, or None where it throws."""
    try:
        return URL(raw, base) if base is not None else URL(raw)
    except ValueError:
        return None


def canonicalize_url(raw: str) -> str | None:
    """None for anything that is not an absolute http(s) URL: a relative or `javascript:` href is a rejected item."""
    url = parse_url(js_trim(raw))
    if url is None or url.protocol not in ("http:", "https:") or not url.hostname:
        return None
    url.hash = ""
    url.hostname = url.hostname.lower()
    params = URLSearchParams(url.search)
    for name in {name for name in params.keys() if _is_tracking_param(name)}:
        params.delete(name)
    params.sort()
    url.search = str(params)
    path = url.pathname
    if len(path) > 1 and path.endswith("/"):
        url.pathname = path.rstrip("/")
    return url.href


def publisher_domain(canonical: str) -> str:
    """The domain a Publisher is keyed on: the hostname without a leading `www.`."""
    host = URL(canonical).hostname
    return host[4:] if host.startswith("www.") else host


def normalize_title(title: str) -> str:
    """Letters and digits only, lowercased, so a re-punctuated headline still matches itself."""
    pieces: list[str] = []
    for ch in title.lower():
        if unicodedata.category(ch)[0] in "LN":
            pieces.append(ch)
        elif not pieces or pieces[-1] != " ":
            pieces.append(" ")
    return js_trim("".join(pieces))
