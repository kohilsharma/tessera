import subprocess
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, text

from tessera.db.adopt import BASELINE_SCHEMA, REPO_DIR, live_schema
from tessera.db.engine import alembic_config
from tessera.db.guards import Refused


def test_clean_bootstrap_matches_committed_baseline_schema(empty_database, container_id, monkeypatch):
    monkeypatch.setenv("PG_CONTAINER", container_id)
    command.upgrade(alembic_config(empty_database), "head")
    assert live_schema(empty_database.database) == BASELINE_SCHEMA.read_text()


def test_bootstrap_creates_extensions_and_records_the_revision(empty_database):
    command.upgrade(alembic_config(empty_database), "head")
    with create_engine(empty_database).connect() as conn:
        extensions = set(conn.execute(text("SELECT extname FROM pg_extension")).scalars())
        assert {"vector", "pg_trgm", "uuid-ossp"} <= extensions
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001"
        assert conn.execute(text("SELECT to_regclass('public.migrations')")).scalar_one() is None


def test_baseline_has_no_downgrade(migrated_database):
    with pytest.raises(NotImplementedError):
        command.downgrade(alembic_config(migrated_database), "base")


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


def test_restore_verify_tool_is_where_adoption_expects_it():
    tool = Path(REPO_DIR / "scripts" / "restore-verify.sh")
    assert subprocess.run([str(tool), "help"], capture_output=True).returncode == 0
