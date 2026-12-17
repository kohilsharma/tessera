"""The HTTP seam: `create_app()` driven over ASGI, as the Express hardening and health tests drive `createApp()`."""

import asyncio
import gzip
import logging
import re
import uuid

import httpx
import pytest
import redis
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.engine import URL
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from tessera.app import create_app
from tessera.lib.encoding import JSONResponse
from tessera.lib.routing import ExpressRoute
from tessera.settings import Settings

ISO_MS_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture
def make_app(migrated_database: URL, redis_url: str):
    redis.from_url(redis_url).flushdb()
    clients: list[TestClient] = []

    def factory(**overrides) -> TestClient:
        settings = Settings(
            **{"database_url": migrated_database.render_as_string(hide_password=False), "redis_url": redis_url, **overrides},
            _env_file=None,  # server/.env may hold the founder's dev Clerk keys
        )
        app = create_app(settings)
        probe = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

        class Body(BaseModel):
            name: str

        @probe.post("/probe/validated")
        def validated(body: Body):
            return JSONResponse({"name": body.name})

        @probe.get("/probe/record/{record_id}")
        def record(record_id: str):
            return JSONResponse({"id": record_id})

        @probe.get("/probe/stable")
        def stable():
            return JSONResponse({"status": "ok"})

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


@pytest.mark.parametrize("path", ["/api/v1/probe/validated", "/api/v1/health", "/api/v1/nope"])
@pytest.mark.parametrize("body", [b"{bad", b"null", b'{"x":NaN}', b" " * (100 * 1024 + 1)])
def test_invalid_json_is_a_global_sanitized_500(make_app, path, body):
    res = make_app().request("POST" if "validated" in path else "GET", path,
                             content=body, headers={"content-type": "application/json"})
    assert res.status_code == 500
    assert res.json() == {"error": "Internal server error"}


def test_the_json_parser_replays_valid_bodies_to_the_route(make_app):
    res = make_app().post("/api/v1/probe/validated", json={"name": "reader"})
    assert res.status_code == 200 and res.json() == {"name": "reader"}


@pytest.mark.parametrize(
    "body,content_type,content_encoding",
    [
        (gzip.compress(b'{"name":"reader"}'), "application/json", "gzip"),
        (b'{"name":"reader"}'.decode().encode("utf-16"), "application/json; charset=utf-16", "identity"),
    ],
)
def test_compressed_and_declared_charset_bodies_are_parsed(make_app, body, content_type, content_encoding):
    res = make_app().post("/api/v1/probe/validated", content=body,
                          headers={"content-type": content_type, "content-encoding": content_encoding})
    assert res.status_code == 200 and res.json() == {"name": "reader"}


@pytest.mark.parametrize(
    "headers",
    [
        {"content-type": "application/json", "content-encoding": "br"},
        {"content-type": "application/json; charset=latin1"},
    ],
)
def test_unreadable_encodings_are_a_sanitized_500(make_app, headers):
    res = make_app().post("/api/v1/probe/validated", content=b'{"name":"reader"}', headers=headers)
    assert res.status_code == 500 and res.json() == {"error": "Internal server error"}


def test_a_compressed_body_cannot_expand_past_the_limit(make_app):
    bomb = gzip.compress(b" " * (100 * 1024 + 1))
    res = make_app().post("/api/v1/probe/validated", content=bomb,
                          headers={"content-type": "application/json", "content-encoding": "gzip"})
    assert res.status_code == 500 and res.json() == {"error": "Internal server error"}


def test_malformed_json_does_not_consume_auth_quota(make_app):
    client = make_app(auth_rate_limit_max=1)
    assert client.post("/api/v1/auth/login", content=b"{bad", headers={"content-type": "application/json"}).status_code == 500
    assert client.post("/api/v1/auth/login", json={}).status_code == 404


def test_head_and_case_insensitive_routes_preserve_parameter_case(make_app):
    client = make_app()
    res = client.head("/API/V1/HEALTH/")
    assert res.status_code == 200 and res.content == b""
    assert client.get("/API/V1/PROBE/RECORD/MixedCase").json() == {"id": "MixedCase"}


def test_json_etags_match_express_and_support_conditional_gets(make_app):
    client = make_app()
    res = client.get("/api/v1/probe/stable")
    assert res.headers["etag"] == 'W/"f-VaSQ4oDUiZblZNAEkkN+sX+q3Sg"'
    for tag in (res.headers["etag"], res.headers["etag"].removeprefix("W/"), "*", '"other", ' + res.headers["etag"]):
        cached = client.get("/api/v1/probe/stable", headers={"if-none-match": tag})
        assert cached.status_code == 304 and cached.content == b""
        assert "content-type" not in cached.headers and "content-length" not in cached.headers
        assert cached.headers["etag"] == res.headers["etag"]
    assert client.get("/api/v1/probe/stable", headers={"if-none-match": res.headers["etag"], "cache-control": "no-cache"}).status_code == 200
    # Express's fresh regex is case-sensitive, although directive names normally are not.
    assert client.get("/api/v1/probe/stable", headers={"if-none-match": res.headers["etag"], "cache-control": "NO-CACHE"}).status_code == 304
    assert client.post("/api/v1/probe/validated", json={"name": "reader"}, headers={"if-none-match": "*"}).status_code == 200


