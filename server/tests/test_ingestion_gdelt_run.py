"""`run_connector` over a GKG window and the DOC API (S01-20, #139). The expected rows are the reference's, but for the run after a
long gap (#270): `tests/ts/gdelt_runs.ts` ran the same steps through the TypeScript `runConnector` and recorded what it left behind. Windows and result sets are committed
captures served from memory, so nothing here touches the network."""

import json
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest

from tessera.ingestion import fetch
from tessera.lib.encoding import iso_ms
from tessera.ingestion.run_connector import RunConnectorDeps, run_connector
from tests.test_ingestion_run import World, world  # noqa: F401  (the Postgres fixture and its helpers)

FIXTURES = Path(__file__).parent / "fixtures"
GKG_ENDPOINT = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"
DOC_ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc?query=semiconductor&timespan=1d"


def read(name: str) -> str:
    return (FIXTURES / "ingestion" / name).read_text(encoding="utf-8")


def window_bytes(kind: str) -> bytes:
    if kind == "notzip":
        return b"<html>Service unavailable</html>"
    if kind == "refused":
        raise RuntimeError("connect ECONNREFUSED 127.0.0.1:80")
    csv = {"ok": read("gkg/20260830190000.gkg.csv"), "malformed": read("gkg/20260830190000-malformed.gkg.csv"),
           "html": "<html><body>Service unavailable</body></html>"}[kind]
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("w.gkg.csv", csv)
    return buffer.getvalue()


def gkg_deps(current: str, windows: dict[str, str]) -> RunConnectorDeps:
    def fetch_bytes(url: str) -> bytes:
        stamp = url.rsplit("/", 1)[1].split(".")[0]
        if stamp not in windows:
            raise AssertionError(f"the run asked for a window the step did not offer: {stamp}")
        return window_bytes(windows[stamp])

    return RunConnectorDeps(
        fetch_text=lambda _url: f"1 a http://data.gdeltproject.org/gdeltv2/{current}.export.CSV.zip\n2 b http://data.gdeltproject.org/gdeltv2/{current}.gkg.csv.zip\n",
        fetch_bytes=fetch_bytes,
        fetch_doc=lambda _url: pytest.fail("a GKG run must not call the DOC API"),
    )


def doc_deps(body: str) -> RunConnectorDeps:
    return RunConnectorDeps(fetch_text=lambda _url: pytest.fail("a DOC run must not fetch a feed"), fetch_doc=lambda _url: body)


def iso(value) -> str | None:
    return None if value is None else iso_ms(value)


