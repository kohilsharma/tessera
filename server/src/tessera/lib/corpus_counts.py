"""Port of `backend/src/lib/corpusCounts.ts`: what is in the corpus, as counts, cached briefly in Redis.

The SQL is the reference's, including the `::int` casts that make Postgres hand back JSON numbers. Without Redis
(the dev default and the whole test stack) the counts are computed inline.
"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.lib.cache import Cache, ttl_from_env
from tessera.lib.story_membership import accepted_membership_sql

# CONTEXT.md "Analysis Text Mode", weakest first (`ANALYSIS_TEXT_MODES` in `backend/src/entities/Article.ts`).
ANALYSIS_TEXT_MODES = ("metadata_only", "feed_excerpt", "api_content", "licensed_full_text", "manual_fixture")
USER_ROLES = ("student", "investor", "admin")
CACHE_KEY = "corpus-counts:v1"


def load_corpus_counts(session: Session, cache: Cache, ttl_raw: str, recency_window_hours: int | float) -> dict[str, Any]:
    cached = cache.get(CACHE_KEY)
    if cached:
        return cached

    mode_rows = session.execute(text(
        f'SELECT "analysisTextMode" AS mode, COUNT(*)::int AS "articleCount", '
        f'COUNT(*) FILTER (WHERE {accepted_membership_sql("articles")})::int AS "clusteredCount" '
        f'FROM "articles" GROUP BY "analysisTextMode"'
    )).mappings().all()
    by_mode = {row["mode"]: row for row in mode_rows}
    # Every mode present with a zero, not only the ones with rows: a missing rung would read as "not measured".
    analysis_modes = [
        {
            "mode": mode,
            "articleCount": by_mode[mode]["articleCount"] if mode in by_mode else 0,
            "clusteredCount": by_mode[mode]["clusteredCount"] if mode in by_mode else 0,
        }
        for mode in ANALYSIS_TEXT_MODES
    ]

    stories = session.execute(text(
        """SELECT COUNT(*)::int AS total,
                  COUNT(*) FILTER (WHERE "id" IN (SELECT DISTINCT "storyId" FROM "articles" WHERE "analysisTextMode" = 'manual_fixture' AND "storyId" IS NOT NULL))::int AS curated,
                  COUNT(*) FILTER (WHERE "lastSeenAt" >= now() - (CAST(:hours AS double precision) * interval '1 hour'))::int AS "insideRecencyWindow"
             FROM "stories\""""
    ), {"hours": recency_window_hours}).mappings().one()

    assignments = session.execute(text(
        """SELECT COUNT(*) FILTER (WHERE "storyAssignmentStatus" = 'auto_accepted')::int AS "autoAccepted",
                  COUNT(*) FILTER (WHERE "storyAssignmentStatus" = 'pending_review')::int AS "pendingReview",
                  COUNT(*) FILTER (WHERE "storyId" IS NULL)::int AS unassigned
             FROM "articles\""""
    )).mappings().one()

    user_rows = session.execute(text('SELECT "role", "active", COUNT(*)::int AS n FROM "users" GROUP BY "role", "active"')).mappings().all()
    # Every role present with zeros, so the panel never has to decide whether a missing role means zero or unknown.
    users = [
        {
            "role": role,
            "active": next((r["n"] for r in user_rows if r["role"] == role and r["active"]), 0),
            "inactive": next((r["n"] for r in user_rows if r["role"] == role and not r["active"]), 0),
        }
        for role in USER_ROLES
    ]

    def count(table: str) -> int:
        return session.execute(text(f'SELECT COUNT(*)::int AS n FROM "{table}"')).scalar_one()

    counts = {
        "analysisModes": analysis_modes,
        "stories": {"total": stories["total"], "curated": stories["curated"], "insideRecencyWindow": stories["insideRecencyWindow"]},
        "assignments": {
            "autoAccepted": assignments["autoAccepted"],
            "pendingReview": assignments["pendingReview"],
            "unassigned": assignments["unassigned"],
        },
        "publishers": count("publishers"),
        "entities": count("entities"),
        "entityEdges": count("entity_edges"),
        "mergeProposalsOutstanding": count("entity_merge_proposals"),
        "users": users,
        "recencyWindowHours": recency_window_hours,
    }
    cache.set(CACHE_KEY, counts, ttl_from_env(ttl_raw, 60))
    return counts
