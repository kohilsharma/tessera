"""`/api/v1/admin/users` (S01-08, #127): Admin-only list, read, change and delete, with the last-admin guard."""

import uuid

import pytest

from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)

URL = "/api/v1/admin/users"


@pytest.fixture
def admin(h):  # noqa: F811
    h.add_user("admin_a", role="admin", email="admin-a@example.com")
    return "admin_a"


def get(h, path="", sub="admin_a", **params):  # noqa: F811
    return h.client.get(URL + path, params=params, headers=h.headers(sub) if sub else {})


def patch(h, user_id, body, sub="admin_a"):  # noqa: F811
    return h.client.patch(f"{URL}/{user_id}", json=body, headers=h.headers(sub))


def delete(h, user_id, sub="admin_a"):  # noqa: F811
    return h.client.delete(f"{URL}/{user_id}", headers=h.headers(sub) if sub else {})


# --- access ----------------------------------------------------------------------------------

@pytest.mark.parametrize("call", [
    lambda h, uid, sub: h.client.get(URL, headers=sub),
    lambda h, uid, sub: h.client.get(f"{URL}/{uid}", headers=sub),
    lambda h, uid, sub: h.client.patch(f"{URL}/{uid}", json={"active": False}, headers=sub),
    lambda h, uid, sub: h.client.delete(f"{URL}/{uid}", headers=sub),
])
def test_signed_out_is_401_and_a_student_is_403_on_every_handler(h, admin, call):  # noqa: F811
    target = h.add_user("user_t")
    h.add_user("user_s")
    assert call(h, target, {}).status_code == 401
    res = call(h, target, h.headers("user_s"))
    assert (res.status_code, res.json()) == (403, {"error": "You do not have access to this resource"})
    assert h.sql("SELECT count(*) FROM users WHERE id = :i AND active", i=target)[0][0] == 1


# --- list -------------------------------------------------------------------------------------

def test_list_has_the_reference_envelope_and_fields_newest_first(h, admin):  # noqa: F811
    h.add_user("user_a", email="old@example.com")
    h.sql("UPDATE users SET \"createdAt\" = '2026-01-01T00:00:00.123Z' WHERE email = 'old@example.com'")
    res = get(h)
    body = res.json()
    assert res.status_code == 200
    assert [k for k in body] == ["items", "page", "pageSize", "total", "totalPages"]
    assert (body["page"], body["pageSize"], body["total"], body["totalPages"]) == (1, 20, 2, 1)
    assert [u["email"] for u in body["items"]] == ["admin-a@example.com", "old@example.com"]
    assert list(body["items"][0]) == ["id", "email", "role", "colorMode", "active", "createdAt"]
    assert body["items"][1]["createdAt"] == "2026-01-01T00:00:00.123Z"


def test_list_filters_by_role_active_and_email_text(h, admin):  # noqa: F811
    t = h.add_user("user_t", role="investor", email="filter-target@example.com", active=False)
    h.add_user("user_o", email="filter-other@example.com")
    res = get(h, role="investor", active="false", q=" TARGET ", pageSize="1")
    assert res.status_code == 200
    assert [u["id"] for u in res.json()["items"]] == [t]
    assert (res.json()["total"], res.json()["totalPages"]) == (1, 1)
    assert "passwordHash" not in res.json()["items"][0]


def test_email_search_matches_the_text_literally_not_as_a_pattern(h, admin):  # noqa: F811
    h.add_user("u1", email="a%b@example.com")
    h.add_user("u2", email="a_b@example.com")
    h.add_user("u3", email="axb@example.com")
    h.add_user("u4", email="back\\slash@example.com")
    emails = lambda q: sorted(u["email"] for u in get(h, q=q).json()["items"])  # noqa: E731
    assert emails("%") == ["a%b@example.com"]
    assert emails("_") == ["a_b@example.com"]
    assert emails("a_b") == ["a_b@example.com"]
    assert emails("\\") == ["back\\slash@example.com"]
    assert emails("AXB") == ["axb@example.com"]  # case-insensitive as before


def test_list_pages_and_reports_total_pages(h, admin):  # noqa: F811
    for n in range(4):
        h.add_user(f"user_{n}")
    body = get(h, page="2", pageSize="2").json()
    assert (body["page"], body["total"], body["totalPages"], len(body["items"])) == (2, 5, 3, 2)
    assert get(h, page="9").json()["items"] == []


