"""`uv run tessera <command>`."""

import argparse
import sys

from sqlalchemy import create_engine

from tessera.app import build_identity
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
    args = parser.parse_args(argv)

    try:
        settings = Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
        _, clerk = build_identity(settings)
        engine = create_engine(url)
        result = provision_admin(
            engine, clerk, args.clerk_user_id, secret_key=settings.clerk_secret_key, allow_live_keys=args.allow_live_keys
        )
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    print(f"{'created' if result.created else 'promoted'} admin {result.email} ({result.user_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
