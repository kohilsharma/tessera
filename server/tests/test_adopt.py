import pytest
from sqlalchemy import create_engine, text

from tessera.db.adopt import adopt
from tessera.db.guards import Refused

from .conftest import run_sql


@pytest.fixture(autouse=True)
def tool_container(container_id, monkeypatch):
    monkeypatch.setenv("PG_CONTAINER", container_id)


def rows(url, sql):
    with create_engine(url).connect() as conn:
        return conn.execute(text(sql)).all()


def test_adopt_stamps_with_no_application_ddl_and_leaves_the_ledger_alone(postgres, typeorm_database):
    name = typeorm_database.database
    run_sql(postgres, name, "INSERT INTO users (email, \"passwordHash\", role) VALUES ('a@example.com', 'x', 'admin')")
    run_sql(
        postgres,
        name,
        """
        CREATE SCHEMA audit;
        CREATE TABLE audit.ddl_log (tag text, identity text);
        CREATE FUNCTION audit.log_ddl() RETURNS event_trigger LANGUAGE plpgsql AS $$
          BEGIN
            INSERT INTO audit.ddl_log SELECT command_tag, object_identity FROM pg_event_trigger_ddl_commands();
          END $$;
        CREATE EVENT TRIGGER log_ddl_end ON ddl_command_end EXECUTE FUNCTION audit.log_ddl();
        """,
    )
    users_before = rows(typeorm_database, "SELECT * FROM users")
    ledger_before = rows(typeorm_database, "SELECT * FROM migrations ORDER BY id")

    adopt(typeorm_database)

    assert rows(typeorm_database, "SELECT version_num FROM alembic_version") == [("0001",)]
    assert rows(typeorm_database, "SELECT * FROM users") == users_before
    assert rows(typeorm_database, "SELECT * FROM migrations ORDER BY id") == ledger_before
    ddl = rows(typeorm_database, "SELECT tag, identity FROM audit.ddl_log")
    assert ddl and all("alembic_version" in identity for _, identity in ddl), ddl


def test_adopt_refuses_a_different_schema_and_prints_the_diff(postgres, typeorm_database):
    run_sql(postgres, typeorm_database.database, "ALTER TABLE users ADD COLUMN nickname text")
    with pytest.raises(Refused) as refusal:
        adopt(typeorm_database)
    assert "+column users.nickname text" in str(refusal.value)
    assert rows(typeorm_database, "SELECT to_regclass('public.alembic_version')") == [(None,)]


def test_adopt_refuses_a_database_without_the_typeorm_ledger(migrated_database):
    with pytest.raises(Refused, match="already has an alembic_version"):
        adopt(migrated_database)


def test_adopt_refuses_a_ledger_that_stops_before_the_terminal_migration(postgres, typeorm_database):
    run_sql(postgres, typeorm_database.database, "DELETE FROM migrations WHERE id = 39")
    with pytest.raises(Refused, match="found 1755778000000"):
        adopt(typeorm_database)


def test_adopt_refuses_a_ledger_past_the_terminal_migration(postgres, typeorm_database):
    run_sql(postgres, typeorm_database.database, "INSERT INTO migrations VALUES (40, 1755780000000, 'New1755780000000')")
    with pytest.raises(Refused, match="found 1755780000000"):
        adopt(typeorm_database)


def test_adopt_refuses_an_empty_database_with_no_ledger(empty_database):
    with pytest.raises(Refused, match="found no ledger"):
        adopt(empty_database)


def test_adopt_refuses_a_remote_host(typeorm_database):
    with pytest.raises(Refused, match="local"):
        adopt(typeorm_database.set(host="db.example.com"))
