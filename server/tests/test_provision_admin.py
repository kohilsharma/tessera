"""`tessera provision-admin`: the only way an Admin comes to exist (Admin is never self-registered)."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from tessera.auth.clerk import ClerkUser, InMemoryClerk
from tessera.auth.provision import provision_admin
from tessera.db.guards import Refused
from tessera.db.models import User  # noqa: F401  (mapping is checked in test_models)


@pytest.fixture
def engine(migrated_database: URL):
    engine = create_engine(migrated_database)
    yield engine
    engine.dispose()


def rows(engine):
    with engine.begin() as conn:
        return conn.execute(text('SELECT email, role, active, "clerkUserId", id FROM users')).fetchall()


def test_creates_an_admin_for_a_clerk_user_with_a_verified_email(engine):
    clerk = InMemoryClerk(emails={"user_boss": "Boss@Example.com"})
    result = provision_admin(engine, clerk, "user_boss", secret_key="sk_test_x", allow_live_keys=False)
    (email, role, active, clerk_id, uid), = rows(engine)
    assert (email, role, active, clerk_id) == ("boss@example.com", "admin", True, "user_boss")
    assert clerk.external_ids == {"user_boss": str(uid)}
    assert result.created


def test_promotes_an_existing_local_user_linked_to_that_clerk_user(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (email, \"passwordHash\", role, \"clerkUserId\") VALUES ('s@example.com', '!clerk', 'student', 'user_s')"))
    result = provision_admin(engine, InMemoryClerk(), "user_s", secret_key="sk_test_x", allow_live_keys=False)
    assert [r[1] for r in rows(engine)] == ["admin"] and not result.created


def test_refuses_a_clerk_user_without_a_verified_primary_email(engine):
    with pytest.raises(Refused, match="verified primary email"):
        provision_admin(engine, InMemoryClerk(emails={"user_x": None}), "user_x", secret_key="sk_test_x", allow_live_keys=False)
    assert rows(engine) == []


def test_never_links_a_local_user_by_matching_email(engine):
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (email, \"passwordHash\", role) VALUES ('same@example.com', 'x', 'student')"))
    with pytest.raises(Refused, match="already uses that email"):
        provision_admin(engine, InMemoryClerk(emails={"user_x": "same@example.com"}), "user_x", secret_key="sk_test_x", allow_live_keys=False)
    assert [r[1] for r in rows(engine)] == ["student"]


def test_refuses_live_keys_unless_the_flag_is_passed(engine):
    with pytest.raises(Refused, match="sk_live_"):
        provision_admin(engine, InMemoryClerk(), "user_x", secret_key="sk_live_abc", allow_live_keys=False)
    assert rows(engine) == []
    provision_admin(engine, InMemoryClerk(), "user_x", secret_key="sk_live_abc", allow_live_keys=True)
    assert len(rows(engine)) == 1


def test_refuses_when_no_clerk_key_is_configured(engine):
    with pytest.raises(Refused, match="CLERK_SECRET_KEY"):
        provision_admin(engine, None, "user_x", secret_key="", allow_live_keys=False)
