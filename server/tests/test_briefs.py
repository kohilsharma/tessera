"""Briefs and cover images (S01-17, #136).

Ports of `backend/tests/briefs.test.ts`, plus the refusals the reference's tests never reach (multer's order, the owner guard on
each handler, `updatedAt`). Uploads go to a temp directory, never to `backend/uploads/`. `parity/cases/briefs.toml` (until 43ce581) compared the
same handlers with Express on a restored copy of the corpus.
"""

import base64
import hashlib
import json
import uuid

import pytest

from tessera.lib.image_validation import sniff_image_type
from tessera.storage import LocalDiskFileStorageProvider
from tests.test_auth import h  # noqa: F401
from tests.test_generation import Gen, high_limit  # noqa: F401
from tests.test_readers import API, corpus  # noqa: F401

MISSING = "00000000-0000-4000-8000-000000000000"
MISSING_STORY = "00000000-0000-4000-8000-000000000001"
# 68 bytes, 1x1 transparent: real magic bytes, small enough to keep in the file.
TINY_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
STUDENT_SUB, INVESTOR_SUB, ADMIN_SUB = "user_s", "user_i", "user_a"
MiB = 1024 * 1024


@pytest.fixture
def uploads(h, tmp_path):  # noqa: F811
    h.client.app.state.storage = LocalDiskFileStorageProvider(str(tmp_path))
    return tmp_path


@pytest.fixture
def world(high_limit, h, corpus, uploads):  # noqa: F811
    """A Story with two accepted Articles (so `/briefs` has something to point at), and a `Gen` for completed runs."""
    publisher = corpus.publisher("briefs.example", name="Briefs Publisher")
    story = corpus.story("Briefs Story", category="technology")
    corpus.article(publisher, story, title="Briefs Article One")
    corpus.article(publisher, story, title="Briefs Article Two")
    world = Gen(h, corpus)
    world.brief_story = story
    return world


def call(h, method, path, sub=STUDENT_SUB, **kw):  # noqa: F811
    return h.client.request(method, API + path, headers=h.headers(sub) if sub else {}, **kw)


def make(world, sub=STUDENT_SUB, **body):
    body = {"title": "My Brief", "category": "technology", "storyId": world.brief_story, **body}
    res = call(world.h, "POST", "/briefs", sub, json=body)
    assert res.status_code == 201, res.text
    return res.json()


def upload(h, brief_id, content=TINY_PNG, name="cover.png", mime="image/png", sub=STUDENT_SUB, field="coverImage"):  # noqa: F811
    return call(h, "POST", f"/briefs/{brief_id}/cover-image", sub, files={field: (name, content, mime)})


def completed_run(world, sub=STUDENT_SUB):
    story, _ = world.story()
    body = world.post(story, sub).json()
    assert body["status"] == "completed", body
    return story, body["id"], len(body["evidence"])


def stored(root):
    return sorted(p.name for p in root.iterdir())


# --- access ---------------------------------------------------------------------------------------------------------------------

