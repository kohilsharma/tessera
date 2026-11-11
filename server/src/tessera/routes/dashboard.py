"""`/api/v1/dashboard/student`, `/dashboard/admin` and `/admin/publishers`: port of `backend/src/routes/dashboard.ts`.

ADR-0004: each role's dashboard is its own endpoint with its own field set. The Investor dashboard is #135's.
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
)
from tessera.db.session import get_session
from tessera.lib.corpus_counts import USER_ROLES, load_corpus_counts
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import JS_WHITESPACE, paginate, positive_int, single
from tessera.lib.publisher_leaning import to_public_leaning
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

# Deep enough to tell a feed that has been failing all morning from one that failed once; the three run histories are
# separate series an operator reads for separate reasons, so each keeps its own depth.
RECENT_INGESTION_RUNS = 20
RECENT_CLUSTERING_RUNS = 20
RECENT_ENTITY_RESOLUTION_RUNS = 20
PROMPT_TEMPLATE_LIMIT = 100
PUBLISHERS_PAGE_SIZE = 20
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


@router.get("/admin/publishers")
def admin_publishers(request: Request, _admin: User = Depends(require_role("admin")), session: Session = Depends(get_session)) -> JSONResponse:
    errors: list[str] = []
    page = positive_int(request.query_params.getlist("page"), 1, errors, "page")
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
