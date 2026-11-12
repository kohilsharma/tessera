"""`/api/v1/briefs` and the cover image: port of `backend/src/routes/briefs.ts`.

A Brief is a Student's or Investor's own saved work: one Story plus, optionally, the generation it froze (ADR-0027). Ownership is
a dependency that loads by id and then compares the owner, as the reference's `requireBriefOwner` does: a non-UUID or missing id
is 404 and another user's Brief is 403. The role guard (Student, Investor) runs before it, and an Admin owns no Brief (ADR-0004).

The cover upload declares no `File` parameter on purpose: FastAPI would parse the whole form before the owner check ran, and its
own 422 text is not the house shape. The route reads the form itself, in multer's order of refusals.
"""

import uuid
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import bindparam, func, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from tessera.auth.deps import require_role
from tessera.db.models import EvidenceSetArticle, GenerationRun, IntelligenceBrief, Story, User
from tessera.db.session import get_session
from tessera.generation.reader_run import load_reader_run
from tessera.generation.view import load_generation_view
from tessera.lib.encoding import BytesResponse, JSONResponse, without_lone_surrogates
from tessera.lib.errors import ApiError
from tessera.lib.image_validation import IMAGE_MIME_TYPES, sniff_image_type
from tessera.lib.list_query import is_uuid, js_trim, paginate, parse_list_query, to_envelope
from tessera.lib.public_views import to_public_story
from tessera.lib.routing import ExpressRoute
from tessera.routes.stories import STORY_CATEGORIES, spectra
from tessera.storage import FileStorageProvider, delete_quietly

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
owner_roles = require_role("student", "investor")

DEFAULT_ARTICLE_CAPACITY_LIMIT = 20
MAX_COVER_IMAGE_BYTES = 2 * 1024 * 1024  # spec v3 section 34.4 "Cover image maximum | 2 MB"
COVER_FIELD = "coverImage"
# Both the media type pre-filter and the byte sniff refuse with this one message: the client cannot tell which gate caught it.
INVALID_COVER_IMAGE = "coverImage must be a JPEG, PNG, or WEBP image"
# shortcut: Starlette spools the whole form before the size check, so a body over this is refused from its header alone (a
# chunked body has no header to read). Upgrade to a streaming parser if an owner uploading huge bodies becomes a concern.
MAX_FORM_BYTES = 10 * 1024 * 1024
NOT_FOUND = "Brief not found"
CONSTRAINT = "Brief violates a database constraint"
PG_CHECK_VIOLATION = "23514"
IMAGE_TYPE_BY_EXTENSION = {".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def brief_owner(brief_id: str, user: User = Depends(owner_roles), session: Session = Depends(get_session)) -> IntelligenceBrief:
    brief = session.get(IntelligenceBrief, uuid.UUID(brief_id)) if is_uuid(brief_id) else None
    if brief is None:
        raise ApiError(404, NOT_FOUND)
    if brief.ownerId != user.id:
        raise ApiError(403, "You do not have access to this Brief")
    return brief


def is_check_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == PG_CHECK_VIOLATION


def evidence_row_counts(session: Session, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """The count a Brief carries: the evidence rows of the generation it froze, A1 to An. The SQL is the reference's."""
    if not run_ids:
        return {}
    query = text(
        'SELECT gr."id" AS "generationRunId", COUNT(*)::int AS "count" '
        'FROM "generation_runs" gr '
        'LEFT JOIN "evidence_set_articles" esa ON esa."evidenceSetId" = gr."evidenceSetId" '
        'WHERE gr."id" = ANY(:ids) GROUP BY gr."id"'
    ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))))
    return {row.generationRunId: row.count for row in session.execute(query, {"ids": run_ids})}


def evidence_row_count(session: Session, run_id: uuid.UUID | None) -> int:
    return evidence_row_counts(session, [run_id]).get(run_id, 0) if run_id else 0


def to_public_brief(brief: IntelligenceBrief, story: Story, article_count: int) -> dict[str, Any]:
    return {
        "id": brief.id,
        "title": brief.title,
        "note": brief.note,
        "category": brief.category,
        "articleCapacityLimit": brief.articleCapacityLimit,
        "coverImageKey": brief.coverImageKey,
        # The bytes are owner-only, so the URL points at this router's guarded route, not at the storage layer.
        "coverImageUrl": f"/api/v1/briefs/{brief.id}/cover-image" if brief.coverImageKey else None,
        "story": {"id": story.id, "slug": story.slug, "title": story.title},
        "generationRunId": brief.generationRunId,
        "ownerId": brief.ownerId,
        "articleCount": article_count,
        "createdAt": brief.createdAt,
        "updatedAt": brief.updatedAt,
    }