def test_an_unknown_route_answers_the_json_404(make_app):
    res = make_app().get("/api/v1/nope?a=1")

    assert res.status_code == 404
    assert res.headers["content-type"].split(";")[0] == "application/json"
    assert res.json() == {"error": "Not found"}
    assert res.headers["x-request-id"]


def test_a_known_path_with_the_wrong_method_is_the_same_json_404(make_app):
    res = make_app().post("/api/v1/health")

    assert res.status_code == 404
    assert res.headers["content-type"].split(";")[0] == "application/json"
    assert res.json() == {"error": "Not found"}
    assert res.headers["x-request-id"]


def test_no_response_carries_x_powered_by(make_app):
    client = make_app()
    responses = [
        client.get("/api/v1/health"),  # 200
        client.get("/api/v1/nope"),  # 404
        client.post("/api/v1/health"),  # wrong method
        client.post("/api/v1/probe/validated", json={}),  # 422
        client.post("/api/v1/probe/validated", content=b"{bad", headers={"content-type": "application/json"}),  # 500
    ]
    assert {r.status_code for r in responses} >= {200, 404, 422, 500}
    assert all("x-powered-by" not in r.headers for r in responses)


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


def test_auth_and_generation_share_the_reference_redis_bucket(make_app):
    client = make_app(auth_rate_limit_max=5, generation_rate_limit_max=2)
    client.post("/api/v1/auth/login", json={})
    client.post("/api/v1/auth/register", json={})
    limited = client.post("/api/v1/flashcards", json={})
    assert limited.status_code == 429
    assert limited.headers["x-ratelimit-limit"] == "2"


@pytest.mark.parametrize(
    ("path", "first_status"),
    [
        ("/api/v1/stories/not-a-uuid/analysis", 401),  # ported (S01-15): an anonymous caller is refused, after the limiter counts it
        ("/api/v1/stories/not-a-uuid/market-read", 401),  # ported (S01-16): refused as anonymous, after the limiter counts it
        ("/api/v1/flashcards", 401),  # ported (S01-18): refused as anonymous, after the limiter counts it
        ("/api/v1/flashcards/search", 401),
    ],
)
def test_expensive_generation_routes_are_limited(make_app, path, first_status):
    client = make_app(generation_rate_limit_max=1)

    assert client.post(path, json={}).status_code == first_status
    assert client.post(path, json={}).status_code == 429


def test_generation_limit_applies_to_post_only(make_app):
    client = make_app(generation_rate_limit_max=1)

    client.post("/api/v1/flashcards", json={})
    assert client.get("/api/v1/flashcards").status_code == 401  # refused as anonymous, not 429


def test_the_window_comes_from_settings(make_app):
    client = make_app(auth_rate_limit_max=1, auth_rate_limit_window_ms=120_000)

    limited = [client.post("/api/v1/auth/login", json={}) for _ in range(2)][1]
    assert limited.headers["retry-after"] == "120"
    assert limited.headers["ratelimit-policy"] == "1;w=120"


def test_forwarded_addresses_are_trusted_only_from_the_tunnel(migrated_database: URL, redis_url: str):
    """PV-13: behind the Preview's cloudflared (172.30.0.10), each reader keeps their own bucket."""
    redis.from_url(redis_url).flushdb()
    settings = Settings(
        database_url=migrated_database.render_as_string(hide_password=False),
        redis_url=redis_url,
        generation_rate_limit_max=1,
        _env_file=None,
    )
    app = ProxyHeadersMiddleware(create_app(settings), trusted_hosts="172.30.0.10")

    async def flashcard_status(peer: str, forwarded: str | None = None) -> int:
        headers = {"X-Forwarded-For": forwarded} if forwarded else {}
        transport = httpx.ASGITransport(app=app, client=(peer, 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://preview.invalid") as client:
            return (await client.post("/api/v1/flashcards", json={}, headers=headers)).status_code

    async def scenario() -> list[int]:
        tunnel, other = "172.30.0.10", "172.30.0.20"
        return [
            await flashcard_status(tunnel, "198.51.100.7"),  # (a) two readers, two buckets
            await flashcard_status(tunnel, "203.0.113.9"),
            await flashcard_status(tunnel, "203.0.113.66, 198.51.100.7"),  # (b) forged left entry: rightmost untrusted wins
            await flashcard_status(other, "192.0.2.1"),  # (c) untrusted peer: header ignored, the peer is the bucket
            await flashcard_status(other, "192.0.2.2"),
        ]

    assert asyncio.run(scenario()) == [401, 401, 429, 401, 429]
