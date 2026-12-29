"""Identity seam: Clerk session tokens resolve to the local `users` row (S01-06, #125).

Driven over ASGI with a local test key pair, as the parity harness does. The local row is the
only source of role and active state.
"""

import time
import uuid
from unittest.mock import Mock

import jwt
import pytest
import redis
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from tessera.app import create_app
from tessera.auth.clerk import InMemoryClerk
from tessera.auth.deps import require_role
from tessera.auth.testing import SESSION_HEADER, TEST_PARTY, make_key_pair, sign_session
from tessera.auth.verifier import InvalidSession, JwtKeyVerifier
from tessera.lib.encoding import JSONResponse
from tessera.lib.routing import ExpressRoute
from tessera.settings import Settings

PRIVATE, PUBLIC = make_key_pair()


class Harness:
    def __init__(self, client: TestClient, clerk: InMemoryClerk, database: URL) -> None:
        self.client, self.clerk = client, clerk
        self._engine = create_engine(database)

    def sql(self, statement: str, **params):
        with self._engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.fetchall() if result.returns_rows else None

    def add_user(self, clerk_id: str | None, role="student", active=True, email=None) -> str:
        email = email or f"{uuid.uuid4().hex[:8]}@example.com"
        self.clerk.passwords[clerk_id] = "current-password"
        return str(self.sql(
            'INSERT INTO users (email, "passwordHash", role, active, "clerkUserId") '
            "VALUES (:e, '!clerk', :r, :a, :c) RETURNING id",
            e=email, r=role, a=active, c=clerk_id,
        )[0][0])

    def headers(self, sub: str, **claims) -> dict[str, str]:
        return {"Authorization": f"Bearer {sign_session(PRIVATE, sub, **claims)}"}


@pytest.fixture
def h(migrated_database: URL, redis_url: str):
    redis.from_url(redis_url).flushdb()
    settings = Settings(
        database_url=migrated_database.render_as_string(hide_password=False),
        redis_url=redis_url,
        test_session_public_key=PUBLIC,
        clerk_authorized_parties=TEST_PARTY,
        _env_file=None,  # server/.env may hold the founder's dev Clerk keys
    )
    clerk = InMemoryClerk()
    app = create_app(settings, clerk=clerk)
    probe = APIRouter(prefix="/api/v1", route_class=ExpressRoute)

    @probe.get("/probe/admin-only", dependencies=[Depends(require_role("admin"))])
    def admin_only():
        return JSONResponse({"ok": True})

    app.include_router(probe)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield Harness(client, clerk, migrated_database)


# --- /auth/me -----------------------------------------------------------------------------

def test_me_returns_the_local_user_for_a_valid_session(h):
    user_id = h.add_user("user_a", email="a@example.com")
    res = h.client.get("/api/v1/auth/me", headers=h.headers("user_a"))
    assert res.status_code == 200
    assert res.json() == {"id": user_id, "email": "a@example.com", "role": "student", "colorMode": "system", "active": True}
    assert list(res.json()) == ["id", "email", "role", "colorMode", "active"]


def test_me_without_a_bearer_header_is_401(h):
    res = h.client.get("/api/v1/auth/me")
    assert (res.status_code, res.json()) == (401, {"error": "Missing or malformed Authorization header"})


@pytest.mark.parametrize("make", [
    lambda: "not-a-jwt",
    lambda: sign_session(PRIVATE, "user_a", ttl=-120),
    lambda: sign_session(PRIVATE, "user_a", azp="https://evil.example"),
    lambda: sign_session(make_key_pair()[0], "user_a"),
    lambda: jwt.encode({"sub": "user_a", "azp": TEST_PARTY, "exp": int(time.time()) + 60}, "secret", algorithm="HS256", headers=SESSION_HEADER),
    lambda: jwt.encode({"sub": "user_a", "azp": TEST_PARTY}, PRIVATE, algorithm="RS256", headers=SESSION_HEADER),
    lambda: jwt.encode(jwt.decode(sign_session(PRIVATE, "user_a"), options={"verify_signature": False}), PRIVATE, algorithm="RS256"),
])
def test_me_with_a_bad_token_is_401(h, make):
    h.add_user("user_a")
    res = h.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {make()}"})
    assert (res.status_code, res.json()) == (401, {"error": "Invalid or expired token"})


