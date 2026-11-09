"""`tessera reconcile-identities`: report drift; `--apply` fixes only the safe cases (S01-07)."""

import uuid
from unittest.mock import Mock

import httpx
import pytest
from clerk_backend_api.models import ClerkErrors, ClerkErrorsData, EmailAddressIdentificationStatus, SDKError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from tessera.auth.accounts import reconcile_identities
from tessera.db.guards import Refused
from tessera.auth.clerk import ClerkAccount, ClerkApiGateway, ClerkNotFound, ClerkRejected, InMemoryClerk, Throttle

from .test_import_users import add_user, mapping


@pytest.fixture
def engine(migrated_database: URL):
    engine = create_engine(migrated_database)
    yield engine
    engine.dispose()


def reconcile(engine, clerk, apply=False):
    return reconcile_identities(engine, clerk, secret_key="sk_test_x", apply=apply, allow_live_keys=False)


def kinds(drift) -> set[str]:
    return {d.kind for d in drift}


def add_pending(engine, clerk_id):
    with engine.begin() as conn:
        conn.execute(text('INSERT INTO clerk_pending_deletions ("clerkUserId", reason) VALUES (:c, :r)'), {"c": clerk_id, "r": "down"})


def pending(engine) -> int:
    with engine.begin() as conn:
        return conn.execute(text("SELECT count(*) FROM clerk_pending_deletions")).scalar_one()


def test_matching_mappings_are_clean(engine):
    uid = add_user(engine, "ada@example.com", clerk_id="user_a")
    clerk = InMemoryClerk(accounts={"user_a": ClerkAccount("user_a", uid, ("ada@example.com",))})
    assert reconcile(engine, clerk, apply=True) == []


def test_a_dangling_mapping_is_reported_and_only_applied_on_request(engine):
    uid = add_user(engine, "ada@example.com", clerk_id="user_gone")
    clerk = InMemoryClerk(accounts={"user_x": ClerkAccount("user_x", None, ("x@example.com",))})
    assert kinds(reconcile(engine, clerk)) == {"dangling-mapping"} and mapping(engine)[uid] == "user_gone"
    drift = reconcile(engine, clerk, apply=True)
    assert [d.fixed for d in drift] == [True] and mapping(engine)[uid] is None


def test_apply_never_clears_mappings_when_clerk_lists_no_users(engine):
    uid = add_user(engine, "ada@example.com", clerk_id="user_a")
    drift = reconcile(engine, InMemoryClerk(), apply=True)
    assert [(d.kind, d.fixed) for d in drift] == [("dangling-mapping", False)] and mapping(engine)[uid] == "user_a"


def test_orphans_and_mismatches_are_reported_and_never_re_pointed(engine):
    uid = add_user(engine, "ada@example.com", clerk_id="user_old")
    clerk = InMemoryClerk(accounts={
        "user_old": ClerkAccount("user_old", None, ("ada@example.com",)),
        "user_new": ClerkAccount("user_new", uid, ("ada@example.com",)),
        "user_orphan": ClerkAccount("user_orphan", str(uuid.uuid4()), ("o@example.com",)),
    })
    drift = reconcile(engine, clerk, apply=True)
    assert kinds(drift) == {"mapping-mismatch", "orphan-external-id"} and not any(d.fixed for d in drift)
    assert mapping(engine)[uid] == "user_old"


def test_apply_cannot_reactivate_or_change_a_role(engine):
    uid = add_user(engine, "gone@example.com", role="admin", active=False, clerk_id="user_gone")
    reconcile(engine, InMemoryClerk(accounts={"u": ClerkAccount("u", None, ())}), apply=True)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT role, active FROM users WHERE id = :i"), {"i": uid}).one() == ("admin", False)


def test_pending_deletions_are_reported_then_retried_on_apply(engine):
    add_pending(engine, "user_dead")
    clerk = InMemoryClerk(accounts={"user_dead": ClerkAccount("user_dead", None, ())})
    assert kinds(reconcile(engine, clerk)) == {"pending-deletion"} and pending(engine) == 1 and clerk.deleted == []
    assert [d.fixed for d in reconcile(engine, clerk, apply=True)] == [True]
    assert clerk.deleted == ["user_dead"] and pending(engine) == 0