ROUTES = [
    ("GET", "/briefs"), ("POST", "/briefs"), ("GET", f"/briefs/{MISSING}"), ("PATCH", f"/briefs/{MISSING}"),
    ("DELETE", f"/briefs/{MISSING}"), ("GET", f"/briefs/{MISSING}/cover-image"), ("POST", f"/briefs/{MISSING}/cover-image"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_handler_is_401_signed_out_and_403_to_an_admin_before_the_id_is_looked_at(h, corpus, uploads, method, path):  # noqa: F811
    assert call(h, method, path, sub=None).status_code == 401
    assert call(h, method, path, sub=ADMIN_SUB).json() == {"error": "You do not have access to this resource"}
    assert call(h, method, path, sub=ADMIN_SUB).status_code == 403


def test_an_admin_is_refused_a_brief_without_guarding_other_endpoints(world):
    h = world.h  # noqa: F811
    res = call(h, "POST", "/briefs", ADMIN_SUB, json={"title": "Admins own no Briefs", "category": "technology", "storyId": world.brief_story})
    assert res.status_code == 403
    assert call(h, "GET", "/search", ADMIN_SUB, params={"q": "briefs"}).status_code == 200


# --- create ---------------------------------------------------------------------------------------------------------------------

def test_a_brief_on_a_story_is_owned_by_the_caller_and_defaults_note_and_capacity(world):
    res = call(world.h, "POST", "/briefs", json={"title": "My Brief", "category": "technology", "storyId": world.brief_story})
    body = res.json()
    assert res.status_code == 201
    assert list(body) == [
        "id", "title", "note", "category", "articleCapacityLimit", "coverImageKey", "coverImageUrl", "story", "generationRunId",
        "ownerId", "articleCount", "createdAt", "updatedAt",
    ]
    assert body["note"] is None and body["articleCapacityLimit"] == 20 and body["articleCount"] == 0
    assert body["coverImageKey"] is None and body["coverImageUrl"] is None and body["generationRunId"] is None
    assert body["story"] == {"id": world.brief_story, "slug": body["story"]["slug"], "title": "Briefs Story"}
    assert body["ownerId"] == world.h.sql("SELECT id FROM users WHERE \"clerkUserId\" = 'user_s'")[0][0].__str__()
    assert body["createdAt"].endswith("Z") and body["updatedAt"].endswith("Z")


@pytest.mark.parametrize(("body", "message"), [
    ({"title": "x", "category": "technology"}, "storyId is required and must be a Story id"),
    ({"title": "x", "category": "technology", "storyId": "not-a-uuid"}, "storyId is required and must be a Story id"),
    ({"title": "x", "category": "technology", "storyId": 7}, "storyId is required and must be a Story id"),
    ({"title": "x", "category": "technology", "storyId": MISSING_STORY}, "storyId must reference an existing Story"),
    ({"category": "technology"}, "title is required"),
    ({"title": "    \t", "category": "technology"}, "title is required"),
    ({"title": 5, "category": "technology"}, "title is required"),
    ({"title": "x", "category": "cooking"}, "category must be one of: politics, business, technology, science, health, world, sports, entertainment"),
    ({"title": "x"}, "category must be one of: politics, business, technology, science, health, world, sports, entertainment"),
    ({"title": "x", "category": "technology", "articleCapacityLimit": 0}, "articleCapacityLimit must be a positive integer"),
    ({"title": "x", "category": "technology", "articleCapacityLimit": True}, "articleCapacityLimit must be a positive integer"),
    ({"title": "x", "category": "technology", "articleCapacityLimit": 1.5}, "articleCapacityLimit must be a positive integer"),
    ({"title": "x", "category": "technology", "articleCapacityLimit": "5"}, "articleCapacityLimit must be a positive integer"),
    ({"title": "x", "category": "technology", "note": 5}, "note must be a string or null"),
    ({"title": "", "category": "cooking", "articleCapacityLimit": -1, "note": []},
     "title is required; note must be a string or null; category must be one of: politics, business, technology, science, health, "
     "world, sports, entertainment; articleCapacityLimit must be a positive integer"),
])
def test_an_invalid_brief_is_422_in_the_house_shape(world, body, message):
    if "storyId" not in body and message != "storyId is required and must be a Story id":
        body = {**body, "storyId": world.brief_story}
    res = call(world.h, "POST", "/briefs", json=body)
    assert (res.status_code, res.json()) == (422, {"error": message})


def test_a_whole_number_written_as_a_float_is_a_valid_capacity_and_a_title_is_stored_as_sent(world):
    brief = make(world, title="  Padded  ", articleCapacityLimit=20.0, note="a note")
    assert (brief["title"], brief["articleCapacityLimit"], brief["note"]) == ("  Padded  ", 20, "a note")


def test_a_body_that_is_not_an_object_is_an_empty_one(world):
    assert call(world.h, "POST", "/briefs", json=[1]).json() == {"error": "storyId is required and must be a Story id"}
    assert call(world.h, "POST", "/briefs").json() == {"error": "storyId is required and must be a Story id"}


# --- saving an analysis ---------------------------------------------------------------------------------------------------------

def test_saving_an_analysis_takes_the_runs_story_and_counts_the_frozen_evidence(world):
    story, run_id, evidence = completed_run(world)
    res = call(world.h, "POST", "/briefs", json={"generationRunId": run_id})
    body = res.json()
    assert res.status_code == 201
    # Saving pre-fills what a hand-made Brief states: the Story's own title and category, and the default capacity.
    assert (body["title"], body["category"], body["articleCapacityLimit"], body["note"]) == ("Pilot line", "world", 20, None)
    assert (body["story"]["id"], body["generationRunId"], body["articleCount"]) == (story, run_id, evidence)

    detail = call(world.h, "GET", f"/briefs/{body['id']}").json()
    assert list(detail)[-2:] == ["story", "analysis"] or list(detail)[-1] == "analysis"
    assert detail["story"]["id"] == story and detail["story"]["articleCount"] == 2
    assert set(detail["story"]) == {
        "id", "slug", "title", "summary", "category", "firstSeenAt", "lastSeenAt", "lastUpdatedAt", "articleCount", "coverageSpectrum",
    }
    assert detail["analysis"]["id"] == run_id and detail["analysis"]["status"] == "completed" and len(detail["analysis"]["evidence"]) == evidence
    assert detail["articleCount"] == evidence


def test_what_the_caller_sends_wins_over_the_prefill(world):
    _, run_id, _ = completed_run(world)
    body = call(world.h, "POST", "/briefs", json={"generationRunId": run_id, "title": "Mine", "note": "n", "articleCapacityLimit": 9, "category": "science"}).json()
    assert (body["title"], body["note"], body["articleCapacityLimit"], body["category"]) == ("Mine", "n", 9, "science")


def test_null_generation_run_id_means_a_hand_made_brief(world):
    brief = make(world, generationRunId=None)
    assert brief["generationRunId"] is None


@pytest.mark.parametrize(("extra", "message"), [
    ({"storyId": "{other}"}, "storyId must match the Story this analysis was generated for"),
    ({"storyId": "{upper}"}, "storyId must match the Story this analysis was generated for"),
    ({"storyId": 5}, "storyId must match the Story this analysis was generated for"),
    ({"articleCapacityLimit": 1}, "articleCapacityLimit cannot be below the {n} evidence row(s) this analysis carries"),
])
def test_an_analysis_refuses_a_disagreeing_story_or_a_capacity_below_its_evidence(world, extra, message):
    story, run_id, evidence = completed_run(world)
    extra = {k: (world.brief_story if v == "{other}" else story.upper() if v == "{upper}" else v) for k, v in extra.items()}
    res = call(world.h, "POST", "/briefs", json={"generationRunId": run_id, **extra})
    assert (res.status_code, res.json()) == (422, {"error": message.format(n=evidence)})
    assert world.h.sql("SELECT count(*) FROM intelligence_briefs")[0][0] == 0


def test_only_a_completed_analysis_under_the_callers_own_lens_can_be_saved(world):
    _, student_run, _ = completed_run(world)
    story, _ = world.story()
    investor_run = world.post(story, INVESTOR_SUB).json()["id"]
    failed = world.h.sql(
        "INSERT INTO generation_runs (\"storyId\", \"evidenceSetId\", lens, \"promptVersion\", status, \"failureCode\", provider, model, \"startedAt\", \"completedAt\") "
        "SELECT \"storyId\", \"evidenceSetId\", lens, \"promptVersion\", 'failed', 'provider_error', provider, model, \"startedAt\", \"completedAt\" FROM generation_runs WHERE id = :r RETURNING id",
        r=student_run,
    )[0][0]
    for run_id, message in [
        (investor_run, "This analysis was written for a different Lens than your own"),
        (str(failed), "Only a completed analysis can be used"),
        (MISSING, "generationRunId must reference an existing analysis"),
        ("not-a-uuid", "generationRunId must be a valid analysis id"),
        (5, "generationRunId must be a valid analysis id"),
    ]:
        res = call(world.h, "POST", "/briefs", json={"generationRunId": run_id})
        assert (res.status_code, res.json()) == (422, {"error": message}), run_id


def test_an_analysis_missing_its_frozen_provenance_cannot_be_saved(world):
    _, run_id, _ = completed_run(world)
    world.h.sql('UPDATE evidence_set_articles SET "titleSnapshot" = NULL, "urlSnapshot" = NULL, "publishedAtSnapshot" = NULL, "analysisTextModeSnapshot" = NULL, '
                '"publisherIdSnapshot" = NULL, "publisherNameSnapshot" = NULL, "publisherDomainSnapshot" = NULL')
    res = call(world.h, "POST", "/briefs", json={"generationRunId": run_id})
    assert (res.status_code, res.json()) == (422, {"error": "This analysis is missing its frozen provenance and cannot be saved"})


def test_a_saved_analysis_keeps_rendering_after_its_story_is_analysed_again(world):
    story, run_id, _ = completed_run(world)
    brief = call(world.h, "POST", "/briefs", json={"generationRunId": run_id}).json()
    world.h.sql("UPDATE articles SET \"analysisText\" = 'Replacement text.' WHERE \"storyId\" = :s", s=story)
    assert world.post(story).json()["reused"] is False
    assert call(world.h, "GET", f"/briefs/{brief['id']}").json()["analysis"]["id"] == run_id


# --- ownership and lifecycle ----------------------------------------------------------------------------------------------------

def test_another_owners_brief_is_403_on_every_handler_and_a_missing_one_is_404(world):
    brief = make(world)
    upload(world.h, brief["id"])
    for method, path, kw in [
        ("GET", f"/briefs/{brief['id']}", {}), ("PATCH", f"/briefs/{brief['id']}", {"json": {"title": "Hijacked"}}),
        ("DELETE", f"/briefs/{brief['id']}", {}), ("GET", f"/briefs/{brief['id']}/cover-image", {}),
        ("POST", f"/briefs/{brief['id']}/cover-image", {"files": {"coverImage": ("c.png", TINY_PNG, "image/png")}}),
    ]:
        res = call(world.h, method, path, INVESTOR_SUB, **kw)
        assert (res.status_code, res.json()) == (403, {"error": "You do not have access to this Brief"}), (method, path)
    for brief_id in (MISSING, "not-a-uuid", brief["id"][:-1]):
        for method, suffix in [("GET", ""), ("PATCH", ""), ("DELETE", ""), ("GET", "/cover-image"), ("POST", "/cover-image")]:
            res = call(world.h, method, f"/briefs/{brief_id}{suffix}", STUDENT_SUB)
            assert (res.status_code, res.json()) == (404, {"error": "Brief not found"}), (method, brief_id, suffix)
    row = world.h.sql('SELECT title, "coverImageKey" FROM intelligence_briefs')[0]
    assert row[0] == "My Brief" and row[1] is not None


def test_the_owner_reads_updates_and_deletes_their_brief_and_an_upper_case_id_is_the_same_id(world):
    brief = make(world, title="CRUD Brief", note="initial note", category="science")
    read = call(world.h, "GET", f"/briefs/{brief['id'].upper()}")
    assert read.status_code == 200
    # A Brief made by hand holds no generation, and says so rather than omitting the field.
    assert read.json()["note"] == "initial note" and read.json()["generationRunId"] is None and read.json()["analysis"] is None
    assert read.json()["articleCount"] == 0 and read.json()["story"]["id"] == world.brief_story
    updated = call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"title": "CRUD Brief Renamed", "note": None})
    assert (updated.status_code, updated.json()["title"], updated.json()["note"]) == (200, "CRUD Brief Renamed", None)
    deleted = call(world.h, "DELETE", f"/briefs/{brief['id']}")
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert call(world.h, "GET", f"/briefs/{brief['id']}").status_code == 404


