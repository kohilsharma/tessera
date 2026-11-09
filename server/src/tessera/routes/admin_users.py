"""`/api/v1/admin/users`: list, read, change role or active, delete. Port of the admin handlers in `backend/src/routes/auth.ts`.

Role and active are local only. `current_user` reads the row on every request, so a change applies to the
user's next request. A delete is local first, then Clerk (`remove_user`).
"""

import math
import re
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.auth.deps import require_role
from tessera.db.models import User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.last_admin_guard import LAST_ADMIN_REFUSAL, NextUserState, would_strand_the_install
from tessera.lib.routing import ExpressRoute
from tessera.routes.auth import REGISTRABLE_ROLES, remove_user, to_public_user

router = APIRouter(prefix="/api/v1/admin/users", route_class=ExpressRoute)

USER_ROLES = (*REGISTRABLE_ROLES, "admin")
PAGE_SIZE = 20
PAGE_MAX = 50
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)  # used with fullmatch: `$` would accept a trailing newline
NOT_FOUND = "User not found"
JS_WHITESPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"

admin_only = require_role("admin")


def to_admin_user(user: User) -> dict[str, Any]:
    return {**to_public_user(user), "createdAt": user.createdAt}


def positive_int(raw: list[str], fallback: int, errors: list[str], field: str) -> int:
    """`parsePositiveInt`: JavaScript's `Number(value)` must be a whole number of at least 1. A repeated param is NaN."""
    if not raw:
        return fallback
    # Python float() accepts non-ASCII digits that JavaScript Number() refuses, so trim JavaScript's whitespace set, then require ASCII.
    text = raw[0].strip(JS_WHITESPACE) if len(raw) == 1 else "x"
    if not text.isascii() or any(c.isspace() for c in text):  # float() also trims \x1c-\x1f, which JavaScript does not
        text = "x"
    try:
        n = 0.0 if text == "" else float(text) if "_" not in text else math.nan
    except ValueError:
        n = math.nan
    if math.isnan(n) or math.isinf(n) or n != int(n) or n < 1:  # shortcut: no 0x/0o/0b literals, which JS Number() accepts
        errors.append(f"{field} must be a positive integer")
        return fallback
    return int(n)


def target_user(session: Session, raw_id: str) -> User:
    user = session.get(User, uuid.UUID(raw_id)) if UUID_RE.fullmatch(raw_id) else None
    if user is None:
        raise ApiError(404, NOT_FOUND)
    return user


@router.get("")
def list_users(request: Request, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    params = request.query_params
    errors: list[str] = []
    page = positive_int(params.getlist("page"), 1, errors, "page")
    page_size = positive_int(params.getlist("pageSize"), PAGE_SIZE, errors, "pageSize")
    if page_size > PAGE_MAX:
        errors.append(f"pageSize must be at most {PAGE_MAX}")
    if errors:
        raise ApiError(422, "; ".join(errors))

    # Express hands a repeated param over as an array; a non-string role or q is then ignored, an active array is invalid.
    def single(name: str) -> str | None:
        values = params.getlist(name)
        return values[0] if len(values) == 1 else None

    role = single("role") or None
    raw_active = params.getlist("active")
    active = None if raw_active in ([], [""]) else True if raw_active == ["true"] else False if raw_active == ["false"] else "invalid"
    q = (single("q") or "").strip()
    if role and role not in USER_ROLES:
        raise ApiError(422, f"Role must be one of: {', '.join(USER_ROLES)}")
    if active == "invalid":
        raise ApiError(422, "active must be true or false")

    filters = []
    if role:
        filters.append(User.role == role)
    if active is not None:
        filters.append(User.active.is_(active))
    if q:
        filters.append(User.email.ilike(f"%{q}%"))
    total = session.scalar(select(func.count()).select_from(User).where(*filters))
    users = session.scalars(
        select(User).where(*filters).order_by(User.createdAt.desc(), User.id).offset((page - 1) * page_size).limit(page_size)
    )
    return JSONResponse({
        "items": [to_admin_user(u) for u in users],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "totalPages": max(1, math.ceil(total / page_size)),
    })


@router.get("/{user_id}")
def read_user(user_id: str, _admin: User = Depends(admin_only), session: Session = Depends(get_session)) -> JSONResponse:
    return JSONResponse(to_admin_user(target_user(session, user_id)))


@router.patch("/{user_id}")
def update_user(
    user_id: str,
    body: Any = Body(None),
    _admin: User = Depends(admin_only),
    session: Session = Depends(get_session),
) -> JSONResponse:
    if not UUID_RE.fullmatch(user_id):
        raise ApiError(404, NOT_FOUND)
    fields = body if isinstance(body, dict) else {}
    has_role, has_active = "role" in fields, "active" in fields
    if not has_role and not has_active:
        raise ApiError(422, "Provide role or active")
    if has_role and (not isinstance(fields["role"], str) or fields["role"] not in USER_ROLES):
        raise ApiError(422, f"Role must be one of: {', '.join(USER_ROLES)}")
    if has_active and not isinstance(fields["active"], bool):
        raise ApiError(422, "active must be a boolean")
    user = target_user(session, user_id)
    next_state = NextUserState(role=fields["role"] if has_role else None, active=fields["active"] if has_active else None)
    if would_strand_the_install(session, user, next_state):
        raise ApiError(409, LAST_ADMIN_REFUSAL)
    if has_role:
        user.role = fields["role"]
    if has_active:
        user.active = fields["active"]
    session.commit()
    session.refresh(user)
    return JSONResponse(to_admin_user(user))


@router.delete("/{user_id}")
def delete_user(
    user_id: str,
    request: Request,
    admin: User = Depends(admin_only),
    session: Session = Depends(get_session),
) -> Response:
    if not UUID_RE.fullmatch(user_id):
        raise ApiError(404, NOT_FOUND)
    # Compared as UUIDs: the reference compares strings, so an upper-case copy of the caller's own id slipped
    # past this check and skipped the password prompt (discrepancy D36).
    if uuid.UUID(user_id) == admin.id:
        raise ApiError(422, "Delete your own account from Account settings, where your password is checked")
    user = target_user(session, user_id)
    if would_strand_the_install(session, user, NextUserState(deleted=True)):
        raise ApiError(409, LAST_ADMIN_REFUSAL)
    remove_user(request, session, user)
    return Response(status_code=204)
