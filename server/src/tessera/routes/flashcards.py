"""`/api/v1/flashcards`: port of `backend/src/routes/flashcards.ts`.

Student-only, and that is the whole access rule: an Investor or an Admin gets 403, and every query is filtered by the caller's
id, so one Student cannot reach another's cards even by id (ADR-0004). Another Student's card is 404, not 403: a card is private
study state, and its id is not shareable the way a Brief's is. `dueAt` is writable nowhere; a review is an event, and the new
schedule is its consequence.
"""

import math
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import Story, User
from tessera.db.session import get_session
from tessera.flashcards.deck import (
    CARD_NOT_FOUND, delete_card, edit_card, generate_deck, load_all_cards, load_card, load_card_history, load_study_deck, review_card,
)
from tessera.flashcards.search import ANSWER_LENGTHS, CARD_COUNTS, EmptyDeckError, generate_search_deck, js_string
from tessera.flashcards.sm2 import MAX_REVIEW_GRADE, MIN_REVIEW_GRADE, is_review_grade
from tessera.generation.reader_run import load_reader_run
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.hybrid_search import embed_for_search
from tessera.lib.list_query import is_uuid, js_trim, parse_list_query, parse_number, single
from tessera.lib.routing import ExpressRoute
from tessera.routes.generation import synthesis_for

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
student = require_role("student")

STATUSES = ("all", "due", "upcoming")


def fields_of(body: Any) -> dict[str, Any]:
    """`req.body ?? {}`: anything that is not a JSON object reads as having no fields."""
    return body if isinstance(body, dict) else {}


def number_of(value: Any) -> float:
    """JavaScript's `Number(value)` for a JSON value."""
    if value is None or isinstance(value, bool):
        return float(bool(value))
    if isinstance(value, (int, float)):
        return float(value)
    return parse_number(js_string(value)) if isinstance(value, (str, list)) else math.nan


def card_id(raw: str) -> uuid.UUID:
    if not is_uuid(raw):
        raise ApiError(404, CARD_NOT_FOUND)
    return uuid.UUID(raw)


def present(request: Request, name: str) -> bool:
    return any(key.partition("[")[0] == name for key in request.query_params.keys())


@router.post("/flashcards")
def make_deck(request: Request, body: Any = Body(None), user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    run = load_reader_run(session, fields_of(body).get("generationRunId"), user.role)
    provider, _identity = synthesis_for(request)
    story = session.get(Story, run.storyId)
    cards = generate_deck(session, provider, user.id, run.id)
    return JSONResponse({"generationRunId": run.id, "storyId": run.storyId, "storyTitle": story.title, "cards": cards}, status_code=201)


@router.post("/flashcards/search")
def make_search_deck(request: Request, body: Any = Body(None), user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    fields = fields_of(body)
    q = fields.get("q")
    count = fields.get("count", 5)  # a default for a missing key only, as destructuring gives; `null` is not 5
    answer_length = fields.get("answerLength", "full")
    if not isinstance(q, str) or not js_trim(q):
        raise ApiError(422, "q is required")
    if number_of(count) not in CARD_COUNTS:
        raise ApiError(422, "count must be 5, 10, or 20")
    if not isinstance(answer_length, str) or answer_length not in ANSWER_LENGTHS:
        raise ApiError(422, "answerLength must be one_word, one_line, or full")
    query, wanted = js_trim(q), int(number_of(count))
    provider, _identity = synthesis_for(request)
    try:
        ids = generate_search_deck(session, provider, user.id, query, embed_for_search(request.app.state, query), wanted, answer_length)
    except EmptyDeckError as err:
        # A provider that answered nothing is a stated failure, not a deck of filler cards.
        session.rollback()
        raise ApiError(502, str(err)) from None
    cards = [card for card in (load_card(session, user.id, one) for one in ids) if card]
    return JSONResponse({"query": query, "cards": cards}, status_code=201)


@router.get("/flashcards")
def study_deck(user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    return JSONResponse(load_study_deck(session, user.id))


@router.get("/flashcards/all")
def all_cards(request: Request, user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    params = request.query_params
    parsed = parse_list_query(params, allowed_sort_by=("createdAt", "dueAt"), default_sort_by="createdAt", max_page_size=50)

    # `status` wins over `filter`, which wins over `due`; a present key counts even when its value is empty.
    # shortcut: a bracketed `status[]=due` (an array or object in Express) reads as invalid here, as the object does there.
    if present(request, "status") or present(request, "filter"):
        status = single(params, "status" if present(request, "status") else "filter") or ""
    elif present(request, "due"):
        status = "due" if single(params, "due") in ("true", "1") else "upcoming"
    else:
        status = "all"
    if status not in STATUSES:
        raise ApiError(422, "status must be all, due, or upcoming")

    query = None
    for name in ("q", "search"):
        if present(request, name):
            query = single(params, name)
            if query is None:
                raise ApiError(422, "q must be a string")
            break
    return JSONResponse(load_all_cards(
        session, user.id, page=parsed.page, page_size=parsed.page_size, sort_by=parsed.sort_by, sort_dir=parsed.sort_dir, status=status, query=query,
    ))


@router.get("/flashcards/{id}")
def read_card(id: str, user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    card = load_card(session, user.id, card_id(id))
    if card is None:
        raise ApiError(404, CARD_NOT_FOUND)
    return JSONResponse(card)


@router.patch("/flashcards/{id}")
def update_card(id: str, body: Any = Body(None), user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    one = card_id(id)
    fields = fields_of(body)
    edits: dict[str, str] = {}
    for key in ("question", "answer"):
        if key in fields:
            if not isinstance(fields[key], str) or not js_trim(fields[key]):
                raise ApiError(422, f"{key} must be a non-empty string")
            edits[key] = js_trim(fields[key])
    card = edit_card(session, user.id, one, edits)
    if card is None:
        raise ApiError(404, CARD_NOT_FOUND)
    return JSONResponse(card)


@router.delete("/flashcards/{id}")
def remove_card(id: str, user: User = Depends(student), session: Session = Depends(get_session)) -> Response:
    delete_card(session, user.id, card_id(id))  # a malformed id is the only 404 here (D78)
    return Response(status_code=204)


@router.get("/flashcards/{id}/history")
def card_history(id: str, user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    history = load_card_history(session, user.id, card_id(id))
    if history is None:
        raise ApiError(404, CARD_NOT_FOUND)
    return JSONResponse({"items": history})


@router.post("/flashcards/{id}/reviews")
def record_review(id: str, body: Any = Body(None), user: User = Depends(student), session: Session = Depends(get_session)) -> JSONResponse:
    grade = fields_of(body).get("grade")
    if not is_review_grade(grade):
        raise ApiError(422, f"grade must be an integer from {MIN_REVIEW_GRADE} to {MAX_REVIEW_GRADE}")
    card = review_card(session, user.id, card_id(id), int(grade))
    if card is None:
        raise ApiError(404, CARD_NOT_FOUND)
    return JSONResponse(card)
