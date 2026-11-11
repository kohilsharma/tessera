"""`GET`, `POST` and `DELETE /api/v1/watchlist`: port of `backend/src/routes/watchlist.ts`.

An Investor's saved sectors and Tickers (ADR-0021). Every query carries `ownerId`, so another Investor's item is a 404 and never
a 403: a 403 would confirm that the id exists.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import User, WatchlistItem
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import JS_WHITESPACE, is_uuid
from tessera.lib.routing import ExpressRoute
from tessera.market.provider import normalize_ticker
from tessera.routes.stories import STORY_CATEGORIES

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
investor_only = require_role("investor")
NOT_FOUND = "Watchlist item not found"


def to_public(item: WatchlistItem) -> dict[str, Any]:
    return {"id": item.id, "kind": item.kind, "value": item.value, "createdAt": item.createdAt}


def parse_item(body: Any) -> tuple[str, str]:
    fields = body if isinstance(body, dict) else {}
    kind, value = fields.get("kind"), fields.get("value")
    if kind not in ("sector", "ticker"):
        raise ApiError(422, "kind must be sector or ticker")
    if not isinstance(value, str) or value.strip(JS_WHITESPACE) == "":
        raise ApiError(422, "value is required")
    if kind == "sector":
        category = value.strip(JS_WHITESPACE).lower()
        if category not in STORY_CATEGORIES:
            raise ApiError(422, "value must be a valid Story category")
        return "sector", category
    ticker = normalize_ticker(value)
    if ticker is None:
        raise ApiError(422, "value must be a valid Ticker")
    return "ticker", ticker


@router.get("/watchlist")
def list_watchlist(user: User = Depends(investor_only), session: Session = Depends(get_session)) -> JSONResponse:
    items = session.scalars(
        select(WatchlistItem).where(WatchlistItem.ownerId == user.id).order_by(WatchlistItem.createdAt, WatchlistItem.id)
    ).all()
    return JSONResponse({"items": [to_public(item) for item in items]})


@router.post("/watchlist")
def add_to_watchlist(body: Any = Body(None), user: User = Depends(investor_only), session: Session = Depends(get_session)) -> JSONResponse:
    kind, value = parse_item(body)
    item = WatchlistItem(ownerId=user.id, kind=kind, value=value)
    session.add(item)
    try:
        session.commit()
    except IntegrityError as exc:
        # The UNIQUE (ownerId, kind, value) is the guard, so two racing requests cannot both succeed.
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "UQ_watchlist_owner_kind_value":
            raise ApiError(409, "That item is already on your watchlist") from None
        raise
    return JSONResponse(to_public(item), status_code=201)


@router.delete("/watchlist/{item_id}")
def remove_from_watchlist(item_id: str, user: User = Depends(investor_only), session: Session = Depends(get_session)) -> Response:
    item = session.scalar(
        select(WatchlistItem).where(WatchlistItem.id == uuid.UUID(item_id), WatchlistItem.ownerId == user.id)
    ) if is_uuid(item_id) else None
    if item is None:
        raise ApiError(404, NOT_FOUND)
    session.delete(item)
    session.commit()
    return Response(status_code=204)
