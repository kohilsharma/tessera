"""The clustering pass and a merge cycle on a clone pair (S01-21): the reference's `runClustering` on clone A, the port's `run_clustering`
on clone B, both with Mock embeddings and the Mock namer, over the restored full corpus plus rows planted for every rule of the pass.

Two claims, each decided by a query or the S01-01 fingerprint tool rather than by reading code:

1. The pass makes the same decisions: every Article's Story (by slug), decision and score, every Story's title, span and member set, the
   run's ledger, and every vector the pass wrote. New Stories get random ids on each clone, so they are keyed by slug (it carries the
   medoid's id prefix, and the planted ids are the same on both). Centroids are pgvector's `avg` on both stacks; the largest difference
   is measured and must be within `CENTROID_TOLERANCE` (a stated bound; zero is expected).
2. A merge then an unmerge leaves each clone as it found it, apart from the residual the reference itself leaves; the two stacks must
   leave the same residual. Run: `cd server && uv run pytest -m parity -s parity/test_clustering_pass.py` (needs the template, Docker
   Postgres and `backend/node_modules`).
"""

import json
import math
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine

from parity.conftest import RESULTS, RUN, RUNS_DIR
from parity.stacks import MOCK_ENV, PG_CONTAINER, REPO, SCRIPT, SNAPSHOT_ROOT, drop_pair, make_pair, restore_verify
from tessera.clustering.merge import merge_stories, unmerge_story
from tessera.clustering.run import ClusteringDeps, run_clustering
from tessera.db.engine import to_sqlalchemy_url
from tessera.embeddings import EMBEDDING_DIMENSIONS, MockEmbeddingProvider, to_vector_literal
from tessera.synthesis import MockSynthesisProvider

CENTROID_TOLERANCE = 1e-6
SIMILARITY, REVIEW = 0.85, 0.85 - 0.1
LEDGER = ("status", "errorSummary", "embedded", "considered", "assigned", "heldForReview", "seeded", "unclustered", "storiesCreated")


def uid(n: int) -> str:
    return f"00000000-0000-4000-b000-{n:012d}"


def axis(plane: int, off_axis: float = 0.0) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[plane * 2], vector[plane * 2 + 1] = math.cos(off_axis), math.sin(off_axis)
    return vector


def band(fraction: float) -> float:
    return math.acos(REVIEW + fraction * (SIMILARITY - REVIEW))


