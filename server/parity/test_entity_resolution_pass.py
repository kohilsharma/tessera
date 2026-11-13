"""The entity resolution pass and an Admin's merge decisions on a clone pair (S01-22): the reference's `runEntityResolution` and
`decideMergeProposal` on clone A, the port's on clone B, over the restored full corpus plus rows planted for every rule of the pass.

The claim is that both stacks write the same graph, decided by queries and not by reading code. Entities, aliases, refusals, proposals
and edges are compared as order-independent digests of their natural keys (kind, normalized name, FeatureID; edges as the unordered name
pair plus the Article), not by id. A digest mismatch is localised to 256 buckets and the differing rows are printed.

Two phases, because ids matter for one thing. A pass that promotes a name inserts it under a fresh random uuid on each clone, and the edge
bound breaks ties between equally strong neighbours by uuid, so on a first pass the two clones can keep different edges at the cut without
either stack being wrong. Phase 1 therefore runs the first pass on both clones and asserts Entities, aliases, refusals and proposals
(edges are measured and reported, not asserted). Phase 2 rebuilds clone B as a copy of clone A, so both hold the same Entity and proposal
ids, decides one proposal each way (accept, refuse) and runs a second pass; every table, the edges and the run ledger must then be equal.
Run: `cd server && uv run pytest -m parity -s parity/test_entity_resolution_pass.py` (needs the template, Docker Postgres and
`backend/node_modules`; about an hour, since each of the four passes scans the whole corpus)."""

import json
import os
import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine

from parity.conftest import RESULTS, RUN, RUNS_DIR
from parity.stacks import MOCK_ENV, PG_CONTAINER, REPO, drop_pair, make_pair
from tessera.db.engine import to_sqlalchemy_url
from tessera.graph.merge import decide_merge_proposal
from tessera.graph.resolution import run_entity_resolution
from tessera.settings import Settings

LEDGER = ("status", "errorSummary", "annotationsRead", "articlesRead", "considered", "promoted", "belowFloor", "demoted", "edgesBuilt", "merged", "proposed")
P = "Quorvex "  # a prefix no name in the corpus carries, so the planted rows cannot interact with it

AUTO = (P + "Institute of Technology", P + "Institut of Technology")  # 0.909: above the automatic bar
BAND_X = (P + "Associated Press", P + "Associated")  # 0.760: held for review, then accepted
BAND_Y = (P + "Wire Service Bureau", P + "Wire Service")  # 0.750: held for review, then refused
REFUSED, AGAINST, TYPO = P + "Securities and Exchange Commission", P + "Securities and Exchange", P + "Securities and Exchange Commision"

ROW_TEXT = {
    "entities": """SELECT concat_ws('|', kind, "canonicalName", "normalizedName", coalesce("featureId", '~'), coalesce(ticker, '~')) AS r FROM entities""",
    "aliases": """SELECT concat_ws('|', kind, "normalizedName", "featureKey", "targetNormalizedName") AS r FROM entity_aliases""",
    "refusals": """SELECT concat_ws('|', kind, "featureKey", "normalizedNameA", "normalizedNameB", coalesce("refusedByUserId"::text, '~')) AS r FROM entity_merge_refusals""",
    "proposals": """SELECT concat_ws('|', s.kind, s."normalizedName", coalesce(s."featureId", '~'), m."normalizedName", p.similarity::text, p."survivorArticleCount", p."mergedArticleCount") AS r
                      FROM entity_merge_proposals p JOIN entities s ON s.id = p."survivorEntityId" JOIN entities m ON m.id = p."mergedEntityId\"""",
    "edges": """SELECT concat_ws('>', LEAST(ka, kb), GREATEST(ka, kb), articleid) AS r FROM (
                  SELECT concat_ws('|', a.kind, a."normalizedName", coalesce(a."featureId", '~')) AS ka, concat_ws('|', b.kind, b."normalizedName", coalesce(b."featureId", '~')) AS kb, e."articleId"::text AS articleid
                    FROM entity_edges e JOIN entities a ON a.id = e."entityAId" JOIN entities b ON b.id = e."entityBId") t""",
}


def uid(n: int) -> str:
    return f"00000000-0000-4000-c000-{n:012d}"


