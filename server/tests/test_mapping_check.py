import pytest
from sqlalchemy import Boolean, Column, DateTime, MetaData, String, Table, Uuid, create_engine

from tessera.db.mapping_check import assert_mapping_matches_schema, mapping_problems


def users_table(**overrides):
    columns = {
        "id": Column("id", Uuid, primary_key=True),
        "email": Column("email", String, nullable=False),
        "passwordHash": Column("passwordHash", String, nullable=False),
        "role": Column("role", String, nullable=False),
        "createdAt": Column("createdAt", DateTime(timezone=True), nullable=False),
        "colorMode": Column("colorMode", String, nullable=False),
        "active": Column("active", Boolean, nullable=False),
        "clerkUserId": Column("clerkUserId", String, nullable=True),
    }
    columns.update(overrides)
    return Table("users", MetaData(), *columns.values())


@pytest.fixture
def conn(migrated_database):
    with create_engine(migrated_database).connect() as connection:
        yield connection


def test_a_matching_mapping_passes(conn):
    assert_mapping_matches_schema(conn, users_table())


def test_wrong_type_wrong_nullability_and_missing_columns_are_named(conn):
    table = users_table(
        email=Column("email", Boolean, nullable=False),
        role=Column("role", String, nullable=True),
        nickname=Column("nickname", String),
    )
    assert mapping_problems(conn, table) == [
        "users.email: mapped boolean, database character varying",
        "users.role: mapped nullable=True, database nullable=False",
        "users.nickname: no such column in the database",
    ]


def test_an_omitted_column_is_reported_unless_the_mapping_is_partial(conn):
    table = Table("users", MetaData(), Column("id", Uuid, primary_key=True))
    assert len(mapping_problems(conn, table)) == 7
    assert mapping_problems(conn, table, exhaustive=False) == []


def test_a_missing_table_is_reported(conn):
    assert mapping_problems(conn, Table("nope", MetaData(), Column("id", Uuid))) == ["table nope does not exist"]