def plant(conn: psycopg.Connection, now: datetime) -> dict[str, str]:
    """Rows exercising each rule of the pass, with every defaulted column given explicitly so the two clones hold identical rows.
    Planes 400+ keep the planted vectors orthogonal to each other; the corpus's Mock vectors are hash-random and score about 0 against
    them. Returns {name: id}."""
    ago = lambda hours: now - timedelta(hours=hours)  # noqa: E731
    publishers = [row[0] for row in conn.execute("SELECT id FROM publishers ORDER BY domain LIMIT 6").fetchall()]
    admin = conn.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY \"createdAt\", id LIMIT 1").fetchone()[0]
    epoch = datetime(2026, 11, 1, tzinfo=UTC)
    ids: dict[str, str] = {}
    n = [0]

    def story(name: str, first: datetime, last: datetime) -> str:
        n[0] += 1
        ids[name] = uid(n[0])
        conn.execute(
            'INSERT INTO stories (id, slug, title, summary, category, "firstSeenAt", "lastSeenAt", "lastUpdatedAt", "createdAt") VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s)',
            (ids[name], f"parity-s0121-{name}", f"Parity {name}", "world", first, last, epoch, epoch),
        )
        return ids[name]

    def article(name: str, publisher: str, *, mode="feed_excerpt", story_id=None, status=None, score=None, published=None, vector=None, text=True) -> str:
        n[0] += 1
        ids[name] = uid(100 + n[0])
        published = published or ago(1)
        conn.execute(
            'INSERT INTO articles (id, "publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "createdAt", "storyId", "storyAssignmentStatus", "storyAssignmentScore") '
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (ids[name], publisher, f"Parity {name}", f"https://parity-s0121.example/{name}", f"body of {name}" if text else None, mode, published, epoch,
             story_id, (status or "auto_accepted") if story_id else None, (1 if score is None else score) if story_id else None),
        )
        if vector is not None:
            conn.execute("UPDATE articles SET embedding = %s::vector WHERE id = %s", (to_vector_literal(vector), ids[name]))
        return ids[name]

    p1, p2, p3, p4 = publishers[:4]
    # A live Story with two accepted members: one candidate joins it, one lands in the review band, one needs re-embedding.
    live = story("live", ago(5), ago(2))
    article("live-m1", p1, story_id=live, vector=axis(400), published=ago(5))
    article("live-m2", p2, story_id=live, vector=axis(400, 0.05), published=ago(2))
    article("joiner", p3, vector=axis(400, 0.1))
    article("borderline", p4, vector=axis(400, band(0.5)))
    article("voided", p4, story_id=live, status="pending_review", score=0.8, published=ago(3))  # no vector: the pass voids it, embeds it from its text
    # A refused pairing: the best Story for "refused" is rejected for it, so the next-best Story is offered instead.
    best, second = story("best", ago(6), ago(3)), story("second", ago(6), ago(3))
    article("best-m", p1, story_id=best, vector=axis(401), published=ago(3))
    article("second-m", p2, story_id=second, vector=axis(401, 0.5), published=ago(3))
    article("refused", p3, vector=axis(401, 0.02))
    conn.execute('INSERT INTO rejected_story_assignments ("articleId", "storyId", "rejectedByUserId", "rejectedAt") VALUES (%s, %s, %s, %s)',
                 (ids["refused"], best, admin, epoch))
    # One Publisher repeating itself never seeds a Story; two Publishers saying the same words do, and the Mock names it.
    article("echo-a", p1, vector=axis(402), published=ago(3))
    article("echo-b", p1, vector=axis(402), published=ago(2))
    article("same-words-a", p1, published=ago(4))
    article("same-words-b", p2, published=ago(2))
    for suffix in ("a", "b"):  # the planted rows above give these the same text: "body of ..." differs, so set it equal explicitly
        conn.execute('UPDATE articles SET title = %s, "analysisText" = %s WHERE id = %s', ("Parity same words", "identical body", ids[f"same-words-{suffix}"]))
    # A medoid with a spread of three Publishers.
    for index, (publisher, off) in enumerate(((p1, 0.2), (p2, 0.0), (p3, -0.2))):
        article(f"trio-{index}", publisher, vector=axis(403, off), published=ago(5 - index))
    # The Curated Corpus is closed: a live Article that matches a curated Story exactly stays Unclustered.
    curated = story("curated", ago(2), ago(1))
    article("fixture", p1, mode="manual_fixture", story_id=curated, vector=axis(404), published=ago(1))
    article("curated-match", p2, vector=axis(404))
    # A dormant Story is out of the recency window at any similarity.
    dormant = story("dormant", ago(24 * 20), ago(24 * 20))
    article("dormant-m", p1, story_id=dormant, vector=axis(405), published=ago(24 * 20))
    article("dormant-match", p2, vector=axis(405))
    # The merge pair, out of the window so the pass leaves them alone: survivor, merged Story, a proposal, citations and a refusal.
    long_ago = ago(24 * 30)
    survivor, merged = story("survivor", long_ago, long_ago + timedelta(hours=2)), story("merged", long_ago + timedelta(hours=4), long_ago + timedelta(hours=6))
    article("sv-1", p1, story_id=survivor, vector=axis(406), published=long_ago)
    article("sv-2", p2, story_id=survivor, vector=axis(406), published=long_ago + timedelta(hours=2))
    article("mg-1", p1, story_id=merged, vector=axis(407), published=long_ago + timedelta(hours=4))
    article("mg-2", p2, story_id=merged, vector=axis(407), published=long_ago + timedelta(hours=6))
    article("mg-pending", p3, story_id=merged, status="pending_review", score=0.79, vector=axis(408), published=long_ago + timedelta(hours=7))
    evidence, run, brief = uid(900), uid(901), uid(902)
    conn.execute('INSERT INTO evidence_sets (id, "storyId", "contentHash", "articleCount", "distinctPublisherCount", "createdAt") VALUES (%s, %s, %s, 2, 2, %s)',
                 (evidence, merged, "parity-s0121-evidence", epoch))
    conn.execute(
        'INSERT INTO generation_runs (id, "storyId", "evidenceSetId", lens, "promptVersion", status, provider, model, "startedAt", "completedAt") '
        "VALUES (%s, %s, %s, 'student_context', 'v1', 'completed', 'mock', 'mock', %s, %s)", (run, merged, evidence, epoch, epoch))
    conn.execute(
        'INSERT INTO intelligence_briefs (id, title, category, "ownerId", "storyId", "generationRunId", "createdAt", "updatedAt") VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
        (brief, "Parity brief", "world", admin, merged, run, epoch, epoch))
    conn.execute('INSERT INTO rejected_story_assignments ("articleId", "storyId", "rejectedByUserId", "rejectedAt") VALUES (%s, %s, %s, %s)',
                 (ids["mg-pending"], merged, admin, datetime(2026, 10, 30, 12, 0, 0, 123000, tzinfo=UTC)))
    return ids


