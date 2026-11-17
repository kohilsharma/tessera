"""The connector admin and run-articles handlers of `/api/v1/ingestion` (S01-19, #138).

Expected values are the reference's (`backend/src/routes/ingestion.ts`, `backend/tests/ingestion.test.ts`).
`parity/cases/ingestion.toml` compared the same handlers with Express until 43ce581 on a restored copy of the corpus."""

import pytest

from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import API

RSS = {"name": "  Parity Feed  ", "kind": "rss", "endpoint": "  https://parity.example/feed.xml  "}


@pytest.fixture
def admin(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor"), ("user_a", "admin")):
        h.add_user(sub, role=role)
    return h


def call(h, method, path, sub="user_a", **kw):  # noqa: F811
    return h.client.request(method, API + path, headers=h.headers(sub) if sub else {}, **kw)


def connector_id(h, name="Krebs") -> str:  # noqa: F811
    return str(h.sql(
        "INSERT INTO ingestion_connectors (name, kind, endpoint, \"feedProvidesFullText\") VALUES (:n, 'rss', 'https://k.example/feed', true) RETURNING id",
        n=name,
    )[0][0])


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/ingestion/connectors"),
    ("PATCH", "/ingestion/connectors/00000000-0000-4000-8000-000000000000"),
    ("DELETE", "/ingestion/connectors/00000000-0000-4000-8000-000000000000"),
    ("POST", "/ingestion/connectors/00000000-0000-4000-8000-000000000000/run"),
    ("GET", "/ingestion/runs/00000000-0000-4000-8000-000000000000/articles"),
])
def test_every_handler_is_admin_only(admin, method, path):
    assert call(admin, method, path, sub=None).status_code == 401
    assert [call(admin, method, path, sub=sub).status_code for sub in ("user_s", "user_i")] == [403, 403]
    assert call(admin, method, path).status_code in (404, 422)  # past the guard: the id is unknown, or the body is empty


def test_a_created_connector_is_trimmed_enabled_and_full_text_defaults_to_false(admin):
    response = call(admin, "POST", "/ingestion/connectors", json={**RSS, "feedProvidesFullText": None})
    assert response.status_code == 201
    body = response.json()
    assert {k: v for k, v in body.items() if k != "id"} == {
        "name": "Parity Feed", "kind": "rss", "endpoint": "https://parity.example/feed.xml", "feedProvidesFullText": False, "enabled": True,
    }
    assert admin.sql("SELECT name FROM ingestion_connectors WHERE id = :i", i=body["id"]) == [("Parity Feed",)]


@pytest.mark.parametrize(("body", "message"), [
    ({}, "name, kind, and endpoint are required"),
    ({**RSS, "cursor": "1"}, "cursor is not an accepted connector field"),
    ({**RSS, "name": "   "}, "name must be a non-empty string"),
    ({**RSS, "kind": "atom"}, "kind must be one of: gdelt_gkg, gdelt_doc, rss, readability"),
    ({**RSS, "feedProvidesFullText": "yes"}, "feedProvidesFullText must be a boolean or null"),
    ({**RSS, "enabled": None}, "enabled must be a boolean"),
    ({**RSS, "kind": "gdelt_doc"}, 'Connectors can only be created with kind "rss": the GDELT connectors are seeded once each and "readability" is not a source'),
])
def test_a_create_that_breaks_a_rule_is_422_and_writes_nothing(admin, body, message):
    response = call(admin, "POST", "/ingestion/connectors", json=body)
    assert (response.status_code, response.json()) == (422, {"error": message})
    assert admin.sql("SELECT count(*) FROM ingestion_connectors")[0][0] == 0


def test_a_duplicate_connector_name_is_422_on_create_and_on_update(admin):
    first, other = connector_id(admin, "Taken"), connector_id(admin, "Other")
    create = call(admin, "POST", "/ingestion/connectors", json={**RSS, "name": "Taken"})
    update = call(admin, "PATCH", f"/ingestion/connectors/{other}", json={"name": "Taken"})
    assert [(r.status_code, r.json()) for r in (create, update)] == [(422, {"error": "Connector name is already in use"})] * 2
    assert first != other