@pytest.mark.parametrize("query,error", [
    ({"page": "0"}, "page must be a positive integer"),
    ({"page": "1.5"}, "page must be a positive integer"),
    ({"page": "\u0665"}, "page must be a positive integer"),  # an Arabic-Indic digit: JavaScript Number() is NaN
    ({"page": "abc", "pageSize": "-1"}, "page must be a positive integer; pageSize must be a positive integer"),
    ({"pageSize": "51"}, "pageSize must be at most 50"),
    ({"role": "owner"}, "Role must be one of: student, investor, admin"),
    ({"active": "yes"}, "active must be true or false"),
])
def test_list_rejects_bad_params_with_the_reference_message(h, admin, query, error):  # noqa: F811
    res = get(h, **query)
    assert (res.status_code, res.json()) == (422, {"error": error})


def test_list_treats_blank_filters_as_absent_and_accepts_javascript_numbers(h, admin):  # noqa: F811
    res = get(h, role="", active="", q="", page="1e0", pageSize=" 5 ")
    assert (res.status_code, res.json()["pageSize"]) == (200, 5)


def test_list_trims_the_whitespace_javascript_trims(h, admin):  # noqa: F811
    assert get(h, page="\u00a05\u3000").json()["page"] == 5  # JavaScript Number() trims Unicode spaces
    for bad in ("\u00855", "\x1c5"):  # neither is JavaScript whitespace
        assert get(h, page=bad).status_code == 422


# --- read -------------------------------------------------------------------------------------

def test_read_returns_one_user_and_404s_unknown_or_malformed_ids(h, admin):  # noqa: F811
    t = h.add_user("user_t", email="t@example.com")
    res = get(h, f"/{t}")
    assert (res.status_code, res.json()["email"], list(res.json())[-1]) == (200, "t@example.com", "createdAt")
    assert get(h, f"/{t.upper()}").status_code == 200
    for bad in (str(uuid.uuid4()), "not-a-uuid", f"{t}%0A"):  # a trailing newline is not a UUID
        res = get(h, f"/{bad}")
        assert (res.status_code, res.json()) == (404, {"error": "User not found"})


# --- change -----------------------------------------------------------------------------------

