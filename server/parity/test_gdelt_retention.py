"""The GDELT retention prune on a clone pair (S01-20): the reference's `pruneExpiredGdeltArticles` on clone A, the port's
`prune_expired_gdelt_articles` on clone B, and the S01-01 fingerprint tool deciding whether the two databases are equal after.

A unit test cannot say what a DELETE with CASCADE does to the whole corpus, so this is the proof for "removes the same rows as the
reference". No server runs and clone B is not adopted: the prune is plain SQL, and adopting would add `alembic_version` and
`clerkUserId`, which the fingerprint would then report as the difference. Run:
`cd server && uv run pytest -m parity -s parity/test_gdelt_retention.py` (needs the template, Docker Postgres and `backend/node_modules`).
"""

import os
import subprocess
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy import create_engine

from parity.conftest import RESULTS, RUN, RUNS_DIR
from parity.stacks import PG_CONTAINER, REPO, SCRIPT, SNAPSHOT_ROOT, drop_pair, make_pair, restore_verify
from tessera.db.engine import to_sqlalchemy_url
from tessera.ingestion.retention import GDELT_RETENTION_DAYS, prune_expired_gdelt_articles

ELIGIBLE = """
    "createdAt" < %(cutoff)s AND "analysisTextMode" = 'metadata_only'
    AND ("discoveredByConnectorId" IS NULL OR "discoveredByConnectorId" IN (SELECT id FROM ingestion_connectors WHERE kind IN ('gdelt_gkg', 'gdelt_doc')))
    AND "storyId" IS NULL AND NOT EXISTS (SELECT 1 FROM evidence_set_articles e WHERE e."articleId" = articles.id)"""


def uid(n: int) -> str:
    return f"00000000-0000-4000-a000-{n:012d}"


def plant(conn: psycopg.Connection, cutoff: datetime) -> dict[str, str]:
    """Rows that exercise every rule of the DELETE, with every column a default would fill given explicitly, so the two clones
    hold identical rows however far apart in time they were planted. Returns {name: id}."""
    expired, inside = cutoff - timedelta(hours=1), cutoff + timedelta(hours=1)
    publisher = conn.execute("SELECT id FROM publishers ORDER BY domain LIMIT 1").fetchone()[0]
    story = conn.execute("SELECT id FROM stories ORDER BY id LIMIT 1").fetchone()[0]
    epoch = datetime(2026, 11, 1, tzinfo=UTC)
    for n, kind in ((1, "gdelt_gkg"), (2, "gdelt_doc"), (3, "rss"), (4, "gdelt_gkg")):
        conn.execute(
            'INSERT INTO ingestion_connectors (id, name, kind, endpoint, enabled, "feedProvidesFullText", "createdAt") VALUES (%s, %s, %s, %s, true, %s, %s)',
            (uid(n), f"parity-s0120-{n}", kind, f"https://parity-s0120.example/{n}", False if kind == "rss" else None, epoch),
        )
    rows = {  # name: (connector, createdAt, mode, extra columns)
        "gkg_expired": (1, expired, "metadata_only", {}),
        "doc_expired": (2, expired, "metadata_only", {}),
        "orphan_expired": (4, expired, "metadata_only", {}),
        "gkg_fresh": (1, inside, "metadata_only", {}),
        "rss_metadata_only": (3, expired, "metadata_only", {}),
        "gkg_enriched": (1, expired, "feed_excerpt", {}),
        "fixture": (None, expired, "manual_fixture", {}),
        "story_member": (1, expired, "metadata_only", {"storyId": story, "storyAssignmentStatus": "auto_accepted"}),
        "pending_review": (1, expired, "metadata_only", {"storyId": story, "storyAssignmentStatus": "pending_review", "storyAssignmentScore": 0.5}),
        "cited": (1, expired, "metadata_only", {}),
        "old_report_fresh_row": (1, inside, "metadata_only", {"publishedAt": datetime(2025, 10, 1, tzinfo=UTC)}),
    }
    ids = {}
    for offset, (name, (connector, created, mode, extra)) in enumerate(rows.items(), start=100):
        ids[name] = uid(offset)
        columns = {"id": ids[name], "publisherId": publisher, "discoveredByConnectorId": None if connector is None else uid(connector),
                   "title": f"parity {name}", "url": f"https://parity-s0120.example/{name}", "analysisText": None if mode == "metadata_only" else "excerpt",
                   "analysisTextMode": mode, "publishedAt": created, "createdAt": created, **extra}
        conn.execute(f"INSERT INTO articles ({', '.join(f'\"{c}\"' for c in columns)}) VALUES ({', '.join(['%s'] * len(columns))})", list(columns.values()))
    conn.execute('INSERT INTO gkg_annotations ("articleId", kind, "surfaceName", "charOffset") VALUES (%s, \'person\', \'Parity Person\', 1)', (ids["gkg_expired"],))
    conn.execute(
        'INSERT INTO evidence_sets (id, "storyId", "contentHash", "articleCount", "distinctPublisherCount", "createdAt") VALUES (%s, %s, %s, 1, 1, %s)',
        (uid(200), story, "parity-s0120-evidence", epoch),
    )
    conn.execute(
        'INSERT INTO evidence_set_articles ("evidenceSetId", "articleId", "evidenceId", "articleContentHash", "sourceRank", "selectionReason", "includedExcerptSnapshot", '
        '"titleSnapshot", "urlSnapshot", "publishedAtSnapshot", "analysisTextModeSnapshot", "publisherIdSnapshot", "publisherNameSnapshot", "publisherDomainSnapshot") '
        "VALUES (%s, %s, 'A1', 'parity-s0120-hash', 1, 'centroid_rank', 'cited', 'Cited', 'https://parity-s0120.example/cited', %s, 'metadata_only', %s, 'Parity', 'parity.example')",
        (uid(200), ids["cited"], epoch, publisher),
    )
    conn.execute("DELETE FROM ingestion_connectors WHERE id = %s", (uid(4),))  # leaves `orphan_expired` with no connector (ON DELETE SET NULL)
    return ids


