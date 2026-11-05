"""Fixtures and the run summary for `uv run pytest -m parity`."""

import os
import subprocess
import time
from pathlib import Path

import pytest

from parity.stacks import REPO, Pair, drop_pair, find_template, fingerprint_matches_template, make_pair

RUNS_DIR = REPO / "docs" / "verification" / "stage-01" / "parity-runs"
RESULTS: list[dict] = []
RUN = {"started": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), "template": None, "clones": [], "fingerprint": []}


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(str(item.fspath)).parent.name == "parity":
            item.add_marker(pytest.mark.parity)


@pytest.fixture(scope="session")
def template() -> str:
    RUN["template"] = find_template()
    return RUN["template"]


@pytest.fixture(scope="session")
def readonly_pair(template) -> Pair:
    """One pair for every read-only case; checked against the template when the group ends."""
    pair = make_pair(template, "ro")
    RUN["clones"] += [pair.a.database, pair.b.database]
    try:
        pair.start()
        yield pair
        if os.environ.get("PARITY_FINGERPRINT") == "1":
            pair.stop()  # the fingerprint tool refuses databases with other sessions
            out = RUNS_DIR / f"{RUN['started']}-fingerprint"
            RUN["fingerprint"] = fingerprint_matches_template(pair, template, out) or ["both clones equal the template"]
    finally:
        pair.stop()
        drop_pair(pair)


@pytest.fixture
def fresh_pair(template) -> Pair:
    """A new pair for one write case."""
    pair = make_pair(template, "w")
    RUN["clones"] += [pair.a.database, pair.b.database]
    try:
        yield pair.start()
    finally:
        pair.stop()
        drop_pair(pair)


def _head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()


def pytest_sessionfinish(session, exitstatus):
    if not RESULTS:
        return
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    label = os.environ.get("PARITY_LABEL", "run")
    path = RUNS_DIR / f"{RUN['started']}-{label}.md"
    counts = {s: sum(1 for r in RESULTS if r["status"] == s) for s in ("PASS", "FAIL", "PENDING")}
    lines = [
        f"# Parity run {RUN['started']} ({label})",
        "",
        f"- git HEAD: `{_head()}`; template: `{RUN['template']}`; clones: {', '.join(f'`{c}`' for c in RUN['clones'])}",
        "- A = Express, B = FastAPI, Mock providers, separate Redis logical databases, no Node worker.",
        f"- Result: {counts['PASS']} passed, {counts['FAIL']} failed, {counts['PENDING']} pending.",
    ]
    if RUN["fingerprint"]:
        lines += ["- Fingerprint check (S01-01 tool) of the read-only clones against the template:", *[f"  - {l}" for l in RUN["fingerprint"]]]
    lines += ["", "| Case | Status | Note |", "|---|---|---|"]
    lines += [f"| `{r['id']}` | {r['status']} | {r['note']} |" for r in RESULTS]
    for r in RESULTS:
        if r["status"] == "FAIL":
            lines += ["", f"## {r['id']}", "", "```", r["report"], "```"]
    path.write_text("\n".join(lines) + "\n")
    print(f"\nparity summary: {path}")
