"""Unhandled errors to Sentry (PV-14), only when a DSN is set: with none, nothing is sent and nothing changes."""

from collections.abc import Callable

import sentry_sdk
from celery.signals import worker_process_init

from tessera.settings import Settings


def init_error_tracking(settings: Settings) -> None:
    if not settings.sentry_dsn:
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        # 3.x replaced send_default_pii with this: no user identity, cookies, headers (the tunnel's carry the reader's
        # address), bodies or frame locals.
        data_collection={"user_info": False, "cookies": {"mode": "off"}, "http_headers": {"request": {"mode": "off"}},
                         "http_bodies": [], "url_query_params": {"mode": "off"}, "stack_frame_variables": False,
                         "database_query_data": False},
        traces_sample_rate=0,
        max_breadcrumbs=0,  # breadcrumbs carry SQL parameters and log fields
        before_send=_withhold_database_messages,
    )


def _withhold_database_messages(event: dict, _hint: dict) -> dict:
    # A database error's message repeats the values it was given (a reader's email, a search); the server log keeps it.
    for value in event.get("exception", {}).get("values", []):
        if (value.get("module") or "").startswith(("psycopg", "sqlalchemy")):
            value["value"] = "database error (message withheld)"
    return event


def track_worker_errors(settings: Settings) -> Callable[..., None]:
    """Initialise in each worker process, after the fork, as the Celery integration expects. Returns the receiver."""

    def receiver(**_: object) -> None:
        init_error_tracking(settings)

    worker_process_init.connect(receiver, weak=False)
    return receiver
