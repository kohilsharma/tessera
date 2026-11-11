"""`/api/v1/dashboard/student`, `/dashboard/investor`, `/dashboard/admin` and `/admin/publishers`: port of `backend/src/routes/dashboard.ts`.

ADR-0004: each role's dashboard is its own endpoint with its own field set.
Key order is the reference entities' property order, which is what Express serialized.
"""

import math
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import (
    Article,
    ClusteringRun,
    EntityResolutionRun,
    IngestionConnector,
    IngestionRun,
    IntelligenceBrief,
    Publisher,
    PromptTemplate,
    User,
    WatchlistItem,
)
from tessera.db.session import get_session
from tessera.generation.comparable import comparable_stories
from tessera.lib.corpus_counts import USER_ROLES, load_corpus_counts
from tessera.lib.encoding import JSONResponse
from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.errors import ApiError
from tessera.lib.list_query import JS_WHITESPACE, paginate, positive_int, single
from tessera.lib.publisher_leaning import to_public_leaning
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership_sql
from tessera.market.service import quotes_result
from tessera.market.story_market import ticker_story_stats

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

# Deep enough to tell a feed that has been failing all morning from one that failed once; the three run histories are
# separate series an operator reads for separate reasons, so each keeps its own depth.
RECENT_INGESTION_RUNS = 20
RECENT_CLUSTERING_RUNS = 20
RECENT_ENTITY_RESOLUTION_RUNS = 20
PROMPT_TEMPLATE_LIMIT = 100
PUBLISHERS_PAGE_SIZE = 20
WATCHLIST_DASHBOARD_LIMIT = 50
# `MIN_SURVIVING_CLAIMS` and `MAX_REQUESTED_CLAIMS` in `backend/src/generation/config.ts`; the generation port (#134) owns them.
PROMPT_CLAIM_COUNT_RANGE = {"min": 2, "max": 8}

# A card is readable only when its citation resolves inside the EvidenceSet it owns (`VALID_CARD_CITATION` in
# `backend/src/flashcards/deck.ts`, copied). The Study port (#137) takes this over.
VALID_CARD_CITATION = """(
  EXISTS (
    SELECT 1
      FROM "flashcard_citations" fc
      JOIN "evidence_sets" fes ON fes."id" = f."evidenceSetId"
      JOIN "evidence_set_articles" fesa
        ON fesa."evidenceSetId" = fes."id" AND fesa."evidenceId" = fc."evidenceId"
     WHERE fc."flashcardId" = f."id"
  )
  OR EXISTS (
    SELECT 1
      FROM "analysis_claims" vc
      JOIN "generation_runs" vr ON vr."id" = vc."generationRunId"
      JOIN "claim_evidence" vce ON vce."claimId" = vc."id"
      JOIN "evidence_set_articles" vesa
        ON vesa."evidenceSetId" = vr."evidenceSetId" AND vesa."evidenceId" = vce."evidenceId"
     WHERE vc."id" = f."claimId"
  )
)"""


def entity_row(row: Any) -> dict[str, Any]:
    """A whole entity as TypeORM serialized it: every mapped column, in declaration order."""
    return {column.key: getattr(row, column.key) for column in inspect(type(row)).column_attrs}


@router.get("/dashboard/student")
def student_dashboard(user: User = Depends(require_role("student")), session: Session = Depends(get_session)) -> JSONResponse:
    briefs = session.execute(
        select(IntelligenceBrief.id, IntelligenceBrief.title, IntelligenceBrief.category)
        .where(IntelligenceBrief.ownerId == user.id)
        .order_by(IntelligenceBrief.updatedAt.desc())
    ).all()
    summary = session.execute(
        text(
            f"""SELECT COUNT(*)::int AS "totalCount",
                       (COUNT(*) FILTER (WHERE "dueAt" <= now()))::int AS "dueCount",
                       MIN("dueAt") FILTER (WHERE "dueAt" > now()) AS "nextDueAt"
                  FROM "flashcards" f
                 WHERE f."ownerId" = :owner AND {VALID_CARD_CITATION}"""
        ),
        {"owner": user.id},
    ).mappings().one()
    return JSONResponse({
        "role": "student",
        "studyCollections": [{"id": b.id, "title": b.title, "category": b.category} for b in briefs],
        "flashcards": dict(summary),
    })


def watchlist_item(item: WatchlistItem) -> dict[str, Any]:
    return {"id": item.id, "kind": item.kind, "value": item.value, "createdAt": item.createdAt}


