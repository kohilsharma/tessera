"""Read side of `backend/src/lib/publisherLeaning.ts` (ADR-0035): a leaning is a cited claim about a Publisher.

The one shape a rating may leave the API in carries its source and credit; a half-recorded or unrecognised
claim is `null` (unrated). `leaning_for`, the only writer, and the AllSides domain table are below (S01-19); nothing in ingestion may infer a rating.
"""

from typing import Any

LEANING_SOURCES: dict[str, dict[str, str]] = {
    "allsides": {
        "name": "AllSides",
        "attribution": "AllSides Media Bias Ratings™. AllSides Technologies, Inc. Retrieved September 2026.",
        "url": "https://www.allsides.com/media-bias/media-bias-ratings",
        "licence": "CC BY-NC 4.0",
        "licenceUrl": "https://creativecommons.org/licenses/by-nc/4.0/",
    },
}

# AllSides' own published wording for each rating; part of the quotation, not a presentation choice.
LEANING_LABELS = {"left": "Left", "lean_left": "Lean Left", "center": "Center", "lean_right": "Lean Right", "right": "Right"}

# The three-way axis DESIGN.md paints, which the five ratings collapse onto.
LEANING_BANDS = {"left": "left", "lean_left": "left", "center": "centre", "lean_right": "right", "right": "right"}

LEANINGS_BY_BAND: dict[str, list[str]] = {"left": [], "centre": [], "right": []}
for _leaning, _band in LEANING_BANDS.items():
    LEANINGS_BY_BAND[_band].append(_leaning)


def to_public_leaning(publisher: Any) -> dict[str, Any] | None:
    """`publisher` is a mapped Publisher (or anything with `leaning` and `leaningSource`)."""
    leaning, leaning_source = publisher.leaning, publisher.leaningSource
    if not leaning or not leaning_source:
        return None
    label, source = LEANING_LABELS.get(leaning), LEANING_SOURCES.get(leaning_source)
    if not label or not source:
        return None
    return {"rating": leaning, "label": label, "band": LEANING_BANDS[leaning], "source": source}


# Read off AllSides' own per-source pages, one page per row; only domains actually read that way are here, because a rating
# recalled rather than read is exactly the invented claim about a real publisher this feature exists to avoid. Extend it by
# reading a page, never by inference. The comments are the reference's.
ALLSIDES_RATED_DOMAINS: dict[str, str] = {
    "theguardian.com": "left",
    "aljazeera.com": "lean_left",
    "apnews.com": "lean_left",
    "cnn.com": "lean_left",
    "nbcnews.com": "lean_left",
    "npr.org": "lean_left",
    "politico.com": "lean_left",
    "washingtonpost.com": "lean_left",
    "bbc.co.uk": "center",
    "bbc.com": "center",
    "thehill.com": "center",
    "wsj.com": "center",
    "nypost.com": "lean_right",
    "washingtonexaminer.com": "lean_right",
    "washingtontimes.com": "lean_right",
    "dailywire.com": "right",
    "foxnews.com": "right",
    "newsmax.com": "right",
    # The three rows below were read off their AllSides pages on 2026-09-08 (chapter
    # 03 of docs/archive/course/plans/ added their feeds; the same rule applied — a page read, not
    # an inference). Bias-meter values at the time: Breitbart 5.00, Daily Caller
    # 3.80, CBS News (Online) -1.50.
    "breitbart.com": "right",
    "dailycaller.com": "right",
    "cbsnews.com": "lean_left",
}


def leaning_for(domain: str) -> dict[str, str] | None:
    """The only writer of a leaning: the longest rated domain `domain` is, or sits beneath, on a dot boundary."""
    host = domain.lower().removeprefix("www.")
    rated = [c for c in ALLSIDES_RATED_DOMAINS if host == c or host.endswith(f".{c}")]
    if not rated:
        return None
    best = max(rated, key=len)
    return {"leaning": ALLSIDES_RATED_DOMAINS[best], "leaningSource": "allsides"}
