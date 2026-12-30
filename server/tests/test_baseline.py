import subprocess
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, text

from tessera.db.adopt import BASELINE_SCHEMA, REPO_DIR, live_schema
from tessera.db.engine import alembic_config
from tessera.db.guards import Refused, refuse_reference_database


def test_clean_bootstrap_matches_committed_baseline_schema(empty_database, container_id, monkeypatch):
    monkeypatch.setenv("PG_CONTAINER", container_id)
    command.upgrade(alembic_config(empty_database), "0001")
    with create_engine(empty_database).begin() as conn:
        actual = live_schema(conn)
    assert actual == BASELINE_SCHEMA.read_text()
    tool_schema = subprocess.run(
        [str(REPO_DIR / "scripts" / "restore-verify.sh"), "schema", empty_database.database,
         "--exclude-table", "migrations", "--exclude-table", "alembic_version"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert actual == tool_schema


def test_bootstrap_creates_extensions_and_records_the_revision(empty_database):
    command.upgrade(alembic_config(empty_database), "head")
    with create_engine(empty_database).connect() as conn:
        extensions = set(conn.execute(text("SELECT extname FROM pg_extension")).scalars())
        assert {"vector", "pg_trgm", "uuid-ossp"} <= extensions
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006"
        assert conn.execute(text("SELECT to_regclass('public.migrations')")).scalar_one() is None


def test_baseline_has_no_downgrade(migrated_database):
    with pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(migrated_database), "base")


def test_shipped_prompt_migration_preserves_existing_prompt_history(empty_database):
    command.upgrade(alembic_config(empty_database), "0003")
    engine = create_engine(empty_database)
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO prompt_templates (version, params, "isCurrent") VALUES (\'operator-v1\', \'{}\'::jsonb, false)'))
        before = conn.execute(text('SELECT row_to_json(t)::text FROM prompt_templates t')).scalars().all()
    command.upgrade(alembic_config(empty_database), "head")
    with engine.connect() as conn:
        assert conn.execute(text('SELECT row_to_json(t)::text FROM prompt_templates t')).scalars().all() == before
    engine.dispose()


def test_upgrade_refuses_a_typeorm_built_database(typeorm_database):
    with pytest.raises(RuntimeError, match="tessera-db adopt"):
        command.upgrade(alembic_config(typeorm_database), "head")


def test_two_runner_guard_refuses_a_ledger_past_the_terminal_migration(typeorm_database):
    engine = create_engine(typeorm_database)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO migrations VALUES (40, 1755780000000, 'SomethingNew1755780000000')"""))
    with pytest.raises(Refused, match="still advanced by TypeORM"):
        command.upgrade(alembic_config(typeorm_database), "head")
    with pytest.raises(Refused, match="still advanced by TypeORM"):
        command.stamp(alembic_config(typeorm_database), "0001")


def test_the_reference_database_name_is_refused(monkeypatch):
    from tessera.db.engine import to_sqlalchemy_url

    monkeypatch.delenv("TESSERA_ALLOW_REFERENCE", raising=False)
    with pytest.raises(Refused, match="reference"):
        command.upgrade(alembic_config(to_sqlalchemy_url("postgres://u:p@localhost:5433/tessera")), "head")


@pytest.mark.parametrize("parameter", ["dbname", "host", "hostaddr", "port", "service", "conninfo"])
def test_connection_routing_overrides_are_refused(parameter):
    from tessera.db.engine import to_sqlalchemy_url

    url = to_sqlalchemy_url("postgres://u:p@localhost:1/tessera_clone").set(query={parameter: "tessera"})
    with pytest.raises(Refused, match="connection-routing"):
        refuse_reference_database(url)


@pytest.mark.parametrize("operation", [command.upgrade, command.stamp])
def test_alembic_refuses_a_reference_dbname_override(operation, monkeypatch):
    from tessera.db.engine import to_sqlalchemy_url

    monkeypatch.delenv("TESSERA_ALLOW_REFERENCE", raising=False)
    url = to_sqlalchemy_url("postgres://u:p@localhost:1/tessera_clone?dbname=tessera")
    with pytest.raises(Refused, match="connection-routing"):
        operation(alembic_config(url), "0001")


@pytest.mark.parametrize("suffix", ["", "/"])
@pytest.mark.parametrize("operation", [command.upgrade, command.stamp])
def test_alembic_requires_an_explicit_database_name(operation, suffix, monkeypatch):
    from tessera.db.engine import to_sqlalchemy_url

    def unexpected_connection(*args, **kwargs):
        pytest.fail("connected before database-name validation")

    monkeypatch.setattr("sqlalchemy.create_engine", unexpected_connection)
    url = to_sqlalchemy_url(f"postgres://tessera:p@localhost:1{suffix}")
    with pytest.raises(Refused, match="explicit database name"):
        operation(alembic_config(url), "0001")


def test_restore_verify_tool_is_where_adoption_expects_it():
    tool = Path(REPO_DIR / "scripts" / "restore-verify.sh")
    assert subprocess.run([str(tool), "help"], capture_output=True).returncode == 0


def test_a_release_leaves_a_database_that_a_newer_one_migrated_as_it_is(migrated_database, capsys):
    """A rollback runs the older release's `alembic upgrade head` on the newer schema (ADR-0044); failing there would keep its API from starting."""
    engine = create_engine(migrated_database)
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    command.upgrade(alembic_config(migrated_database), "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "9999"
    engine.dispose()
    capsys.readouterr()
    command.current(alembic_config(migrated_database))  # what infra/preview/smoke.sh asks, and the sentence it accepts
    assert capsys.readouterr().out == "the database is at 9999, newer than this release's 0006: left as it is\n"


def test_threads_can_be_migrated_again_after_a_rollback_stamped_the_database_back(migrated_database):
    """v0.1.9 can't do the above, so going back to it means stamping 0005 first (infra/preview/README.md). Going forward again must work."""
    engine = create_engine(migrated_database)
    for step, revision in ((command.stamp, "0005"), (command.upgrade, "0006")):
        step(alembic_config(migrated_database), revision)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == revision
    engine.dispose()