def snapshot(conn: psycopg.Connection) -> dict:
    """Everything the pass decides, keyed so that two clones whose new Stories have different ids can be compared."""
    run = conn.execute('SELECT id, ' + ", ".join(f'"{c}"' for c in LEDGER) + ' FROM clustering_runs ORDER BY "startedAt" DESC LIMIT 1').fetchone()
    articles = conn.execute(
        'SELECT a.id::text, s.slug, a."storyAssignmentStatus", a."storyAssignmentScore", md5(a.embedding::text) FROM articles a LEFT JOIN stories s ON s.id = a."storyId" '
        "WHERE a.\"analysisTextMode\" <> 'metadata_only' ORDER BY a.id").fetchall()
    stories = conn.execute(
        'SELECT s.slug, s.title, s.category, s.summary, s."firstSeenAt", s."lastSeenAt", s."clusteringRunId" = %s, s.embedding::text, '
        '(SELECT array_agg(a.id::text ORDER BY a.id) FROM articles a WHERE a."storyId" = s.id) FROM stories s ORDER BY s.slug', (run[0],)).fetchall()
    rejected = conn.execute('SELECT "articleId"::text, "storyId"::text, "rejectedByUserId"::text FROM rejected_story_assignments ORDER BY 1, 2').fetchall()
    return {"run": dict(zip(LEDGER, run[1:])), "articles": articles, "stories": stories, "rejected": rejected, "run_id": run[0]}


def centroid_gap(a: str | None, b: str | None) -> float:
    if a is None or b is None:
        return 0.0 if a is b else math.inf
    return max(abs(x - y) for x, y in zip(json.loads(a), json.loads(b)))


def fingerprint(database: str, out: Path) -> Path:
    restore_verify("fingerprint", database, "-o", str(out))
    return out


def compare(a: Path, b: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(SCRIPT), "compare", str(a), str(b)], capture_output=True, text=True, env={**os.environ, "PG_CONTAINER": PG_CONTAINER})


def ts(*args: str, database_url: str) -> str:
    done = subprocess.run(["npx", "tsx", "../server/parity/ts/clustering_pass.ts", *args], cwd=REPO / "backend", capture_output=True, text=True, timeout=3600,
                          env={**os.environ, **MOCK_ENV, "DATABASE_URL": database_url, "NODE_ENV": "test", "REDIS_URL": ""})
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def tagged(output: str, tag: str) -> str:
    return next(line.split(" ", 1)[1] for line in output.splitlines() if line.startswith(tag + " "))


