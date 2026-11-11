"""Port of `backend/src/timeline/buildTimeline.ts`: a computed read view of a **set of Articles** over time.

The seam takes a set, never a query: `/stories/:id/timeline` passes one Story's accepted members, and
`/search/timeline` passes the search's matches and groups them into lanes against the same axis. Times are
whole milliseconds, as Node reads them, so the bucketing matches the reference to the millisecond.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from tessera.db.models import Article, EvidenceSet, GenerationRun, Publisher
from tessera.lib.public_views import to_public_article

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS
PERIODS = (("hour", HOUR_MS), ("day", DAY_MS), ("week", 7 * DAY_MS))
MAX_BUCKETS = 60


def ms(moment: datetime) -> int:
    return (moment - EPOCH) // timedelta(milliseconds=1)


def from_ms(value: int) -> datetime:
    return EPOCH + timedelta(milliseconds=value)


def _aligned_origin(start: int, size: int) -> int:
    anchor = min(size, DAY_MS)
    return start // anchor * anchor


def _bucket_count(start: int, end: int, size: int) -> int:
    return (end - _aligned_origin(start, size)) // size + 1


def to_timeline_events(evidence_sets: list[EvidenceSet], runs: list[GenerationRun]) -> list[dict[str, Any]]:
    """Only completed runs belong here; which rows to pass is the caller's."""
    return [
        *({"kind": "evidence_frozen", "id": s.id, "at": s.createdAt, "articleCount": s.articleCount} for s in evidence_sets),
        *({"kind": "analysis_completed", "id": r.id, "at": r.completedAt, "lens": r.lens} for r in runs),
    ]


def build_timeline(articles: list[tuple[Article, Publisher]], events: list[dict[str, Any]]) -> dict[str, Any]:
    # Ties on the millisecond break on id; lowercase UUID strings order the same under localeCompare and `<`.
    ordered_articles = sorted(articles, key=lambda pair: (ms(pair[0].publishedAt), str(pair[0].id)))
    points = [{**to_public_article(a, p), "storyId": a.storyId} for a, p in ordered_articles]
    ordered = sorted(events, key=lambda e: (ms(e["at"]), str(e["id"])))

    times = [ms(a.publishedAt) for a, _ in ordered_articles] + [ms(e["at"]) for e in ordered]
    if not times:
        return {"from": None, "to": None, "granularity": "day", "points": points, "events": ordered, "volume": []}

    start, end = min(times), max(times)
    granularity, size = next((p for p in PERIODS if _bucket_count(start, end, p[1]) <= MAX_BUCKETS), PERIODS[-1])
    origin = _aligned_origin(start, size)
    # A set whose only marks are events has no reporting per period at all; a lull inside reporting keeps its zeros.
    counts = [0] * (_bucket_count(start, end, size) if points else 0)
    for a, _ in ordered_articles:
        counts[(ms(a.publishedAt) - origin) // size] += 1
    volume = [{"periodStart": from_ms(origin + i * size), "count": n} for i, n in enumerate(counts)]
    return {"from": from_ms(start), "to": from_ms(end), "granularity": granularity, "points": points, "events": ordered, "volume": volume}


def to_lanes(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    """One lane per Story against the whole set's axis, in the order each Story's coverage began."""
    if not timeline["volume"]:
        return []
    origin = ms(timeline["volume"][0]["periodStart"])
    size = dict(PERIODS)[timeline["granularity"]]
    lanes: dict[Any, dict[str, Any]] = {}
    for point in timeline["points"]:
        if point["storyId"] is None:
            continue
        lane = lanes.setdefault(point["storyId"], {"storyId": point["storyId"], "volume": [0] * len(timeline["volume"])})
        lane["volume"][(ms(point["publishedAt"]) - origin) // size] += 1
    return list(lanes.values())
