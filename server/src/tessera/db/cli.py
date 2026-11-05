import argparse
import sys

from tessera.db.adopt import adopt
from tessera.db.engine import database_url
from tessera.db.guards import Refused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tessera-db")
    parser.add_argument("command", choices=["adopt"], help="stamp a TypeORM-built database at the baseline")
    parser.parse_args(argv)
    try:
        adopt(database_url())
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    print("adopted: stamped revision 0001, no application DDL run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
