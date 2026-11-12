"""One test per case file entry. Run with `cd server && uv run pytest -m parity`."""

import dataclasses
import os
import re

import psycopg
import pytest

from parity.cases import load_all
from tessera.embeddings import MockEmbeddingProvider, to_vector_literal
from parity.compare import Response, walk, compare, format_report
from parity.conftest import RESULTS
from parity.db_effects import effects, snapshot, uploads_effects, uploads_snapshot
from parity.stacks import Pair

CASES = load_all()


def _connect(stack):
    return psycopg.connect(stack.database_url, autocommit=True)


def _resolve_sql(case, conn, user_ids):
    """`{sql:SELECT ...}` in a path or a body string is the first column of the first row, read from clone A (both clones hold
    the same rows); `{user:KIND}` in a body string is that session's user id (the same on both clones)."""
    def value(match):
        row = conn.execute(match[1]).fetchone()
        if row is None:
            raise RuntimeError(f"case {case.id}: {match[1]!r} returned no row")
        return str(row[0])

    def text(raw):
        return re.sub(r"\{user:(\w+)\}", lambda m: user_ids[m[1]], re.sub(r"\{sql:(.+?)\}", value, raw))

    def deep(node):
        if isinstance(node, str):
            return text(node)
        if isinstance(node, dict):
            return {key: deep(item) for key, item in node.items()}
        if isinstance(node, list):
            return [deep(item) for item in node]
        return node

    return dataclasses.replace(case, path=re.sub(r"\{sql:(.+?)\}", value, case.path), body=deep(case.body),
                               raw_body=None if case.raw_body is None else text(case.raw_body))


def _mock_vectors(statement: str) -> str:
    """`{mock_vector:TEXT}` in setup SQL is the Mock's vector for TEXT as a pgvector literal (equal to the TS Mock's, by
    `tests/test_embeddings.py`). It is how a case plants a semantic hit both stacks' Mock query embedding will find."""
    return re.sub(r"\{mock_vector:(.+?)\}", lambda m: to_vector_literal(MockEmbeddingProvider().embed(m[1])), statement)


def _run(case, pair: Pair) -> list[str]:
    pair.a.reset_redis()
    pair.b.reset_redis()
    request_id = f"parity-{case.id}"
    tables = case.tables
    with _connect(pair.a) as ca, _connect(pair.b) as cb:
        for statement in case.setup:
            statement = _mock_vectors(statement)
            ca.execute(statement)
            cb.execute(statement)
        case = _resolve_sql(case, ca, pair.a.user_ids)
        before = (snapshot(ca, tables), snapshot(cb, tables)) if tables else None
        files_before = (uploads_snapshot(pair.a.uploads_dir), uploads_snapshot(pair.b.uploads_dir)) if case.uploads else None
        extras = {"files": case.files, "form": case.form}
        for _ in range(case.repeat - 1):  # earlier hits count against the limiter; only the last is compared
            for stack in (pair.a, pair.b):
                stack.send(case.method, case.path, case.query, case.body, request_id, case.request_headers, case.raw_body, case.session, **extras)
        a = pair.a.send(case.method, case.path, case.query, case.body, request_id, case.request_headers, case.raw_body, case.session, **extras)
        b = pair.b.send(case.method, case.path, case.query, case.body, request_id, case.request_headers, case.raw_body, case.session, **extras)
        if os.environ.get("PARITY_BREAK") == case.id:  # self-test: prove a broken case shows a diff
            b = Response(b.status, b.headers, b.body.replace(b'"ok"', b'"broken"', 1))
        diffs = compare(case, a, b)
        if case.expect_status is not None:
            for label, got in (("A", a), ("B", b)):
                if got.status != case.expect_status:
                    diffs.append(f"expected status {case.expect_status}: {label} answered {got.status}")
        if files_before:
            walked = []
            walk(uploads_effects(files_before[0], uploads_snapshot(pair.a.uploads_dir)),
                 uploads_effects(files_before[1], uploads_snapshot(pair.b.uploads_dir)), "$", walked)
            diffs += [line.replace("body ", "uploads ", 1) for line in walked]
        if tables:
            db_ignores = [i.path.removeprefix("db.") for i in case.ignore if i.path.startswith("db.")]
            tree_a = effects(before[0], snapshot(ca, tables), db_ignores)
            tree_b = effects(before[1], snapshot(cb, tables), db_ignores)
            walked: list[str] = []
            walk(tree_a, tree_b, "$", walked)
            diffs += [line.replace("body ", "db ", 1) for line in walked]
    return diffs


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_case(case, request):
    if case.pending:
        RESULTS.append({"id": case.id, "status": "PENDING", "note": case.pending, "report": ""})
        pytest.skip(f"pending: {case.pending}")
    pair = request.getfixturevalue("fresh_pair" if case.writes else "readonly_pair")
    diffs = _run(case, pair)
    report = format_report(case, diffs)
    print(report)
    RESULTS.append({"id": case.id, "status": "FAIL" if diffs else "PASS", "note": f"{len(diffs)} difference(s)" if diffs else "", "report": report})
    assert not diffs, "\n" + report
