"""Create or promote the local Admin for a Clerk user. Admin is never self-registered."""

import uuid
from dataclasses import dataclass

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tessera.auth.clerk import ClerkGateway
from tessera.db.guards import Refused
from tessera.db.models import NO_PASSWORD, User
from tessera.routes.auth import normalize_email


@dataclass(frozen=True)
class Provisioned:
    user_id: str
    email: str
    created: bool


def provision_admin(
    engine: Engine, clerk: ClerkGateway | None, clerk_user_id: str, *, secret_key: str, allow_live_keys: bool
) -> Provisioned:
    if not secret_key.strip() or clerk is None:
        raise Refused("CLERK_SECRET_KEY is not set: the Clerk user cannot be fetched.")
    if secret_key.startswith("sk_live_") and not allow_live_keys:
        raise Refused("CLERK_SECRET_KEY is a production key (sk_live_). Pass --allow-live-keys to use it.")
    clerk_user = clerk.get_user(clerk_user_id)
    if not clerk_user.verified_primary_email:
        raise Refused(f"Clerk user {clerk_user_id} has no verified primary email address.")
    email = normalize_email(clerk_user.verified_primary_email)

    with Session(engine) as session:
        user = session.scalar(select(User).where(User.clerkUserId == clerk_user_id))
        if user is not None:
            user.role, user.active = "admin", True
            session.commit()
            return Provisioned(str(user.id), user.email, created=False)
        # Never link by matching email: an unmapped local user with this email is somebody to resolve by hand.
        if session.scalar(select(User.id).where(User.email == email)):
            raise Refused(f"A local user already uses that email ({email}) and is not linked to {clerk_user_id}.")
        user = User(id=uuid.uuid4(), email=email, passwordHash=NO_PASSWORD, role="admin", clerkUserId=clerk_user_id)
        session.add(user)
        session.flush()
        clerk.set_external_id(clerk_user_id, str(user.id))
        session.commit()
        return Provisioned(str(user.id), email, created=True)