def test_updated_at_moves_on_every_change_and_stays_put_for_an_empty_patch(world):
    brief = make(world)
    original_created = world.h.sql('SELECT "createdAt" FROM intelligence_briefs WHERE id = :i', i=brief["id"])[0][0]

    def stamp():
        created, updated = world.h.sql('SELECT "createdAt", "updatedAt" FROM intelligence_briefs WHERE id = :i', i=brief["id"])[0]
        assert created == original_created
        assert created.microsecond % 1000 == updated.microsecond % 1000 == 0
        return updated

    first = stamp()
    assert call(world.h, "PATCH", f"/briefs/{brief['id']}", json={}).json()["title"] == "My Brief"
    assert stamp() == first
    assert call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"note": "x"}).status_code == 200
    second = stamp()
    assert second > first
    assert upload(world.h, brief["id"]).status_code == 200
    assert stamp() > second


@pytest.mark.parametrize(("body", "message"), [
    ({"storyId": MISSING_STORY}, "A Brief's Story is fixed when it is made"),
    ({"storyId": None}, "A Brief's Story is fixed when it is made"),
    ({"title": "  "}, "title is required"),
    ({"category": "cooking"}, "category must be one of: politics, business, technology, science, health, world, sports, entertainment"),
    ({"articleCapacityLimit": 0}, "articleCapacityLimit must be a positive integer"),
    ({"note": 3}, "note must be a string or null"),
    ({"generationRunId": 5}, "generationRunId must be a valid analysis id"),
    ({"generationRunId": MISSING}, "generationRunId must reference an existing analysis"),
])
def test_an_invalid_update_is_422_and_changes_nothing(world, body, message):
    brief = make(world)
    res = call(world.h, "PATCH", f"/briefs/{brief['id']}", json=body)
    assert (res.status_code, res.json()) == (422, {"error": message})
    assert world.h.sql("SELECT title, note, category FROM intelligence_briefs")[0] == ("My Brief", None, "technology")


