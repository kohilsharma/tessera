"""Port of `backend/src/lib/coverageSpectrum.ts`: how a Story's accepted reporting divides along the leaning axis."""

from tessera.lib.publisher_leaning import LEANING_BANDS

BLINDSPOT_SHARE = 0.8


def build_coverage_spectrum(counts: list[tuple[str | None, int]]) -> dict:
    """`counts` is (publisher leaning, number of accepted Articles) pairs.

    shortcut: a leaning outside the five ratings counts as unrated; the reference would add NaN under an
    `undefined` key. A row can only hold one by hand-editing; revisit if the ingestion port ever writes one.
    """
    spectrum = {"left": 0, "centre": 0, "right": 0, "unrated": 0}
    total = 0
    for leaning, count in counts:
        total += count
        spectrum[LEANING_BANDS.get(leaning or "", "unrated")] += count
    rated = spectrum["left"] + spectrum["centre"] + spectrum["right"]
    # sorted() is stable like the reference's sort, so a tie keeps left, centre, right order.
    dominant, dominant_count = sorted(((band, spectrum[band]) for band in ("left", "centre", "right")), key=lambda x: -x[1])[0]
    blindspot = (
        dominant
        if rated >= 2 and rated / total >= 0.5 and dominant in ("left", "right") and dominant_count / rated >= BLINDSPOT_SHARE
        else None
    )
    return {**spectrum, "total": total, "blindspot": blindspot}