def respond_with_brief(session: Session, brief_id: uuid.UUID, status_code: int = 200, article_count: int | None = None) -> JSONResponse:
    """Re-reads the Brief, so the response is what the write committed."""
    session.expire_all()
    brief = session.get(IntelligenceBrief, brief_id)
    story = session.get(Story, brief.storyId)
    count = evidence_row_count(session, brief.generationRunId) if article_count is None else article_count
    return JSONResponse(to_public_brief(brief, story, count), status_code=status_code)


def parse_brief_input(fields: dict[str, Any], is_create: bool) -> dict[str, Any]:
    """Create needs title and category (note and capacity default); update accepts any subset. storyId is not parsed here."""
    errors: list[str] = []
    value: dict[str, Any] = {}
    if is_create or "title" in fields:
        title = fields.get("title")
        if not isinstance(title, str) or js_trim(title) == "":
            errors.append("title is required")
        else:
            value["title"] = without_lone_surrogates(title)
    if "note" in fields:
        note = fields["note"]
        if note is not None and not isinstance(note, str):
            errors.append("note must be a string or null")
        else:
            value["note"] = None if note is None else without_lone_surrogates(note)
    elif is_create:
        value["note"] = None
    if is_create or "category" in fields:
        category = fields.get("category")
        if not isinstance(category, str) or category not in STORY_CATEGORIES:
            errors.append(f"category must be one of: {', '.join(STORY_CATEGORIES)}")
        else:
            value["category"] = category
    if "articleCapacityLimit" in fields:
        limit = fields["articleCapacityLimit"]
        # A JSON `true` is an int in Python, and `20.0` is a whole number in JavaScript.
        whole = isinstance(limit, int) and not isinstance(limit, bool) or isinstance(limit, float) and limit.is_integer()
        if not whole or limit < 1:
            errors.append("articleCapacityLimit must be a positive integer")
        else:
            value["articleCapacityLimit"] = int(limit)
    elif is_create:
        value["articleCapacityLimit"] = DEFAULT_ARTICLE_CAPACITY_LIMIT
    if errors:
        raise ApiError(422, "; ".join(errors))
    return value


def saved_analysis(session: Session, generation_run_id: Any, role: str) -> tuple[GenerationRun, list[uuid.UUID]]:
    """#55: what saving an analysis pins. The run is referenced, not copied: it is written once and never edited, so
    regenerating its Story leaves this Brief's analysis as it was (ADR-0027). Returns the run and its Articles in A1..An order."""
    run = load_reader_run(session, generation_run_id, role)
    rows = session.execute(
        select(EvidenceSetArticle.articleId, EvidenceSetArticle.titleSnapshot)
        .where(EvidenceSetArticle.evidenceSetId == run.evidenceSetId)
        .order_by(EvidenceSetArticle.sourceRank)
    ).all()
    # A set frozen before the provenance snapshot existed cannot be rendered, and a Brief cannot unpin a run.
    if any(title is None for _, title in rows):
        raise ApiError(422, "This analysis is missing its frozen provenance and cannot be saved")
    return run, [article_id for article_id, _ in rows]


def fields_of(body: Any) -> dict[str, Any]:
    return body if isinstance(body, dict) else {}


@router.get("/briefs")
def list_briefs(request: Request, user: User = Depends(owner_roles), session: Session = Depends(get_session)) -> JSONResponse:
    query = parse_list_query(
        request.query_params, allowed_sort_by=("createdAt", "updatedAt", "title"), default_sort_by="createdAt", allowed_categories=STORY_CATEGORIES
    )
    sort_column = getattr(IntelligenceBrief, query.sort_by)
    stmt = (
        select(IntelligenceBrief, Story)
        .join(Story, Story.id == IntelligenceBrief.storyId)
        .where(IntelligenceBrief.ownerId == user.id)
        .order_by(sort_column.asc() if query.sort_dir == "asc" else sort_column.desc())
    )
    if query.category:
        stmt = stmt.where(IntelligenceBrief.category == query.category)
    if query.date_from:
        stmt = stmt.where(IntelligenceBrief.createdAt >= query.date_from)
    if query.date_to:
        stmt = stmt.where(IntelligenceBrief.createdAt <= query.date_to)
    rows, total = paginate(session, stmt, IntelligenceBrief.id, query.page, query.page_size)
    counts = evidence_row_counts(session, [brief.generationRunId for brief, _ in rows if brief.generationRunId])
    items = [to_public_brief(brief, story, counts.get(brief.generationRunId, 0) if brief.generationRunId else 0) for brief, story in rows]
    return JSONResponse(to_envelope(items, query.page, query.page_size, total))


