import argparse
import sys

from tessera.db.adopt import BASELINE_REVISION, adopt
from tessera.db.engine import database_url
from tessera.db.guards import Refused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tessera-db")
    parser.add_argument("command", choices=["adopt"], help="stamp a TypeORM-built database at the baseline")
    parser.parse_args(argv)
    try:
        adopt(database_url())
    except (Refused, RuntimeError) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    print(f"adopted: stamped revision {BASELINE_REVISION}, no application DDL run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