def test_the_same_windows_and_result_sets_leave_the_same_rows_as_the_reference(world):  # noqa: F811
    """Articles, Publishers, annotations (the jsonb as text, so `12` against `12.0` and SQL NULL against JSON `null` both show),
    runs and enrichments. Ids and the run's own clocks are the only columns left out."""
    recorded = json.loads((FIXTURES / "ts_gdelt_runs.json").read_text(encoding="utf-8"))
    # #270: after a gap of 12 missed windows the reference read the current one alone. Ours also reads the newest 8, each serving the
    # same 4 rows here, so 9 windows of duplicates are found and 4 windows skipped.
    after_gap, gap_run = recorded["steps"][8], recorded["rows"]["runs"][13]
    assert after_gap["windows"] == {"20260830233000": "ok"} and gap_run["errorSummary"].startswith("skipped 12 missed window(s) before 20260830233000")
    after_gap["windows"] = dict.fromkeys(["20260830213000", "20260830214500", "20260830220000", "20260830221500", "20260830223000", "20260830224500",
                                          "20260830230000", "20260830231500", "20260830233000"], "ok")
    gap_run.update(discovered=36, duplicate=36, errorSummary="skipped 4 missed window(s) before 20260830213000: over the 8-window catch-up cap")
    connectors = {}
    for step in recorded["steps"]:
        name = step["connector"]
        if name not in connectors:
            kind = "gdelt_gkg" if step["kind"] == "gkg" else "gdelt_doc"
            row = world.connector(kind=kind, endpoint=GKG_ENDPOINT if step["kind"] == "gkg" else step.get("endpoint", DOC_ENDPOINT))
            world.sql("UPDATE ingestion_connectors SET name = :n WHERE id = :i", n=name, i=row.id)
            connectors[name] = type(row)(row.id, name, row.kind, row.endpoint, row.feedProvidesFullText, row.enabled)
            for seed in recorded["seeds"].get(name, []):
                world.sql("INSERT INTO publishers (name, domain) VALUES (:n, :d) ON CONFLICT (domain) DO NOTHING", n="Seeded " + seed["domain"], d=seed["domain"])
                world.sql(
                    'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt") '
                    "SELECT id, :t, :u, :x, :m, '2026-08-30T00:00:00Z' FROM publishers WHERE domain = :d",
                    t=seed["title"], u=seed["url"], x=seed["text"], m=seed["mode"], d=seed["domain"],
                )
        connector = connectors[name]
        if step["kind"] == "gkg":
            for index, cursor in enumerate(step.get("priorRuns", [])):
                moment = datetime(2026, 8, 30, 0, 0, index, tzinfo=UTC)
                world.sql(
                    'INSERT INTO ingestion_runs ("connectorId", "connectorName", status, "startedAt", "completedAt", cursor) '
                    "VALUES (:c, :n, 'succeeded', :t, :t, :cursor)",
                    c=connector.id, n=name, t=moment, cursor=cursor,
                )
            run_connector(world.engine, connector, gkg_deps(step["current"], step["windows"]))
        else:
            body = read(f"doc/{step['body']}") if step["body"].endswith(".json") else step["body"]
            run_connector(world.engine, connector, doc_deps(body))

    def rows(statement):
        return [dict(r._mapping) for r in world.sql(statement)]

    expected = recorded["rows"]
    got_articles = [
        {**row, "publishedAt": iso(row["publishedAt"]), "storyId": None if row["storyId"] is None else str(row["storyId"])}
        for row in rows(
            """SELECT a.url, a.title, a."analysisText", a."analysisTextMode", a."publishedAt", a.tone, a."storyId",
                      p.domain AS "publisherDomain", c.name AS "connectorName"
                 FROM articles a JOIN publishers p ON p.id = a."publisherId" LEFT JOIN ingestion_connectors c ON c.id = a."discoveredByConnectorId" ORDER BY a.url"""
        )
    ]
    assert got_articles == expected["articles"]
    assert rows('SELECT name, domain, "termsClass", leaning, "leaningSource" FROM publishers ORDER BY domain') == expected["publishers"]
    assert rows(
        """SELECT a.url, g.kind, g."surfaceName", g."charOffset", g."locationDetail"::text AS "locationDetail", g."locationDetail" IS NULL AS "detailIsSqlNull"
             FROM gkg_annotations g JOIN articles a ON a.id = g."articleId" ORDER BY a.url, g.kind, g."charOffset", g."surfaceName\""""
    ) == expected["annotations"]
    assert rows(
        'SELECT "connectorName", status, discovered, inserted, enriched, duplicate, "rejectedByPolicy", failed, "errorSummary", cursor FROM ingestion_runs ORDER BY "startedAt", id'
    ) == expected["runs"]
    assert rows(
        'SELECT r."connectorName", a.url FROM ingestion_run_enrichments e JOIN ingestion_runs r ON r.id = e."runId" JOIN articles a ON a.id = e."articleId" ORDER BY r."startedAt", r.id, a.url'
    ) == expected["enrichments"]


# --- what the reference tests assert about a run directly --------------------------------------------------------------------

def test_a_gkg_row_lands_as_a_metadata_only_unclustered_article_with_no_text(world):  # noqa: F811
    connector = world.connector(kind="gdelt_gkg", endpoint=GKG_ENDPOINT)
    run = run_connector(world.engine, connector, gkg_deps("20260830190000", {"20260830190000": "ok"}))
    assert (run.status, run.discovered, run.inserted, run.failed, run.cursor) == ("succeeded", 4, 4, 0, "20260830190000")
    articles = world.articles(discoveredByConnectorId=connector.id)
    assert {a["analysisTextMode"] for a in articles} == {"metadata_only"}
    assert all(a["analysisText"] is None and a["storyId"] is None and a["tone"] is not None for a in articles)
    publishers = world.sql('SELECT domain, "termsClass", leaning, "leaningSource" FROM publishers ORDER BY domain')
    assert [tuple(p) for p in publishers] == [(d, "licensed", None, None) for d in ("indiatimes.com", "kdwa.com", "thehindu.com", "wmuk.org")]


