"""`tessera import-users`: existing local accounts move to Clerk without crossing ownership (S01-07)."""

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from tessera.auth.accounts import import_users
from tessera.auth.clerk import ClerkAccount, InMemoryClerk
from tessera.db.guards import Refused
from tessera.db.models import NO_PASSWORD

DIGEST = "$2a$10$" + "a" * 53


@pytest.fixture
def engine(migrated_database: URL):
    engine = create_engine(migrated_database)
    yield engine
    engine.dispose()


def add_user(engine, email, *, role="student", active=True, digest=DIGEST, clerk_id=None) -> str:
    user_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text('INSERT INTO users (id, email, "passwordHash", role, active, "clerkUserId") VALUES (:i, :e, :p, :r, :a, :c)'),
            {"i": user_id, "e": email, "p": digest, "r": role, "a": active, "c": clerk_id},
        )
    return user_id


def mapping(engine) -> dict[str, str | None]:
    with engine.begin() as conn:
        return {str(i): c for i, c in conn.execute(text('SELECT id, "clerkUserId" FROM users'))}


def run(engine, clerk, **kwargs):
    options = dict(secret_key="sk_test_x", dry_run=False, include_fixtures=False, include_inactive=False, allow_live_keys=False)
    return import_users(engine, clerk, **{**options, **kwargs})


def actions(report) -> dict[str, str]:
    return {o.email: o.action for o in report.outcomes}


def test_imports_a_local_user_under_the_same_uuid_with_the_existing_digest(engine):
    uid = add_user(engine, "ada@example.com")
    clerk = InMemoryClerk()
    report = run(engine, clerk)
    clerk_id = mapping(engine)[uid]
    assert clerk_id and actions(report) == {"ada@example.com": "imported"}
    account = clerk.accounts[clerk_id]
    assert account.external_id == uid and account.emails == ("ada@example.com",)
    assert clerk.digests[clerk_id] == DIGEST
    assert clerk.reserved == {clerk_id}


def test_a_second_run_changes_nothing(engine):
    add_user(engine, "ada@example.com")
    clerk = InMemoryClerk()
    run(engine, clerk)
    before, accounts = mapping(engine), dict(clerk.accounts)
    report = run(engine, clerk)
    assert report.outcomes == [] and mapping(engine) == before and clerk.accounts == accounts


def test_dry_run_prints_the_plan_and_writes_nothing(engine):
    uid = add_user(engine, "ada@example.com")
    clerk = InMemoryClerk()
    report = run(engine, clerk, dry_run=True)
    assert actions(report) == {"ada@example.com": "would-import"}
    assert mapping(engine)[uid] is None and clerk.accounts == {}


def test_fixture_accounts_are_skipped_unless_asked_for(engine):
    add_user(engine, "student@tessera.local")
    clerk = InMemoryClerk()
    assert actions(run(engine, clerk)) == {"student@tessera.local": "skipped-fixture"}
    assert clerk.accounts == {}
    assert actions(run(engine, clerk, include_fixtures=True)) == {"student@tessera.local": "imported"}


@pytest.mark.parametrize("email", ["student+clerk_test@example.com", "admin-s0107+clerk_test@example.com"])
def test_python_demo_accounts_are_also_skipped_without_development_fixture_opt_in(engine, email):
    add_user(engine, email)
    clerk = InMemoryClerk()
    assert actions(run(engine, clerk)) == {email: "skipped-fixture"}
    assert clerk.accounts == {}
    with pytest.raises(Refused, match="development"):
        run(engine, clerk, include_fixtures=True, secret_key="sk_live_x", allow_live_keys=True)
    assert actions(run(engine, clerk, include_fixtures=True)) == {email: "imported"}


def test_fixtures_never_go_into_a_production_instance(engine):
    add_user(engine, "student@tessera.local")
    with pytest.raises(Refused, match="development"):
        run(engine, InMemoryClerk(), include_fixtures=True, secret_key="sk_live_x", allow_live_keys=True)


def test_inactive_users_are_skipped_unless_asked_for_and_stay_inactive(engine):
    uid = add_user(engine, "gone@example.com", active=False)
    clerk = InMemoryClerk()
    assert actions(run(engine, clerk)) == {"gone@example.com": "skipped-inactive"}
    assert actions(run(engine, clerk, include_inactive=True)) == {"gone@example.com": "imported"}
    with engine.begin() as conn:
        assert conn.execute(text("SELECT active FROM users WHERE id = :i"), {"i": uid}).scalar_one() is False


