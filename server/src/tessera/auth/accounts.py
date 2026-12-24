"""Move existing local accounts to Clerk (`import-users`) and report drift afterwards (`reconcile-identities`).

The local `users` row stays the authority for role and active state, and `users.id` stays the owner of every
Brief, Flashcard and watchlist item. Nothing here links by email, changes a role, reactivates a user or points
a mapping at a different local UUID.
"""

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tessera.auth.clerk import ClerkError, ClerkGateway, ClerkNotFound, ClerkRejected
from tessera.db.guards import Refused
from tessera.db.models import ClerkPendingDeletion, User
from tessera.routes.auth import normalize_email

# The course app's seed accounts (backend/src/seed.ts: `<role>@tessera.local`) and every `+clerk_test@example.com` address, however
# the role is spelled: development holds `<role>-s0107+clerk_test@example.com`, and the seed password is published.
FIXTURE_SUFFIXES = ("@tessera.local", "+clerk_test@example.com")
# #143's Clerk-compatible demo accounts, the ones `tessera seed` converges.
FIXTURE_EMAILS = {f"{role}+clerk_test@example.com": role for role in ("student", "investor", "admin")}
BCRYPT = re.compile(r"^\$2[abxy]\$\d{2}\$.{53}$")


@dataclass(frozen=True)
class Outcome:
    email: str
    user_id: str
    action: str
    detail: str = ""


@dataclass
class ImportReport:
    outcomes: list[Outcome] = field(default_factory=list)
    stopped: bool = False  # a Clerk outage ended the run early; re-running resumes


def require_clerk(clerk: ClerkGateway | None, secret_key: str, allow_live_keys: bool) -> ClerkGateway:
    if not secret_key.strip() or clerk is None:
        raise Refused("CLERK_SECRET_KEY is not set.")
    if secret_key.startswith("sk_live_") and not allow_live_keys:
        raise Refused("CLERK_SECRET_KEY is a production key (sk_live_). Pass --allow-live-keys to use it.")
    return clerk


def import_users(
    engine: Engine,
    clerk: ClerkGateway | None,
    *,
    secret_key: str,
    dry_run: bool,
    include_fixtures: bool,
    include_inactive: bool,
    allow_live_keys: bool,
    only_user_ids: set[uuid.UUID] | None = None,
) -> ImportReport:
    clerk = require_clerk(clerk, secret_key, allow_live_keys)
    if include_fixtures and secret_key.startswith("sk_live_"):
        raise Refused("Course fixture accounts are imported only into a development instance (sk_test_).")

    accounts = clerk.list_accounts()
    by_email = {email: a for a in accounts for email in a.emails}
    by_external_id = {a.external_id: a for a in accounts if a.external_id}
    report = ImportReport()

    with Session(engine) as session:
        users = list(session.scalars(select(User).order_by(User.createdAt, User.id)))
        taken_clerk_ids = {u.clerkUserId for u in users if u.clerkUserId}
        spellings: dict[str, int] = {}
        for u in users:
            spellings[normalize_email(u.email)] = spellings.get(normalize_email(u.email), 0) + 1

        def record(user: User, action: str, detail: str = "") -> None:
            report.outcomes.append(Outcome(user.email, str(user.id), action, detail))

        for user in (u for u in users if u.clerkUserId is None and (only_user_ids is None or u.id in only_user_ids)):
            email = user.email.strip()
            if spellings[normalize_email(email)] > 1:
                record(user, "duplicate-case", "another local user has this email in a different case; resolve by hand")
            elif normalize_email(email).endswith(FIXTURE_SUFFIXES) and not include_fixtures:
                record(user, "skipped-fixture", "course fixture account; pass --include-fixtures on a dev instance")
            elif not user.active and not include_inactive:
                record(user, "skipped-inactive", "inactive; pass --include-inactive (it stays refused locally)")
            elif (held := by_external_id.get(str(user.id))) is not None:
                if normalize_email(email) in held.emails and held.id not in taken_clerk_ids:
                    # We created this Clerk user earlier and stopped before storing its id. Needs no digest, so a
                    # Clerk-only (`!clerk`) user resumes here too.
                    if not dry_run:
                        user.clerkUserId = held.id
                        session.commit()
                        taken_clerk_ids.add(held.id)
                    record(user, "would-resume" if dry_run else "resumed", held.id)
                else:
                    record(user, "external-id-taken", f"Clerk user {held.id} already holds this id; decide by hand")
            elif not BCRYPT.match(user.passwordHash):
                record(user, "skipped-no-password", "no bcrypt digest to import")
            elif (other := by_email.get(normalize_email(email))) is not None:
                record(user, "duplicate-email", f"Clerk user {other.id} already has this email; not linked")
            elif dry_run:
                record(user, "would-import")
            else:
                try:
                    clerk_id = clerk.create_imported_user(email, user.passwordHash, str(user.id))
                except ClerkRejected as exc:
                    record(user, "rejected", str(exc))
                    continue
                except ClerkError as exc:
                    record(user, "stopped", f"{exc}; re-run to resume")
                    report.stopped = True
                    break
                user.clerkUserId = clerk_id
                session.commit()
                taken_clerk_ids.add(clerk_id)
                record(user, "imported", clerk_id)
    return report


