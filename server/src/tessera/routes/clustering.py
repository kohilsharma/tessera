"""`/api/v1/clustering/*`: port of `backend/src/routes/clustering.ts`, and `DELETE /api/v1/stories/:id/thread` (S05-02).

ADR-0004: operating the pipeline is an Admin capability: a Student or Investor gets 403 on every route here, and an anonymous
caller 401. The trigger enqueues and the worker executes, exactly as ingestion's does (#42), so there is one execution path.
History is read from Postgres (ADR-0026), never the queue: the runs are `GET /dashboard/admin`'s `clusteringRuns`, and a Story's
merges are its `mergeHistory`, so neither has a route here.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.clustering.merge import merge_stories, unmerge_story
from tessera.clustering.review import ASSIGNMENT_DECISIONS, decide_pending_assignment
from tessera.clustering.threads import remove_from_thread
from tessera.db.models import Article, Publisher, Story, User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid, paginate, parse_list_query, to_envelope
from tessera.lib.public_views import to_public_article
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import PENDING_ASSIGNMENT

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
admin_only = require_role("admin")

# What a refused merge (#52) tells the operator. `not_found` is the one refusal that is not a 422.
MERGE_REFUSALS = {
    "same_story": "A Story cannot be merged into itself",
    "curated": "A Story in the Curated Corpus cannot be merged",
}


def body_value(body: Any, key: str) -> Any:
    """`(req.body ?? {})[key]`: only an object has the field."""
    return body.get(key) if isinstance(body, dict) else None


def is_text(value: Any) -> bool:
    return isinstance(value, str)


# A collection POST with no id, unlike ingestion's per-connector trigger: clustering is one pass over the whole corpus. Pressing it
# twice while a run is queued or in flight is a no-op (`tessera.jobs`), so a second press is accepted and adds no second run.
@router.post("/clustering/runs")
def run_clustering_now(request: Request, _admin: User = Depends(admin_only)) -> JSONResponse:
    request.app.state.clustering_queue.enqueue_run()
    return JSONResponse({"status": "accepted"}, status_code=202)


@router.post("/clustering/merges/{merge_id}/unmerge")
def unmerge(merge_id: str, request: Request, _admin: User = Depends(admin_only)) -> JSONResponse:
    if not is_uuid(merge_id):
        raise ApiError(404, "Story merge not found")
    result = unmerge_story(request.app.state.engine, request.app.state.cache, uuid.UUID(merge_id))
    if result["status"] == "unmerged":
        return JSONResponse(result)
    if result["reason"] == "not_found":
        raise ApiError(404, "Story merge not found")
    raise ApiError(422, "This Story merge can no longer be reversed")


# The review queue (#50). Every row is a proposal the job made and would not commit: the Article, the Story it was proposed for, and
# the similarity behind the proposal. Sorted by score, descending, by default: the most confident proposals are the cheapest to
# decide. Inner joins: a pending assignment has a Story by definition, and this is the one read path in the app where that Story is
# deliberately not the accepted kind.
@router.get("/clustering/pending")
def pending(request: Request, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    query = parse_list_query(request.query_params, allowed_sort_by=("storyAssignmentScore", "publishedAt"), default_sort_by="storyAssignmentScore")
    column = Article.storyAssignmentScore if query.sort_by == "storyAssignmentScore" else Article.publishedAt
    stmt = (
        select(Article, Publisher, Story)
        .join(Story, Story.id == Article.storyId)
        .join(Publisher, Publisher.id == Article.publisherId)
        .where(Article.storyAssignmentStatus == PENDING_ASSIGNMENT)
        .order_by(column.asc() if query.sort_dir == "asc" else column.desc())
    )
    rows, total = paginate(session, stmt, Article.id, query.page, query.page_size)
    items = [
        {
            **to_public_article(article, publisher),
            # The number the proposal rests on, named for the decision rather than for the column.
            "score": article.storyAssignmentScore,
            "proposedStory": {"id": story.id, "slug": story.slug, "title": story.title, "category": story.category},
        }
        for article, publisher, story in rows
    ]
    return JSONResponse(to_envelope(items, query.page, query.page_size, total))


# The merge (#52), and the one command on this surface that is not an enqueue: it is a correction to two named rows an operator is
# looking at, done in the request and answered with what it did.
@router.post("/clustering/merges")
def merge(request: Request, body: Any = Body(None), _admin: User = Depends(admin_only)) -> JSONResponse:
    survivor, merged = body_value(body, "survivorStoryId"), body_value(body, "mergedStoryId")
    if not (is_text(survivor) and is_uuid(survivor) and is_text(merged) and is_uuid(merged)):
        raise ApiError(422, "survivorStoryId and mergedStoryId must both be Story ids")
    result = merge_stories(request.app.state.engine, request.app.state.cache, survivor, merged)
    if result["status"] == "merged":
        return JSONResponse({key: result[key] for key in ("survivorStoryId", "mergedStoryId", "movedArticles")})
    if result["reason"] == "not_found":
        raise ApiError(404, "Story not found")
    raise ApiError(422, MERGE_REFUSALS[result["reason"]])


# A wrong Thread link (ADR-0047): nobody approves links, so an Admin has to be able to take one back, for good.
@router.delete("/stories/{story_id}/thread")
def remove_story_from_thread(story_id: str, request: Request, _admin: User = Depends(admin_only)) -> Response:
    if not is_uuid(story_id) or not remove_from_thread(request.app.state.engine, uuid.UUID(story_id)):
        raise ApiError(404, "This Story is not in a Thread")
    return Response(status_code=204)


# The decision. PATCH on the assignment rather than two command routes: accept and reject are one field's two values on one thing,
# identified by its Article (an Article has at most one Story Assignment, ADR-0026).
@router.patch("/clustering/pending/{article_id}")
def decide(article_id: str, request: Request, body: Any = Body(None), admin: User = Depends(admin_only)) -> JSONResponse:
    decision = body_value(body, "decision")
    if not (is_text(decision) and decision in ASSIGNMENT_DECISIONS):
        raise ApiError(422, f"decision must be one of: {', '.join(ASSIGNMENT_DECISIONS)}")
    if not is_uuid(article_id):
        raise ApiError(404, "Pending assignment not found")
    # 404 covers three cases that are one thing to a reviewer: no such Article, one that was never pending, and one another operator
    # has already decided. All three mean the row this decision was aimed at is not there to decide.
    decided = decide_pending_assignment(request.app.state.engine, request.app.state.cache, article_id, decision, admin.id)
    if decided is None:
        raise ApiError(404, "Pending assignment not found")
    return JSONResponse(decided)