def test_refuses_a_production_key_without_the_flag_and_a_missing_key(engine):
    add_user(engine, "ada@example.com")
    with pytest.raises(Refused, match="sk_live_"):
        run(engine, InMemoryClerk(), secret_key="sk_live_x")
    with pytest.raises(Refused, match="CLERK_SECRET_KEY"):
        run(engine, None, secret_key="")
    run(engine, InMemoryClerk(), secret_key="sk_live_x", allow_live_keys=True)


def test_a_clerk_user_with_the_same_email_is_reported_not_linked(engine):
    uid = add_user(engine, "ada@example.com")
    clerk = InMemoryClerk(accounts={"user_other": ClerkAccount("user_other", None, ("ada@example.com",))})
    report = run(engine, clerk)
    assert actions(report) == {"ada@example.com": "duplicate-email"}
    assert mapping(engine)[uid] is None and list(clerk.accounts) == ["user_other"]


def test_local_emails_differing_only_by_case_are_reported_not_merged(engine):
    a, b = add_user(engine, "Ada@example.com"), add_user(engine, "ada@Example.com")
    clerk = InMemoryClerk()
    report = run(engine, clerk)
    assert actions(report) == {"Ada@example.com": "duplicate-case", "ada@Example.com": "duplicate-case"}
    assert mapping(engine) == {a: None, b: None} and clerk.accounts == {}


def test_a_digest_that_is_not_bcrypt_is_skipped(engine):
    add_user(engine, "clerk-made@example.com", digest=NO_PASSWORD)
    clerk = InMemoryClerk()
    assert actions(run(engine, clerk)) == {"clerk-made@example.com": "skipped-no-password"}
    assert clerk.accounts == {}


def test_resumes_after_a_crash_between_the_clerk_create_and_the_local_write(engine):
    uid = add_user(engine, "ada@example.com")
    clerk = InMemoryClerk(accounts={"user_made": ClerkAccount("user_made", uid, ("ada@example.com",))})
    assert actions(run(engine, clerk)) == {"ada@example.com": "resumed"}
    assert mapping(engine)[uid] == "user_made" and list(clerk.accounts) == ["user_made"]


def test_an_external_id_held_by_a_different_email_is_reported_not_linked(engine):
    uid = add_user(engine, "ada@example.com")
    clerk = InMemoryClerk(accounts={"user_x": ClerkAccount("user_x", uid, ("someone@else.com",))})
    assert actions(run(engine, clerk)) == {"ada@example.com": "external-id-taken"}
    assert mapping(engine)[uid] is None


def test_clerk_refusing_one_user_does_not_stop_the_others(engine):
    add_user(engine, "bad@example.com")
    good = add_user(engine, "good@example.com")
    clerk = InMemoryClerk(reject_emails={"bad@example.com"})
    report = run(engine, clerk)
    assert actions(report) == {"bad@example.com": "rejected", "good@example.com": "imported"}
    assert mapping(engine)[good]


def test_a_clerk_outage_stops_the_run_and_a_rerun_resumes(engine):
    first, second = add_user(engine, "a@example.com"), add_user(engine, "b@example.com")
    clerk = InMemoryClerk(fail_after=1)
    report = run(engine, clerk)
    assert report.stopped and sum(v is not None for v in mapping(engine).values()) == 1
    clerk.fail_after = None
    run(engine, clerk)
    assert all(mapping(engine)[u] for u in (first, second)) and len(clerk.accounts) == 2


def test_fixture_detection_ignores_case_and_surrounding_space(engine):
    add_user(engine, " Student@Tessera.Local ")
    clerk = InMemoryClerk()
    assert actions(run(engine, clerk)) == {" Student@Tessera.Local ": "skipped-fixture"}
    assert clerk.accounts == {}


def test_a_clerk_only_user_with_a_surviving_clerk_user_is_resumed_not_skipped(engine):
    uid = add_user(engine, "clerk-made@example.com", digest=NO_PASSWORD)
    clerk = InMemoryClerk(accounts={"user_a": ClerkAccount("user_a", uid, ("clerk-made@example.com",))})
    assert actions(run(engine, clerk)) == {"clerk-made@example.com": "resumed"} and mapping(engine)[uid] == "user_a"