def plant(conn: psycopg.Connection, now: datetime) -> None:
    """Annotated Articles for each rule of the pass, with every defaulted column given explicitly so the two clones hold identical rows."""
    epoch = datetime(2026, 11, 1, tzinfo=UTC)
    publisher = uid(1)
    conn.execute("INSERT INTO publishers (id, domain, name) VALUES (%s, 'parity-s0122.example', 'Parity S0122')", (publisher,))
    counter, offset = [100], [0]

    def article(names: list[tuple[str, str, str | None]], label: str) -> None:
        """`names` is (kind, surface name, featureId)."""
        counter[0] += 1
        article_id = uid(counter[0])
        conn.execute(
            'INSERT INTO articles (id, "publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "createdAt") VALUES (%s, %s, %s, %s, NULL, \'metadata_only\', %s, %s)',
            (article_id, publisher, f"Parity {label} {counter[0]}", f"https://parity-s0122.example/{counter[0]}", now - timedelta(hours=1), epoch),
        )
        for kind, name, feature_id in names:
            offset[0] += 1
            detail = json.dumps({"featureId": feature_id, "countryCode": "US", "latitude": 1, "longitude": 2}) if kind == "location" else None
            conn.execute('INSERT INTO gkg_annotations ("articleId", kind, "surfaceName", "charOffset", "locationDetail") VALUES (%s, %s, %s, %s, %s::jsonb)',
                         (article_id, kind, name, offset[0], detail))

    def co(names: list[str], count: int, label: str, kind: str = "person") -> None:
        for _ in range(count):
            article([(kind, name, None) for name in names], label)

    co([P + "Ada", P + "Grace"], 6, "pair")  # promoted, one cited edge
    co([P + "Passing Mention"], 4, "below-floor")
    for spelling in (P + "Jean-Luc", P.lower() + "jean luc", P.upper() + "JEAN-LUC", P + " Jean  Luc", P + "Jean-Luc"):  # five spellings, one name
        article([("person", spelling, None)], "fold")
    co([P + "José Álvarez"], 5, "accent")  # `[:alnum:]` keeps the accent
    for feature in ("FEAT-QA", "FEAT-QB"):  # one name, two places
        for _ in range(5):
            article([("location", P + "Springfield", feature)], f"place-{feature}")
    co([P + "Springfield"], 5, "person-place")  # the same name as a person: a third Entity
    co([P + "Smallville"], 4, "below-floor-place", "location")
    for _ in range(5):
        article([("person", P + "Themed", None), ("theme", "TAX_FNCACT", None)], "theme")
    # Merge pairs: the survivor is the better-attested side (one Article more), each reported beside its own second organization.
    for survivor, merged in (AUTO, BAND_X, BAND_Y):
        co([survivor, P + "Global Newswire"], 6, "survivor", "organization")
        co([merged, P + "Regional Press Club"], 5, "merged", "organization")
    # A refusal that has to be read through the fold: the typo is better attested than the refused name and folds it away.
    co([REFUSED, P + "Bureau Wire"], 5, "refused", "organization")
    co([AGAINST, P + "Wire Bureau"], 5, "against", "organization")
    co([TYPO, P + "Bureau Wire"], 8, "typo", "organization")
    admin = conn.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY \"createdAt\", id LIMIT 1").fetchone()[0]
    conn.execute(
        'INSERT INTO entity_merge_refusals (kind, "featureKey", "normalizedNameA", "normalizedNameB", "refusedByUserId", "refusedAt") VALUES (\'organization\', \'\', LEAST(%s, %s), GREATEST(%s, %s), %s, %s)',
        (REFUSED.lower(), AGAINST.lower(), REFUSED.lower(), AGAINST.lower(), admin, epoch),
    )
    # An Entity nothing cites any more: the pass demotes it.
    conn.execute("INSERT INTO entities (id, kind, \"canonicalName\", \"normalizedName\") VALUES (%s, 'person', %s, %s)", (uid(9), P + "Stale", (P + "Stale").lower()))


def digests(conn: psycopg.Connection) -> dict[str, dict[str, tuple[int, int]]]:
    """Per table, an order-independent digest in 256 buckets: (rows, sum of each row's md5 as a number)."""
    out = {}
    for table, query in ROW_TEXT.items():
        rows = conn.execute(
            f"SELECT left(md5(r), 2) AS b, count(*), sum(('x' || substr(md5(r), 1, 15))::bit(60)::bigint::numeric) FROM ({query}) t GROUP BY 1"
        ).fetchall()
        out[table] = {b: (n, int(s)) for b, n, s in rows}
    return out