def test_a_brief_cannot_freeze_another_storys_analysis(world):
    brief = make(world)
    _, run_id, _ = completed_run(world)
    res = call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"generationRunId": run_id})
    assert (res.status_code, res.json()) == (422, {"error": "A Brief can only freeze an analysis of its own Story"})


def test_a_brief_can_freeze_detach_and_resize_around_its_analysis(world):
    story, run_id, evidence = completed_run(world)
    brief = call(world.h, "POST", "/briefs", json={"generationRunId": run_id}).json()
    below = call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"articleCapacityLimit": evidence - 1})
    assert (below.status_code, below.json()) == (
        422, {"error": f"articleCapacityLimit cannot be below the {evidence} evidence row(s) this Brief's analysis carries"})
    assert call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"articleCapacityLimit": evidence}).json()["articleCapacityLimit"] == evidence
    detached = call(world.h, "PATCH", f"/briefs/{brief['id']}", json={"generationRunId": None}).json()
    assert (detached["generationRunId"], detached["articleCount"]) == (None, 0)
    # By hand the Brief is on a Story with a run of its own: freezing it needs room for its evidence.
    own = call(world.h, "POST", "/briefs", json={"title": "Own", "category": "world", "storyId": story}).json()
    call(world.h, "PATCH", f"/briefs/{own['id']}", json={"articleCapacityLimit": 1})
    res = call(world.h, "PATCH", f"/briefs/{own['id']}", json={"generationRunId": run_id})
    assert (res.status_code, res.json()) == (422, {"error": f"articleCapacityLimit cannot be below the {evidence} evidence row(s) this analysis carries"})
    refrozen = call(world.h, "PATCH", f"/briefs/{own['id']}", json={"generationRunId": run_id, "articleCapacityLimit": 10}).json()
    assert (refrozen["generationRunId"], refrozen["articleCount"]) == (run_id, evidence)


