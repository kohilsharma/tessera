"""Read side of `backend/src/lib/publisherLeaning.ts` (ADR-0035): a leaning is a cited claim about a Publisher.

The one shape a rating may leave the API in carries its source and credit; a half-recorded or unrecognised
claim is `null` (unrated). `leaningFor`, the only writer, and the AllSides domain table stay with ingestion (S01-19).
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
