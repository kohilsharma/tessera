"""Clean database fingerprint against the real TypeORM seed, without the reference app or corpus.

Generated UUIDs are replaced with natural keys, generated times and bcrypt salts are ignored. Dates from the authored
fixtures and vector/searchVector values stay in the fingerprint. Approved identity differences: .local emails become
Clerk test addresses, and Python's Clerk mappings are checked by test_seed.py. Only migration/identity ledger tables
absent on the other stack are omitted; all application tables, including empty ones, are compared.
"""

import hashlib
import json
import os
import subprocess
from pathlib import Path

from sqlalchemy import create_engine, text

from tessera.auth.clerk import InMemoryClerk
from tessera.seed import seed_all
from tessera.settings import Settings

REPO = Path(__file__).resolve().parents[2]
LEDGERS = {"migrations", "alembic_version", "clerk_pending_deletions", "job_deliveries"}
GENERATED_TIMES = {"createdAt", "updatedAt", "lastUpdatedAt", "startedAt", "completedAt"}


def fingerprint(engine):
    with engine.connect() as conn:
        tables = conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")).scalars().all()
        data = {t: conn.execute(text(f'SELECT row_to_json(t) FROM "{t}" t')).scalars().all() for t in tables if t not in LEDGERS}
    identities = {}
    for row in data["users"]:
        row["email"] = row["email"].replace("@tessera.local", "+clerk_test@example.com")
        identities[row["id"]] = row["email"]
        row.pop("clerkUserId", None)
        result = subprocess.run(["node", "-e", 'process.exit(require("bcryptjs").compareSync("tessera-demo", process.argv[1]) ? 0 : 1)', row["passwordHash"]],
                                cwd=REPO / "backend", capture_output=True)
        assert result.returncode == 0, "Seed password differs"
        row["passwordHash"] = "<verified demo password>"
    for table, key in (("publishers", "domain"), ("stories", "slug"), ("articles", "url"), ("ingestion_connectors", "name"), ("prompt_templates", "version")):
        identities.update({r["id"]: r[key] for r in data[table]})
    for r in data["entities"]:
        identities[r["id"]] = "|".join((r["kind"], r["normalizedName"], r["featureId"] or ""))
    for r in data["intelligence_briefs"]:
        identities[r["id"]] = r["title"] + "|" + identities[r["ownerId"]]
        r["coverImageKey"] = "<verified cover file>"
    for r in data["gkg_annotations"]:
        identities[r["id"]] = "|".join((identities[r["articleId"]], r["kind"], str(r["charOffset"]), r["surfaceName"]))
    for r in data["entity_edges"]:
        a, b = sorted((identities[r["entityAId"]], identities[r["entityBId"]]))
        r["entityAId"], r["entityBId"] = a, b
        identities[r["id"]] = "|".join((a, b, identities[r["articleId"]]))
    assert len(data["entity_resolution_runs"]) == 1
    identities[data["entity_resolution_runs"][0]["id"]] = "<first graph run>"
    normalized = {}
    for table, rows in data.items():
        normalized[table] = sorted(json.dumps({key: identities.get(value, value) if isinstance(value, str) else value
                                              for key, value in row.items() if key not in GENERATED_TIMES}, sort_keys=True) for row in rows)
    return normalized


def test_clean_python_seed_has_the_ts_database_fingerprint(empty_database, migrated_database, tmp_path):
    ts_uploads, py_uploads = tmp_path / "ts", tmp_path / "py"
    mock_env = {name: "" for name in os.environ if name.startswith(("EMBEDDING_", "SYNTHESIS_", "MARKET_", "GEMINI_"))}
    result = subprocess.run(
        [str(REPO / "backend/node_modules/.bin/tsx"), "../server/tests/ts/seed_run.ts"], cwd=REPO / "backend",
        env={**os.environ, **mock_env, "EMBEDDING_PROVIDER": "mock", "SEED_PASSWORD": "tessera-demo", "NODE_ENV": "test",
             "DATABASE_URL": empty_database.set(drivername="postgresql").render_as_string(hide_password=False),
             "REDIS_URL": "", "UPLOADS_DIR": str(ts_uploads)}, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    settings = Settings(database_url=migrated_database.render_as_string(hide_password=False), redis_url="", clerk_secret_key="sk_test_fake",
                        uploads_dir=str(py_uploads), _env_file=None)
    a, b = create_engine(empty_database), create_engine(migrated_database)
    try:
        seed_all(b, InMemoryClerk(), settings)
        ts, py = fingerprint(a), fingerprint(b)
        assert ts.keys() == py.keys()
        assert ts == py, {t: {"ts": ts[t], "py": py[t]} for t in ts if ts[t] != py[t]}
        hashes = lambda root: sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir())
        assert hashes(ts_uploads) == hashes(py_uploads)
        print("Seed fingerprints equal:", {t: len(rows) for t, rows in ts.items()})
        print("SHA-256:", hashlib.sha256(json.dumps(ts, sort_keys=True).encode()).hexdigest())
    finally:
        a.dispose()
        b.dispose()
