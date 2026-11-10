"""`/api/v1/search` and `/search/timeline`: port of `backend/src/routes/search.ts`.

Both readings rank one query with one relevance (`_matches`); the timeline caps the set at 200 and pins it to
relevance, and accepts (and ignores) the list's `page`, `sort` and `pageSize` so a switched URL never 422s.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher, Story, User
from tessera.auth.deps import current_user
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.hybrid_search import SearchFilters, embed_query_or_none, hybrid_search_article_ids
from tessera.lib.list_query import JS_WHITESPACE, joined, parse_list_query, single, to_envelope
from tessera.lib.public_views import to_public_article
from tessera.lib.routing import ExpressRoute
from tessera.market.story_market import normalize_ticker
from tessera.routes.stories import STORY_CATEGORIES
from tessera.timeline import build_timeline, to_lanes

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

TIMELINE_MATCH_CAP = 200


def _story_ref(story: Story) -> dict[str, Any]:
    return {"id": story.id, "slug": story.slug, "title": story.title}


def _matches(request: Request, session: Session, cap: int | None = None):
    params = request.query_params
    q = (single(params, "q") or "").strip(JS_WHITESPACE)
    ticker = None
    if "ticker" in params:
        ticker = normalize_ticker(joined(params, "ticker") or "")
        if ticker is None:
            raise ApiError(422, "ticker must be a valid Ticker")
    if not q and not ticker:
        raise ApiError(422, "q is required")

    parsed = parse_list_query(
        params, allowed_sort_by=("relevance", "publishedAt"), default_sort_by="relevance", allowed_categories=STORY_CATEGORIES, max_page_size=cap
    )
    if cap:
        filters = SearchFilters(1, cap, "relevance", "desc", parsed.category, parsed.date_from, parsed.date_to, ticker)
    else:
        filters = SearchFilters(parsed.page, parsed.page_size, parsed.sort_by, parsed.sort_dir, parsed.category, parsed.date_from, parsed.date_to, ticker)

    state, settings = request.app.state, request.app.state.settings
    model = settings.embedding_model.strip() or "mock"
    vector = embed_query_or_none(q, state.embedder, state.cache, model, settings.search_embedding_cache_ttl_seconds) if q else None
    hits, total = hybrid_search_article_ids(session, q, filters, vector)
    rows = (
        session.execute(
            select(Article, Publisher, Story)
            .join(Publisher, Publisher.id == Article.publisherId)
            .join(Story, Story.id == Article.storyId)
            .where(Article.id.in_([uuid.UUID(article_id) for article_id, _ in hits]))
        ).all()
        if hits
        else []
    )
    return hits, total, filters, rows


@router.get("/search")
def search(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    hits, total, filters, rows = _matches(request, session)
    by_id = {str(article.id): (article, publisher, story) for article, publisher, story in rows}
    # Re-ordered to the fused rank; no analysisText, as on every list (ADR-0018).
    items = []
    for article_id, score in hits:
        if article_id in by_id:
            article, publisher, story = by_id[article_id]
            items.append({**to_public_article(article, publisher), "story": _story_ref(story), "score": score})
    return JSONResponse(to_envelope(items, filters.page, filters.page_size, total))


@router.get("/search/timeline")
def search_timeline(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    _hits, total, _filters, rows = _matches(request, session, TIMELINE_MATCH_CAP)
    # No analytical events on this axis: they are facts about one Story, which a lane routes into.
    timeline = build_timeline([(article, publisher) for article, publisher, _ in rows], [])
    stories = {article.storyId: story for article, _, story in rows}
    lanes = [{"story": _story_ref(stories[lane["storyId"]]), "volume": lane["volume"]} for lane in to_lanes(timeline) if lane["storyId"] in stories]
    return JSONResponse({**timeline, "total": total, "lanes": lanes})