def test_the_list_holds_only_the_callers_briefs_each_with_its_story(world):
    make(world, title="A's Brief", category="world")
    make(world, INVESTOR_SUB, title="B's Brief", category="world")
    listed = call(world.h, "GET", "/briefs").json()
    assert [b["title"] for b in listed["items"]] == ["A's Brief"]
    assert listed["items"][0]["story"]["title"] == "Briefs Story"
    assert {k: listed[k] for k in ("page", "pageSize", "total", "totalPages")} == {"page": 1, "pageSize": 20, "total": 1, "totalPages": 1}


def test_the_list_sorts_filters_and_pages_with_the_shared_list_contract(world):
    for title, category in [("b", "world"), ("c", "science"), ("a", "world")]:
        make(world, title=title, category=category)
    world.h.sql("UPDATE intelligence_briefs SET \"createdAt\" = '2026-01-01T00:00:00Z' WHERE title = 'b'")
    world.h.sql("UPDATE intelligence_briefs SET \"createdAt\" = '2026-01-02T00:00:00Z' WHERE title = 'c'")
    world.h.sql("UPDATE intelligence_briefs SET \"createdAt\" = '2026-01-03T00:00:00Z' WHERE title = 'a'")

    def titles(**params):
        res = call(world.h, "GET", "/briefs", params=params)
        assert res.status_code == 200, res.text
        return [b["title"] for b in res.json()["items"]]

    assert titles() == ["a", "c", "b"]
    assert titles(sort="title:asc") == ["a", "b", "c"]
    assert titles(category="world", sort="createdAt:asc") == ["b", "a"]
    assert titles(dateFrom="2026-01-02", dateTo="2026-01-02") == ["c"]
    paged = call(world.h, "GET", "/briefs", params={"pageSize": 2, "page": 2}).json()
    assert ([b["title"] for b in paged["items"]], paged["total"], paged["totalPages"]) == (["b"], 3, 2)
    bad = call(world.h, "GET", "/briefs", params={"sort": "nope", "pageSize": 99})
    assert (bad.status_code, bad.json()) == (422, {"error": "pageSize must be at most 50; sort field must be one of: createdAt, updatedAt, title"})


