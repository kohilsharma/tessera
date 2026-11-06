"""One test per case file entry. Run with `cd server && uv run pytest -m parity`."""

import os

import psycopg
import pytest

from parity.cases import load_all
from parity.compare import Response, walk, compare, format_report
from parity.conftest import RESULTS
from parity.db_effects import effects, snapshot
from parity.stacks import Pair

CASES = load_all()


def _connect(stack):
    return psycopg.connect(stack.database_url, autocommit=True)


def _run(case, pair: Pair) -> list[str]:
    pair.a.reset_redis()
    pair.b.reset_redis()
    request_id = f"parity-{case.id}"
    tables = case.tables
    with _connect(pair.a) as ca, _connect(pair.b) as cb:
        before = (snapshot(ca, tables), snapshot(cb, tables)) if tables else None
        a = pair.a.send(case.method, case.path, case.query, case.body, request_id, case.request_headers, case.raw_body)
        b = pair.b.send(case.method, case.path, case.query, case.body, request_id, case.request_headers, case.raw_body)
        if os.environ.get("PARITY_BREAK") == case.id:  # self-test: prove a broken case shows a diff
            b = Response(b.status, b.headers, b.body.replace(b'"ok"', b'"broken"', 1))
        diffs = compare(case, a, b)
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