def test_a_token_from_another_issuer_is_refused_when_an_issuer_is_configured(migrated_database, redis_url):
    settings = Settings(
        database_url=migrated_database.render_as_string(hide_password=False), redis_url=redis_url,
        test_session_public_key=PUBLIC, clerk_authorized_parties=TEST_PARTY, clerk_issuer="https://mine.clerk.accounts.dev", _env_file=None,
    )
    with TestClient(create_app(settings, clerk=InMemoryClerk())) as client:
        engine = create_engine(migrated_database)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (email, \"passwordHash\", role, \"clerkUserId\") VALUES ('i@example.com', '!clerk', 'student', 'user_i')"))
        mine = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sign_session(PRIVATE, 'user_i', iss='https://mine.clerk.accounts.dev')}"})
        other = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sign_session(PRIVATE, 'user_i', iss='https://other.clerk.accounts.dev')}"})
        none = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sign_session(PRIVATE, 'user_i')}"})
    assert (mine.status_code, other.status_code, none.status_code) == (200, 401, 401)


def test_a_session_with_no_local_user_is_refused_like_a_deleted_user(h):
    res = h.client.get("/api/v1/auth/me", headers=h.headers("user_nobody"))
    assert (res.status_code, res.json()) == (401, {"error": "Token identifies a user that no longer exists"})


def test_an_inactive_user_with_a_valid_session_is_refused_like_the_reference(h):
    h.add_user("user_off", active=False)
    res = h.client.get("/api/v1/auth/me", headers=h.headers("user_off"))
    assert (res.status_code, res.json()) == (401, {"error": "This account is deactivated"})


def test_a_role_change_in_the_local_row_applies_on_the_next_request(h):
    user_id = h.add_user("user_r", role="student")
    token = h.headers("user_r")
    assert h.client.get("/api/v1/probe/admin-only", headers=token).status_code == 403
    h.sql("UPDATE users SET role = 'admin' WHERE id = :i", i=user_id)
    assert h.client.get("/api/v1/probe/admin-only", headers=token).status_code == 200
    h.sql("UPDATE users SET role = 'investor' WHERE id = :i", i=user_id)
    assert h.client.get("/api/v1/probe/admin-only", headers=token).status_code == 403


def test_role_like_claims_in_the_token_do_not_grant_admin(h):
    h.add_user("user_s", role="student")
    token = h.headers("user_s", role="admin", public_metadata={"role": "admin"}, metadata={"role": "admin"}, org_role="org:admin")
    assert h.client.get("/api/v1/probe/admin-only", headers=token).status_code == 403
    assert h.client.get("/api/v1/auth/me", headers=token).json()["role"] == "student"


def test_the_cookie_is_not_a_credential(h):
    h.add_user("user_a")
    h.client.cookies.set("__session", sign_session(PRIVATE, "user_a"))
    assert h.client.get("/api/v1/auth/me").status_code == 401
    h.client.cookies.clear()


# --- POST /auth/register --------------------------------------------------------------------

def register(h, sub="user_new", body=None, **headers):
    return h.client.post("/api/v1/auth/register", json=body if body is not None else {"role": "student"},
                         headers=headers or h.headers(sub))