def test_the_annotation_of_a_non_location_is_sql_null_not_json_null(world):  # noqa: F811
    run_connector(world.engine, world.connector(kind="gdelt_gkg", endpoint=GKG_ENDPOINT), gkg_deps("20260830190000", {"20260830190000": "ok"}))
    kinds = world.sql('SELECT kind, "locationDetail" IS NULL, COALESCE("locationDetail"::text = \'null\', false) FROM gkg_annotations GROUP BY 1, 2, 3 ORDER BY 1')
    assert [tuple(k) for k in kinds] == [("location", False, False), ("organization", True, False), ("person", True, False), ("theme", True, False)]


def test_a_gkg_run_on_a_disabled_connector_records_nothing(world):  # noqa: F811
    connector = world.connector(kind="gdelt_gkg", endpoint=GKG_ENDPOINT, enabled=False)
    assert run_connector(world.engine, connector, gkg_deps("20260830190000", {})) is None
    assert world.sql("SELECT count(*) FROM ingestion_runs")[0][0] == 0


# --- our own departure from the reference (#270) ------------------------------------------------------------------------------

def test_after_a_long_gap_a_refused_current_window_does_not_stop_the_connector(world):  # noqa: F811
    """GDELT's CDN answered 404 for the newest windows for an hour on 2026-12-25; reading the current one alone never recovers."""
    connector = world.connector(kind="gdelt_gkg", endpoint=GKG_ENDPOINT)
    run_connector(world.engine, connector, gkg_deps("20260829190000", {"20260829190000": "ok"}))
    windows = dict.fromkeys(["20260830170000", "20260830171500", "20260830173000", "20260830174500", "20260830180000", "20260830181500", "20260830183000"], "ok")
    run = run_connector(world.engine, connector, gkg_deps("20260830190000", {**windows, "20260830184500": "refused", "20260830190000": "refused"}))
    assert (run.status, run.cursor) == ("succeeded", "20260830183000")
    assert run.errorSummary.startswith("skipped 87 missed window(s) before 20260830170000")
    caught_up = run_connector(world.engine, connector, gkg_deps("20260830191500", dict.fromkeys(["20260830184500", "20260830190000", "20260830191500"], "ok")))
    assert (caught_up.status, caught_up.cursor, caught_up.errorSummary) == ("succeeded", "20260830191500", None)


# --- the DOC and GKG fetchers --------------------------------------------------------------------------------------------------

@pytest.fixture
def served(monkeypatch):
    """A loopback server that records the headers it saw and answers what the test sets. The DOC and window fetchers do no address
    vetting (the endpoint is operator configuration, as in the reference), so a local server is a faithful transport."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[dict[str, str]] = []
    reply = {"status": 200, "body": b""}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(dict(self.headers))
            self.send_response(reply["status"])
            self.send_header("Content-Length", str(len(reply["body"])))
            self.end_headers()
            self.wfile.write(reply["body"])

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(fetch, "pace", lambda *_args: None)
    yield f"http://127.0.0.1:{server.server_port}/x", seen, reply
    server.shutdown()


def test_the_doc_fetcher_identifies_as_a_browser_and_refuses_a_non_ok_response(served):
    url, seen, reply = served
    reply.update(status=429, body=b"Rate limit exceeded.")
    with pytest.raises(RuntimeError, match=r"responded 429"):
        fetch.http_fetch_doc_text(url)
    assert len(seen) == 1
    assert seen[0]["User-Agent"].startswith("Mozilla/5.0 ") and "Tessera" not in seen[0]["User-Agent"]
    assert "application/json" in seen[0]["Accept"]


def test_the_doc_fetcher_takes_a_turn_in_the_five_second_queue_first(served, monkeypatch):
    url, _seen, reply = served
    turns = []
    monkeypatch.setattr(fetch, "pace", lambda key, interval: turns.append((key, interval)))
    reply.update(status=200, body="﻿{}".encode())
    assert fetch.http_fetch_doc_text(url) == "{}"  # `res.text()` drops a BOM
    assert turns == [("doc", 5000)]


def test_the_window_fetcher_asks_for_a_zip_and_returns_the_bytes_untouched(served):
    url, seen, reply = served
    reply.update(status=200, body=b"PK\x03\x04\xff\xfe")
    assert fetch.http_fetch_bytes(url) == b"PK\x03\x04\xff\xfe"
    assert seen[0]["User-Agent"].startswith("TesseraBot/") and "application/zip" in seen[0]["Accept"]
    reply.update(status=503, body=b"")
    with pytest.raises(RuntimeError, match=r"responded 503"):
        fetch.http_fetch_bytes(url)
