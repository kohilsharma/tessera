"""The HTTP seam: `create_app()` driven over ASGI, as the Express hardening and health tests drive `createApp()`."""

import logging
import re
import uuid

import pytest
import redis
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.engine import URL

from tessera.app import create_app
from tessera.settings import Settings

ISO_MS_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture
def make_app(migrated_database: URL, redis_url: str):
    redis.from_url(redis_url).flushdb()
    clients: list[TestClient] = []

    def factory(**overrides) -> TestClient:
        settings = Settings(
            **{"database_url": migrated_database.render_as_string(hide_password=False), "redis_url": redis_url, **overrides}
        )
        app = create_app(settings)
        probe = APIRouter(prefix="/api/v1")

        class Body(BaseModel):
            name: str

        @probe.post("/probe/validated")
        def validated(body: Body):
            return {"name": body.name}

        @probe.get("/probe/boom")
        def boom():
            raise RuntimeError("nothing behind this door")

        app.include_router(probe)
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def test_health_reports_ok_with_a_live_database_round_trip(make_app):
    res = make_app().get("/api/v1/health")

    assert res.status_code == 200
    assert res.headers["content-type"] == "application/json; charset=utf-8"
    body = res.json()
    assert list(body) == ["status", "db", "timestamp"]
    assert (body["status"], body["db"]) == ("ok", "ok")
    assert ISO_MS_Z.match(body["timestamp"])


def test_health_is_500_when_postgres_is_down(make_app, caplog):
    client = make_app(database_url="postgresql://tessera:tessera@127.0.0.1:1/tessera_down")
    with caplog.at_level(logging.INFO, logger="tessera"):
        res = client.get("/api/v1/health")

    assert res.status_code == 500
    body = res.json()
    assert (body["status"], body["db"]) == ("error", "error")
    assert ISO_MS_Z.match(body["timestamp"])
    assert any(getattr(r, "fields", {}).get("errorCode") == "database_unavailable" for r in caplog.records)


def test_trailing_slash_is_served_like_express(make_app):
    assert make_app().get("/api/v1/health/").status_code == 200


def test_a_request_id_is_echoed_and_logged(make_app, caplog):
    with caplog.at_level(logging.INFO, logger="tessera"):
        res = make_app().get("/api/v1/health", headers={"X-Request-Id": "request-test-1"})

    assert res.headers["x-request-id"] == "request-test-1"
    completed = next(r for r in caplog.records if r.getMessage() == "request.completed")
    assert completed.fields["requestId"] == "request-test-1"
    assert (completed.fields["method"], completed.fields["resultStatus"]) == ("GET", 200)
    assert completed.fields["path"] == "/api/v1/health"
    assert isinstance(completed.fields["durationMs"], float)


def test_story_and_connector_ids_in_the_url_are_logged(make_app, caplog):
    client = make_app()
    with caplog.at_level(logging.INFO, logger="tessera"):
        client.get("/api/v1/stories/story-1/x")
        client.get("/api/v1/admin/connectors/c-9?x=1")

    ids = [r.fields for r in caplog.records if r.getMessage() == "request.completed"]
    assert ids[0]["storyId"] == "story-1" and "connectorId" not in ids[0]
    assert ids[1]["connectorId"] == "c-9" and "storyId" not in ids[1]


def test_a_request_id_is_generated_when_none_is_sent(make_app):
    res = make_app().get("/api/v1/health")

    assert str(uuid.UUID(res.headers["x-request-id"])) == res.headers["x-request-id"]


def test_an_unexpected_exception_is_a_sanitized_500_that_is_logged(make_app, caplog):
    with caplog.at_level(logging.INFO, logger="tessera"):
        res = make_app().get("/api/v1/probe/boom?x=1", headers={"X-Request-Id": "boom-1"})

    assert res.status_code == 500
    assert res.json() == {"error": "Internal server error"}
    assert res.headers["x-request-id"] == "boom-1"
    failed = next(r for r in caplog.records if r.getMessage() == "request.failed")
    assert failed.fields["error"] == "nothing behind this door"
    assert failed.fields["path"] == "/api/v1/probe/boom?x=1"
    assert "RuntimeError" in failed.fields["stack"]
    completed = next(r for r in caplog.records if r.getMessage() == "request.completed")
    assert completed.fields["errorCode"] == "internal_error"