def test_the_list_counts_each_briefs_frozen_evidence(world):
    _, run_id, evidence = completed_run(world)
    call(world.h, "POST", "/briefs", json={"generationRunId": run_id})
    make(world, title="By hand")
    counts = {b["title"]: b["articleCount"] for b in call(world.h, "GET", "/briefs").json()["items"]}
    assert counts == {"Pilot line": evidence, "By hand": 0}


# --- cover images ---------------------------------------------------------------------------------------------------------------

def test_a_valid_png_is_stored_under_a_server_made_key_and_served_back_to_its_owner_alone(world, uploads):
    brief = make(world)
    res = upload(world.h, brief["id"], name="../../evil.png")
    body = res.json()
    assert res.status_code == 200
    assert body["coverImageKey"].startswith(f"{brief['id']}-") and body["coverImageKey"].endswith(".png")
    assert body["coverImageUrl"] == f"/api/v1/briefs/{brief['id']}/cover-image"
    assert stored(uploads) == [body["coverImageKey"]]
    served = call(world.h, "GET", body["coverImageUrl"][len("/api/v1"):])
    assert (served.status_code, served.headers["content-type"], served.content) == (200, "image/png", TINY_PNG)
    assert served.headers["etag"].startswith('W/"')
    assert call(world.h, "GET", body["coverImageUrl"][len("/api/v1"):], sub=None).status_code == 401
    assert call(world.h, "GET", body["coverImageUrl"][len("/api/v1"):], sub=INVESTOR_SUB).status_code == 403


@pytest.mark.parametrize(("content", "kind", "mime"), [
    (b"\xff\xd8\xff\xe0" + b"x" * 20, "jpeg", "image/jpeg"),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"x" * 20, "webp", "image/webp"),
])
def test_jpeg_and_webp_are_stored_under_their_sniffed_extension_whatever_the_file_was_called(world, uploads, content, kind, mime):
    brief = make(world)
    res = upload(world.h, brief["id"], content, name="cover.png", mime=mime)
    assert res.json()["coverImageKey"].endswith(f".{kind}")
    assert call(world.h, "GET", f"/briefs/{brief['id']}/cover-image").headers["content-type"] == mime


def test_the_type_is_sniffed_from_the_bytes_never_from_what_the_client_said(world, uploads):
    brief = make(world)
    res = upload(world.h, brief["id"], b"\xff\xd8\xff\xe0" + b"x" * 20, name="cover.png", mime="image/png")
    assert res.json()["coverImageKey"].endswith(".jpeg")


def test_a_brief_with_no_cover_image_is_404(world):
    brief = make(world)
    res = call(world.h, "GET", f"/briefs/{brief['id']}/cover-image")
    assert (res.status_code, res.json()) == (404, {"error": "Brief has no cover image"})


def test_a_row_whose_file_is_gone_is_404_not_a_fault(world, uploads):
    brief = make(world)
    key = upload(world.h, brief["id"]).json()["coverImageKey"]
    (uploads / key).unlink()
    assert call(world.h, "GET", f"/briefs/{brief['id']}/cover-image").status_code == 404


