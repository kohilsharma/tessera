import pytest

from parity.cases import load_all, load_file


def test_an_ignore_without_a_reason_is_refused(tmp_path):
    f = tmp_path / "x.toml"
    f.write_text('[[case]]\nid = "a"\nmethod = "GET"\npath = "/p"\n[[case.ignore]]\npath = "$.id"\nreason = " "\n')
    with pytest.raises(ValueError, match="no reason"):
        load_file(f)


def test_duplicate_case_ids_are_refused(tmp_path):
    for name in ("a.toml", "b.toml"):
        (tmp_path / name).write_text('[[case]]\nid = "same"\nmethod = "GET"\npath = "/p"\n')
    with pytest.raises(ValueError, match="duplicate case ids: same"):
        load_all(tmp_path)


def test_request_id_and_content_type_are_always_compared(tmp_path):
    f = tmp_path / "t.toml"
    f.write_text('[[case]]\nid = "a"\nmethod = "GET"\npath = "/p"\nheaders = ["X-Extra"]\n')
    [case] = load_file(f)
    assert case.compared_headers == ["content-type", "x-request-id", "x-extra"]


def test_setup_sql_and_user_placeholders_load_from_the_admin_users_file():
    cases = {c.id: c for c in load_all()}
    assert cases["admin-users-patch-last-admin-409"].setup[0].startswith("UPDATE users SET active = false")
    assert cases["admin-users-delete-other-user"].path == "/api/v1/admin/users/{user:investor}"
    assert cases["admin-users-list-admin"].setup == []


def test_readers_file_loads_with_sql_placeholders_and_setup():
    cases = {c.id: c for c in load_all()}
    assert "{sql:" in cases["article-detail-student"].path
    assert cases["story-detail-admin-merge-history"].writes and cases["story-detail-admin-merge-history"].setup
    assert cases["story-detail-investor"].pending.startswith("S01-16")


def test_briefs_file_loads_uploads_and_four_write_cases():
    cases = {c.id: c for c in load_all() if c.id.startswith("briefs-")}
    assert sorted(c.id for c in cases.values() if c.writes) == [
        "briefs-cover-upload-replaces", "briefs-create-from-analysis", "briefs-delete-with-cover", "briefs-update-freeze-analysis",
    ]
    assert cases["briefs-cover-upload-over-two-mib"].files[0]["pad_to"] == 2 * 1024 * 1024 + 1 and cases["briefs-cover-upload-over-two-mib"].uploads
    boundary = cases["briefs-cover-upload-exactly-two-mib"]
    assert boundary.files[0]["pad_to"] == 2 * 1024 * 1024 and boundary.expect_status == 422
    assert boundary.uploads and boundary.tables == ["intelligence_briefs"] and not boundary.writes
    assert cases["briefs-cover-upload-no-file"].form == {"coverImage": "just text"}
    assert all(c.expect_status for c in cases.values())


def test_flashcards_file_loads_with_five_write_cases_and_every_status_stated():
    cases = {c.id: c for c in load_all() if c.id.startswith("flashcards-")}
    assert sorted(c.id for c in cases.values() if c.writes) == [
        "flashcards-delete-another-students-card", "flashcards-edit", "flashcards-make-from-analysis", "flashcards-review-rounds-half-up",
        "flashcards-search-deck",
    ]
    assert cases["flashcards-review-rounds-half-up"].setup[0].startswith("UPDATE flashcards SET repetitions = 3")
    assert cases["flashcards-all-paged-by-due-date"].query == {"page": "2", "pageSize": "5", "sort": "dueAt:asc"}
    assert all(c.expect_status for c in cases.values())
