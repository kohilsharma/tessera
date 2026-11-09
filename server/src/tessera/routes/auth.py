"""`/api/v1/auth/*`: register (complete local registration), me. Port of `backend/src/routes/auth.ts`.

Clerk handles credentials and sessions. `POST /auth/login` is retired: Clerk signs in. The admin user
routes are in `admin_users.py`.
"""

import re
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tessera.auth.clerk import ClerkError
from tessera.auth.deps import clerk_session, current_user
from tessera.auth.verifier import SessionClaims
from tessera.db.models import NO_PASSWORD, ClerkPendingDeletion, User
from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.errors import ApiError
from tessera.lib.last_admin_guard import LAST_ADMIN_REFUSAL, NextUserState, would_strand_the_install
from tessera.lib.logging import log
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
REGISTRABLE_ROLES = ("student", "investor")
COLOR_MODES = ("system", "light", "dark")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def to_public_user(user: User) -> dict[str, Any]:
    return {"id": str(user.id), "email": user.email, "role": user.role, "colorMode": user.colorMode, "active": user.active}


def clerk_gateway(request: Request):
    clerk = request.app.state.clerk
    if clerk is None:
        raise ApiError(502, "The sign-in service is not configured")
    return clerk


def unique_violation_of(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def check_password(request: Request, user: User, password: str) -> None:
    try:
        matches = clerk_gateway(request).verify_password(user.clerkUserId, password)
    except ClerkError:
        raise ApiError(502, "The sign-in service could not be reached") from None
    if not matches:
        raise ApiError(401, "Current password is incorrect")


def remove_user(request: Request, session: Session, user: User) -> None:
    """The local delete, then the Clerk delete. A failed Clerk call leaves a pending-deletion row for `reconcile-identities`."""
    clerk_user_id = user.clerkUserId
    if clerk_user_id is None:  # never imported: nothing on the Clerk side
        session.delete(user)
        session.commit()
        return
    pending = ClerkPendingDeletion(clerkUserId=clerk_user_id, reason="Clerk deletion awaiting confirmation")
    session.add(pending)
    session.delete(user)
    session.commit()
    try:
        clerk_gateway(request).delete_user(clerk_user_id)
    except Exception as exc:  # the local deletion stands; S01-07's reconciliation command finishes the Clerk side
        pending.reason = str(exc)[:500]
        session.commit()
        log("error", "auth.clerk_delete_failed", errorCode="clerk_unavailable")
    else:
        session.delete(pending)
        session.commit()


@router.post("/auth/register")
def register(
    request: Request,
    body: dict[str, Any] | None = Body(None),
    claims: SessionClaims = Depends(clerk_session),
    session: Session = Depends(get_session),
) -> JSONResponse:
    role = (body or {}).get("role", "student")
    if not isinstance(role, str) or role not in REGISTRABLE_ROLES:
        raise ApiError(422, f"Role must be one of: {', '.join(REGISTRABLE_ROLES)}")
    if session.scalar(select(User.id).where(User.clerkUserId == claims.clerk_user_id)):
        raise ApiError(409, "An account already exists for this sign-in")

    clerk = clerk_gateway(request)
    try:
        clerk_user = clerk.get_user(claims.clerk_user_id)
    except ClerkError:
        log("error", "auth.clerk_lookup_failed", errorCode="clerk_unavailable")
        raise ApiError(502, "The sign-in service could not be reached") from None
    if not clerk_user.verified_primary_email:
        raise ApiError(422, "Verify your email address before finishing registration")
    email = normalize_email(clerk_user.verified_primary_email)
    if session.scalar(select(User.id).where(User.email == email)):
        raise ApiError(409, "Email is already registered")

    user = User(id=uuid.uuid4(), email=email, passwordHash=NO_PASSWORD, role=role, clerkUserId=claims.clerk_user_id)
    session.add(user)
    try:
        session.flush()
        # Before commit: if Clerk cannot be updated the local row is rolled back and the caller retries.
        clerk.set_external_id(claims.clerk_user_id, str(user.id))
    except IntegrityError as exc:
        session.rollback()
        # The pre-checks answer the common case; the UNIQUE constraints are the guard when two requests race.
        if unique_violation_of(exc) == "UQ_users_clerkUserId":
            raise ApiError(409, "An account already exists for this sign-in") from None
        raise ApiError(409, "Email is already registered") from None
    except ClerkError:
        session.rollback()
        log("error", "auth.clerk_link_failed", errorCode="clerk_unavailable")
        raise ApiError(502, "The sign-in service could not be reached") from None
    session.commit()
    session.refresh(user)
    return JSONResponse({"user": to_public_user(user)}, status_code=201)


@router.get("/auth/me")
def me(user: User = Depends(current_user)) -> JSONResponse:
    return JSONResponse(to_public_user(user))


@router.patch("/auth/me")
def update_me(
    request: Request,
    body: dict[str, Any] | None = Body(None),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> JSONResponse:
    fields = body or {}
    if "role" in fields or "theme" in fields:
        raise ApiError(422, "Your role sets your Role Theme; neither can be changed here")
    email = fields.get("email")
    if "email" in fields and (not isinstance(email, str) or not EMAIL_RE.match(email)):
        raise ApiError(422, "A valid email is required")
    if "newPassword" in fields and "currentPassword" not in fields:
        raise ApiError(422, "Changing your password requires your current one")
    if "newPassword" in fields and (not isinstance(fields["newPassword"], str) or len(fields["newPassword"]) < 8):
        raise ApiError(422, "New password must be at least 8 characters")
    if "currentPassword" in fields and not isinstance(fields["currentPassword"], str):
        raise ApiError(422, "Current password must be a string")
    color_mode = fields.get("colorMode")
    if "colorMode" in fields and color_mode not in COLOR_MODES:
        raise ApiError(422, f"Colour mode must be one of: {', '.join(COLOR_MODES)}")

    if "currentPassword" in fields:
        check_password(request, user, fields["currentPassword"])

    if "email" in fields:
        normalized = normalize_email(email)
        if normalized != user.email:
            # The sign-in service owns the address and its verification; the local row follows it.
            try:
                verified = clerk_gateway(request).get_user(user.clerkUserId).verified_primary_email
            except ClerkError:
                raise ApiError(502, "The sign-in service could not be reached") from None
            if not verified or normalize_email(verified) != normalized:
                raise ApiError(422, "Verify that email address on your sign-in account first")
            if session.scalar(select(User.id).where(User.email == normalized)):
                raise ApiError(409, "Email is already registered")
            user.email = normalized
    if "colorMode" in fields:
        user.colorMode = color_mode
    try:
        session.flush()
        if "newPassword" in fields:
            clerk_gateway(request).update_password(user.clerkUserId, fields["newPassword"])
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ApiError(409, "Email is already registered") from None
    except ClerkError:
        session.rollback()
        raise ApiError(502, "The sign-in service could not be reached") from None
    session.refresh(user)
    return JSONResponse(to_public_user(user))


@router.delete("/auth/me")
def delete_me(
    request: Request,
    body: Any = Body(None),
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> Response:
    password = body.get("currentPassword") if isinstance(body, dict) else None
    if not isinstance(password, str) or not password:
        raise ApiError(422, "Your current password is required to delete your account")
    check_password(request, user, password)
    # Owned rows (briefs, flashcards, watchlist) cascade at the database; shared records keep their rows.
    if would_strand_the_install(session, user, NextUserState(deleted=True)):
        raise ApiError(409, LAST_ADMIN_REFUSAL)
    remove_user(request, session, user)
    return Response(status_code=204)