@router.post("/briefs")
def create_brief(body: Any = Body(None), user: User = Depends(owner_roles), session: Session = Depends(get_session)) -> JSONResponse:
    fields = fields_of(body)
    # The one field that turns creating a Brief into saving an analysis. `null` means what leaving it out means.
    requested = fields.get("generationRunId")
    run, article_ids = saved_analysis(session, requested, user.role) if requested is not None else (None, [])

    # Saving an analysis fixes the Story (the run's own); a hand-made Brief states it and must point at something.
    if run is not None:
        story_id = run.storyId
        sent = fields.get("storyId")
        if sent is not None and sent != str(story_id):
            raise ApiError(422, "storyId must match the Story this analysis was generated for")
        story = session.get(Story, story_id)
    else:
        sent = fields.get("storyId")
        if not isinstance(sent, str) or not is_uuid(sent):
            raise ApiError(422, "storyId is required and must be a Story id")
        story = session.get(Story, uuid.UUID(sent))
        if story is None:
            raise ApiError(422, "storyId must reference an existing Story")

    # Saving pre-fills the Story's own title and category; anything the caller did send still wins.
    prefill = (
        {"title": story.title, "category": story.category, "note": None, "articleCapacityLimit": DEFAULT_ARTICLE_CAPACITY_LIMIT}
        if run is not None else {}
    )
    values = {**prefill, **parse_brief_input(fields, is_create=run is None)}

    # #20's capacity, repurposed: it caps the evidence rows the frozen generation carries. Refused rather than truncating,
    # because a Brief holding some of what its claims cite is a Brief whose citations do not resolve.
    if run is not None and len(article_ids) > values["articleCapacityLimit"]:
        raise ApiError(422, f"articleCapacityLimit cannot be below the {len(article_ids)} evidence row(s) this analysis carries")

    stamp = func.date_trunc("milliseconds", func.now())
    brief = IntelligenceBrief(
        **values, ownerId=user.id, storyId=story.id, generationRunId=run.id if run is not None else None,
        createdAt=stamp, updatedAt=stamp,
    )
    session.add(brief)
    try:
        session.commit()
    except IntegrityError as exc:
        if not is_check_violation(exc):
            raise
        raise ApiError(422, CONSTRAINT) from None
    return respond_with_brief(session, brief.id, 201, len(article_ids))


@router.get("/briefs/{brief_id}")
def read_brief(brief: IntelligenceBrief = Depends(brief_owner), session: Session = Depends(get_session)) -> JSONResponse:
    story = session.get(Story, brief.storyId)
    count, spectrum = spectra(session, [story.id])[story.id]  # the accepted members only, as /stories/:id serves them
    run = session.get(GenerationRun, brief.generationRunId) if brief.generationRunId else None
    return JSONResponse({
        **to_public_brief(brief, story, evidence_row_count(session, brief.generationRunId)),
        "story": to_public_story(story, count, spectrum),
        # The frozen claims, read by the loader Story detail uses, so a saved analysis renders as it was saved.
        "analysis": load_generation_view(session, run) if run else None,
    })


@router.patch("/briefs/{brief_id}")
def update_brief(
    body: Any = Body(None),
    user: User = Depends(owner_roles),
    brief: IntelligenceBrief = Depends(brief_owner),
    session: Session = Depends(get_session),
) -> JSONResponse:
    fields = fields_of(body)
    # A Brief's Story is fixed when it is made: pretending otherwise would strand the frozen generation.
    if "storyId" in fields:
        raise ApiError(422, "A Brief's Story is fixed when it is made")
    values = parse_brief_input(fields, is_create=False)

    has_run = "generationRunId" in fields
    run, article_ids = saved_analysis(session, fields["generationRunId"], user.role) if has_run and fields["generationRunId"] is not None else (None, [])
    if run is not None and run.storyId != brief.storyId:
        raise ApiError(422, "A Brief can only freeze an analysis of its own Story")

    # The lock is for this pairing: capacity and the frozen run are two fields of one row, and two concurrent PATCHes must not
    # interleave into a Brief whose cap is below what it cites.
    locked = session.scalar(
        select(IntelligenceBrief).where(IntelligenceBrief.id == brief.id).with_for_update().execution_options(populate_existing=True)
    )
    if locked is None:
        session.rollback()
        raise ApiError(404, NOT_FOUND)
    attached = evidence_row_count(session, locked.generationRunId)
    capacity = values.get("articleCapacityLimit", locked.articleCapacityLimit)
    failure = None
    if "articleCapacityLimit" in values and values["articleCapacityLimit"] < attached:
        failure = f"articleCapacityLimit cannot be below the {attached} evidence row(s) this Brief's analysis carries"
    elif run is not None and len(article_ids) > capacity:
        failure = f"articleCapacityLimit cannot be below the {len(article_ids)} evidence row(s) this analysis carries"
    if failure:
        session.rollback()
        raise ApiError(422, failure)

    changes = {**values, **({"generationRunId": run.id if run is not None else None} if has_run else {})}
    if changes:  # an empty PATCH is a no-op, and leaves updatedAt alone
        try:
            session.execute(update(IntelligenceBrief).where(IntelligenceBrief.id == brief.id).values(
                **changes, updatedAt=func.date_trunc("milliseconds", func.statement_timestamp()),
            ))
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            if not is_check_violation(exc):
                raise
            raise ApiError(422, CONSTRAINT) from None
    else:
        session.rollback()
    return respond_with_brief(session, brief.id)


