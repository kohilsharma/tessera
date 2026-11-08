"""Refuse non-development or mismatched effective Clerk keys before a live harness writes."""

import os
from pathlib import Path

from dotenv import dotenv_values


def development_key(repo: Path) -> str:
    keys = [os.environ.get("CLERK_SECRET_KEY", dotenv_values(repo / file).get("CLERK_SECRET_KEY", ""))
            for file in ("server/.env", "web/.env.local")]
    if not all(key and key.startswith("sk_test_") for key in keys):
        raise ValueError("The live harness requires development Clerk keys in both stacks")
    if keys[0] != keys[1]:
        raise ValueError("Both stacks must use the same Clerk development instance")
    return keys[0]


if __name__ == "__main__":
    print(development_key(Path(__file__).resolve().parents[2]))
