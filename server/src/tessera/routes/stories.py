"""`/api/v1/stories` and `/stories/:id`: port of the list and detail handlers in `backend/src/routes/stories.ts`.

Every read joins through accepted membership (`accepted_membership`), so a pending Story Assignment is in none
of these responses. The timeline is S01-11's. The analysis panel is S01-10's; the Investor market panel is S01-16's (`/stories/:id/market-read` is in `routes/market.py`).
"""

import uuid
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import Article, ClusteringRun, EvidenceSet, GenerationRun, IntelligenceBrief, Publisher, Story, StoryMergeRecord, User
from tessera.db.session import get_session
from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.like_pattern import LIKE_ESCAPE, like_contains
from tessera.lib.list_query import JS_WHITESPACE, is_uuid, joined, paginate, parse_list_query, parse_reader_filters, single, to_envelope
from tessera.lib.public_views import to_public_article, to_public_story
from tessera.lib.publisher_leaning import LEANINGS_BY_BAND
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership
from tessera.market.story_market import load_story_market
from tessera.timeline import build_timeline, to_timeline_events

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

STORY_CATEGORIES = ("politics", "business", "technology", "science", "health", "world", "sports", "entertainment")
NOT_FOUND = "Story not found"


def row_dict(entity: Any) -> dict[str, Any]:
    """A whole row, as TypeORM serialises an entity: every mapped column, in the entity's property order."""
    return {column.key: getattr(entity, column.key) for column in entity.__table__.columns}


def spectra(session: Session, story_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, dict[str, Any]]]:
    """Per Story: its accepted Article count and coverage spectrum, from one grouped read."""
    rows = session.execute(
        select(Article.storyId, Publisher.leaning, func.count())
        .join(Publisher, Publisher.id == Article.publisherId)
        .where(Article.storyId.in_(story_ids), accepted_membership(Article))
        .group_by(Article.storyId, Publisher.leaning)
    ).all()
    counts: dict[uuid.UUID, list[tuple[str | None, int]]] = defaultdict(list)
    for story_id, leaning, count in rows:
        counts[story_id].append((leaning, count))
    return {story_id: (sum(n for _, n in counts[story_id]), build_coverage_spectrum(counts[story_id])) for story_id in story_ids}


