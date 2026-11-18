"""`/api/v1/ingestion/*`: port of `backend/src/routes/ingestion.ts`.

ADR-0004: operating ingestion is an Admin capability; a Student or Investor gets 403 and an anonymous caller 401. The trigger
enqueues and the worker executes (#42), so the one execution path is what is demoed. What the Admin surface reads afterwards is
the IngestionRun row in Postgres (ADR-0024), never the queue, so the console renders with the worker stopped. The connectors list
is the `connectors` array of `GET /dashboard/admin`, not a route here.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import Article, IngestionConnector, IngestionRun, Publisher, Story, User
from tessera.db.session import get_session
from tessera.generation.template import PG_UNIQUE_VIOLATION
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid, js_trim, paginate, positive_int, single, to_envelope
from tessera.lib.routing import ExpressRoute
from tessera.lib.story_membership import ACCEPTED_ASSIGNMENT
from tessera.routes.dashboard import to_public_ingestion_run

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
admin_only = require_role("admin")

CONNECTOR_KINDS = ("gdelt_gkg", "gdelt_doc", "rss", "readability")
ALLOWED_FIELDS = ("name", "kind", "endpoint", "feedProvidesFullText", "enabled")
RUN_ARTICLES_PAGE_SIZE = 20


def body_fields(body: Any) -> dict[str, Any]:
    """`req.body ?? {}` read with `Object.keys`: an object, or an array whose keys are its indices; anything else has no keys."""
    if isinstance(body, dict):
        # JavaScript lists integer-like keys first, ascending, then the rest in insertion order.
        index = sorted((k for k in body if k.isascii() and k.isdigit() and str(int(k)) == k and int(k) < 2**32 - 1), key=int)
        return {**{k: body[k] for k in index}, **{k: v for k, v in body.items() if k not in index}}
    if isinstance(body, list):
        return {str(i): v for i, v in enumerate(body)}
    return {}


def is_text(value: Any) -> bool:
    return isinstance(value, str)


def validate_connector_fields(body: dict[str, Any], partial: bool) -> str | None:
    unknown = next((key for key in body if key not in ALLOWED_FIELDS), None)
    if unknown is not None:
        return f"{unknown} is not an accepted connector field"
    if not partial and not (is_text(body.get("name")) and is_text(body.get("kind")) and is_text(body.get("endpoint"))):
        return "name, kind, and endpoint are required"
    if "name" in body and (not is_text(body["name"]) or not js_trim(body["name"])):
        return "name must be a non-empty string"
    if "kind" in body and (not is_text(body["kind"]) or body["kind"] not in CONNECTOR_KINDS):
        return f"kind must be one of: {', '.join(CONNECTOR_KINDS)}"
    if "endpoint" in body and (not is_text(body["endpoint"]) or not js_trim(body["endpoint"])):
        return "endpoint must be a non-empty string"
    if "feedProvidesFullText" in body and body["feedProvidesFullText"] is not None and not isinstance(body["feedProvidesFullText"], bool):
        return "feedProvidesFullText must be a boolean or null"
    if "enabled" in body and not isinstance(body["enabled"], bool):
        return "enabled must be a boolean"
    return None


def connector_payload(connector: IngestionConnector) -> dict[str, Any]:
    return {
        "id": connector.id, "name": connector.name, "kind": connector.kind, "endpoint": connector.endpoint,
        "feedProvidesFullText": connector.feedProvidesFullText, "enabled": connector.enabled,
    }


def find_connector(session: Session, connector_id: str) -> IngestionConnector | None:
    return session.get(IngestionConnector, uuid.UUID(connector_id)) if is_uuid(connector_id) else None


def commit_connector(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == PG_UNIQUE_VIOLATION:
            raise ApiError(422, "Connector name is already in use") from exc
        raise


# The drill-down a run's `inserted` / `enriched` counts land on. Its own admin-only route rather than a filter on `/articles`,
# because a clickable number lands on *exactly* the rows it counted: most of a run's rows are unclustered, and the reader index's
# accepted-membership join (correctly) hides them. This route reads the run's own linkage with no membership filter, the same
# operator-surface precedent as `/clustering/pending`. Membership still runs, but only to *label* a row: it decides whether a row
# can open its Article record or only its publisher's page.
@router.get("/ingestion/runs/{run_id}/articles")
def run_articles(run_id: str, request: Request, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    run = session.get(IngestionRun, uuid.UUID(run_id)) if is_uuid(run_id) else None
    if run is None:
        raise ApiError(404, "Ingestion run not found")

    # `req.query.kind === undefined` is the default; any other non-string (repeated or bracketed) is not a valid kind.
    given = any(key.partition("[")[0] == "kind" for key in request.query_params.keys())
    kind = single(request.query_params, "kind") if given else "inserted"
    if kind not in ("inserted", "enriched"):
        kind = None
    if kind is None:
        raise ApiError(422, "kind must be 'inserted' or 'enriched'")
    errors: list[str] = []
    page = positive_int(request.query_params, 1, errors, "page")
    if errors:
        raise ApiError(422, "; ".join(errors))

    stmt = select(Article, Publisher, Story).join(Publisher, Publisher.id == Article.publisherId).outerjoin(Story, Story.id == Article.storyId)
    if kind == "enriched":
        stmt = stmt.where(text('EXISTS (SELECT 1 FROM "ingestion_run_enrichments" ire WHERE ire."articleId" = articles.id AND ire."runId" = :run_id)').bindparams(run_id=run.id))
    else:
        stmt = stmt.where(Article.ingestionRunId == run.id)
    rows, total = paginate(session, stmt.order_by(Article.createdAt.desc()), Article.id, page, RUN_ARTICLES_PAGE_SIZE)
    items = [
        {
            "id": article.id, "title": article.title, "url": article.url, "publishedAt": article.publishedAt,
            "analysisTextMode": article.analysisTextMode, "publisher": {"id": publisher.id, "name": publisher.name},
            "story": {"id": story.id, "slug": story.slug, "title": story.title}
            if story is not None and article.storyAssignmentStatus == ACCEPTED_ASSIGNMENT else None,
        }
        for article, publisher, story in rows
    ]
    return JSONResponse({"run": to_public_ingestion_run(run), "kind": kind, **to_envelope(items, page, RUN_ARTICLES_PAGE_SIZE, total)})


@router.post("/ingestion/connectors")
def create_connector(body: Any = Body(None), _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    fields = body_fields(body)
    if (error := validate_connector_fields(fields, False)) is not None:
        raise ApiError(422, error)
    kind = fields["kind"]
    # Only an operator creates an RSS feed. The GKG firehose and the DOC API are one seeded connector each, a second is a
    # duplicate source, and `readability` is not a source at all. Refused here with the reason rather than only in the form.
    # PATCH stays open to every kind: editing a DOC query or disabling the firehose is the one control an operator has.
    if kind != "rss":
        raise ApiError(422, 'Connectors can only be created with kind "rss": the GDELT connectors are seeded once each and "readability" is not a source')
    connector = IngestionConnector(
        name=js_trim(fields["name"]), kind=kind, endpoint=js_trim(fields["endpoint"]),
        feedProvidesFullText=False if fields.get("feedProvidesFullText") is None else fields["feedProvidesFullText"],
        enabled=True if "enabled" not in fields else fields["enabled"],
    )
    session.add(connector)
    commit_connector(session)
    return JSONResponse(connector_payload(connector), status_code=201)


# #42: the trigger enqueues, and the worker executes. The scheduler feeds the same queue, so there is exactly one execution path.
@router.post("/ingestion/connectors/{connector_id}/run")
def run_connector_now(connector_id: str, request: Request, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    connector = find_connector(session, connector_id)
    if connector is None:
        raise ApiError(404, "Connector not found")
    # Refusing a disabled connector is the whole point of the flag: a misbehaving feed is stopped without a deploy. Checked here
    # so the refusal is immediate; `run_connector` refuses it again on the way out of the queue. 422, not 409: the error contract
    # is 401/403/404/422, and a switched-off connector is an invalid target for this command.
    if not connector.enabled:
        raise ApiError(422, "Connector is disabled")
    # Enqueueing the same connector while its run is queued or in flight is a no-op, so a second press is accepted and adds no run.
    request.app.state.ingestion_queue.enqueue_run({"connectorId": str(connector.id)})
    return JSONResponse({"connectorId": connector.id, "status": "accepted"}, status_code=202)


@router.patch("/ingestion/connectors/{connector_id}")
def update_connector(connector_id: str, body: Any = Body(None), _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    fields = body_fields(body)
    if not fields:
        raise ApiError(422, "Provide at least one connector field")
    if (error := validate_connector_fields(fields, True)) is not None:
        raise ApiError(422, error)
    connector = find_connector(session, connector_id)
    if connector is None:
        raise ApiError(404, "Connector not found")

    if "name" in fields:
        connector.name = js_trim(fields["name"])
    if "kind" in fields:
        connector.kind = fields["kind"]
    if "endpoint" in fields:
        connector.endpoint = js_trim(fields["endpoint"])
    if "feedProvidesFullText" in fields:
        connector.feedProvidesFullText = fields["feedProvidesFullText"]
    if "enabled" in fields:
        connector.enabled = fields["enabled"]
    if connector.kind != "rss":
        connector.feedProvidesFullText = None
    commit_connector(session)
    return JSONResponse(connector_payload(connector))


@router.delete("/ingestion/connectors/{connector_id}")
def delete_connector(connector_id: str, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    connector = find_connector(session, connector_id)
    if connector is None:
        raise ApiError(404, "Connector not found")
    retained = session.scalar(text('SELECT count(*) FROM "ingestion_runs" WHERE "connectorId" = :id').bindparams(id=connector.id)) or 0
    session.delete(connector)
    session.commit()  # the run's connectorId becomes NULL (ON DELETE SET NULL), and its connectorName snapshot keeps it readable
    # No `id`: TypeORM's `remove` clears the entity's id, so the reference's body never carried it. Parity compares the body.
    return JSONResponse({
        "status": "deleted", "runsRetained": retained,
        "message": f"Connector deleted; {retained} ingestion run{'' if retained == 1 else 's'} retained." if retained else "Connector deleted; no ingestion runs were recorded.",
    })