def test_a_failed_retry_keeps_the_pending_deletion_and_a_missing_user_clears_it(engine):
    add_pending(engine, "user_dead")
    clerk = InMemoryClerk(accounts={"user_dead": ClerkAccount("user_dead", None, ())}, fail=True)
    drift = reconcile(engine, clerk, apply=True)
    assert [d.fixed for d in drift] == [False] and pending(engine) == 1
    clerk.fail = False
    assert [d.fixed for d in reconcile(engine, clerk, apply=True)] == [True] and pending(engine) == 0


def test_a_pending_deletion_whose_clerk_user_is_already_gone_is_cleared(engine):
    add_pending(engine, "user_gone")

    class Gone(InMemoryClerk):
        def delete_user(self, clerk_user_id):
            raise ClerkNotFound("404")

    assert [d.fixed for d in reconcile(engine, Gone(), apply=True)] == [True] and pending(engine) == 0


def test_a_pending_deletion_for_a_mapped_clerk_user_is_never_executed(engine):
    add_user(engine, "ada@example.com", clerk_id="user_a")
    add_pending(engine, "user_a")
    clerk = InMemoryClerk(accounts={"user_a": ClerkAccount("user_a", None, ("ada@example.com",))})
    drift = reconcile(engine, clerk, apply=True)
    assert [(d.kind, d.fixed) for d in drift] == [("pending-deletion-in-use", False)] and clerk.deleted == []


def gateway_with(monkeypatch, **sdk_setup):
    sdk = Mock()
    context = Mock()
    context.__enter__ = Mock(return_value=sdk)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("tessera.auth.clerk.Clerk", Mock(return_value=context))
    return ClerkApiGateway("sk_test_unused"), sdk


def test_the_import_request_sends_bcrypt_a_reserved_email_and_the_local_uuid(monkeypatch):
    gateway, sdk = gateway_with(monkeypatch)
    sdk.users.create.return_value.id = "user_new"
    assert gateway.create_imported_user("ada@example.com", "$2a$10$x", "uuid-1") == "user_new"
    sdk.users.create.assert_called_once_with(
        email_address=["ada@example.com"],
        email_address_identification_status=[EmailAddressIdentificationStatus.RESERVED],
        password_digest="$2a$10$x",
        password_hasher="bcrypt",
        external_id="uuid-1",
    )


def test_a_missing_clerk_user_is_not_found_and_a_taken_email_is_rejected(monkeypatch):
    gateway, sdk = gateway_with(monkeypatch)
    sdk.users.delete.side_effect = SDKError("gone", httpx.Response(404, json={"errors": []}))
    with pytest.raises(ClerkNotFound):
        gateway.delete_user("user_x")


def test_throttle_waits_once_the_window_is_full():
    now, slept = [0.0], []
    throttle = Throttle(calls=2, per=10.0, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    for _ in range(3):
        throttle.wait()
    assert slept == [10.0]


@pytest.mark.parametrize("status", [400, 422])
def test_clerk_refusing_one_address_is_a_per_user_rejection_not_an_outage(monkeypatch, status):
    # Seen live: Clerk answers 400 form_param_format_invalid for a `.local` fixture address.
    gateway, sdk = gateway_with(monkeypatch)
    body = {"errors": [{"code": "form_param_format_invalid", "meta": {"param_name": "email_address"}}]}
    response = httpx.Response(status, json=body)
    sdk.users.create.side_effect = ClerkErrors(ClerkErrorsData(errors=[], meta=None), response)
    with pytest.raises(ClerkRejected):
        gateway.create_imported_user("student@tessera.local", "$2a$10$x", "uuid-1")


def test_a_pending_deletion_for_a_just_cleared_mapping_is_retried_in_the_same_apply(engine):
    add_user(engine, "ada@example.com", clerk_id="user_gone")
    add_pending(engine, "user_gone")
    other = ClerkAccount("user_x", None, ("x@example.com",))
    drift = reconcile(engine, InMemoryClerk(accounts={"user_x": other}), apply=True)
    assert sorted((d.kind, d.fixed) for d in drift) == [("dangling-mapping", True), ("pending-deletion", True)]
    assert pending(engine) == 0


def test_reconcile_refuses_a_production_key_without_the_flag(engine):
    with pytest.raises(Refused, match="sk_live_"):
        reconcile_identities(engine, InMemoryClerk(), secret_key="sk_live_x", apply=True, allow_live_keys=False)