def test_replacing_a_cover_image_deletes_the_previous_file(world, uploads):
    brief = make(world)
    first = upload(world.h, brief["id"]).json()
    second = upload(world.h, brief["id"]).json()
    assert second["coverImageKey"] != first["coverImageKey"]
    assert stored(uploads) == [second["coverImageKey"]]
    assert call(world.h, "GET", second["coverImageUrl"][len("/api/v1"):]).status_code == 200


def test_deleting_a_brief_deletes_its_cover_image_file(world, uploads):
    brief = make(world)
    key = upload(world.h, brief["id"]).json()["coverImageKey"]
    other = make(world, title="Other")
    other_key = upload(world.h, other["id"]).json()["coverImageKey"]
    assert call(world.h, "DELETE", f"/briefs/{brief['id']}").status_code == 204
    assert stored(uploads) == [other_key] and key not in stored(uploads)


def test_one_byte_below_two_mib_passes_and_the_limit_and_above_are_refused(world, uploads):
    brief = make(world)
    assert upload(world.h, brief["id"], TINY_PNG + b"\0" * (2 * MiB - len(TINY_PNG) - 1)).status_code == 200
    key = world.h.sql("SELECT \"coverImageKey\" FROM intelligence_briefs")[0][0]
    for size in (2 * MiB, 2 * MiB + 1):
        res = upload(world.h, brief["id"], TINY_PNG + b"\0" * (size - len(TINY_PNG)))
        assert (res.status_code, res.json()) == (422, {"error": "File too large"})
        assert world.h.sql("SELECT \"coverImageKey\" FROM intelligence_briefs")[0][0] == key and stored(uploads) == [key]


def test_a_body_far_over_the_limit_is_refused_from_its_header(world, uploads):
    brief = make(world)
    res = upload(world.h, brief["id"], TINY_PNG + b"\0" * (11 * MiB))
    assert (res.status_code, res.json()) == (422, {"error": "File too large"})
    assert stored(uploads) == []


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"content": b"not an image", "name": "cover.txt", "mime": "text/plain"}, "coverImage must be a JPEG, PNG, or WEBP image"),
    ({"content": b"not actually a png", "name": "cover.png", "mime": "image/png"}, "coverImage must be a JPEG, PNG, or WEBP image"),
    ({"content": TINY_PNG, "name": "cover.png", "mime": "image/gif"}, "coverImage must be a JPEG, PNG, or WEBP image"),
    ({"content": b"", "name": "cover.png", "mime": "image/png"}, "coverImage must be a JPEG, PNG, or WEBP image"),
    ({"content": TINY_PNG, "name": "cover.png", "mime": "image/png", "field": "avatar"}, "Unexpected field"),
])
def test_an_invalid_upload_is_422_and_leaves_nothing_behind(world, uploads, kwargs, message):
    brief = make(world)
    res = upload(world.h, brief["id"], **kwargs)
    assert (res.status_code, res.json()) == (422, {"error": message})
    assert stored(uploads) == [] and world.h.sql("SELECT \"coverImageKey\" FROM intelligence_briefs")[0][0] is None


def test_a_media_type_with_parameters_and_in_any_case_is_the_type_it_names(world, uploads):
    brief = make(world)
    assert upload(world.h, brief["id"], mime="IMAGE/PNG; charset=binary").status_code == 200


def test_no_file_is_a_422_whether_the_field_is_missing_text_or_not_multipart_at_all(world, uploads):
    brief = make(world)
    url = f"/briefs/{brief['id']}/cover-image"
    required = {"error": "coverImage file is required"}
    for kw in (
        {"files": {"other": ("", b"", "application/octet-stream")}} | {"data": {"x": "y"}},
        {"data": {"coverImage": "just text"}, "files": {"x": ("", b"")}},
        {"json": {"coverImage": "x"}},
        {},
    ):
        res = call(world.h, "POST", url, **kw)
        assert (res.status_code, res.json()) == (422, required), kw
    # A file part without a file name is a field to multer.
    res = call(world.h, "POST", url, files={"coverImage": (None, TINY_PNG)})
    assert (res.status_code, res.json()) == (422, required)


