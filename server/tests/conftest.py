"""Fixtures for tests that need Postgres. Needs Docker (testcontainers).

`migrated_database` is the one later tickets use: a fresh database at Alembic head, cloned
from a template that is migrated once per session. `typeorm_database` is the same schema
shaped like a database TypeORM built (a `migrations` ledger, no `alembic_version`).
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from sqlalchemy.engine import URL
from testcontainers.postgres import PostgresContainer

from tessera.db.engine import alembic_config, to_sqlalchemy_url
from tessera.db.guards import TYPEORM_TERMINAL_NAME, TYPEORM_TERMINAL_TIMESTAMP

IMAGE = "pgvector/pgvector:pg16"
TEMPLATE = "tessera_test_template"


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
def typeorm_database(postgres: PostgresContainer, migrated_database: URL) -> URL:
    """The baseline schema as TypeORM leaves it: a ledger ending at the terminal migration, no Alembic."""
    run_sql(
        postgres,
        migrated_database.database,
        f"""
        DROP TABLE alembic_version;
        CREATE TABLE migrations (id integer NOT NULL PRIMARY KEY, "timestamp" bigint NOT NULL, name varchar NOT NULL);
        INSERT INTO migrations VALUES
          (38, 1755778000000, 'RecordMergedBriefs1755778000000'),
          (39, {TYPEORM_TERMINAL_TIMESTAMP}, '{TYPEORM_TERMINAL_NAME}');
        """,
    )
    return migrated_database
