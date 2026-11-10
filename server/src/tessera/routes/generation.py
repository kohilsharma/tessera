"""`GET /api/v1/stories/:id/analysis`: port of the read handler in `backend/src/routes/generation.ts`.

Nothing is generated here. The `POST` (S01-20) shares `resolve_lens` and `load_generation_view`.
"""

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import Article, GenerationRun, Story, User
from tessera.db.session import get_session
from tessera.generation.config import GENERATION_LENSES, lens_for_role
from tessera.generation.view import load_generation_view
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership
from tessera.routes.stories import NOT_FOUND

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)


def resolve_lens(requested: str | None | list[str], role: str) -> str:
    """The Lens comes from the role; only an Admin names it. `requested` is None when no Lens was sent at all."""
    derived = lens_for_role(role)
    if requested is not None and derived:
        raise ApiError(422, "Your Lens is derived from your role and cannot be chosen")
    if not derived and requested not in GENERATION_LENSES:
        raise ApiError(422, f"lens must be one of: {', '.join(GENERATION_LENSES)}")
    return derived or str(requested)


@router.get("/stories/{story_id}/analysis")
def read_analysis(story_id: str, request: Request, user: User = Depends(current_user), session: Session = Depends(get_session)) -> JSONResponse:
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, NOT_FOUND)

    # Express's `req.query.lens` is a string for one value and an array or object for a repeated or bracketed one.
    sent = []
    bracketed = False
    for key, value in request.query_params.multi_items():
        # qs treats a wrapped root like `[lens]tail` as `lens`, ignoring text between bracket groups.
        if key.startswith("[lens]"):
            tail = key[6:]
            key = "lens" + (tail[tail.index("["):] if "[" in tail else "")
        if key == "lens":
            sent.append(value)
        elif key.startswith("lens["):
            bracketed = True
    if not sent and not bracketed:
        requested = None  # no Lens sent at all
    elif len(sent) == 1 and not bracketed:
        requested = sent[0]
    else:
        requested = [*sent]  # Express would see an array or object: sent, and never a valid Lens
    lens = resolve_lens(requested, user.role)

    members = session.scalar(select(func.count()).select_from(Article).where(Article.storyId == story.id, accepted_membership(Article)))
    if not members:
        return JSONResponse(None)
    run = session.scalars(
        select(GenerationRun)
        .where(GenerationRun.storyId == story.id, GenerationRun.lens == lens, GenerationRun.status == "completed")
        .order_by(GenerationRun.completedAt.desc(), GenerationRun.id)
        .limit(1)
    ).first()
    return JSONResponse(load_generation_view(session, run) if run else None)