def test_a_second_file_or_a_wrong_field_name_is_an_unexpected_field(world, uploads):
    brief = make(world)
    url = f"/briefs/{brief['id']}/cover-image"
    res = call(world.h, "POST", url, files=[("coverImage", ("a.png", TINY_PNG, "image/png")), ("coverImage", ("b.png", TINY_PNG, "image/png"))])
    assert (res.status_code, res.json()) == (422, {"error": "Unexpected field"})
    res = call(world.h, "POST", url, files=[("coverImage", ("a.png", TINY_PNG, "image/png")), ("extra", ("b.png", TINY_PNG, "image/png"))])
    assert (res.status_code, res.json()) == (422, {"error": "Unexpected field"})
    assert stored(uploads) == []


def test_the_owner_check_runs_before_the_body_is_read(world, uploads):
    brief = make(world)
    res = upload(world.h, brief["id"], b"not an image", sub=INVESTOR_SUB)
    assert res.status_code == 403
    assert upload(world.h, MISSING, b"not an image").status_code == 404
    assert call(world.h, "POST", f"/briefs/{brief['id']}/cover-image", sub=None, files={"coverImage": ("a.png", TINY_PNG, "image/png")}).status_code == 401


def test_a_failed_database_write_drops_the_file_it_just_saved(world, uploads):
    brief = make(world)
    key = upload(world.h, brief["id"]).json()["coverImageKey"]
    world.h.sql("CREATE FUNCTION refuse_cover() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'refused'; END $$")
    world.h.sql("CREATE TRIGGER refuse BEFORE UPDATE OF \"coverImageKey\" ON intelligence_briefs FOR EACH ROW EXECUTE FUNCTION refuse_cover()")
    res = upload(world.h, brief["id"])
    assert res.status_code == 500
    assert stored(uploads) == [key] and world.h.sql("SELECT \"coverImageKey\" FROM intelligence_briefs")[0][0] == key


# --- storage and sniffing -------------------------------------------------------------------------------------------------------

def test_the_storage_provider_never_leaves_its_directory(tmp_path):
    root = tmp_path / "uploads"
    storage = LocalDiskFileStorageProvider(str(root))
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    storage.save("../escape.png", b"a", "image/png")
    storage.save("nested/inner.png", b"b", "image/png")
    assert sorted(p.name for p in root.iterdir()) == ["escape.png", "inner.png"] and outside.read_bytes() == b"secret"
    assert storage.read("../outside.txt") is None and storage.read("/etc/passwd") is None
    for key in ("..", ".", "", "x/.."):
        assert storage.read(key) is None
        storage.delete(key)
        with pytest.raises(ValueError):
            storage.save(key, b"x", "image/png")
    storage.delete("../outside.txt")
    assert outside.read_bytes() == b"secret" and root.exists()
    storage.delete("escape.png")
    storage.delete("escape.png")  # best effort: already gone is fine
    assert storage.read("escape.png") is None and storage.read("inner.png") == b"b"


def test_an_unset_uploads_directory_is_uploads_under_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    LocalDiskFileStorageProvider(None).save("k.png", b"x", "image/png")
    assert (tmp_path / "uploads" / "k.png").read_bytes() == b"x"


@pytest.mark.parametrize(("data", "kind"), [
    (b"\xff\xd8\xff", "jpeg"), (b"\xff\xd8", None), (TINY_PNG, "png"), (TINY_PNG[:7], None), (b"RIFF1234WEBP", "webp"),
    (b"RIFF1234WEBX", None), (b"RIFF1234WEB", None), (b"GIF89a", None), (b"", None),
])
def test_sniffing_reads_the_signature_and_nothing_else(data, kind):
    assert sniff_image_type(data) == kind


def test_a_restored_cover_resolves_by_its_stored_key_unchanged(world, uploads):
    brief = make(world)
    key = f"{brief['id']}-{uuid.uuid4()}.png"
    (uploads / key).write_bytes(TINY_PNG)
    world.h.sql('UPDATE intelligence_briefs SET "coverImageKey" = :k WHERE id = :i', k=key, i=brief["id"])
    served = call(world.h, "GET", f"/briefs/{brief['id']}/cover-image")
    assert hashlib.sha256(served.content).hexdigest() == hashlib.sha256(TINY_PNG).hexdigest()
    assert json.loads(call(world.h, "GET", f"/briefs/{brief['id']}").text)["coverImageKey"] == key
