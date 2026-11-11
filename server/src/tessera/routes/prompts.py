"""`POST /api/v1/prompt-templates` and `PATCH /api/v1/prompt-templates/:id`: port of `backend/src/routes/prompts.ts`.

ADR-0021's Admin tuning surface (#57): an Admin shapes what every reader gets (tone, claim count, what the Lens weighs, which
claim types are asked for) without a deploy. What they cannot reach from here is the citation validation layer, which lives
below the prompt in `generation/validate.py` and takes no configuration at all. Student and Investor get 403 on every route
here, an anonymous caller 401. There is no GET: a version is read on the Admin dashboard payload, beside the runs it produced.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import PromptTemplate, User
from tessera.db.session import get_session
from tessera.generation.template import create_prompt_template, is_version_label, parse_prompt_params, set_prompt_template_current
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)
admin_only = require_role("admin")


def template_json(template: PromptTemplate, **override: Any) -> dict[str, Any]:
    return {
        "id": template.id, "version": template.version, "params": template.params, "isCurrent": template.isCurrent,
        "createdByUserId": template.createdByUserId, "createdAt": template.createdAt, **override,
    }


# Created, never current: a version can be staged and read before every reader gets it.
@router.post("/prompt-templates")
def create_template(body: Any = Body(None), admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    fields = body if isinstance(body, dict) else {}
    version, params = fields.get("version"), fields.get("params")
    if not is_version_label(version):
        raise ApiError(422, "version must be a label of up to 64 letters, digits, dots, dashes or underscores")
    parsed = parse_prompt_params(params)
    if not parsed.ok:
        raise ApiError(422, parsed.error)
    template = create_prompt_template(session, version, parsed.params, admin.id)
    # A version label is how a past run is traced back to the parameters that wrote it, so a second set of parameters under a
    # label already in use is a conflict rather than an update. Tuning again means a new version.
    if template is None:
        raise ApiError(409, f'Prompt version "{version}" already exists')
    # Express answers with the entity it saved, not a reload: the fields it set, in the order it set them, then the database's
    # id, isCurrent and createdAt. Re-reading `params` would return Postgres's jsonb key order instead of the request's.
    body_out = {
        "version": version, "params": parsed.params, "createdByUserId": template.createdByUserId,
        "id": template.id, "isCurrent": template.isCurrent, "createdAt": template.createdAt,
    }
    session.commit()
    return JSONResponse(body_out, status_code=201)


# Activation, the only mutation. PATCH on the version rather than a command route, and only one direction: superseding a
# version means activating another, because a table with nothing current is a state #57 does not describe.
@router.patch("/prompt-templates/{template_id}")
def activate_template(template_id: str, body: Any = Body(None), _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    fields = body if isinstance(body, dict) else {}
    if fields.get("isCurrent") is not True:
        raise ApiError(422, "isCurrent must be true: a version is superseded by activating another")
    if not is_uuid(template_id):
        raise ApiError(404, "Prompt version not found")
    updated = set_prompt_template_current(session, uuid.UUID(template_id))
    if updated is None:
        raise ApiError(404, "Prompt version not found")
    session.commit()
    return JSONResponse(template_json(updated, isCurrent=True))
