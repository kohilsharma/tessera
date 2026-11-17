"""`/api/v1/graph`: the reader's graph, one Entity's neighbourhood and the evidence under an edge, and the Admin's resolution routes.

Port of `backend/src/routes/graph.ts`: the three reader `GET`s, then the Admin trigger and merge review (#141). `current_user` and no role
guard: a Student and an Investor read the same graph, because a co-occurrence the two roles were shown differently would
be evidence about the reader rather than about the reporting.

`GET /graph` reads no query string, by design: a bound is not a parameter, so `?nodes=5000` is a request about nothing and is
ignored, not rejected. `theme` is the one parameter the other two accept, and it only narrows.
"""

from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user, require_role
from tessera.db.models import User
from tessera.db.session import get_session
from tessera.graph.config import GDELT_RETENTION_DAYS
from tessera.graph.merge import MERGE_PROPOSAL_DECISIONS, decide_merge_proposal
from tessera.graph.view import load_edge_citations, load_entity_neighbourhood, load_graph_view, load_proposal_citations
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import JS_WHITESPACE, is_uuid, parse_list_query, single, to_envelope
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
# ADR-0004: operating the pipeline is an Admin capability: a Student or Investor gets 403 here, and an anonymous caller 401.
admin_only = require_role("admin")


def theme_of(request: Request) -> str | None:
    """Anything unusable falls back to the unfaceted picture rather than 422ing: a reader following a stale link is owed
    the page. A repeated `?theme=a&theme=b` is an array in Express, so it is not a string and counts as unusable."""
    theme = single(request.query_params, "theme")
    return theme if theme is not None and theme.strip(JS_WHITESPACE) != "" else None


@router.get("/graph")
def graph(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    return JSONResponse(load_graph_view(session, request.app.state.settings))


@router.get("/graph/entities/{entity_id}")
def entity_neighbourhood(entity_id: str, request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    # 404 for an id that is not a uuid as well as for one the graph does not hold: both are a link that no longer resolves.
    view = load_entity_neighbourhood(session, entity_id, theme_of(request), request.app.state.settings) if is_uuid(entity_id) else None
    if view is None:
        raise ApiError(404, "Entity not found")
    return JSONResponse(view)


@router.get("/graph/entities/{entity_id}/edges/{other_entity_id}")
def edge_evidence(
    entity_id: str, other_entity_id: str, request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)
) -> JSONResponse:
    evidence = (
        load_edge_citations(session, entity_id, other_entity_id, theme_of(request), request.app.state.settings)
        if is_uuid(entity_id) and is_uuid(other_entity_id)
        else None
    )
    if evidence is None:
        raise ApiError(404, "Edge not found")
    return JSONResponse(evidence)


# The trigger enqueues and the worker executes, exactly as ingestion's and clustering's do: the schedule feeds the same queue, so there
# is one execution path. History is read back from Postgres (`entityResolutionRuns` in `GET /dashboard/admin`), never the queue. A
# collection POST with no id: a pass is one rebuild over every staged annotation. Pressing it twice while a pass is queued or in
# flight is a no-op (`tessera.jobs`), so a second press is accepted and adds no second pass.
@router.post("/graph/resolution-runs")
def run_resolution_now(request: Request, _admin: User = Depends(admin_only)) -> JSONResponse:
    request.app.state.graph_queue.enqueue_run()
    return JSONResponse({"status": "accepted"}, status_code=202)


PROPOSALS_SQL = """
  SELECT p."id", p."similarity", p."survivorArticleCount", p."mergedArticleCount",
         s."id" AS "survivorId", s."kind" AS "survivorKind", s."canonicalName" AS "survivorName",
         m."id" AS "mergedId", m."kind" AS "mergedKind", m."canonicalName" AS "mergedName"
    FROM "entity_merge_proposals" p
    JOIN "entities" s ON s."id" = p."survivorEntityId"
    JOIN "entities" m ON m."id" = p."mergedEntityId"
   ORDER BY p."similarity" {direction}, p."id" ASC
  OFFSET :offset LIMIT :limit"""


# The merge review queue (#67): every row is a candidate the pass would not commit, with both surface names, the kind they share and
# the reporting behind each side. Sorted by similarity descending by default: the closest pairs are the most likely merges and the
# ones a wrong decision costs most. Inner joins: both foreign keys are NOT NULL and cascade.
@router.get("/graph/merge-proposals")
def merge_proposals(request: Request, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    query = parse_list_query(request.query_params, allowed_sort_by=("similarity",), default_sort_by="similarity")
    total = session.execute(text('SELECT COUNT(*) FROM "entity_merge_proposals"')).scalar_one()
    rows = session.execute(
        text(PROPOSALS_SQL.format(direction="ASC" if query.sort_dir == "asc" else "DESC")),
        {"offset": (query.page - 1) * query.page_size, "limit": query.page_size},
    ).all()
    # Through the graph's read seam, like every other firehose read (see `load_proposal_citations`).
    samples = load_proposal_citations(session, [i for row in rows for i in (row.survivorId, row.mergedId)])

    def side(entity_id: Any, kind: str, name: str, article_count: int) -> dict[str, Any]:
        # The surface form GDELT used, not the fold the similarity was measured over.
        return {"id": entity_id, "kind": kind, "canonicalName": name, "articleCount": article_count, "articles": samples.get(entity_id, [])}

    items = [
        {
            "id": row.id,
            "similarity": row.similarity,
            # One kind, stated once: candidate pairs are same-kind by construction.
            "kind": row.survivorKind,
            "survivor": side(row.survivorId, row.survivorKind, row.survivorName, row.survivorArticleCount),
            "merged": side(row.mergedId, row.mergedKind, row.mergedName, row.mergedArticleCount),
        }
        for row in rows
    ]
    # The corpus this queue reads, on the surface that draws it: the exemption AGENTS.md grants the graph seam is granted on that condition.
    return JSONResponse({**to_envelope(items, query.page, query.page_size, total), "retainedDays": GDELT_RETENTION_DAYS})


# The decision. PATCH on the proposal: accept and refuse are one field's two values on one held row, and there is nothing for the
# caller to name, because the pass fixed which name survives.
@router.patch("/graph/merge-proposals/{proposal_id}")
def decide(proposal_id: str, request: Request, body: Any = Body(None), admin: User = Depends(admin_only)) -> JSONResponse:
    decision = body.get("decision") if isinstance(body, dict) else None
    if not (isinstance(decision, str) and decision in MERGE_PROPOSAL_DECISIONS):
        raise ApiError(422, f"decision must be one of: {', '.join(MERGE_PROPOSAL_DECISIONS)}")
    if not is_uuid(proposal_id):
        raise ApiError(404, "Merge proposal not found")
    # 404 covers three cases that are one thing to a reviewer: no such proposal, one another operator has already decided, and one a
    # pass rebuilt away because a name left the working set.
    decided = decide_merge_proposal(request.app.state.engine, proposal_id, decision, admin.id)
    if decided is None:
        raise ApiError(404, "Merge proposal not found")
    return JSONResponse(decided)