@pytest.mark.parametrize("role", ["student", "investor"])
def test_register_creates_the_local_user_and_links_clerk(h, role):
    h.clerk.emails["user_new"] = "New.Person@Example.com"
    res = register(h, body={"role": role})
    assert res.status_code == 201
    user = res.json()["user"]
    assert (user["email"], user["role"], user["active"], user["colorMode"]) == ("new.person@example.com", role, True, "system")
    assert "token" not in res.json()
    row = h.sql('SELECT "clerkUserId", "passwordHash" FROM users WHERE id = :i', i=user["id"])[0]
    assert row[0] == "user_new"
    assert row[1] == "!clerk"  # not a bcrypt hash, so no password can match it
    assert h.clerk.external_ids == {"user_new": user["id"]}


def test_register_defaults_to_student(h):
    assert register(h, body={}).json()["user"]["role"] == "student"


@pytest.mark.parametrize("role", ["admin", "root", 7, None])
def test_register_rejects_roles_other_than_student_and_investor(h, role):
    res = register(h, body={"role": role})
    assert (res.status_code, res.json()) == (422, {"error": "Role must be one of: student, investor"})
    assert h.sql("SELECT count(*) FROM users")[0][0] == 0


def test_register_needs_a_verified_clerk_session(h):
    res = h.client.post("/api/v1/auth/register", json={"role": "student"})
    assert res.status_code == 401


def test_register_refuses_a_second_local_account_for_the_same_clerk_user(h):
    h.add_user("user_new")
    res = register(h)
    assert (res.status_code, res.json()) == (409, {"error": "An account already exists for this sign-in"})
    assert h.sql("SELECT count(*) FROM users")[0][0] == 1


def test_register_refuses_an_email_owned_by_another_local_user(h):
    h.add_user("user_other", email="taken@example.com")
    h.clerk.emails["user_new"] = "Taken@example.com"
    res = register(h)
    assert (res.status_code, res.json()) == (409, {"error": "Email is already registered"})
    assert h.sql('SELECT count(*) FROM users WHERE "clerkUserId" = \'user_new\'')[0][0] == 0


def test_register_refuses_a_clerk_user_with_no_verified_primary_email(h):
    h.clerk.emails["user_new"] = None
    res = register(h)
    assert res.status_code == 422
    assert h.sql("SELECT count(*) FROM users")[0][0] == 0


def test_register_leaves_no_local_user_when_clerk_cannot_be_updated(h):
    h.clerk.fail = True
    res = register(h)
    assert res.status_code == 502
    assert h.sql("SELECT count(*) FROM users")[0][0] == 0


def test_register_never_links_by_matching_email(h):
    h.add_user(None, email="legacy@example.com")  # an imported user with no Clerk mapping yet
    h.clerk.emails["user_new"] = "legacy@example.com"
    assert register(h).status_code == 409
    assert h.sql('SELECT "clerkUserId" FROM users')[0][0] is None


# --- PATCH /auth/me -------------------------------------------------------------------------

def test_patch_me_sets_the_colour_mode(h):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json={"colorMode": "dark"}, headers=h.headers("user_a"))
    assert (res.status_code, res.json()["colorMode"]) == (200, "dark")


def test_patch_me_rejects_a_bad_colour_mode(h):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json={"colorMode": "sepia"}, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (422, {"error": "Colour mode must be one of: system, light, dark"})


@pytest.mark.parametrize("body", [{"role": "admin"}, {"theme": "x"}])
def test_patch_me_refuses_role_and_theme(h, body):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json=body, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (422, {"error": "Your role sets your Role Theme; neither can be changed here"})


def test_patch_me_takes_a_new_email_only_when_clerk_has_it_verified(h):
    uid = h.add_user("user_a", email="old@example.com")
    h.clerk.emails["user_a"] = "new@example.com"
    bad = h.client.patch("/api/v1/auth/me", json={"email": "other@example.com"}, headers=h.headers("user_a"))
    assert bad.status_code == 422
    ok = h.client.patch("/api/v1/auth/me", json={"email": "New@Example.com"}, headers=h.headers("user_a"))
    assert (ok.status_code, ok.json()["email"]) == (200, "new@example.com")
    assert h.sql("SELECT email FROM users WHERE id = :i", i=uid)[0][0] == "new@example.com"


