"""Fixtures for tests that need Postgres. Needs Docker (testcontainers).

`migrated_database` is the one later tickets use: a fresh database at Alembic head, cloned
from a template that is migrated once per session. `typeorm_database` is the baseline (0001) schema
shaped like a database TypeORM built (a `migrations` ledger, no `alembic_version`).
"""

import os
import uuid
from collections.abc import Callable, Iterator

import psycopg
import pytest
from alembic import command
from sqlalchemy.engine import URL
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy
from testcontainers.postgres import PostgresContainer

from tessera.db.engine import alembic_config, to_sqlalchemy_url
from tessera.db.guards import TYPEORM_TERMINAL_NAME, TYPEORM_TERMINAL_TIMESTAMP

IMAGE = "pgvector/pgvector:0.8.6-pg16"  # pinned: baseline.sql records the extension version
TEMPLATE = "tessera_test_template"
BASELINE_TEMPLATE = "tessera_test_baseline"


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer(IMAGE, username="tessera", password="tessera", dbname="postgres") as container:
        yield container


def database_url_for(postgres: PostgresContainer, name: str) -> URL:
    return to_sqlalchemy_url(
        f"postgresql://tessera:tessera@{postgres.get_container_host_ip()}:"
        f"{postgres.get_exposed_port(5432)}/{name}"
    )


def run_sql(postgres: PostgresContainer, database: str, statement: str) -> None:
    url = database_url_for(postgres, database).render_as_string(hide_password=False)
    with psycopg.connect(url.replace("+psycopg", ""), autocommit=True) as conn:
        conn.execute(statement)


@pytest.fixture(scope="session")
def container_id(postgres: PostgresContainer) -> str:
    return postgres.get_wrapped_container().id


@pytest.fixture(scope="session")
def migrated_template(postgres: PostgresContainer) -> str:
    run_sql(postgres, "postgres", f"CREATE DATABASE {TEMPLATE}")
    command.upgrade(alembic_config(database_url_for(postgres, TEMPLATE)), "head")
    return TEMPLATE


@pytest.fixture(scope="session")
def baseline_template(postgres: PostgresContainer) -> str:
    """Revision 0001 only: what a TypeORM-built database looks like before adoption and later revisions."""
    run_sql(postgres, "postgres", f"CREATE DATABASE {BASELINE_TEMPLATE}")
    command.upgrade(alembic_config(database_url_for(postgres, BASELINE_TEMPLATE)), "0001")
    return BASELINE_TEMPLATE


def _database(postgres: PostgresContainer, template: str | None) -> Iterator[URL]:
    name = f"tessera_t_{uuid.uuid4().hex[:10]}"
    suffix = f" TEMPLATE {template}" if template else ""
    run_sql(postgres, "postgres", f"CREATE DATABASE {name}{suffix}")
    try:
        yield database_url_for(postgres, name)
    finally:
        run_sql(postgres, "postgres", f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture
def empty_database(postgres: PostgresContainer) -> Iterator[URL]:
    yield from _database(postgres, None)


@pytest.fixture
def migrated_database(postgres: PostgresContainer, migrated_template: str) -> Iterator[URL]:
    yield from _database(postgres, migrated_template)


@pytest.fixture
def typeorm_database(postgres: PostgresContainer, baseline_template: str) -> Iterator[URL]:
    """The baseline schema as TypeORM leaves it: a ledger ending at the terminal migration, no Alembic."""
    clone = _database(postgres, baseline_template)
    url = next(clone)
    try:
        run_sql(
            postgres,
            url.database,
            f"""
            DROP TABLE alembic_version;
            CREATE TABLE migrations (id integer NOT NULL PRIMARY KEY, "timestamp" bigint NOT NULL, name varchar NOT NULL);
            INSERT INTO migrations VALUES
              (38, 1755778000000, 'RecordMergedBriefs1755778000000'),
              (39, {TYPEORM_TERMINAL_TIMESTAMP}, '{TYPEORM_TERMINAL_NAME}');
            """,
        )
        yield url
    finally:
        clone.close()


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    container = DockerContainer("redis:7-alpine").with_exposed_ports(6379).waiting_for(LogMessageWaitStrategy("Ready to accept connections"))
    with container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_provider_keys(monkeypatch) -> None:
    """A key exported in the shell must not turn a test into a paid call (ADR-0033): the reference pins these empty too.
    Only the opt-in live smoke reaches a provider, and it reads `server/.env` itself."""
    for name in [n for n in os.environ if n.startswith(("SYNTHESIS_", "EMBEDDING_", "MARKET_", "GEMINI_"))]:
        monkeypatch.delenv(name)



# PV-14: a DSN nothing listens on; `sentry_events` captures envelopes before the transport would send them.
SENTRY_STUB_DSN = "http://public@127.0.0.1:9/1"


@pytest.fixture
def sentry_events(monkeypatch) -> Iterator[Callable[[], list[dict]]]:
    """Call after Sentry is initialised: returns the list each captured error event is appended to."""
    import sentry_sdk

    def capture() -> list[dict]:
        events: list[dict] = []
        transport = sentry_sdk.get_client().transport
        monkeypatch.setattr(transport, "capture_envelope", lambda envelope: events.extend(
            item.payload.json for item in envelope.items if item.headers.get("type") == "event"))
        return events

    yield capture
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)  # back to the non-recording client for the rest of the suite
    assert not sentry_sdk.is_initialized()