@router.get("/stories")
def list_stories(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    params = request.query_params
    # lastUpdatedAt is the default: a reader opening the list wants what is new, and "new" is a membership change.
    query = parse_list_query(
        params, allowed_sort_by=("lastUpdatedAt", "firstSeenAt", "title"), default_sort_by="lastUpdatedAt", allowed_categories=STORY_CATEGORIES
    )
    leaning, publisher_id = parse_reader_filters(params)
    has_analysis = None
    if "hasAnalysis" in params:
        value = single(params, "hasAnalysis")
        if value not in ("true", "false"):
            raise ApiError(422, "hasAnalysis must be 'true' or 'false'")
        has_analysis = value == "true"
    clustering_run_id = None
    if (raw := joined(params, "clusteringRunId")) is not None:
        if not is_uuid(raw):
            raise ApiError(422, "clusteringRunId must be a clustering run id")
        clustering_run_id = uuid.UUID(raw)

    sort_column = getattr(Story, query.sort_by)
    stmt = select(Story).order_by(sort_column.asc() if query.sort_dir == "asc" else sort_column.desc())
    # A title fragment, for the Story picker in BriefForm. A literal substring: `%` and `_` in it are not wildcards.
    if text := (single(params, "q") or "").strip(JS_WHITESPACE):
        stmt = stmt.where(Story.title.ilike(like_contains(text), escape=LIKE_ESCAPE))
    if query.category:
        stmt = stmt.where(Story.category == query.category)
    if clustering_run_id:
        stmt = stmt.where(Story.clusteringRunId == clustering_run_id)
    # Both bounds test firstSeenAt: a Story is dated by when its coverage began.
    if query.date_from:
        stmt = stmt.where(Story.firstSeenAt >= query.date_from)
    if query.date_to:
        stmt = stmt.where(Story.firstSeenAt <= query.date_to)
    # The leaning and publisher filters test the same accepted membership the count does.
    if leaning:
        stmt = stmt.where(
            exists().where(
                Article.storyId == Story.id, accepted_membership(Article),
                Article.publisherId == Publisher.id, Publisher.leaning.in_(LEANINGS_BY_BAND[leaning]),
            )
        )
    if publisher_id:
        stmt = stmt.where(exists().where(Article.storyId == Story.id, accepted_membership(Article), Article.publisherId == publisher_id))
    if has_analysis is not None:
        analysed = exists().where(GenerationRun.storyId == Story.id, GenerationRun.status == "completed")
        stmt = stmt.where(analysed if has_analysis else ~analysed)

    rows, total = paginate(session, stmt, Story.id, query.page, query.page_size)
    stories = [row[0] for row in rows]
    by_story = spectra(session, [story.id for story in stories])
    items = [to_public_story(story, *by_story[story.id]) for story in stories]
    return JSONResponse(to_envelope(items, query.page, query.page_size, total))


@router.get("/stories/{story_id}")
def read_story(story_id: str, request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, NOT_FOUND)

    # A proposal held for review carries this Story's id but is not part of it until an Admin says so.
    members = session.execute(
        select(Article, Publisher)
        .join(Publisher, Publisher.id == Article.publisherId)
        .where(Article.storyId == story.id, accepted_membership(Article))
        .order_by(Article.publishedAt, Article.id)  # the reference leaves ties on publishedAt unordered
    ).all()
    count, spectrum = spectra(session, [story.id])[story.id]
    body = {**to_public_story(story, count, spectrum), "articles": [to_public_article(a, p) for a, p in members]}

    if user.role == "investor":
        state = request.app.state
        market = load_story_market(session, state.cache, state.settings, str(story.id))
        body.update(market=market["market"], marketStatus=market["status"], marketTotal=market["total"])
    elif user.role == "admin":
        run = session.get(ClusteringRun, story.clusteringRunId) if story.clusteringRunId else None
        latest = session.scalars(
            select(GenerationRun).where(GenerationRun.storyId == story.id, GenerationRun.status == "completed").order_by(GenerationRun.completedAt.desc()).limit(1)
        ).first()
        history = session.scalars(
            select(StoryMergeRecord).where(StoryMergeRecord.survivorStoryId == story.id).order_by(StoryMergeRecord.createdAt.desc()).limit(10)
        ).all()
        merged = session.scalar(select(func.count()).select_from(StoryMergeRecord).where(StoryMergeRecord.survivorStoryId == story.id))
        body["adminPanel"] = {
            "clusteringRun": row_dict(run) if run else None,
            "latestAnalysis": row_dict(latest) if latest else None,
            "mergeHistory": [row_dict(record) for record in history],
            "mergeHistoryTotal": merged,
        }
    elif user.role == "student":
        body["studentPanel"] = {
            "collectionCount": session.scalar(select(func.count()).select_from(IntelligenceBrief).where(IntelligenceBrief.ownerId == user.id))
        }
    return JSONResponse(body)


@router.get("/stories/{story_id}/timeline")
def story_timeline(story_id: str, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    """Accepted reporting over time, with the Story's frozen EvidenceSets and completed runs on the same axis."""
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, NOT_FOUND)
    articles = session.execute(
        select(Article, Publisher).join(Publisher, Publisher.id == Article.publisherId).where(Article.storyId == story.id, accepted_membership(Article))
    ).all()
    evidence_sets = session.scalars(select(EvidenceSet).where(EvidenceSet.storyId == story.id)).all()
    runs = session.scalars(select(GenerationRun).where(GenerationRun.storyId == story.id, GenerationRun.status == "completed")).all()
    return JSONResponse(build_timeline([(a, p) for a, p in articles], to_timeline_events(list(evidence_sets), list(runs))))