# The Investor surface is market context over the corpus (CONTEXT.md: Investor = "watchlist/sectors"): the Story categories rolled
# up with live coverage counts, the Investor's own watchlist with the reporting behind each row, and the Stories an analysis can
# be written about.
@router.get("/dashboard/investor")
def investor_dashboard(request: Request, user: User = Depends(require_role("investor")), session: Session = Depends(get_session)) -> JSONResponse:
    state = request.app.state
    # Accepted members only (#50): a rollup counting proposals would state coverage no Investor can reach.
    sectors = session.execute(text(f"""
        SELECT story."category" AS category, COUNT(DISTINCT story."id")::int AS "storyCount", COUNT(article."id")::int AS "articleCount"
          FROM "stories" story
          LEFT JOIN "articles" article ON article."storyId" = story."id" AND {accepted_membership_sql("article")}
         GROUP BY story."category" ORDER BY story."category" ASC
    """)).mappings().all()
    sector_counts = {row["category"]: (row["storyCount"], row["articleCount"]) for row in sectors}

    watchlist = session.scalars(
        select(WatchlistItem).where(WatchlistItem.ownerId == user.id).order_by(WatchlistItem.createdAt, WatchlistItem.id).limit(WATCHLIST_DASHBOARD_LIMIT)
    ).all()
    watchlist_total = session.scalar(select(func.count()).select_from(WatchlistItem).where(WatchlistItem.ownerId == user.id))
    tickers = [item.value for item in watchlist if item.kind == "ticker"]
    ticker_quotes = quotes_result(state.cache, state.settings, tickers)
    # How much reporting stands behind each tracked Ticker, through the same join as the Story market panel, so the numbers
    # cannot disagree with the panel a row opens into.
    ticker_stats = ticker_story_stats(session, tickers)

    # The composition a tracked sector's reporting is read through: how many of its Stories carry a completed analysis, and the
    # coverage spectrum over its accepted Articles, the same calculation /stories draws with.
    tracked = [item.value for item in watchlist if item.kind == "sector"]
    analysed: dict[str, int] = {}
    leanings: dict[str, list[tuple[str | None, int]]] = {}
    if tracked:
        analysed = dict(session.execute(text("""
            SELECT s."category", COUNT(DISTINCT gr."storyId")::int AS "analysedCount"
              FROM "generation_runs" gr JOIN "stories" s ON s."id" = gr."storyId"
             WHERE gr."status" = 'completed' AND s."category" = ANY(:tracked)
             GROUP BY s."category"
        """), {"tracked": tracked}).all())
        for category, leaning, count in session.execute(text(f"""
            SELECT s."category", p."leaning", COUNT(*)::int AS "articleCount"
              FROM "articles" a
              JOIN "stories" s ON s."id" = a."storyId"
              JOIN "publishers" p ON p."id" = a."publisherId"
             WHERE {accepted_membership_sql("a")} AND s."category" = ANY(:tracked)
             GROUP BY s."category", p."leaning"
        """), {"tracked": tracked}):
            leanings.setdefault(category, []).append((leaning, count))

    def row_for(item: WatchlistItem) -> dict[str, Any]:
        if item.kind == "ticker":
            status, value = ticker_quotes.get(item.value, ("empty", None))
            return {
                **watchlist_item(item), "quote": value, "quoteStatus": status,
                "stats": ticker_stats.get(item.value, {"storyCount": 0, "lastUpdatedAt": None}),
            }
        story_count, article_count = sector_counts.get(item.value, (0, 0))
        return {**watchlist_item(item), "coverage": {
            "storyCount": story_count, "articleCount": article_count, "analysedCount": analysed.get(item.value, 0),
            "coverageSpectrum": build_coverage_spectrum(leanings.get(item.value, [])),
        }}

    return JSONResponse({
        "role": "investor",
        "watchlistTotal": watchlist_total,
        "watchlist": [row_for(item) for item in watchlist],
        "sectors": [{"category": c, "storyCount": counts[0], "articleCount": counts[1]} for c, counts in sector_counts.items()],
        "comparableStories": comparable_stories(session, state.cache, state.settings),
    })


@router.get("/admin/publishers")
def admin_publishers(request: Request, _admin: User = Depends(require_role("admin")), session: Session = Depends(get_session)) -> JSONResponse:
    errors: list[str] = []
    page = positive_int(request.query_params, 1, errors, "page")
    # A repeated `q` is an array in Express, so it is not a string and reads as no search.
    q = (single(request.query_params, "q") or "").strip(JS_WHITESPACE)
    if errors:
        raise ApiError(422, "; ".join(errors))
    # The corpus-wide widest row, so a measure bar means the same length on every page.
    corpus_widest = session.execute(text(
        'SELECT COALESCE(MAX(count), 0)::int AS max FROM (SELECT publisher.id, COUNT(article.id) AS count '
        'FROM "publishers" publisher LEFT JOIN "articles" article ON article."publisherId" = publisher."id" '
        "GROUP BY publisher.id) per_publisher"
    )).scalar_one()
    article_count = select(func.count(Article.id)).where(Article.publisherId == Publisher.id).correlate(Publisher).scalar_subquery()
    stmt = select(Publisher, article_count.label("articleCount")).order_by(Publisher.name.asc())
    if q:
        stmt = stmt.where(Publisher.name.ilike(f"%{q}%"))
    rows, total = paginate(session, stmt, Publisher.id, page, PUBLISHERS_PAGE_SIZE)
    return JSONResponse({
        "page": page,
        "pageSize": PUBLISHERS_PAGE_SIZE,
        "total": total,
        "totalPages": max(1, math.ceil(total / PUBLISHERS_PAGE_SIZE)),
        "corpusWidestArticleCount": corpus_widest,
        "q": q,
        "items": [
            {
                "id": p.id, "name": p.name, "domain": p.domain,
                # CONTEXT.md "Terms Class": an operator has to see which sources someone has narrowed.
                "termsClass": p.termsClass,
                # The rating and its credit travel together (ADR-0035); null for a Publisher AllSides has not rated.
                "leaning": to_public_leaning(p),
                "articleCount": n,
            }
            for p, n in rows
        ],
    })


