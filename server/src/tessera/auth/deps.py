"""Authentication dependencies. The local `users` row is the only source of role and active state.

Clerk proves who is calling (`sub`); it never grants a role. Claims and metadata beyond `sub` are
not read. The token comes from the `Authorization` header only, so the API has no cookie to forge.
"""

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from tessera.auth.verifier import InvalidSession, SessionClaims
from tessera.db.models import User
from tessera.db.session import get_session
from tessera.lib.errors import ApiError
from tessera.lib.logging import log

NO_LOCAL_USER = "Token identifies a user that no longer exists"


def clerk_session(request: Request) -> SessionClaims:
    """A verified Clerk session, whether or not a local user exists yet."""
    parts = (request.headers.get("authorization") or "").split(" ")
    if len(parts) < 2 or parts[0] != "Bearer" or not parts[1]:
        raise ApiError(401, "Missing or malformed Authorization header")
    verifier = request.app.state.verifier
    if verifier is None:
        raise ApiError(401, "Invalid or expired token")
    try:
        return verifier.verify(parts[1])
    except InvalidSession as exc:
        # The reason (expired, wrong party, wrong issuer ...) stays in the log; the caller only learns "invalid".
        log("info", "auth.token_refused", errorCode="invalid_token", reason=str(exc))
        raise ApiError(401, "Invalid or expired token") from None


def current_user(claims: SessionClaims = Depends(clerk_session), session: Session = Depends(get_session)) -> User:
    user = session.scalar(select(User).where(User.clerkUserId == claims.clerk_user_id))
    if user is None:
        raise ApiError(401, NO_LOCAL_USER)
    if not user.active:
        raise ApiError(401, "This account is deactivated")
    return user


def require_role(*roles: str):
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise ApiError(403, "You do not have access to this resource")
        return user

    return check