def differences(ca: psycopg.Connection, cb: psycopg.Connection, a: dict, b: dict, skip: tuple[str, ...] = ()) -> list[str]:
    problems = []
    for table in ROW_TEXT:
        if a[table] == b[table] or table in skip:
            continue
        buckets = sorted({k for k in a[table] if a[table].get(k) != b[table].get(k)} | {k for k in b[table] if a[table].get(k) != b[table].get(k)})
        rows = {}
        for label, conn in (("A", ca), ("B", cb)):
            rows[label] = {r[0] for r in conn.execute(f"SELECT r FROM ({ROW_TEXT[table]}) t WHERE left(md5(r), 2) = ANY(%s)", (buckets,)).fetchall()}
        only_a, only_b = sorted(rows["A"] - rows["B"])[:5], sorted(rows["B"] - rows["A"])[:5]
        problems.append(f"{table}: {sum(n for n, _ in a[table].values())} vs {sum(n for n, _ in b[table].values())} rows; only in the reference: {only_a}; only in the port: {only_b}")
    return problems


def ts(*args: str, database_url: str) -> str:
    done = subprocess.run(["npx", "tsx", "../server/parity/ts/entity_resolution_pass.ts", *args], cwd=REPO / "backend", capture_output=True, text=True, timeout=7200,
                          env={**os.environ, **MOCK_ENV, "DATABASE_URL": database_url, "NODE_ENV": "test", "REDIS_URL": ""})
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def tagged(output: str, tag: str) -> str:
    return next(line.split(" ", 1)[1] for line in output.splitlines() if line.startswith(tag + " "))


def psql(statement: str) -> None:
    done = subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "tessera", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", statement], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def proposal_id(conn: psycopg.Connection, survivor: str) -> str:
    return str(conn.execute('SELECT p.id FROM entity_merge_proposals p JOIN entities s ON s.id = p."survivorEntityId" WHERE s."normalizedName" = %s', (survivor.lower(),)).fetchone()[0])