@router.get("/briefs/{brief_id}/cover-image")
def read_cover_image(request: Request, brief: IntelligenceBrief = Depends(brief_owner)) -> Response:
    data = request.app.state.storage.read(brief.coverImageKey) if brief.coverImageKey else None
    if data is None:
        raise ApiError(404, "Brief has no cover image")
    # The extension was generated from the sniffed bytes on upload, so it is a trustworthy type, not anything the client said.
    kind = IMAGE_TYPE_BY_EXTENSION.get(PurePosixPath(brief.coverImageKey).suffix, "application/octet-stream")
    return BytesResponse(data, media_type=kind)


async def read_cover_upload(request: Request) -> tuple[bytes, str]:
    """The one `coverImage` file of a multipart body and its sniffed type, refusing in multer's order: another field or a second
    file, then the media type the part claims, then the size, then (after the loop) a missing file, then the bytes."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_FORM_BYTES:
        raise ApiError(422, "File too large")
    if not request.headers.get("content-type", "").lower().lstrip().startswith("multipart/"):
        raise ApiError(422, "coverImage file is required")  # multer passes a body that is not multipart straight through
    try:
        form = await request.form()
    except StarletteHTTPException as exc:  # a malformed body (Starlette answers 400; the reference answers multer's 422)
        raise ApiError(422, str(exc.detail)) from None
    chosen: UploadFile | None = None
    for name, part in form.multi_items():
        if not isinstance(part, UploadFile) or not part.filename:
            continue  # a text field, or a file part with no file name: multer skips both
        if name != COVER_FIELD or chosen is not None:
            raise ApiError(422, "Unexpected field")
        # busboy hands multer the part's type without parameters, and defaults a part with none to text/plain.
        if (part.content_type or "text/plain").split(";")[0].strip().lower() not in IMAGE_MIME_TYPES:
            raise ApiError(422, INVALID_COVER_IMAGE)
        if (part.size or 0) >= MAX_COVER_IMAGE_BYTES:  # Multer 2.2.0 refuses at the limit, not only above it.
            raise ApiError(422, "File too large")
        chosen = part
    if chosen is None:
        raise ApiError(422, "coverImage file is required")
    data = await chosen.read()
    kind = sniff_image_type(data)
    if kind is None:
        raise ApiError(422, INVALID_COVER_IMAGE)
    return data, kind


def replace_cover(session: Session, storage: FileStorageProvider, brief: IntelligenceBrief, data: bytes, kind: str) -> JSONResponse:
    old_key = brief.coverImageKey
    # Server-generated key (spec v3 section 20.4): the client's file name never reaches the filesystem.
    key = f"{brief.id}-{uuid.uuid4()}.{kind}"
    storage.save(key, data, f"image/{kind}")
    try:
        session.execute(update(IntelligenceBrief).where(IntelligenceBrief.id == brief.id).values(
            coverImageKey=key, updatedAt=func.date_trunc("milliseconds", func.statement_timestamp()),
        ))
        session.commit()
    except Exception:
        session.rollback()
        delete_quietly(storage, key)  # the row still points at the old key, so the file just written is unreachable
        raise
    if old_key:
        delete_quietly(storage, old_key)
    return respond_with_brief(session, brief.id)


@router.post("/briefs/{brief_id}/cover-image")
async def upload_cover_image(
    request: Request, brief: IntelligenceBrief = Depends(brief_owner), session: Session = Depends(get_session)
) -> JSONResponse:
    data, kind = await read_cover_upload(request)
    return await run_in_threadpool(replace_cover, session, request.app.state.storage, brief, data, kind)


@router.delete("/briefs/{brief_id}")
def delete_brief(request: Request, brief: IntelligenceBrief = Depends(brief_owner), session: Session = Depends(get_session)) -> Response:
    key = brief.coverImageKey
    session.delete(brief)
    session.commit()
    # The row is gone, so nothing can reference this key again; without this the file outlives its Brief and stays fetchable.
    if key:
        delete_quietly(request.app.state.storage, key)
    return Response(status_code=204)
