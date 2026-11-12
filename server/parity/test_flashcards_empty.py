"""The 502 on a real cache miss, with scripted Mock providers on both apps (S01-18).

Run: `cd server && uv run pytest -m parity -s parity/test_flashcards_empty.py`.
Uses one isolated clone pair and in-process apps; no reference edits or hosted providers.
"""

import json
import os
import subprocess

import psycopg
import pytest
from fastapi.testclient import TestClient

from parity.cases import Case
from parity.compare import Response, compare, format_report
from parity.conftest import RESULTS, RUN
from parity.db_effects import snapshot
from parity.stacks import EXPRESS_JWT_SECRET, MOCK_ENV, REPO, TEST_PUBLIC_KEY, drop_pair, make_pair
from tessera.app import create_app
from tessera.auth.clerk import InMemoryClerk
from tessera.auth.testing import TEST_PARTY
from tessera.embeddings import MockEmbeddingProvider
from tessera.settings import Settings
from tessera.synthesis import MockSynthesisProvider, SynthesisIdentity


class EmptyProvider(MockSynthesisProvider):
    calls = 0

    def complete(self, request):
        self.calls += 1
        return "{}"


@pytest.fixture
def empty_pair(template):
    pair = make_pair(template, "w")
    RUN["clones"] += [pair.a.database, pair.b.database]
    try:
        pair.b._bring_to_head()
        for stack in (pair.a, pair.b):
            stack.open_sessions()
            with psycopg.connect(stack.database_url, autocommit=True) as conn:
                conn.execute('DELETE FROM "flashcard_generation_cache"')
        yield pair
    finally:
        pair.stop()
        drop_pair(pair)


@pytest.mark.parametrize("case", [Case(
    id="flashcards-search-empty-provider", method="POST", path="/api/v1/flashcards/search", writes=True, expect_status=502,
)], ids=lambda c: c.id)
def test_empty_provider_matches_express_and_writes_nothing(case, empty_pair, monkeypatch):
    pair = empty_pair
    for key in ("EMBEDDING_API_KEY", "CLERK_SECRET_KEY", "CLERK_JWT_KEY", "CLERK_ISSUER"):
        monkeypatch.setenv(key, "must-not-be-used")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
    tables = ["flashcards", "flashcard_citations", "flashcard_generation_cache", "evidence_sets", "evidence_set_articles"]
    with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
        before = snapshot(ca, tables), snapshot(cb, tables)
        env = {**os.environ, **MOCK_ENV, "DATABASE_URL": pair.a.database_url, "REDIS_URL": "", "NODE_ENV": "test", "JWT_SECRET": EXPRESS_JWT_SECRET,
               "PARITY_AUTH": pair.a.sessions["student"], "UPLOADS_DIR": str(pair.a.uploads_dir)}
        done = subprocess.run(["npx", "tsx", "../server/parity/ts/flashcards_empty.ts"], cwd=REPO / "backend", env=env,
                              capture_output=True, text=True, timeout=90)
        assert done.returncode == 0, done.stdout + done.stderr
        raw = json.loads(next(line.removeprefix("PARITY_RESPONSE ") for line in done.stdout.splitlines() if line.startswith("PARITY_RESPONSE ")))
        a = Response(raw["status"], raw["headers"], raw["body"].encode())
        pair.b.reset_redis()
        settings = Settings(database_url=pair.b.database_url, redis_url=pair.b.redis_url, test_session_public_key=TEST_PUBLIC_KEY,
                            clerk_authorized_parties=TEST_PARTY, clerk_secret_key="", clerk_jwt_key="", clerk_issuer="",
                            embedding_provider="mock", synthesis_provider="mock", market_provider="mock", _env_file=None)
        app = create_app(settings, clerk=InMemoryClerk())
        assert isinstance(app.state.embedder, MockEmbeddingProvider), "never send this parity request to a hosted embedder"
        provider = EmptyProvider()
        app.state.synthesis = (provider, SynthesisIdentity("mock", "mock"))
        with TestClient(app, raise_server_exceptions=False) as client:
            res = client.post(case.path, json={"q": "said", "count": 5, "answerLength": "full"},
                              headers={"Authorization": pair.b.sessions["student"], "X-Request-Id": f"parity-{case.id}"})
        b = Response(res.status_code, dict(res.headers), res.content)
        diffs = compare(case, a, b)
        for label, response in (("A", a), ("B", b)):
            if response.status != case.expect_status:
                diffs.append(f"expected 502: {label} answered {response.status}")
        if provider.calls != 1:
            diffs.append(f"expected one empty-provider call on B, got {provider.calls}")
        if (snapshot(ca, tables), snapshot(cb, tables)) != before:
            diffs.append("a failed deck changed card, citation, evidence or cache rows")
        report = format_report(case, diffs)
        RESULTS.append({"id": case.id, "status": "FAIL" if diffs else "PASS", "note": f"{len(diffs)} difference(s)", "report": report})
        print(report)
        assert not diffs, report