def test_the_pass_decides_what_the_reference_decides_and_a_merge_cycle_leaves_the_same_residual(template):
    pair = make_pair(template, "cl")
    RUN["clones"] += [pair.a.database, pair.b.database]
    out = RUNS_DIR / f"{RUN['started']}-s01-21-clustering"
    now = datetime.now(UTC).replace(microsecond=0)
    try:
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            ids_a, ids_b = plant(ca, now), plant(cb, now)
            assert ids_a == ids_b
            before = ca.execute("SELECT count(*) FROM articles WHERE \"storyId\" IS NULL AND embedding IS NOT NULL AND \"analysisTextMode\" <> 'metadata_only'").fetchone()[0]
            unembedded = ca.execute("SELECT count(*) FROM articles WHERE embedding IS NULL AND \"analysisTextMode\" IN ('feed_excerpt', 'api_content', 'licensed_full_text')").fetchone()[0]
            stories_before = ca.execute("SELECT count(*) FROM stories").fetchone()[0]

        started = time.time()
        output = ts("pass", database_url=pair.a.database_url)
        ts_seconds = time.time() - started
        run_a = json.loads(tagged(output, "PARITY_RUN"))
        engine = create_engine(to_sqlalchemy_url(pair.b.database_url))
        started = time.time()
        run_b = run_clustering(engine, ClusteringDeps(embedder=MockEmbeddingProvider(), namer=MockSynthesisProvider()))
        py_seconds = time.time() - started

        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            snap_a, snap_b = snapshot(ca), snapshot(cb)
        problems = []
        if snap_a["run"] != snap_b["run"]:
            problems.append(f"run ledgers differ: {snap_a['run']} vs {snap_b['run']}")
        if snap_a["run"]["status"] != "succeeded":
            problems.append(f"the reference pass did not succeed: {run_a}")
        for label, left, right in (("articles", snap_a["articles"], snap_b["articles"]), ("rejected", snap_a["rejected"], snap_b["rejected"])):
            if left != right:
                diffs = [(x, y) for x, y in zip(left, right) if x != y][:5]
                problems.append(f"{label} differ ({len(left)} vs {len(right)} rows): {diffs}")
        gaps = []
        if [s[0] for s in snap_a["stories"]] != [s[0] for s in snap_b["stories"]]:
            problems.append("the two clones hold different Stories: " + str(set(s[0] for s in snap_a["stories"]) ^ set(s[0] for s in snap_b["stories"])))
        else:
            for sa, sb in zip(snap_a["stories"], snap_b["stories"]):
                if sa[:7] + (sa[8],) != sb[:7] + (sb[8],):
                    problems.append(f"story {sa[0]} differs: {sa[:7]} {sa[8]} vs {sb[:7]} {sb[8]}")
                gaps.append(centroid_gap(sa[7], sb[7]))
        worst = max(gaps, default=0.0)
        if worst > CENTROID_TOLERANCE:
            problems.append(f"a centroid differs by {worst}, above the stated tolerance {CENTROID_TOLERANCE}")
        new_stories = [s for s in snap_a["stories"] if s[6]]
        planted_checks = {
            "joiner accepted into live": next(a for a in snap_a["articles"] if a[0] == ids_a["joiner"])[1:3] == ("parity-s0121-live", "auto_accepted"),
            "borderline held for review": next(a for a in snap_a["articles"] if a[0] == ids_a["borderline"])[1:3] == ("parity-s0121-live", "pending_review"),
            "refused pairing offered to the next-best Story": next(a for a in snap_a["articles"] if a[0] == ids_a["refused"])[1] != "parity-s0121-best",
            "one Publisher repeating itself stays Unclustered": all(next(a for a in snap_a["articles"] if a[0] == ids_a[k])[1] is None for k in ("echo-a", "echo-b")),
            "curated match stays Unclustered": next(a for a in snap_a["articles"] if a[0] == ids_a["curated-match"])[1] is None,
            "dormant match stays Unclustered": next(a for a in snap_a["articles"] if a[0] == ids_a["dormant-match"])[1] is None,
            "the Mock names the two-Publisher Story": any(s[1] == "[mock] Parity same words" for s in new_stories),
            "the trio's medoid names its Story": any(s[1] == "[mock] Parity trio-1" for s in new_stories),
        }
        problems += [f"planted rule not exercised: {name}" for name, held in planted_checks.items() if not held]

        # --- merge then unmerge, on both stacks, fingerprinted before and after -----------------------------------------------
        survivor, merged = ids_a["survivor"], ids_a["merged"]
        fps = {label: fingerprint(db, out / f"{label}-before") for label, db in (("A", pair.a.database), ("B", pair.b.database))}
        merge_a = json.loads(tagged(ts("merge", survivor, merged, database_url=pair.a.database_url), "PARITY_MERGE"))
        merge_b = merge_stories(engine, None, survivor, merged)
        merge_b = {k: str(v) if hasattr(v, "hex") else v for k, v in merge_b.items()}
        if merge_a != merge_b:
            problems.append(f"merge results differ: {merge_a} vs {merge_b}")
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            records = [c.execute('SELECT id::text, "evidenceSetIds"::text, "generationRunIds"::text, "briefIds"::text, "articles"::text, "mergedStory"::text, "rejectedAssignments"::text FROM story_merge_records').fetchall() for c in (ca, cb)]
        if [r[1:] for r in records[0]] != [r[1:] for r in records[1]]:
            problems.append(f"merge snapshots differ:\n{records[0]}\n{records[1]}")
        unmerge_a = json.loads(tagged(ts("unmerge", records[0][0][0], database_url=pair.a.database_url), "PARITY_UNMERGE"))
        unmerge_b = unmerge_story(engine, None, records[1][0][0])
        unmerge_b = {k: str(v) if hasattr(v, "hex") else v for k, v in unmerge_b.items()}
        if unmerge_a != unmerge_b:
            problems.append(f"unmerge results differ: {unmerge_a} vs {unmerge_b}")
        engine.dispose()
        after = {label: fingerprint(db, out / f"{label}-after") for label, db in (("A", pair.a.database), ("B", pair.b.database))}
        residual = {label: compare(fps[label], after[label]) for label in ("A", "B")}
        same_residual = {label: residual[label].stdout.replace(f"{label}-", "") for label in ("A", "B")}
        if same_residual["A"] != same_residual["B"]:
            problems.append("the merge cycle leaves a different residual on the two stacks:\n== A\n" + residual["A"].stdout + "\n== B\n" + residual["B"].stdout)

        notes = [
            f"candidates before: {before} Unclustered and embedded, {unembedded} clusterable without a vector, {stories_before} Stories",
            f"reference pass {ts_seconds:.1f}s (process start included), port pass {py_seconds:.1f}s",
            f"run ledger (both): {snap_a['run']}",
            f"new Stories: {len(new_stories)}; Articles compared: {len(snap_a['articles'])}; largest centroid gap over {len(gaps)} Stories: {worst:g} (tolerance {CENTROID_TOLERANCE:g})",
            f"merge: {merge_a}; unmerge: {unmerge_a}",
            "merge then unmerge, fingerprint before vs after (identical on A and B: " + str(same_residual["A"] == same_residual["B"]) + "):",
            residual["A"].stdout[-3000:] or "(no difference)",
        ]
        text = "\n".join(notes)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.txt").write_text(text)
        print(text)
        RESULTS.append({"id": "clustering-pass-and-merge-cycle", "status": "FAIL" if problems else "PASS", "note": notes[2], "report": "\n".join(problems)})
        assert not problems, "\n".join(problems)
    finally:
        drop_pair(pair)
