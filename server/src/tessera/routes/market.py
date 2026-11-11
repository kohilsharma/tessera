"""`POST /api/v1/stories/:id/market-read`: port of that handler in `backend/src/routes/stories.ts`.

Investor only. Spends model budget and writes a frozen EvidenceSet, so it is a POST on the generation rate limit. A refusal is
a 422 with an `errorCode`: the guard did its job, and the reader is told which rule stopped the read.
"""

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import Story, User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.routing import ExpressRoute
from tessera.market.market_read import generate_market_read
from tessera.routes.generation import synthesis_for
from tessera.routes.stories import NOT_FOUND

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
UNAVAILABLE_MESSAGE = {
    "market_data": "This Story has no usable market data to read",
    "reporting": "This Story has no accepted reporting to read",
}


@router.post("/stories/{story_id}/market-read")
def request_market_read(
    story_id: str, request: Request, _investor: User = Depends(require_role("investor")), session: Session = Depends(get_session)
) -> JSONResponse:
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, NOT_FOUND)
    state = request.app.state
    outcome = generate_market_read(session, state.cache, state.settings, lambda: synthesis_for(request), str(story.id))
    if "unavailable" in outcome:
        raise ApiError(422, UNAVAILABLE_MESSAGE[outcome["unavailable"]])
    if "refused" in outcome:
        raise ApiError(422, "This market read was refused before it could be shown", outcome["refused"])
    return JSONResponse({"marketRead": outcome})
