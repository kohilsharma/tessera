"""Restored cover images load unchanged (S01-17, #136).

For every Brief in the restored data that names a `coverImageKey`, the owner fetches it through FastAPI over a clone whose
uploads directory is the restore's copy, and the SHA-256 of what comes back must equal the template's file. Files no Brief
names are counted, not failed: the founder's directory holds covers that were replaced and never cleaned up by hand.
Run: `cd server && uv run pytest -m parity parity/test_brief_covers.py -s`.
"""

import hashlib

import psycopg
import pytest
import redis
from alembic import command
from fastapi.testclient import TestClient

from parity.stacks import FASTAPI_REDIS_DB, PG_URL_BASE, REDIS_BASE, SNAPSHOT_ROOT, TEST_PRIVATE_KEY, TEST_PUBLIC_KEY, restore_verify
from tessera.app import create_app
from tessera.auth.clerk import InMemoryClerk
from tessera.auth.testing import TEST_PARTY, sign_session
from tessera.db.adopt import adopt
from tessera.db.engine import alembic_config, to_sqlalchemy_url
from tessera.settings import Settings

CLONE = "tessera_parity_covers"


@pytest.fixture
def clone(template):
    restore_verify("clone", template, CLONE)
    try:
        url = f"{PG_URL_BASE}/{CLONE}"
        with psycopg.connect(url, autocommit=True) as conn:
            if not conn.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()[0]:
                adopt(to_sqlalchemy_url(url))
            command.upgrade(alembic_config(to_sqlalchemy_url(url)), "head")
            conn.execute("""UPDATE users SET "clerkUserId" = 'cover_' || id::text""")
        yield url
    finally:
        restore_verify("drop", CLONE)


def test_every_restored_cover_is_served_to_its_owner_byte_for_byte(clone, template):
    original = SNAPSHOT_ROOT / "restores" / template / "uploads"
    uploads = SNAPSHOT_ROOT / "restores" / CLONE / "uploads"
    redis_url = f"{REDIS_BASE}/{FASTAPI_REDIS_DB}"
    redis.from_url(redis_url).flushdb()
    app = create_app(Settings(database_url=clone, redis_url=redis_url, test_session_public_key=TEST_PUBLIC_KEY, clerk_authorized_parties=TEST_PARTY,
                              uploads_dir=str(uploads), _env_file=None), clerk=InMemoryClerk())
    with psycopg.connect(clone, autocommit=True) as conn:
        briefs = conn.execute("""SELECT id, "ownerId", "coverImageKey", 'cover_' || "ownerId"::text FROM intelligence_briefs WHERE "coverImageKey" IS NOT NULL ORDER BY id""").fetchall()
    assert briefs, "the restored data should hold at least one Brief with a cover"

    with TestClient(app, raise_server_exceptions=False) as client:
        for brief_id, _owner, key, subject in briefs:
            res = client.get(f"/api/v1/briefs/{brief_id}/cover-image", headers={"Authorization": f"Bearer {sign_session(TEST_PRIVATE_KEY, subject, ttl=3600)}"})
            assert res.status_code == 200, (key, res.text)
            assert hashlib.sha256(res.content).hexdigest() == hashlib.sha256((original / key).read_bytes()).hexdigest(), key

    named = {key for _, _, key, _ in briefs}
    orphans = sorted(p.name for p in original.iterdir() if p.name not in named)
    print(f"\n{len(briefs)} cover(s) served unchanged; {len(orphans)} of {len(named) + len(orphans)} files in uploads/ are named by no Brief")