def cascade_report(conn: psycopg.Connection, cutoff: datetime) -> list[str]:
    """Every table that cascades from `articles`, and how many of its rows belong to an Article the prune will take: the measured
    answer to "what else goes with them"."""
    lines = []
    for table, column in conn.execute(
        """SELECT conrelid::regclass::text, a.attname FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
            WHERE c.confrelid = 'articles'::regclass AND c.contype = 'f' AND c.confdeltype = 'c' ORDER BY 1"""
    ).fetchall():
        total, doomed = conn.execute(
            f'SELECT count(*), count(*) FILTER (WHERE "{column}" IN (SELECT id FROM articles WHERE {ELIGIBLE})) FROM "{table}"', {"cutoff": cutoff}
        ).fetchone()
        lines.append(f"{table}.{column}: {doomed} of {total} rows go with the pruned Articles")
    return lines


def fingerprint(database: str, out):
    restore_verify("fingerprint", database, "-o", str(out))
    return out


def compare(a, b) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(SCRIPT), "compare", str(a), str(b)], capture_output=True, text=True, env={**os.environ, "PG_CONTAINER": PG_CONTAINER})


def test_the_prune_removes_the_same_rows_as_the_reference_and_leaves_equal_databases(template):
    pair = make_pair(template, "ret")
    RUN["clones"] += [pair.a.database, pair.b.database]
    out = RUNS_DIR / f"{RUN['started']}-s01-20-retention"
    try:
        cutoff = datetime.now(UTC) - timedelta(days=GDELT_RETENTION_DAYS)
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            ids_a, ids_b = plant(ca, cutoff), plant(cb, cutoff)
            assert ids_a == ids_b
            eligible = ca.execute(f"SELECT count(*) FROM articles WHERE {ELIGIBLE}", {"cutoff": cutoff}).fetchone()[0]
            before = ca.execute("SELECT count(*) FROM articles").fetchone()[0]
            report = cascade_report(ca, cutoff)
        assert eligible >= 3, "the planted rows alone make three victims"

        done = subprocess.run(["npx", "tsx", "../server/parity/ts/gdelt_retention.ts"], cwd=REPO / "backend", capture_output=True, text=True, timeout=1800,
                              env={**os.environ, "DATABASE_URL": pair.a.database_url, "NODE_ENV": "test", "REDIS_URL": ""})
        assert done.returncode == 0, done.stdout + done.stderr
        pruned_a = int(next(line.split()[1] for line in done.stdout.splitlines() if line.startswith("PARITY_PRUNED ")))
        engine = create_engine(to_sqlalchemy_url(pair.b.database_url))
        pruned_b = prune_expired_gdelt_articles(engine)
        engine.dispose()

        victims = {"gkg_expired", "doc_expired", "orphan_expired"}
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            for label, conn in (("A", ca), ("B", cb)):
                held = {name for name, id_ in ids_a.items() if conn.execute("SELECT 1 FROM articles WHERE id = %s", (id_,)).fetchone()}
                assert held == set(ids_a) - victims, f"{label} kept {sorted(held)}"
                assert conn.execute('SELECT count(*) FROM gkg_annotations WHERE "articleId" = %s', (ids_a["gkg_expired"],)).fetchone()[0] == 0
                assert conn.execute("SELECT count(*) FROM articles").fetchone()[0] == before - eligible
        fp_a, fp_b = fingerprint(pair.a.database, out / "A"), fingerprint(pair.b.database, out / "B")
        same = compare(fp_a, fp_b)
        template_fp = SNAPSHOT_ROOT / "restores" / template / "fingerprint"
        moved = compare(template_fp, fp_a)  # not a trivial pass: the prune must have changed the database
        notes = [f"eligible before: {eligible}; reference pruned {pruned_a}; port pruned {pruned_b}; articles {before} -> {before - eligible}", *report]
        problems = []
        if not (pruned_a == pruned_b == eligible):
            problems.append(f"counts differ: reference {pruned_a}, port {pruned_b}, predicate {eligible}")
        if same.returncode != 0:
            problems.append("the clones differ after the prunes:\n" + same.stdout)
        if moved.returncode == 0:
            problems.append("the prune changed nothing: clone A still equals the template")
        text = "\n".join([*notes, "", "== A vs B", same.stdout, "== template vs A (must differ)", moved.stdout[-3000:]])
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.txt").write_text(text)
        print(text)
        RESULTS.append({"id": "gdelt-retention-prune", "status": "FAIL" if problems else "PASS", "note": notes[0], "report": "\n".join(problems)})
        assert not problems, "\n".join(problems)
    finally:
        drop_pair(pair)
