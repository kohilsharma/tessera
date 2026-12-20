"""Port of `comparableStories` in `backend/src/generation/evidence.ts` (#56): the Stories an analysis can actually be written
about, which the Investor dashboard routes into.

Candidate discovery is one cheap aggregate; the final gate calls `select_evidence` itself, so wire-copy collapse and every
future eligibility rule have one implementation. Candidates are *ranked* by coverage balance, never filtered on it: leaning
comes from AllSides, which rates nationally prominent outlets, and the curated corpus publishers are unrated by definition, so
a strict balance filter would empty the dashboard. Ranking scores the leaning balance of each candidate's distinct *eligible*
Publishers (who is reporting, not how much), bucketed by the one `build_coverage_spectrum`; that score is not a Coverage
Spectrum, which counts Articles. The Coverage Spectrum a row *displays* is the
Story page's (`spectra`: every accepted member, counted per Article, as CONTEXT.md defines Coverage Spectrum), so the row equals
`/stories/:id` (D70). The Node reference displayed the Publisher count; the founder chose the glossary at stage exit.
"""

import unicodedata
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.generation.config import MIN_DISTINCT_PUBLISHERS
from tessera.generation.evidence import NON_SPACE, distinct_publisher_count, epoch_ms, select_evidence
from tessera.lib.cache import Cache, ttl_from_env
from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.encoding import is_number, iso_ms
from tessera.lib.list_query import parse_date
from tessera.lib.story_membership import accepted_membership_sql
from tessera.lib.story_read import STORY_CATEGORIES, spectra

COMPARABLE_STORY_LIMIT = 10
COMPARABLE_STORIES_CACHE_KEY = "comparable-stories:v3"  # the writers of membership (#138, #140) delete it, as the reference's do
DEFAULT_TTL_SECONDS = 30


def invalidate_comparable_stories_cache(cache: Cache) -> None:
    cache.delete(COMPARABLE_STORIES_CACHE_KEY)


def _is_spectrum(value: Any) -> bool:
    return (
        isinstance(value, dict) and all(is_number(value.get(key)) for key in ("left", "centre", "right", "unrated", "total"))
        and "blindspot" in value and (value["blindspot"] is None or value["blindspot"] in ("left", "centre", "right"))
    )


def _decode(value: Any) -> list[dict[str, Any]] | None:
    """Cached JSON is untrusted: one bad row makes the whole value a miss."""
    if not isinstance(value, list):
        return None
    decoded = []
    for row in value:
        if not isinstance(row, dict):
            return None
        last_seen = parse_date(row["lastSeenAt"]) if isinstance(row.get("lastSeenAt"), str) else None
        count = row.get("publisherCount")
        if (
            not isinstance(row.get("id"), str) or not isinstance(row.get("title"), str) or row.get("category") not in STORY_CATEGORIES
            or not is_number(count) or count != int(count) or count < 0 or not _is_spectrum(row.get("coverageSpectrum")) or last_seen is None
        ):
            return None
        decoded.append({
            "id": row["id"], "title": row["title"], "category": row["category"], "publisherCount": count,
            "lastSeenAt": last_seen, "coverageSpectrum": row["coverageSpectrum"],
        })
    return decoded


def _title_key(title: str) -> tuple[str, str]:
    # shortcut: approximates ICU `localeCompare` (accents and case ignored first, lowercase before uppercase on a tie). It
    # differs for titles led by punctuation, which ICU sorts below digits and ASCII does not. It only breaks a three-way tie.
    stripped = "".join(c for c in unicodedata.normalize("NFKD", title) if not unicodedata.combining(c))
    return stripped.casefold(), title.swapcase()


def comparable_stories(session: Session, cache: Cache, settings) -> list[dict[str, Any]]:
    cached = _decode(cache.get(COMPARABLE_STORIES_CACHE_KEY))
    if cached is not None:
        return [{**row, "lastSeenAt": iso_ms(row["lastSeenAt"])} for row in cached]

    candidates = session.execute(text(f"""
        SELECT s."id", s."title", s."category", s."lastSeenAt", s."lastUpdatedAt"
          FROM "stories" s
          JOIN "articles" a ON a."storyId" = s."id" AND {accepted_membership_sql("a")}
           AND a."analysisText" ~ :non_space AND a."embedding" IS NOT NULL
         GROUP BY s."id"
        HAVING COUNT(DISTINCT a."publisherId") >= :minimum
    """), {"non_space": NON_SPACE, "minimum": MIN_DISTINCT_PUBLISHERS}).mappings().all()

    # One row per distinct eligible Publisher per candidate: two unrated outlets leaning the same way are still two.
    leaning_rows = session.execute(text(f"""
        SELECT DISTINCT a."storyId", a."publisherId", p."leaning"
          FROM "articles" a
          JOIN "publishers" p ON p."id" = a."publisherId"
         WHERE a."storyId" = ANY(CAST(:ids AS uuid[])) AND {accepted_membership_sql("a")}
           AND a."analysisText" ~ :non_space AND a."embedding" IS NOT NULL
    """), {"ids": [str(c["id"]) for c in candidates], "non_space": NON_SPACE}).mappings().all() if candidates else []
    ranking = {
        c["id"]: build_coverage_spectrum([(r["leaning"], 1) for r in leaning_rows if r["storyId"] == c["id"]]) for c in candidates
    }

    def rated_sides(story_id) -> int:
        return sum(1 for band in ("left", "centre", "right") if ranking[story_id][band] > 0)

    ordered = sorted(
        candidates,
        key=lambda c: (-rated_sides(c["id"]), -ranking[c["id"]]["total"], -epoch_ms(c["lastUpdatedAt"]), _title_key(c["title"])),
    )
    selected: list[tuple[Any, int]] = []
    for story in ordered:
        publisher_count = distinct_publisher_count(select_evidence(session, str(story["id"]), settings.evidence_near_duplicate_similarity))
        if publisher_count < MIN_DISTINCT_PUBLISHERS:
            continue
        selected.append((story, publisher_count))
        if len(selected) == COMPARABLE_STORY_LIMIT:
            break
    # The displayed spectrum is the Story page's, read once for the rows kept (D70); `ranking` above never reaches the wire.
    displayed = spectra(session, [story["id"] for story, _ in selected]) if selected else {}
    comparable = [{
        "id": str(story["id"]), "title": story["title"], "category": story["category"], "publisherCount": publisher_count,
        "lastSeenAt": iso_ms(story["lastSeenAt"]), "coverageSpectrum": displayed[story["id"]][1],
    } for story, publisher_count in selected]
    cache.set(COMPARABLE_STORIES_CACHE_KEY, comparable, ttl_from_env(settings.comparable_stories_cache_ttl_seconds, DEFAULT_TTL_SECONDS))
    return comparable