def test_patch_me_refuses_an_email_owned_by_another_user(h):
    h.add_user("user_b", email="b@example.com")
    h.add_user("user_a", email="a@example.com")
    h.clerk.emails["user_a"] = "b@example.com"
    res = h.client.patch("/api/v1/auth/me", json={"email": "b@example.com"}, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (409, {"error": "Email is already registered"})


def test_patch_me_changes_the_clerk_password_without_changing_local_ownership(h):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json={"newPassword": "longenough1", "currentPassword": "current-password"}, headers=h.headers("user_a"))
    assert res.status_code == 200
    assert h.clerk.passwords["user_a"] == "longenough1"
    assert h.sql('SELECT "passwordHash" FROM users')[0][0] == "!clerk"


@pytest.mark.parametrize("body,error", [
    ({"newPassword": "longenough1"}, "Changing your password requires your current one"),
    ({"newPassword": "short", "currentPassword": "current-password"}, "New password must be at least 8 characters"),
    ({"currentPassword": 42}, "Current password must be a string"),
])
def test_patch_me_keeps_reference_password_validation(h, body, error):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json=body, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (422, {"error": error})


def test_wrong_password_cannot_partially_update_the_account(h):
    h.add_user("user_a")
    res = h.client.patch("/api/v1/auth/me", json={"currentPassword": "wrong", "newPassword": "new-password", "colorMode": "dark"}, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (401, {"error": "Current password is incorrect"})
    assert h.clerk.passwords["user_a"] == "current-password"
    assert h.sql('SELECT "colorMode" FROM users')[0][0] == "system"


def test_clerk_password_update_failure_rolls_back_local_changes(h):
    h.add_user("user_a")
    h.clerk.fail = True
    res = h.client.patch("/api/v1/auth/me", json={"currentPassword": "current-password", "newPassword": "new-password", "colorMode": "dark"}, headers=h.headers("user_a"))
    assert res.status_code == 502
    assert h.sql('SELECT "colorMode" FROM users')[0][0] == "system"


# --- DELETE /auth/me ------------------------------------------------------------------------

def delete(h, sub="user_a", password="current-password"):
    return h.client.request("DELETE", "/api/v1/auth/me", json={"currentPassword": password}, headers=h.headers(sub))


@pytest.mark.parametrize("password,status", [(None, 422), ("", 422), (42, 422), ("wrong", 401)])
def test_delete_requires_the_current_password_on_the_server(h, password, status):
    h.add_user("user_a")
    res = delete(h, password=password)
    assert res.status_code == status
    assert h.sql("SELECT count(*) FROM users")[0][0] == 1
    assert h.sql("SELECT count(*) FROM clerk_pending_deletions")[0][0] == 0
    assert h.clerk.deleted == []


@pytest.mark.parametrize("body", [{}, [], [{"currentPassword": "current-password"}]])
def test_delete_without_a_password_property_keeps_the_reference_error(h, body):
    h.add_user("user_a")
    res = h.client.request("DELETE", "/api/v1/auth/me", json=body, headers=h.headers("user_a"))
    assert (res.status_code, res.json()) == (422, {"error": "Your current password is required to delete your account"})
    assert h.sql("SELECT count(*) FROM users")[0][0] == 1

def test_delete_me_removes_the_local_user_then_the_clerk_user(h):
    uid = h.add_user("user_a")
    h.sql("INSERT INTO watchlist_items (\"ownerId\", kind, value) VALUES (:o, 'sector', 'x')", o=uid)
    res = delete(h)
    assert res.status_code == 204
    assert h.sql("SELECT count(*) FROM users")[0][0] == 0
    assert h.sql("SELECT count(*) FROM watchlist_items")[0][0] == 0  # owned rows cascade
    assert h.clerk.deleted == ["user_a"]
    assert h.sql("SELECT count(*) FROM clerk_pending_deletions")[0][0] == 0


def test_delete_me_records_a_pending_deletion_when_clerk_fails(h):
    h.add_user("user_a")
    h.clerk.fail = True
    res = delete(h)
    assert res.status_code == 204
    assert h.sql("SELECT count(*) FROM users")[0][0] == 0
    rows = h.sql('SELECT "clerkUserId", reason FROM clerk_pending_deletions')
    assert [r[0] for r in rows] == ["user_a"] and rows[0][1]


def test_deletion_intent_is_durable_before_the_clerk_call(h, monkeypatch):
    def interrupted(sub):
        assert h.sql("SELECT count(*) FROM users")[0][0] == 0
        assert h.sql('SELECT "clerkUserId" FROM clerk_pending_deletions')[0][0] == sub
        raise RuntimeError("process interrupted")
    monkeypatch.setattr(h.clerk, "delete_user", interrupted)
    assert delete(h).status_code == 401  # no account exists yet
    h.add_user("user_a")
    assert delete(h).status_code == 204
    assert h.sql("SELECT count(*) FROM clerk_pending_deletions")[0][0] == 1


def test_delete_me_refuses_to_remove_the_last_active_admin(h):
    h.add_user("user_admin", role="admin")
    res = delete(h, "user_admin")
    assert res.status_code == 409
    assert res.json()["error"].startswith("This is the last active admin")
    assert h.clerk.deleted == []


def test_delete_me_is_allowed_when_another_admin_remains(h):
    h.add_user("user_admin", role="admin")
    h.add_user("user_admin2", role="admin")
    assert delete(h, "user_admin").status_code == 204


@pytest.mark.parametrize("token", ["oat_invalid", "m2m_invalid", "ak_invalid", "mt_invalid"])
def test_non_session_tokens_are_refused_without_network_calls(monkeypatch, token):
    client = Mock(side_effect=AssertionError("verification must be offline"))
    monkeypatch.setattr("httpx.Client", client)
    with pytest.raises(InvalidSession):
        JwtKeyVerifier(PUBLIC, [TEST_PARTY]).verify(token)
    client.assert_not_called()


# --- test sessions cannot meet real keys ------------------------------------------------------

@pytest.mark.parametrize("real", [{"clerk_secret_key": "sk_test_abc"}, {"clerk_jwt_key": PUBLIC}])
def test_test_sessions_cannot_be_enabled_beside_a_real_clerk_key(real):
    with pytest.raises(ValueError, match="never enabled with real Clerk keys"):
        Settings(database_url="postgres://x:x@localhost:1/t", redis_url="redis://localhost:1", test_session_public_key=PUBLIC, _env_file=None, **real)


@pytest.mark.parametrize("key", [{"clerk_jwt_key": PUBLIC}, {"test_session_public_key": PUBLIC}])
def test_a_verifier_without_authorized_parties_refuses_to_start(key):
    # Clerk skips the azp check when given no parties; an empty setting must not mean "any origin".
    with pytest.raises(ValueError, match="CLERK_AUTHORIZED_PARTIES is empty"):
        Settings(database_url="postgres://x:x@localhost:1/t", redis_url="redis://localhost:1", _env_file=None, **key)


def test_app_startup_fails_with_test_sessions_and_a_real_key(monkeypatch, migrated_database, redis_url):
    monkeypatch.setenv("DATABASE_URL", migrated_database.render_as_string(hide_password=False))
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("TEST_SESSION_PUBLIC_KEY", PUBLIC)
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test_abc")
    with pytest.raises(ValueError):
        create_app(Settings(_env_file=None))


def test_an_app_with_no_identity_configured_refuses_every_token(migrated_database, redis_url):
    app = create_app(Settings(database_url=migrated_database.render_as_string(hide_password=False), redis_url=redis_url, _env_file=None))
    with TestClient(app) as client:
        res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {sign_session(PRIVATE, 'x')}"})
    assert res.status_code == 401
