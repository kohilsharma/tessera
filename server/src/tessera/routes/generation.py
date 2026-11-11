"""`GET` and `POST /api/v1/stories/:id/analysis`: port of `backend/src/routes/generation.ts`.

The `GET` reads the latest completed run and generates nothing. The `POST` is the flagship's one endpoint: it may spend money
and create rows, so it is a POST, and it is singular because a Story has one current analysis per Lens (ADR-0027): asking
twice for the same evidence under the same Lens returns the run that already exists.
"""

import threading
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import Article, GenerationRun, Story, User
from tessera.db.session import get_session
from tessera.generation.config import GENERATION_LENSES, lens_for_role
from tessera.generation.run import GenerationDeps, run_generation
from tessera.generation.view import load_generation_view
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import accepted_membership
from tessera.routes.stories import NOT_FOUND
from tessera.synthesis import SynthesisIdentity, SynthesisProvider, create_synthesis_provider, synthesis_provider_identity

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

SENT_NULL = object()  # `{"lens": null}` was sent (and is no Lens), which is not the same as sending nothing
AWAITING_REVIEW = "This Story's reporting is still awaiting review, so there is nothing admitted to analyse yet"
NO_TEXT = "This Story's admitted reporting carries no text Tessera can analyse"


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


_synthesis_lock = threading.Lock()


def synthesis_for(request: Request) -> tuple[SynthesisProvider, SynthesisIdentity]:
    """The provider and the identity recorded with each run. Built on first use, like the reference builds it per request:
    a misconfigured host answers 500 here and leaves every other route working. Tests set `app.state.synthesis`."""
    state = request.app.state
    with _synthesis_lock:
        if getattr(state, "synthesis", None) is None:
            settings = state.settings
            state.synthesis = (create_synthesis_provider(settings), synthesis_provider_identity(settings))
        return state.synthesis


@router.post("/stories/{story_id}/analysis")
def request_analysis(
    story_id: str,
    request: Request,
    body: Any = Body(None),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> JSONResponse:
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, NOT_FOUND)

    # ADR-0027: the Lens comes from the role, and only an Admin names it. A Student asking for the investor Lens is refused
    # rather than quietly given their own: substituting would make the response a lie about what was asked.
    fields = body if isinstance(body, dict) else {}
    requested = None if "lens" not in fields else (SENT_NULL if fields["lens"] is None else fields["lens"])
    lens = resolve_lens(requested, user.role)

    # The two refusals below are stated states, not errors, and the wording says which one fired (chapter 04 item 10).
    members = session.scalar(select(func.count()).select_from(Article).where(Article.storyId == story.id, accepted_membership(Article)))
    if not members:
        raise ApiError(422, AWAITING_REVIEW)

    synth, identity = synthesis_for(request)
    settings = request.app.state.settings
    user_id, canonical_id = user.id, str(story.id)  # lowercase, so an upper-case id shares its in-flight key
    session.close()  # no connection is held across a model call that can take minutes
    outcome = run_generation(
        request.app.state.engine,
        GenerationDeps(synth, identity.provider, identity.model, settings.synthesis_max_tokens, settings.synthesis_timeout_ms),
        canonical_id, lens, user_id,
    )
    if outcome.status == "no_evidence":
        raise ApiError(422, NO_TEXT)  # accepted members exist, but none carries text evidence selection can read
    # v3 section 16.2's minimum distinct Publishers, after the wire-copy collapse: five outlets running one wire report are
    # one source, and an analysis of how coverage compares needs something to compare it with.
    if outcome.status == "insufficient_publishers":
        raise ApiError(422, f"Analysis needs reporting from at least two publishers; this Story has {outcome.publisher_count}")
    # A completed and a failed run are both 200: both are the honest answer to "what is the analysis of this Story", and the
    # failure is in the run as a `failureCode` a reader can be shown (ADR-0010). A 502 would lose the run id an Admin needs.
    return JSONResponse({**outcome.view, "reused": outcome.status == "reused"})