def to_public_ingestion_run(run: IngestionRun) -> dict[str, Any]:
    """`toPublicIngestionRun`: the name comes off the run's own snapshot; `cursor` is the scheduler's and is not served."""
    return {
        "id": run.id,
        "connectorId": run.connectorId,
        "connectorName": "Deleted connector" if run.connectorName is None else run.connectorName,
        "status": run.status,
        "startedAt": run.startedAt,
        "completedAt": run.completedAt,
        "discovered": run.discovered,
        "inserted": run.inserted,
        "enriched": run.enriched,
        "duplicate": run.duplicate,
        "rejectedByPolicy": run.rejectedByPolicy,
        "failed": run.failed,
        "errorSummary": run.errorSummary,
    }


@router.get("/dashboard/admin")
def admin_dashboard(request: Request, _admin: User = Depends(require_role("admin")), session: Session = Depends(get_session)) -> JSONResponse:
    settings = request.app.state.settings
    templates = session.scalars(select(PromptTemplate).order_by(PromptTemplate.createdAt.desc()).limit(PROMPT_TEMPLATE_LIMIT)).all()
    run_counts = dict(session.execute(
        text(
            'SELECT "promptVersion", COUNT(*)::int AS "generationRuns" FROM "generation_runs" '
            'WHERE "promptVersion" = ANY(CAST(:versions AS text[])) GROUP BY "promptVersion"'
        ),
        {"versions": [t.version for t in templates]},
    ).all())

    role_counts = dict(session.execute(select(User.role, func.count()).group_by(User.role)).all())
    # Every role present with a zero, so the client never decides whether a missing key means zero or unknown.
    user_counts = {role: role_counts.get(role, 0) for role in USER_ROLES}

    connectors = session.execute(
        select(
            IngestionConnector.id, IngestionConnector.name, IngestionConnector.kind, IngestionConnector.endpoint,
            IngestionConnector.feedProvidesFullText, IngestionConnector.enabled,
        ).order_by(IngestionConnector.name.asc())
    ).all()

    # ADR-0024: run history is read from Postgres, never the queue, so this renders with the worker stopped.
    ingestion_runs = session.scalars(select(IngestionRun).order_by(IngestionRun.startedAt.desc()).limit(RECENT_INGESTION_RUNS)).all()
    # Whether each run's counts have rows to land on. Both UNION branches come back as `inserted`, as in the reference, and
    # only the presence of a row matters: a run with any linked Article or enrichment is attributable.
    linked_ids = {
        row[0]
        for row in session.execute(
            text(
                'SELECT "ingestionRunId" AS id, COUNT(*)::int AS inserted '
                'FROM "articles" WHERE "ingestionRunId" = ANY(CAST(:ids AS uuid[])) GROUP BY "ingestionRunId" '
                "UNION ALL "
                'SELECT "runId" AS id, COUNT(*)::int AS enriched '
                'FROM "ingestion_run_enrichments" WHERE "runId" = ANY(CAST(:ids AS uuid[])) GROUP BY "runId"'
            ),
            {"ids": [run.id for run in ingestion_runs]},
        )
    }

    clustering_runs = session.scalars(select(ClusteringRun).order_by(ClusteringRun.startedAt.desc()).limit(RECENT_CLUSTERING_RUNS)).all()
    resolution_runs = session.scalars(
        select(EntityResolutionRun).order_by(EntityResolutionRun.startedAt.desc()).limit(RECENT_ENTITY_RESOLUTION_RUNS)
    ).all()

    return JSONResponse({
        "role": "admin",
        "userCounts": user_counts,
        "corpusCounts": load_corpus_counts(
            session, request.app.state.cache, settings.corpus_counts_cache_ttl_seconds, settings.clustering_recency_window_hours
        ),
        "connectors": [
            {"id": c.id, "name": c.name, "kind": c.kind, "endpoint": c.endpoint, "feedProvidesFullText": c.feedProvidesFullText, "enabled": c.enabled}
            for c in connectors
        ],
        "ingestionRuns": [{**to_public_ingestion_run(run), "articlesLinked": run.id in linked_ids} for run in ingestion_runs],
        "clusteringRuns": [entity_row(run) for run in clustering_runs],
        "entityResolutionRuns": [entity_row(run) for run in resolution_runs],
        "promptClaimCountRange": PROMPT_CLAIM_COUNT_RANGE,
        "promptTemplates": [
            {
                "id": t.id, "version": t.version, "params": t.params, "isCurrent": t.isCurrent, "createdAt": t.createdAt,
                # The runs this version wrote, matched on the version label because that is what a run records.
                "generationRunCount": run_counts.get(t.version, 0),
            }
            for t in templates
        ],
    })