def test_changing_the_kind_away_from_rss_clears_the_feed_policy(admin):
    cid = connector_id(admin)
    response = call(admin, "PATCH", f"/ingestion/connectors/{cid}", json={"kind": "gdelt_doc", "name": " Doc "})
    assert response.status_code == 200
    assert response.json() == {"id": cid, "name": "Doc", "kind": "gdelt_doc", "endpoint": "https://k.example/feed", "feedProvidesFullText": None, "enabled": True}


@pytest.mark.parametrize(("body", "message"), [
    ({}, "Provide at least one connector field"),
    ({"id": "x"}, "id is not an accepted connector field"),
    ({"kind": 7}, f"kind must be one of: gdelt_gkg, gdelt_doc, rss, readability"),
])
def test_an_update_with_nothing_valid_to_apply_is_422(admin, body, message):
    cid = connector_id(admin)
    assert (call(admin, "PATCH", f"/ingestion/connectors/{cid}", json=body).json()) == {"error": message}


def test_deleting_a_connector_keeps_its_runs_readable(admin):
    cid = connector_id(admin, "Doomed")
    admin.sql('INSERT INTO ingestion_runs ("connectorId", "connectorName", status, "startedAt") VALUES (:c, \'Doomed\', \'succeeded\', now())', c=cid)
    response = call(admin, "DELETE", f"/ingestion/connectors/{cid}")
    assert (response.status_code, response.json()) == (200, {"status": "deleted", "runsRetained": 1, "message": "Connector deleted; 1 ingestion run retained."})
    assert admin.sql('SELECT "connectorId", "connectorName" FROM ingestion_runs') == [(None, "Doomed")]
    assert call(admin, "DELETE", f"/ingestion/connectors/{cid}").status_code == 404


def test_deleting_a_connector_that_never_ran_says_so(admin):
    response = call(admin, "DELETE", f"/ingestion/connectors/{connector_id(admin)}")
    assert response.json()["message"] == "Connector deleted; no ingestion runs were recorded."


def test_run_articles_lists_what_the_run_inserted_or_enriched_with_membership_only_labelling(admin):
    cid = connector_id(admin)
    run = str(admin.sql("INSERT INTO ingestion_runs (\"connectorId\", status, \"startedAt\") VALUES (:c, 'succeeded', now()) RETURNING id", c=cid)[0][0])
    publisher = admin.sql("INSERT INTO publishers (name, domain) VALUES ('P', 'p.example') RETURNING id")[0][0]
    ids = [
        admin.sql(
            'INSERT INTO articles ("publisherId", title, url, "analysisTextMode", "publishedAt", "ingestionRunId") '
            "VALUES (:p, :t, :u, 'feed_excerpt', now(), :r) RETURNING id",
            p=publisher, t=f"Article {i}", u=f"https://p.example/{i}", r=run if i < 21 else None,
        )[0][0]
        for i in range(22)
    ]
    admin.sql('INSERT INTO ingestion_run_enrichments ("runId", "articleId") VALUES (:r, :a)', r=run, a=ids[21])
    inserted = call(admin, "GET", f"/ingestion/runs/{run}/articles", params={"page": 2}).json()
    assert (inserted["kind"], inserted["page"], inserted["total"], len(inserted["items"])) == ("inserted", 2, 21, 1)
    enriched = call(admin, "GET", f"/ingestion/runs/{run}/articles", params={"kind": "enriched"}).json()
    assert [(a["title"], a["story"]) for a in enriched["items"]] == [("Article 21", None)]
    assert call(admin, "GET", f"/ingestion/runs/{run}/articles", params={"kind": "duplicate"}).status_code == 422
    assert call(admin, "GET", f"/ingestion/runs/{run}/articles", params={"page": 0}).status_code == 422
    # Express's qs reads `kind[]=enriched` as an array and `kind=a&kind=b` likewise: neither is a string, so both are refused.
    assert call(admin, "GET", f"/ingestion/runs/{run}/articles?kind[]=enriched").status_code == 422
    assert call(admin, "GET", f"/ingestion/runs/{run}/articles?kind=inserted&kind=enriched").status_code == 422
    assert call(admin, "GET", "/ingestion/runs/not-a-uuid/articles", params={"kind": "duplicate"}).status_code == 404
