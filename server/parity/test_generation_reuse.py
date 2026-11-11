"""Reuse of historical runs on a restored clone (S01-15, #134): a request for an unchanged Story returns its existing run.

Every completed run in the founder's data was written by a real provider, so the Mock cannot reach them. This asks as the
identity each one recorded, with a provider that fails the test if it is ever called, so no key is needed and nothing is paid.
It exercises the reuse key whole (evidence hash, Lens, prompt version, provider origin, model) against real bytes, which is
what S01-14's hashes were for. Run: `cd server && uv run pytest -m parity parity/test_generation_reuse.py`.
"""

import psycopg
import pytest
import redis
from alembic import command
from fastapi.testclient import TestClient

from parity.stacks import FASTAPI_REDIS_DB, PG_URL_BASE, REDIS_BASE, TEST_PRIVATE_KEY, TEST_PUBLIC_KEY, restore_verify
from tessera.app import create_app
from tessera.auth.clerk import InMemoryClerk
from tessera.auth.testing import TEST_PARTY, sign_session
from tessera.db.adopt import adopt
from tessera.db.engine import alembic_config, to_sqlalchemy_url
from tessera.settings import Settings
from tessera.synthesis import SynthesisIdentity

CLONE = "tessera_parity_reuse"


class MustNotBeCalled:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, request):
        self.calls += 1
        raise AssertionError("the provider was called: the existing run should have been reused")


@pytest.fixture
def clone(template):
    restore_verify("clone", template, CLONE)
    try:
        url = f"{PG_URL_BASE}/{CLONE}"
        with psycopg.connect(url, autocommit=True) as conn:
            if not conn.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()[0]:
                adopt(to_sqlalchemy_url(url))
            command.upgrade(alembic_config(to_sqlalchemy_url(url)), "head")
            conn.execute("""UPDATE users SET "clerkUserId" = 'reuse_admin' WHERE id = (SELECT id FROM users WHERE role = 'admin' AND active ORDER BY "createdAt", id LIMIT 1)""")
        yield url
    finally:
        restore_verify("drop", CLONE)


def test_every_unchanged_historical_run_is_returned_to_a_request_for_its_story(clone):
    redis_url = f"{REDIS_BASE}/{FASTAPI_REDIS_DB}"
    redis.from_url(redis_url).flushdb()
    settings = Settings(database_url=clone, redis_url=redis_url, test_session_public_key=TEST_PUBLIC_KEY, clerk_authorized_parties=TEST_PARTY,
                        generation_rate_limit_max=1000, _env_file=None)
    app = create_app(settings, clerk=InMemoryClerk())
    headers = {"Authorization": f"Bearer {sign_session(TEST_PRIVATE_KEY, 'reuse_admin', ttl=3600)}"}
    with psycopg.connect(clone, autocommit=True) as conn:
        runs = conn.execute("""SELECT r.id, r."storyId", r.lens, r.provider, r.model FROM generation_runs r WHERE r.status = 'completed' ORDER BY r."completedAt", r.id""").fetchall()
    assert len(runs) == 9, "the restored data should hold the 9 completed runs this test was written against"

    reused, changed = [], []
    with TestClient(app, raise_server_exceptions=False) as client:
        for run_id, story_id, lens, provider, model in runs:
            spy = MustNotBeCalled()
            app.state.synthesis = (spy, SynthesisIdentity(provider, model))
            res = client.post(f"/api/v1/stories/{story_id}/analysis", json={"lens": lens}, headers=headers)
            assert res.status_code == 200, res.text
            body = res.json()
            if body["id"] == str(run_id):
                assert body["reused"] is True and spy.calls == 0 and body["status"] == "completed"
                reused.append(str(run_id))
            else:
                changed.append(str(run_id))  # the Story's evidence moved since the run: a new run is the right answer
                assert body["reused"] is False
    with psycopg.connect(clone, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM generation_runs WHERE status = 'completed'").fetchone()[0] == 9
    # Recorded with the PR: 8 of 9 are reused byte for byte. The ninth (a deepseek student_context run on one Story) no longer
    # selects the evidence it was frozen over, which the reference's reuse SQL would answer the same way.
    assert len(reused) == 8 and len(changed) == 1
