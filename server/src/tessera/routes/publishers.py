"""`/api/v1/publishers`: port of `backend/src/routes/publishers.ts`, the typeahead behind the Publisher filter.

At most ten names, only Publishers with accepted Story membership: suggesting a firehose-only outlet would
offer a filter that matches nothing a reader can open.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import Article, Publisher, User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.like_pattern import LIKE_ESCAPE, like_contains
from tessera.lib.list_query import JS_WHITESPACE, joined
from tessera.lib.publisher_leaning import to_public_leaning
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)


@router.get("/publishers")
def list_publishers(request: Request, _user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    q = (joined(request.query_params, "q") or "").strip(JS_WHITESPACE)
    accepted = func.count(Article.id)
    rows = session.execute(
        select(Publisher, accepted.label("accepted"))
        .join(Article, (Article.publisherId == Publisher.id) & Article.storyId.is_not(None) & accepted_membership(Article))
        .where(Publisher.name.ilike(like_contains(q), escape=LIKE_ESCAPE))
        .group_by(Publisher.id)
        .order_by(accepted.desc(), Publisher.name.asc())
        .limit(10)
    ).all()
    return JSONResponse({
        "items": [
            {
                "id": p.id, "name": p.name, "domain": p.domain, "acceptedArticleCount": n,
                # The rating and its source together, or nothing.
                "leaning": to_public_leaning(p),
            }
            for p, n in rows
        ]
    })
