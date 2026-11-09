"""`uv run tessera <command>`."""

import argparse
import sys

from sqlalchemy import create_engine

from tessera.app import build_identity
from tessera.auth.accounts import import_users, reconcile_identities
from tessera.auth.clerk import ClerkError, Throttle
from tessera.auth.provision import provision_admin
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import Refused, refuse_reference_database
from tessera.settings import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tessera")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("provision-admin", help="create or promote the local Admin for a Clerk user")
    admin.add_argument("--clerk-user-id", required=True)
    admin.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    imp = commands.add_parser("import-users", help="create Clerk users for local accounts (bcrypt digest, reserved email)")
    imp.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    imp.add_argument("--include-fixtures", action="store_true", help="also import the course fixture accounts (development instance only)")
    imp.add_argument("--include-inactive", action="store_true", help="also import inactive users (they stay refused locally)")
    imp.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    rec = commands.add_parser("reconcile-identities", help="report drift between local users and Clerk")
    rec.add_argument("--apply", action="store_true", help="fix the safe cases: clear a dangling clerkUserId, retry a pending Clerk deletion")
    rec.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    args = parser.parse_args(argv)

    try:
        settings = Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
        _, clerk = build_identity(settings, Throttle().wait)
        engine = create_engine(url)
        key = settings.clerk_secret_key
        if args.command == "import-users":
            report = import_users(
                engine, clerk, secret_key=key, dry_run=args.dry_run, include_fixtures=args.include_fixtures,
                include_inactive=args.include_inactive, allow_live_keys=args.allow_live_keys,
            )
            for o in report.outcomes:
                print(f"{o.action:20} {o.email}  {o.user_id}  {o.detail}".rstrip())
            print(f"{len(report.outcomes)} considered" + (" (dry run)" if args.dry_run else ""))
            return 1 if report.stopped else 0
        if args.command == "reconcile-identities":
            drift = reconcile_identities(engine, clerk, secret_key=key, apply=args.apply, allow_live_keys=args.allow_live_keys)
            for d in drift:
                print(f"{'fixed' if d.fixed else 'drift':6} {d.kind:24} {d.subject}  {d.detail}")
            left = [d for d in drift if not d.fixed]
            print(f"{len(drift)} drift, {len(left)} left" + ("" if args.apply else " (report only; --apply fixes the safe cases)"))
            return 1 if left else 0
        result = provision_admin(
            engine, clerk, args.clerk_user_id, secret_key=key, allow_live_keys=args.allow_live_keys
        )
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    except ClerkError as exc:
        print(f"Clerk failed: {exc}", file=sys.stderr)
        return 1
    print(f"{'created' if result.created else 'promoted'} admin {result.email} ({result.user_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