@dataclass(frozen=True)
class Drift:
    kind: str
    subject: str
    detail: str
    fixed: bool = False


def reconcile_identities(
    engine: Engine, clerk: ClerkGateway | None, *, secret_key: str, apply: bool, allow_live_keys: bool
) -> list[Drift]:
    """Report drift between local users and Clerk. `apply` fixes only the safe cases."""
    clerk = require_clerk(clerk, secret_key, allow_live_keys)
    accounts = {a.id: a for a in clerk.list_accounts()}
    drift: list[Drift] = []

    with Session(engine) as session:
        users = list(session.scalars(select(User).order_by(User.createdAt, User.id)))
        by_uuid = {str(u.id): u for u in users}

        for user in users:
            if user.clerkUserId and user.clerkUserId not in accounts:
                # Zero accounts looks like the wrong Clerk instance; clearing every mapping would strand
                # users whose password lives only in Clerk, so that case stays a report.
                safe = apply and bool(accounts)
                drift.append(Drift("dangling-mapping", f"{user.email} ({user.id})", f"Clerk user {user.clerkUserId} is missing", safe))
                if safe:
                    user.clerkUserId = None
        session.flush()
        mapped = {u.clerkUserId: u for u in users if u.clerkUserId}  # after the clears above

        for account in accounts.values():
            if not account.external_id:
                continue
            owner = by_uuid.get(account.external_id)
            if owner is None:
                drift.append(Drift("orphan-external-id", account.id, f"external_id {account.external_id} has no local user"))
            elif owner.clerkUserId != account.id:
                held = owner.clerkUserId or "no Clerk user"
                drift.append(Drift("mapping-mismatch", account.id, f"local user {owner.id} maps to {held}; never re-pointed here"))

        for pending in session.scalars(select(ClerkPendingDeletion).order_by(ClerkPendingDeletion.createdAt)):
            subject = pending.clerkUserId
            if subject in mapped:
                drift.append(Drift("pending-deletion-in-use", subject, f"local user {mapped[subject].id} maps to it; not deleted"))
            elif not apply:
                drift.append(Drift("pending-deletion", subject, pending.reason))
            else:
                try:
                    clerk.delete_user(subject)
                except ClerkNotFound:
                    pass
                except ClerkError as exc:
                    pending.reason = str(exc)[:500]
                    drift.append(Drift("pending-deletion", subject, f"retry failed: {pending.reason}"))
                    continue
                session.delete(pending)
                drift.append(Drift("pending-deletion", subject, pending.reason, fixed=True))
        session.commit()
    return drift
