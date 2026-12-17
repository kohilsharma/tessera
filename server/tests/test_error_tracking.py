"""PV-14: unhandled errors reach Sentry only when a DSN is set, and carry no personal data."""

import pytest
import redis
import sentry_sdk
from celery.signals import worker_process_init
from fastapi.testclient import TestClient
from sqlalchemy.engine import URL

from tessera.app import create_app
from tessera.error_tracking import track_worker_errors
from tessera.settings import Settings
from tests.conftest import SENTRY_STUB_DSN


@pytest.fixture
def settings(migrated_database: URL, redis_url: str, sentry_events):
    redis.from_url(redis_url).flushdb()

    def build(**overrides) -> Settings:
        return Settings(database_url=migrated_database.render_as_string(hide_password=False), redis_url=redis_url,
                        _env_file=None, **overrides)

    return build


def test_no_dsn_leaves_sentry_uninitialised(settings) -> None:
    create_app(settings())
    assert not sentry_sdk.is_initialized()


def test_an_unhandled_error_is_captured_once_without_personal_data(settings, sentry_events) -> None:
    app = create_app(settings(sentry_dsn=SENTRY_STUB_DSN, sentry_environment="preview"))
    assert sentry_sdk.is_initialized()
    events = sentry_events()

    @app.get("/api/v1/probe/boom")
    def boom():
        raise RuntimeError("nothing behind this door")

    headers = {"Authorization": "Bearer secret", "Cookie": "__session=abc", "CF-Connecting-IP": "203.0.113.9",
               "X-Forwarded-For": "203.0.113.9"}
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/probe/boom", headers=headers)
    sentry_sdk.flush()

    assert response.status_code == 500 and response.json() == {"error": "Internal server error"}
    assert len(events) == 1
    event = events[0]
    assert event["environment"] == "preview"
    assert "user" not in event
    request = event.get("request", {})
    assert "cookies" not in request
    assert not {name.lower() for name in request.get("headers", {})} & {"authorization", "cookie"}
    # The test's own source lines ride in the stack context, so look only at what came from the request.
    for leaked in ("secret", "abc", "203.0.113.9"):
        assert leaked not in str(request)
    assert "REMOTE_ADDR" not in request.get("env", {})


def test_a_worker_process_initialises_only_with_a_dsn(settings) -> None:
    for dsn, initialised in (("", False), (SENTRY_STUB_DSN, True)):
        receiver = track_worker_errors(settings(sentry_dsn=dsn))
        try:
            worker_process_init.send(sender=None)
        finally:
            worker_process_init.disconnect(receiver)
        assert sentry_sdk.is_initialized() is initialised