def test_a_validation_error_is_422_with_the_house_error_shape(make_app):
    res = make_app().post("/api/v1/probe/validated", json={})

    assert res.status_code == 422
    body = res.json()
    assert list(body) == ["error"]
    assert isinstance(body["error"], str) and "name" in body["error"]


def test_a_malformed_json_body_is_a_422_not_a_500(make_app):
    res = make_app().post("/api/v1/probe/validated", content=b"{bad", headers={"content-type": "application/json"})

    assert res.status_code == 422
    assert list(res.json()) == ["error"]


def test_an_unknown_route_gets_the_express_404_page(make_app):
    res = make_app().get("/api/v1/nope?a=1")

    assert res.status_code == 404
    assert res.headers["content-type"] == "text/html; charset=utf-8"
    assert res.headers["content-security-policy"] == "default-src 'none'"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.text == (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>Error</title>\n</head>\n'
        "<body>\n<pre>Cannot GET /api/v1/nope</pre>\n</body>\n</html>\n"
    )


def test_a_known_path_with_the_wrong_method_is_also_the_404_page(make_app):
    res = make_app().post("/api/v1/health")

    assert res.status_code == 404
    assert "<pre>Cannot POST /api/v1/health</pre>" in res.text


def test_the_404_page_escapes_html(make_app):
    res = make_app().get("/api/v1/a&b")

    assert "<pre>Cannot GET /api/v1/a&amp;b</pre>" in res.text


def test_login_is_limited_without_consuming_quota_on_other_routes(make_app):
    client = make_app(auth_rate_limit_max=1)

    first = client.post("/api/v1/auth/login", json={})
    limited = client.post("/api/v1/auth/login/", json={})

    assert first.status_code == 404  # no login route until S01-06; the limiter still counts it
    assert first.headers["x-ratelimit-limit"] == "1"
    assert first.headers["x-ratelimit-remaining"] == "0"
    assert first.headers["ratelimit-policy"] == "1;w=60"
    assert first.headers["ratelimit"] == "limit=1, remaining=0, reset=60"
    assert limited.status_code == 429
    assert limited.json() == {"error": "Too many requests", "errorCode": "rate_limited"}
    assert limited.headers["retry-after"] == "60"
    assert limited.headers["x-ratelimit-limit"] == "1"
    assert limited.headers["x-ratelimit-remaining"] == "0"
    assert limited.headers["x-request-id"]
    assert client.get("/api/v1/health").status_code == 200
    assert "x-ratelimit-limit" not in client.get("/api/v1/health").headers


def test_register_shares_the_login_bucket(make_app):
    client = make_app(auth_rate_limit_max=1)

    client.post("/api/v1/auth/login", json={})
    assert client.post("/api/v1/auth/register", json={}).status_code == 429


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/stories/not-a-uuid/analysis",
        "/api/v1/stories/not-a-uuid/market-read",
        "/api/v1/flashcards",
        "/api/v1/flashcards/search",
    ],
)
def test_expensive_generation_routes_are_limited(make_app, path):
    client = make_app(generation_rate_limit_max=1)

    assert client.post(path, json={}).status_code == 404
    assert client.post(path, json={}).status_code == 429


def test_generation_limit_applies_to_post_only(make_app):
    client = make_app(generation_rate_limit_max=1)

    client.post("/api/v1/flashcards", json={})
    assert client.get("/api/v1/flashcards").status_code == 404


def test_the_window_comes_from_settings(make_app):
    client = make_app(auth_rate_limit_max=1, auth_rate_limit_window_ms=120_000)

    limited = [client.post("/api/v1/auth/login", json={}) for _ in range(2)][1]
    assert limited.headers["retry-after"] == "120"
    assert limited.headers["ratelimit-policy"] == "1;w=120"
