"""`/api/v1/articles` and `/articles/:id`: port of `backend/src/routes/articles.ts`.

The list is added inside ADR-0022's invariant: every row is an accepted Story member, so the bodyless firehose
stays invisible by construction. An Article without accepted membership is absent from the list and 404s below.
"""

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import Article, Publisher, Story, User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid, joined, paginate, parse_list_query, parse_reader_filters, to_envelope
from tessera.lib.public_views import may_serve_text, to_public_article
from tessera.lib.publisher_leaning import LEANINGS_BY_BAND, to_public_leaning
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

ANALYSIS_TEXT_MODES = ("metadata_only", "feed_excerpt", "api_content", "licensed_full_text", "manual_fixture")
RELATED_STORIES = 5


def story_ref(story: Story) -> dict:
    return {"id": story.id, "slug": story.slug, "title": story.title}


@router.get("/articles")
def list_articles(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    params = request.query_params
    query = parse_list_query(params, allowed_sort_by=("publishedAt",), default_sort_by="publishedAt")
    leaning, publisher_id = parse_reader_filters(params)
    text_mode = None
    if (raw := joined(params, "textMode")) is not None:
        if raw not in ANALYSIS_TEXT_MODES:
            raise ApiError(422, f"textMode must be one of: {', '.join(ANALYSIS_TEXT_MODES)}")
        text_mode = raw

    # The inner joins are the invariant: no accepted Story membership, no public record.
    stmt = (
        select(Article, Publisher, Story)
        .join(Publisher, Publisher.id == Article.publisherId)
        .join(Story, Story.id == Article.storyId)
        .where(accepted_membership(Article))
    )
    stmt = stmt.order_by(Article.publishedAt.asc() if query.sort_dir == "asc" else Article.publishedAt.desc())
    if query.date_from:
        stmt = stmt.where(Article.publishedAt >= query.date_from)
    if query.date_to:
        stmt = stmt.where(Article.publishedAt <= query.date_to)
    if publisher_id:
        stmt = stmt.where(Article.publisherId == publisher_id)
    if leaning:
        stmt = stmt.where(Publisher.leaning.in_(LEANINGS_BY_BAND[leaning]))
    if text_mode:
        stmt = stmt.where(Article.analysisTextMode == text_mode)

    rows, total = paginate(session, stmt, Article.id, query.page, query.page_size)
    items = [
        {
            **to_public_article(article, publisher),
            # A third party's claim about the publisher, in the one shape it may leave the API in.
            "publisherLeaning": to_public_leaning(publisher.leaning, publisher.leaningSource),
            "story": story_ref(story),
        }
        for article, publisher, story in rows
    ]
    return JSONResponse(to_envelope(items, query.page, query.page_size, total))


@router.get("/articles/{article_id}")
def read_article(article_id: str, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    found = None
    if is_uuid(article_id):
        found = session.execute(
            select(Article, Publisher, Story)
            .join(Publisher, Publisher.id == Article.publisherId)
            .join(Story, Story.id == Article.storyId)
            .where(Article.id == uuid.UUID(article_id), accepted_membership(Article))
        ).first()
    # An Unclustered Article and a pending Story Assignment are the same non-record: 404, never a partial one.
    if found is None:
        raise ApiError(404, "Article not found")
    article, publisher, story = found

    # "Related" is a real relationship: other accepted Stories this Publisher also covers, most recent first.
    related = session.scalars(
        select(Story)
        .join(Article, Article.storyId == Story.id)
        .where(Article.publisherId == article.publisherId, Story.id != story.id, accepted_membership(Article))
        .group_by(Story.id)
        .order_by(Story.lastSeenAt.desc(), Story.id)
        .limit(RELATED_STORIES)
    ).all()

    public = to_public_article(article, publisher)
    return JSONResponse({
        **public,
        # The Publisher's own rights class, so the page can name the rule that governed what it serves.
        "publisher": {**public["publisher"], "termsClass": publisher.termsClass},
        "analysisText": article.analysisText if may_serve_text(publisher.termsClass, article.analysisTextMode) else None,
        "publisherLeaning": to_public_leaning(publisher.leaning, publisher.leaningSource),
        "story": story_ref(story),
        "relatedStories": [story_ref(r) for r in related],
    })
