"""Port of `backend/src/lib/lastAdminGuard.ts`: one predicate behind every path that could remove the last admin."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.db.models import User

LAST_ADMIN_REFUSAL = (
    "This is the last active admin, so it cannot be demoted, deactivated, or deleted "
    "— promote another admin first"
)


@dataclass(frozen=True)
class NextUserState:
    role: str | None = None
    active: bool | None = None
    deleted: bool = False


def would_strand_the_install(session: Session, target: User, next_state: NextUserState) -> bool:
    if target.role != "admin" or not target.active:
        return False
    still_admin = not next_state.deleted and (next_state.role or target.role) == "admin"
    next_active = target.active if next_state.active is None else next_state.active
    if still_admin and not next_state.deleted and next_active:
        return False
    active_admins = session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True)))
    return active_admins <= 1
