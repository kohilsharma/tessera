"""`/api/v1/graph`: the reader's graph, one Entity's neighbourhood and the evidence under an edge.

Port of the three reader `GET`s in `backend/src/routes/graph.ts` (the Admin routes are #141's). `current_user` and no role
guard: a Student and an Investor read the same graph, because a co-occurrence the two roles were shown differently would
be evidence about the reader rather than about the reporting.

`GET /graph` reads no query string, by design: a bound is not a parameter, so `?nodes=5000` is a request about nothing and is
ignored, not rejected. `theme` is the one parameter the other two accept, and it only narrows.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from tessera.auth.deps import current_user
from tessera.db.models import User
from tessera.db.session import get_session
from tessera.graph.view import load_edge_citations, load_entity_neighbourhood, load_graph_view
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import JS_WHITESPACE, is_uuid, single
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)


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