def test_patch_changes_role_and_active_and_returns_the_user(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    res = patch(h, t, {"role": "investor", "active": False})
    assert (res.status_code, res.json()["role"], res.json()["active"]) == (200, "investor", False)
    assert h.sql("SELECT role, active FROM users WHERE id = :i", i=t)[0] == ("investor", False)
    assert patch(h, t, {"active": True}).json()["active"] is True


def test_a_deactivated_users_next_request_is_refused_and_reactivation_restores_it(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    assert h.client.get("/api/v1/auth/me", headers=h.headers("user_t")).status_code == 200
    patch(h, t, {"active": False})
    res = h.client.get("/api/v1/auth/me", headers=h.headers("user_t"))
    assert (res.status_code, res.json()) == (401, {"error": "This account is deactivated"})
    patch(h, t, {"active": True})
    assert h.client.get("/api/v1/auth/me", headers=h.headers("user_t")).status_code == 200


def test_a_role_change_applies_on_the_users_next_request(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    assert get(h, sub="user_t").status_code == 403
    patch(h, t, {"role": "admin"})
    assert get(h, sub="user_t").status_code == 200
    patch(h, t, {"role": "student"})
    assert get(h, sub="user_t").status_code == 403


def test_patch_never_calls_clerk(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    h.clerk.fail = True  # a Clerk outage must not matter for role or active
    assert patch(h, t, {"role": "investor"}).status_code == 200


@pytest.mark.parametrize("body,error", [
    ({}, "Provide role or active"),
    ([], "Provide role or active"),
    ({"name": "x"}, "Provide role or active"),
    ({"role": "nope"}, "Role must be one of: student, investor, admin"),
    ({"role": None}, "Role must be one of: student, investor, admin"),
    ({"role": 1}, "Role must be one of: student, investor, admin"),
    ({"active": "no"}, "active must be a boolean"),
    ({"active": 0}, "active must be a boolean"),
    ({"role": "nope", "active": "no"}, "Role must be one of: student, investor, admin"),
])
def test_patch_rejects_bad_bodies_with_422(h, admin, body, error):  # noqa: F811
    t = h.add_user("user_t")
    res = patch(h, t, body)
    assert (res.status_code, res.json()) == (422, {"error": error})
    assert h.sql("SELECT role, active FROM users WHERE id = :i", i=t)[0] == ("student", True)


def test_patch_validates_the_body_before_it_looks_the_user_up(h, admin):  # noqa: F811
    assert patch(h, str(uuid.uuid4()), {}).status_code == 422
    assert patch(h, str(uuid.uuid4()), {"active": False}).json() == {"error": "User not found"}
    assert patch(h, "not-a-uuid", {}).status_code == 404


# --- last-admin guard -------------------------------------------------------------------------

def test_the_last_active_admin_cannot_be_demoted_or_deactivated(h, admin):  # noqa: F811
    me = h.sql("SELECT id FROM users WHERE role = 'admin'")[0][0]
    for body in ({"role": "student"}, {"role": "investor", "active": True}, {"active": False}):
        res = patch(h, me, body)
        assert res.status_code == 409 and "last active admin" in res.json()["error"]
    # An inactive admin does not count, so deleting one leaves the caller untouched.
    other = h.add_user("admin_b", role="admin", active=False)
    assert delete(h, other).status_code == 204
    assert h.sql("SELECT role, active FROM users WHERE id = :i", i=str(me))[0] == ("admin", True)


def test_the_guard_counts_only_active_admins_when_the_caller_is_not_the_target(h, admin):  # noqa: F811
    target = h.add_user("admin_b", role="admin")
    assert patch(h, target, {"role": "student"}).status_code == 200
    assert patch(h, target, {"role": "admin"}).status_code == 200
    assert patch(h, target, {"active": False}).status_code == 200
    assert delete(h, target).status_code == 204


def test_a_sole_active_admin_stays_protected_when_another_admin_is_the_caller(h, admin):  # noqa: F811
    # `admin_a` is deactivated through the second admin, leaving `admin_b` alone; `admin_b` cannot be removed by itself.
    b = h.add_user("admin_b", role="admin")
    a = h.sql("SELECT id FROM users WHERE email = 'admin-a@example.com'")[0][0]
    assert patch(h, str(a), {"active": False}, sub="admin_b").status_code == 200
    res = patch(h, b, {"active": False}, sub="admin_b")
    assert res.status_code == 409


# --- delete -----------------------------------------------------------------------------------

def test_delete_removes_the_local_user_then_the_clerk_user(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    h.sql("INSERT INTO watchlist_items (\"ownerId\", kind, value) VALUES (:o, 'sector', 'x')", o=t)
    res = delete(h, t)
    assert (res.status_code, res.content) == (204, b"")
    assert h.sql("SELECT count(*) FROM users WHERE id = :i", i=t)[0][0] == 0
    assert h.sql("SELECT count(*) FROM watchlist_items")[0][0] == 0
    assert h.clerk.deleted == ["user_t"]
    assert h.sql("SELECT count(*) FROM clerk_pending_deletions")[0][0] == 0
    assert delete(h, t).json() == {"error": "User not found"}


def test_delete_keeps_the_local_deletion_and_a_pending_record_when_clerk_fails(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    h.clerk.fail = True
    assert delete(h, t).status_code == 204
    assert h.sql("SELECT count(*) FROM users WHERE id = :i", i=t)[0][0] == 0
    rows = h.sql('SELECT "clerkUserId", reason FROM clerk_pending_deletions')
    assert [r[0] for r in rows] == ["user_t"] and rows[0][1]


def test_delete_of_a_user_with_no_clerk_user_is_local_only(h, admin):  # noqa: F811
    t = h.add_user(None)
    assert delete(h, t).status_code == 204
    assert h.clerk.deleted == []
    assert h.sql("SELECT count(*) FROM clerk_pending_deletions")[0][0] == 0


def test_an_admin_cannot_delete_themself_by_any_spelling_of_their_id(h, admin):  # noqa: F811
    me = str(h.sql("SELECT id FROM users WHERE role = 'admin'")[0][0])
    h.add_user("admin_b", role="admin")  # so the last-admin guard is not what answers
    for spelling in (me, me.upper()):
        res = delete(h, spelling)
        assert (res.status_code, res.json()) == (422, {"error": "Delete your own account from Account settings, where your password is checked"})
    assert h.sql("SELECT count(*) FROM users")[0][0] == 2


def test_delete_404s_a_malformed_id(h, admin):  # noqa: F811
    t = h.add_user("user_t")
    for bad in ("not-a-uuid", f"{t}%0A"):
        assert delete(h, bad).json() == {"error": "User not found"}
        assert patch(h, bad, {"active": False}).json() == {"error": "User not found"}