def test_the_pass_and_the_decisions_write_the_graph_the_reference_writes(template):
    pair = make_pair(template, "er")
    RUN["clones"] += [pair.a.database, pair.b.database]
    out = RUNS_DIR / f"{RUN['started']}-s01-22-entity-resolution"
    now = datetime.now(UTC).replace(microsecond=0)
    config = Settings(database_url=pair.b.database_url, redis_url="redis://127.0.0.1:6379/0", _env_file=None)
    engine = create_engine(to_sqlalchemy_url(pair.b.database_url))
    problems: list[str] = []
    notes: list[str] = []
    try:
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            plant(ca, now)
            plant(cb, now)
            for names, floor, label in ((AUTO, 0.9, "auto"), (BAND_X, 0.6, "band-x"), (BAND_Y, 0.6, "band-y")):
                score = ca.execute("SELECT similarity(%s, %s)", (names[0].lower(), names[1].lower())).fetchone()[0]
                assert score >= floor and (label == "auto" or score < 0.9), (label, score)
            before = ca.execute("SELECT (SELECT count(*) FROM entities), (SELECT count(*) FROM entity_aliases), (SELECT count(*) FROM entity_merge_proposals), (SELECT count(*) FROM entity_edges)").fetchone()
            notes.append(f"before: {before[0]} Entities, {before[1]} aliases, {before[2]} proposals, {before[3]} edges")

        def run_both(label: str) -> None:
            exact = label != "pass 1"
            started = time.time()
            output = ts("pass", database_url=pair.a.database_url)
            ts_seconds = time.time() - started
            run_a = json.loads(tagged(output, "PARITY_RUN"))
            started = time.time()
            run_b = run_entity_resolution(engine, config)
            py_seconds = time.time() - started
            ledger_a, ledger_b = {k: run_a[k] for k in LEDGER}, {k: run_b[k] for k in LEDGER}
            if not exact:  # phase 1: the edge count depends on uuid tie-breaks between new Entities, so it is reported, not asserted
                ledger_a.pop("edgesBuilt"), ledger_b.pop("edgesBuilt")
            if ledger_a != ledger_b:
                problems.append(f"{label}: run ledgers differ: {ledger_a} vs {ledger_b}")
            if ledger_a["status"] != "succeeded":
                problems.append(f"{label}: the reference pass did not succeed: {run_a}")
            notes.append(f"{label}: reference {ts_seconds:.1f}s (process start included), port {py_seconds:.1f}s; edgesBuilt {run_a['edgesBuilt']} vs {run_b['edgesBuilt']}; ledger {ledger_a}")

        def compare(label: str, edges: bool = True) -> None:
            with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
                a, b = digests(ca), digests(cb)
                found = differences(ca, cb, a, b, skip=() if edges else ("edges",))
                counts = {t: sum(n for n, _ in a[t].values()) for t in ROW_TEXT}
            problems.extend(f"{label}: {p}" for p in found)
            notes.append(f"{label}: {'EQUAL' if not found else 'DIFFERENT'} {counts}")

        run_both("pass 1")
        compare("pass 1", edges=False)

        with psycopg.connect(pair.a.database_url, autocommit=True) as ca, psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            planted = "SELECT count(*) FROM entity_merge_proposals p JOIN entities s ON s.id = p.\"survivorEntityId\" JOIN entities m ON m.id = p.\"mergedEntityId\" WHERE s.\"normalizedName\" LIKE %s AND m.\"normalizedName\" LIKE %s"
            checks = {
                "auto merge folded the typo": cb.execute("SELECT count(*) FROM entity_aliases WHERE \"normalizedName\" = %s", (AUTO[1].lower(),)).fetchone()[0] == 1,
                "the refused name folded into the typo": cb.execute("SELECT count(*) FROM entity_aliases WHERE \"normalizedName\" = %s AND \"targetNormalizedName\" = %s", (REFUSED.lower(), TYPO.lower())).fetchone()[0] == 1,
                # A real Entity named like the planted one may pair with it legitimately, so only a pair of two planted names counts.
                "the refusal kept the chain pair out of the queue": cb.execute(planted, (P.lower() + "securities%", P.lower() + "securities%")).fetchone()[0] == 0,
                "both band pairs are held": all(cb.execute('SELECT count(*) FROM entity_merge_proposals p JOIN entities s ON s.id = p."survivorEntityId" WHERE s."normalizedName" = %s', (x[0].lower(),)).fetchone()[0] == 1 for x in (BAND_X, BAND_Y)),
                "the stale Entity was demoted": cb.execute("SELECT count(*) FROM entities WHERE id = %s", (uid(9),)).fetchone()[0] == 0,
                "the Theme was not promoted": cb.execute("SELECT count(*) FROM entities WHERE \"normalizedName\" = %s", ((P + "Themed").lower(),)).fetchone()[0] == 1
                and cb.execute("SELECT count(*) FROM entities WHERE \"normalizedName\" = 'tax fncact'").fetchone()[0] == 0,
            }
            problems += [f"planted rule not exercised: {name}" for name, held in checks.items() if not held]

        # Phase 2: B becomes a copy of A, so every Entity and proposal id is shared and the uuid tie-break cannot differ.
        engine.dispose()
        psql(f'DROP DATABASE IF EXISTS "{pair.b.database}" WITH (FORCE)')
        psql(f'CREATE DATABASE "{pair.b.database}" TEMPLATE "{pair.a.database}"')
        engine = create_engine(to_sqlalchemy_url(pair.b.database_url))
        with psycopg.connect(pair.a.database_url, autocommit=True) as ca:
            admin = str(ca.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY \"createdAt\", id LIMIT 1").fetchone()[0])
            ids = {"accept": proposal_id(ca, BAND_X[0]), "refuse": proposal_id(ca, BAND_Y[0])}
        compare("phase 2 start (B copied from A)")
        for decision, proposal in ids.items():
            decided_a = json.loads(tagged(ts("decide", proposal, decision, admin, database_url=pair.a.database_url), "PARITY_DECISION"))
            decided_b = decide_merge_proposal(engine, proposal, decision, uuid.UUID(admin))
            decided_b = {k: str(v) for k, v in decided_b.items()}
            if decided_a != decided_b:
                problems.append(f"{decision}: decisions differ: {decided_a} vs {decided_b}")
        compare("after the decisions")
        run_both("pass 2")
        compare("pass 2")
        with psycopg.connect(pair.b.database_url, autocommit=True) as cb:
            held = {
                "the refused pair stays refused": cb.execute('SELECT count(*) FROM entity_merge_proposals p JOIN entities s ON s.id = p."survivorEntityId" WHERE s."normalizedName" = %s', (BAND_Y[0].lower(),)).fetchone()[0] == 0,
                "the accepted merge stays merged": cb.execute('SELECT count(*) FROM entities WHERE "normalizedName" = %s', (BAND_X[1].lower(),)).fetchone()[0] == 0
                and cb.execute('SELECT count(*) FROM entities WHERE "normalizedName" = %s', (BAND_X[0].lower(),)).fetchone()[0] == 1,
            }
            problems += [f"after the second pass: {name} did not hold" for name, ok in held.items() if not ok]

        text = "\n".join(notes)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.txt").write_text(text)
        print(text)
        RESULTS.append({"id": "entity-resolution-pass-and-decisions", "status": "FAIL" if problems else "PASS", "note": notes[1], "report": "\n".join(problems)})
        assert not problems, "\n".join(problems)
    finally:
        engine.dispose()
        if not problems:  # a failed hour-long run keeps its clones for diagnosis; drop them by name afterwards
            drop_pair(pair)
