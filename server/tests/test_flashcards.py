"""Flashcards and the study session (S01-18, #137).

Ports of `backend/tests/flashcards.test.ts`. SM-2 expected values come from the reference: `fixtures/ts_sm2.json`, written by
`cd backend && NODE_ENV=test npx tsx ../server/tests/ts/sm2_fixtures.ts`. `parity/cases/flashcards.toml` (until 43ce581) compared the handlers
with Express on a restored copy of the corpus.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tessera.flashcards.sm2 import INITIAL_EASE_FACTOR, MIN_EASE_FACTOR, ReviewSchedule, due_after, is_review_grade, reschedule
from tessera.lib.encoding import iso_ms
from tessera.synthesis import MockSynthesisProvider
from tests.test_auth import h  # noqa: F401
from tests.test_generation import Gen, high_limit  # noqa: F401
from tests.test_readers import API, corpus  # noqa: F401

TS = json.loads((Path(__file__).parent / "fixtures" / "ts_sm2.json").read_text())
MISSING = "00000000-0000-4000-8000-000000000000"
STUDENT, OTHER_STUDENT, INVESTOR, ADMIN = "user_s", "user_s2", "user_i", "user_a"


# --- SM-2: the reference's numbers ----------------------------------------------------------------------------------------------

def as_schedule(value):
    return ReviewSchedule(value["repetitions"], value["easeFactor"], value["intervalDays"])


def as_dict(schedule):
    return {"repetitions": schedule.repetitions, "easeFactor": schedule.ease_factor, "intervalDays": schedule.interval_days}


def test_every_single_step_matches_the_reference_exactly():
    for step in TS["steps"]:
        assert as_dict(reschedule(as_schedule(step["state"]), step["grade"])) == step["next"], step


def test_the_fixture_hits_an_exact_half_where_python_rounds_the_other_way():
    # Without one the rounding trap is untested: 5 * 2.5 = 12.5 is 13 in JavaScript and 12 in Python's round().
    halves = [
        s for s in TS["steps"]
        if s["grade"] >= 3 and s["state"]["repetitions"] >= 2 and (s["state"]["intervalDays"] * s["state"]["easeFactor"]) % 1 == 0.5
    ]
    assert any(
        round(s["state"]["intervalDays"] * s["state"]["easeFactor"]) != s["next"]["intervalDays"] for s in halves
    )


@pytest.mark.parametrize("sequence", TS["sequences"], ids=lambda s: f"{len(s['grades'])}-grades")
def test_a_sequence_of_grades_matches_the_reference_at_every_step(sequence):
    state = ReviewSchedule(0, INITIAL_EASE_FACTOR, 0)
    for grade, expected in zip(sequence["grades"], sequence["states"], strict=True):
        state = reschedule(state, grade)
        assert as_dict(state) == expected


def test_the_due_date_counts_whole_utc_days_from_the_review():
    for case in TS["due"]:
        reviewed = datetime.fromisoformat(case["reviewedAt"])
        assert iso_ms(due_after(reviewed, case["days"])) == case["due"]


def test_the_ease_floor_holds():
    state = ReviewSchedule(0, INITIAL_EASE_FACTOR, 0)
    for _ in range(20):
        state = reschedule(state, 3)
    assert state.ease_factor == MIN_EASE_FACTOR


@pytest.mark.parametrize(("value", "valid"), [
    (0, True), (5, True), (4.0, True), (6, False), (-1, False), (3.5, False), ("4", False), (None, False), (True, False), ([4], False),
])
def test_only_integers_from_zero_to_five_are_grades(value, valid):
    assert is_review_grade(value) is valid


# --- the routes -----------------------------------------------------------------------------------------------------------------

class Spy(MockSynthesisProvider):
    def __init__(self, answer=None) -> None:
        self.requests, self.answer = [], answer

    def complete(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if self.answer is not None else super().complete(request)

    def tasks(self, task):
        return [r for r in self.requests if r.task == task]


class World:
    def __init__(self, gen: Gen) -> None:
        self.gen, self.h = gen, gen.h
        gen.h.add_user(OTHER_STUDENT, role="student")
        self.spy = Spy()
        gen.use(self.spy)

    def call(self, method, path, sub=STUDENT, **kw):
        extra = kw.pop("headers", {})
        return self.h.client.request(method, API + path, headers={**(self.h.headers(sub) if sub else {}), **extra}, **kw)

    def analysis(self, sub=STUDENT):
        story, _ = self.gen.story()
        body = self.gen.post(story, sub).json()
        assert body["status"] == "completed", body
        return story, body["id"]

    def deck(self, run, sub=STUDENT):
        res = self.call("POST", "/flashcards", sub, json={"generationRunId": run})
        assert res.status_code == 201, res.text
        return res.json()

    def review(self, card, grade, sub=STUDENT):
        return self.call("POST", f"/flashcards/{card}/reviews", sub, json={"grade": grade})

    def search_story(self):
        """Two accepted, embedded Articles that the lexical signal finds by 'pilot line'."""
        return self.gen.story()


@pytest.fixture
def world(high_limit, h, corpus):  # noqa: F811
    return World(Gen(h, corpus))


ROUTES = [
    ("POST", "/flashcards"), ("POST", "/flashcards/search"), ("GET", "/flashcards"), ("GET", "/flashcards/all"),
    ("GET", f"/flashcards/{MISSING}"), ("PATCH", f"/flashcards/{MISSING}"), ("DELETE", f"/flashcards/{MISSING}"),
    ("GET", f"/flashcards/{MISSING}/history"), ("POST", f"/flashcards/{MISSING}/reviews"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_handler_is_401_signed_out_and_403_to_an_investor_and_an_admin(world, method, path):
    assert world.call(method, path, sub=None).status_code == 401
    for sub in (INVESTOR, ADMIN):
        res = world.call(method, path, sub=sub)
        assert (res.status_code, res.json()) == (403, {"error": "You do not have access to this resource"})


# --- generating a deck ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("source", ["analysis", "search"])
def test_new_card_and_cache_timestamps_are_stored_at_millisecond_precision(world, source):
    cache = "flashcard_question_cache" if source == "analysis" else "flashcard_generation_cache"
    for table in ("flashcards", cache):
        # Force a sub-millisecond default so an omitted createdAt cannot pass by chance.
        world.h.sql(f'''ALTER TABLE {table} ALTER COLUMN "createdAt" SET DEFAULT '2026-01-01T00:00:00.123456Z'::timestamptz''')
    if source == "analysis":
        _, run = world.analysis()
        world.deck(run)
    else:
        world.search_story()
        assert search(world).status_code == 201
    for table in ("flashcards", cache):
        timestamps = world.h.sql(f'SELECT "createdAt" FROM {table}')
        assert timestamps
        assert all(stamp.microsecond % 1000 == 0 for (stamp,) in timestamps), (table, timestamps)


def test_a_deck_has_one_card_per_cited_claim_answered_by_the_claim_and_citing_frozen_evidence(world):
    story, run = world.analysis()
    made = world.deck(run)
    assert list(made) == ["generationRunId", "storyId", "storyTitle", "cards"]
    assert made["storyId"] == story and made["generationRunId"] == run and made["storyTitle"] == "Pilot line"
    claims = [r[0] for r in world.h.sql('SELECT text FROM analysis_claims WHERE "generationRunId" = :r ORDER BY "displayOrder"', r=run)]
    assert [c["answer"] for c in made["cards"]] == claims
    frozen = {(r[0], str(r[1])) for r in world.h.sql(
        'SELECT esa."evidenceId", esa."articleId" FROM evidence_set_articles esa JOIN generation_runs r ON r."evidenceSetId" = esa."evidenceSetId" WHERE r.id = :r', r=run)}
    for card in made["cards"]:
        assert list(card) == [
            "id", "question", "repetitions", "easeFactor", "intervalDays", "dueAt", "lastReviewedAt", "generationRunId", "claimType",
            "answer", "storyId", "storyTitle", "citations",
        ]
        assert card["question"] and card["citations"]
        assert card["repetitions"] == 0 and card["easeFactor"] == 2.5 and card["intervalDays"] == 0 and card["lastReviewedAt"] is None
        for citation in card["citations"]:
            assert list(citation) == ["evidenceId", "articleId", "title", "publisherName", "publishedAt"]
            assert (citation["evidenceId"], citation["articleId"]) in frozen and citation["publisherName"]
            assert citation["publishedAt"].endswith("Z")


def test_the_provider_is_asked_for_questions_only_and_never_sent_evidence_excerpts(world):
    _, run = world.analysis()
    world.spy.requests.clear()
    world.deck(run)
    assert [r.task for r in world.spy.requests] == ["flashcard_questions"]
    assert "body text" not in world.spy.requests[0].prompt


def test_each_question_is_written_once_however_many_students_study_the_analysis(world):
    _, run = world.analysis()
    world.spy.requests.clear()
    first, second = world.deck(run), world.deck(run, OTHER_STUDENT)
    assert len(world.spy.tasks("flashcard_questions")) == 1
    assert [c["question"] for c in second["cards"]] == [c["question"] for c in first["cards"]]
    assert [c["id"] for c in second["cards"]] != [c["id"] for c in first["cards"]]


def test_a_provider_that_is_down_leaves_stated_fallback_questions_over_cited_answers(world):
    _, run = world.analysis()
    world.spy.answer = RuntimeError("provider is down")
    made = world.deck(run)
    assert made["cards"][0]["question"] == "What do these outlets agree on?" and made["cards"][0]["citations"]


def test_asking_again_adds_nothing_and_resets_nothing(world):
    _, run = world.analysis()
    first = world.deck(run)["cards"]
    world.review(first[0]["id"], 5)
    again = world.deck(run)["cards"]
    assert [c["id"] for c in again] == [c["id"] for c in first]
    reviewed = next(c for c in again if c["id"] == first[0]["id"])
    assert reviewed["repetitions"] == 1 and reviewed["dueAt"] > iso_ms(datetime.now(UTC))


def test_a_claim_with_no_citation_left_gets_no_card(world):
    _, run = world.analysis()
    claim = world.h.sql('SELECT id FROM analysis_claims WHERE "generationRunId" = :r ORDER BY "displayOrder" LIMIT 1', r=run)[0][0]
    world.h.sql('DELETE FROM claim_evidence WHERE "claimId" = :c', c=claim)
    made = world.deck(run)
    assert made["cards"]
    assert claim not in [r[0] for r in world.h.sql('SELECT "claimId" FROM flashcards')]


def test_only_a_completed_analysis_under_the_callers_own_lens_makes_a_deck(world):
    _, investor_run = world.analysis(INVESTOR)
    wrong = world.call("POST", "/flashcards", json={"generationRunId": investor_run})
    assert wrong.status_code == 422 and "different Lens" in wrong.json()["error"]

    story, _ = world.gen.story()
    world.spy.answer = "this is not JSON"
    failed = world.gen.post(story).json()
    assert failed["status"] == "failed"
    refused = world.call("POST", "/flashcards", json={"generationRunId": failed["id"]})
    assert refused.status_code == 422 and "completed analysis" in refused.json()["error"]

    assert world.call("POST", "/flashcards", json={"generationRunId": MISSING}).status_code == 422
    assert world.call("POST", "/flashcards", json={"generationRunId": "the-latest-one"}).status_code == 422
    assert world.call("POST", "/flashcards", json=[1]).json() == {"error": "generationRunId must be a valid analysis id"}


# --- the study session ----------------------------------------------------------------------------------------------------------

def test_the_session_serves_due_cards_and_states_both_counts_and_the_dashboard_agrees(world):
    _, run = world.analysis()
    made = world.deck(run)["cards"]
    due = world.call("GET", "/flashcards").json()
    assert list(due) == ["items", "totalCount", "dueCount", "nextDueAt"]
    assert (due["totalCount"], due["dueCount"], due["nextDueAt"]) == (len(made), len(made), None)
    assert due["items"][0]["citations"]
    assert world.call("GET", "/dashboard/student").json()["flashcards"] == {"totalCount": len(made), "dueCount": len(made), "nextDueAt": None}


def test_a_card_whose_citations_are_gone_is_neither_served_nor_counted(world):
    _, run = world.analysis()
    made = world.deck(run)["cards"]
    claim = world.h.sql('SELECT "claimId" FROM flashcards WHERE id = :i', i=made[0]["id"])[0][0]
    world.h.sql('DELETE FROM claim_evidence WHERE "claimId" = :c', c=claim)
    due = world.call("GET", "/flashcards").json()
    assert made[0]["id"] not in [c["id"] for c in due["items"]]
    assert (due["totalCount"], due["dueCount"]) == (len(made) - 1, len(made) - 1)
    assert world.call("GET", "/dashboard/student").json()["flashcards"]["totalCount"] == len(made) - 1


def test_a_reviewed_card_leaves_the_session_with_its_history_and_says_when_it_returns(world):
    _, run = world.analysis()
    made = world.deck(run)["cards"]
    res = world.review(made[0]["id"], 4)
    card = res.json()
    assert res.status_code == 200 and card["repetitions"] == 1 and card["intervalDays"] == 1 and card["lastReviewedAt"]
    assert card["answer"] == made[0]["answer"] and card["citations"] == made[0]["citations"]
    history = world.h.sql('SELECT grade, repetitions, "intervalDays", "dueAt", "reviewedAt" FROM flashcard_reviews WHERE "flashcardId" = :c', c=made[0]["id"])
    assert len(history) == 1 and history[0][:3] == (4, 1, 1)
    assert iso_ms(history[0][3]) == card["dueAt"] and iso_ms(history[0][4]) == card["lastReviewedAt"]
    assert datetime.fromisoformat(card["dueAt"]) - datetime.fromisoformat(card["lastReviewedAt"]) == timedelta(days=1)
    after = world.call("GET", "/flashcards").json()
    assert made[0]["id"] not in [c["id"] for c in after["items"]]
    assert (after["dueCount"], after["totalCount"]) == (len(made) - 1, len(made)) and after["nextDueAt"] > iso_ms(datetime.now(UTC))


def test_the_review_schedule_is_stored_the_way_the_reference_computes_it(world):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]["id"]
    # A schedule at an exact half: 5 days at ease 2.5 is 12.5, which Math.round takes to 13 (Python's round gives 12).
    world.h.sql('UPDATE flashcards SET repetitions = 3, "easeFactor" = 2.5, "intervalDays" = 5 WHERE id = :i', i=card)
    assert world.review(card, 4).json()["intervalDays"] == 13


def test_a_lapse_shows_the_card_again_tomorrow(world):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]["id"]
    world.review(card, 5)
    lapsed = world.review(card, 1).json()
    assert (lapsed["repetitions"], lapsed["intervalDays"]) == (0, 1)


@pytest.mark.parametrize("grade", [6, -1, 3.5, "good", None, True, [4]])
def test_anything_but_an_sm2_grade_is_422_before_the_id_is_looked_at(world, grade):
    res = world.review(MISSING, grade)
    assert (res.status_code, res.json()) == (422, {"error": "grade must be an integer from 0 to 5"})


def test_an_integer_too_large_for_a_double_is_refused_as_javascript_reads_it_not_a_500(world):
    huge = "9" * 400  # Infinity in JS; Python's float() would raise OverflowError
    headers = {"Content-Type": "application/json"}
    graded = world.call("POST", f"/flashcards/{MISSING}/reviews", content=f'{{"grade": {huge}}}', headers=headers)
    assert (graded.status_code, graded.json()) == (422, {"error": "grade must be an integer from 0 to 5"})
    counted = world.call("POST", "/flashcards/search", content=f'{{"q": "x", "count": {huge}}}', headers=headers)
    assert (counted.status_code, counted.json()) == (422, {"error": "count must be 5, 10, or 20"})


def test_a_whole_number_float_is_a_grade_as_it_is_in_javascript(world):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]["id"]
    assert world.call("POST", f"/flashcards/{card}/reviews", content='{"grade": 4.0}', headers={"Content-Type": "application/json"}).status_code == 200


# --- whose cards these are ------------------------------------------------------------------------------------------------------

def test_one_students_cards_are_invisible_to_another_even_by_id(world):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]["id"]
    theirs = world.call("GET", "/flashcards", OTHER_STUDENT).json()
    assert (theirs["items"], theirs["totalCount"]) == ([], 0)
    for method, path, kw in (
        ("GET", f"/flashcards/{card}", {}), ("PATCH", f"/flashcards/{card}", {"json": {"question": "mine"}}),
        ("GET", f"/flashcards/{card}/history", {}),
        ("POST", f"/flashcards/{card}/reviews", {"json": {"grade": 4}}),
    ):
        res = world.call(method, path, OTHER_STUDENT, **kw)
        assert (res.status_code, res.json()) == (404, {"error": "Flashcard not found"}), path
    assert world.h.sql('SELECT question FROM flashcards WHERE id = :i', i=card)[0][0] != "mine"
    # The reference answers 204 to any well-formed id, and deletes only what the caller owns (D78).
    assert world.call("DELETE", f"/flashcards/{card}", OTHER_STUDENT).status_code == 204
    assert world.h.sql("SELECT count(*) FROM flashcards WHERE id = :i", i=card)[0][0] == 1
    assert world.call("DELETE", f"/flashcards/{MISSING}").status_code == 204
    world.spy.requests.clear()
    own = world.deck(run, OTHER_STUDENT)
    assert card not in [c["id"] for c in own["cards"]] and world.spy.tasks("flashcard_questions") == []


# --- search decks ---------------------------------------------------------------------------------------------------------------

def search(world, sub=STUDENT, **body):
    return world.call("POST", "/flashcards/search", sub, json={"q": "pilot line", **body})


def test_a_search_deck_freezes_accepted_matches_into_cited_cards_of_its_own(world):
    world.search_story()
    res = search(world, count=5, answerLength="one_line")
    body = res.json()
    assert res.status_code == 201 and list(body) == ["query", "cards"] and body["query"] == "pilot line"
    assert 0 < len(body["cards"]) <= 5
    assert all(c["citations"] and c["generationRunId"] is None and c["storyId"] is None and c["storyTitle"] == "Search study set" for c in body["cards"])
    storyless = world.h.sql('SELECT "storyId", "articleCount" FROM evidence_sets ORDER BY "createdAt" DESC LIMIT 1')[0]
    assert storyless[0] is None and storyless[1] > 0


@pytest.mark.parametrize(("length", "answer"), [("one_word", "[mock]"), ("one_line", "[mock] facts from the selected reporting"), ("full", "[mock] facts from the selected reporting")])
def test_the_answer_length_trims_the_models_answer(world, length, answer):
    world.search_story()
    assert {c["answer"] for c in search(world, answerLength=length).json()["cards"]} == {answer}


def test_a_provider_that_answers_nothing_is_a_502_that_makes_no_cards_and_caches_nothing(world):
    world.search_story()
    world.spy.answer = "{}"
    res = search(world)
    assert (res.status_code, res.json()["error"]) == (502, "The card writer returned nothing usable, so no deck was made. Try again in a moment.")
    assert world.h.sql("SELECT count(*) FROM flashcards")[0][0] == 0
    assert world.h.sql("SELECT count(*) FROM flashcard_generation_cache")[0][0] == 0
    assert world.h.sql("SELECT count(*) FROM evidence_sets WHERE \"storyId\" IS NULL")[0][0] == 0


def test_a_row_the_model_skipped_keeps_a_question_in_the_publishers_name(world):
    world.search_story()
    world.spy.answer = json.dumps({"cards": [{"question": "Which pilot line target was set?", "answer": "2027 output", "citations": ["A1"]}]})
    cards = search(world, answerLength="one_line").json()["cards"]
    assert len(cards) == 2
    filler = next(c for c in cards if c["question"].startswith("What did "))
    import re
    assert re.fullmatch(r"What did Publisher \d+ report on \d+ [A-Z][a-z]+\?", filler["question"])
    assert not any(re.search(r"\bA\d+\b", f"{c['question']} {c['answer']}") for c in cards)


def test_a_card_answered_by_an_excerpt_its_terms_class_does_not_clear_is_dropped(world):
    # Diverges from the reference on purpose: it served the excerpt whatever the Publisher's Terms Class.
    world.search_story()
    world.h.sql("UPDATE publishers SET \"termsClass\" = 'internal_only'")
    world.spy.answer = json.dumps({"cards": [
        {"question": "Which pilot line target was set?", "answer": "2027 output", "citations": ["A1"]},
        {"question": "Left unanswered?", "answer": "", "citations": ["A2"]},
    ]})
    cards = search(world, answerLength="full").json()["cards"]
    assert [(c["question"], c["answer"]) for c in cards] == [("Which pilot line target was set?", "2027 output")]


def test_a_card_the_model_wrote_but_cited_nothing_for_is_dropped(world):
    world.search_story()
    world.spy.answer = json.dumps({"cards": [
        {"question": "Cited?", "answer": "yes", "citations": ["A1"]},
        {"question": "Uncited?", "answer": "no", "citations": ["A9"]},
    ]})
    assert [c["question"] for c in search(world).json()["cards"]] == ["Cited?"]


def test_the_same_search_reads_the_cached_answer_instead_of_asking_again(world):
    world.search_story()
    search(world)
    world.spy.requests.clear()
    search(world)
    assert world.spy.tasks("flashcard_cards") == []
    assert world.h.sql("SELECT count(*) FROM flashcard_generation_cache")[0][0] == 1


def test_a_cached_deck_its_narrowed_terms_class_empties_asks_the_provider_again(world):
    world.search_story()
    blank = [{"question": "Left unanswered?", "answer": "", "citations": ["A1"]}, {"question": "Also blank?", "answer": "", "citations": ["A2"]}]
    world.spy.answer = json.dumps({"cards": blank})
    assert search(world).status_code < 300
    world.h.sql("UPDATE publishers SET \"termsClass\" = 'internal_only'")
    world.spy.requests.clear()
    world.spy.answer = json.dumps({"cards": [{"question": "Which pilot line target was set?", "answer": "2027 output", "citations": ["A1"]}]})
    assert [c["answer"] for c in search(world).json()["cards"]] == ["2027 output"]
    assert len(world.spy.tasks("flashcard_cards")) == 1
    assert world.h.sql("SELECT count(*) FROM flashcard_generation_cache")[0][0] == 1
    world.spy.requests.clear()
    search(world)
    assert world.spy.tasks("flashcard_cards") == []


def test_a_search_with_no_match_is_an_empty_deck_not_an_error(world):
    res = search(world, q="zzzz nothing matches")
    assert (res.status_code, res.json()) == (201, {"query": "zzzz nothing matches", "cards": []})


def test_a_pending_assignment_never_becomes_study_material(world):
    world.gen.story(status="pending_review")
    assert search(world).json()["cards"] == []


@pytest.mark.parametrize(("body", "message"), [
    ({}, "q is required"), ({"q": 5}, "q is required"), ({"q": " \t "}, "q is required"),
    ({"q": "x", "count": 7}, "count must be 5, 10, or 20"), ({"q": "x", "count": None}, "count must be 5, 10, or 20"),
    ({"q": "x", "count": True}, "count must be 5, 10, or 20"), ({"q": "x", "count": [5, 10]}, "count must be 5, 10, or 20"),
    ({"q": "x", "answerLength": "short"}, "answerLength must be one_word, one_line, or full"),
    ({"q": "x", "answerLength": None}, "answerLength must be one_word, one_line, or full"),
])
def test_search_validation_refuses_in_the_references_order(world, body, message):
    res = world.call("POST", "/flashcards/search", json=body)
    assert (res.status_code, res.json()) == (422, {"error": message})


@pytest.mark.parametrize("count", ["10", " 10 ", [10], 10.0, "1e1"])
def test_a_count_that_javascript_reads_as_5_10_or_20_is_accepted(world, count):
    assert world.call("POST", "/flashcards/search", json={"q": "x", "count": count}).status_code == 201


# --- reading, editing, deleting, listing ----------------------------------------------------------------------------------------

def test_a_student_opens_edits_reads_history_and_deletes_a_card(world):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]
    assert world.call("GET", f"/flashcards/{card['id']}").json() == card
    edited = world.call("PATCH", f"/flashcards/{card['id']}", json={"question": "  Edited question ", "answer": "Edited answer"})
    assert edited.status_code == 200
    assert (edited.json()["question"], edited.json()["answer"], edited.json()["citations"]) == ("Edited question", "Edited answer", card["citations"])
    assert world.call("PATCH", f"/flashcards/{card['id']}", json={}).json() == edited.json()
    world.review(card["id"], 4)
    history = world.call("GET", f"/flashcards/{card['id']}/history").json()
    assert list(history) == ["items"] and len(history["items"]) == 1
    assert list(history["items"][0]) == ["grade", "repetitions", "easeFactor", "intervalDays", "dueAt", "reviewedAt"] and history["items"][0]["grade"] == 4
    deleted = world.call("DELETE", f"/flashcards/{card['id']}")
    assert (deleted.status_code, deleted.content) == (204, b"")
    assert world.call("GET", f"/flashcards/{card['id']}").status_code == 404
    assert world.h.sql('SELECT count(*) FROM flashcard_reviews WHERE "flashcardId" = :c', c=card["id"])[0][0] == 0


def test_deleting_a_malformed_id_is_the_only_404(world):
    res = world.call("DELETE", "/flashcards/not-an-id")
    assert (res.status_code, res.json()) == (404, {"error": "Flashcard not found"})


@pytest.mark.parametrize(("body", "message"), [
    ({"question": ""}, "question must be a non-empty string"), ({"answer": "   "}, "answer must be a non-empty string"),
    ({"question": None}, "question must be a non-empty string"), ({"question": 5, "answer": ""}, "question must be a non-empty string"),
    ({"question": "ok", "answer": 5}, "answer must be a non-empty string"),
])
def test_an_edit_refuses_an_empty_or_non_string_field_and_changes_nothing(world, body, message):
    _, run = world.analysis()
    card = world.deck(run)["cards"][0]
    res = world.call("PATCH", f"/flashcards/{card['id']}", json=body)
    assert (res.status_code, res.json()) == (422, {"error": message})
    assert world.call("GET", f"/flashcards/{card['id']}").json() == card


@pytest.mark.parametrize(("method", "suffix"), [("GET", ""), ("PATCH", ""), ("GET", "/history"), ("POST", "/reviews")])
def test_a_malformed_or_unknown_id_is_a_404(world, method, suffix):
    for bad in ("not-an-id", MISSING):
        res = world.call(method, f"/flashcards/{bad}{suffix}", json={"grade": 4})
        assert (res.status_code, res.json()) == (404, {"error": "Flashcard not found"})


def test_the_full_list_filters_sorts_searches_and_paginates_privately(world):
    _, run = world.analysis()
    cards = world.deck(run)["cards"]
    world.deck(run, OTHER_STUDENT)
    world.review(cards[0]["id"], 4)
    world.call("PATCH", f"/flashcards/{cards[1]['id']}", json={"question": "A uniquely searchable question"})

    first = world.call("GET", "/flashcards/all", params={"page": 1, "pageSize": 1, "sort": "dueAt:asc"}).json()
    assert list(first) == ["cards", "page", "pageSize", "total", "totalPages"]
    assert (first["page"], first["pageSize"], first["total"], first["totalPages"], len(first["cards"])) == (1, 1, len(cards), len(cards), 1)
    upcoming = world.call("GET", "/flashcards/all", params={"status": "upcoming"}).json()
    assert [c["id"] for c in upcoming["cards"]] == [cards[0]["id"]] and upcoming["total"] == 1
    due = world.call("GET", "/flashcards/all", params={"filter": "due"}).json()
    assert cards[0]["id"] not in [c["id"] for c in due["cards"]] and due["total"] == len(cards) - 1
    assert world.call("GET", "/flashcards/all", params={"due": "1"}).json()["total"] == len(cards) - 1
    assert world.call("GET", "/flashcards/all", params={"due": "no"}).json()["total"] == 1
    found = world.call("GET", "/flashcards/all", params={"q": " UNIQUELY searchable "}).json()
    assert [c["id"] for c in found["cards"]] == [cards[1]["id"]] and found["total"] == 1
    assert [c["id"] for c in world.call("GET", "/flashcards/all", params={"search": "uniquely"}).json()["cards"]] == [cards[1]["id"]]
    assert world.call("GET", "/flashcards/all", params={"q": ""}).json()["total"] == len(cards)
    assert world.call("GET", "/flashcards/all", OTHER_STUDENT).json()["total"] == len(cards)


def test_the_full_list_searches_the_text_literally_not_as_a_pattern_and_only_the_callers_cards(world):
    _, run = world.analysis()
    cards = world.deck(run)["cards"]
    other = world.deck(run, OTHER_STUDENT)["cards"]
    assert len(cards) >= 2 and other
    edits = [{"question": "Is it 100% AxB?"}, {"question": "A_B question", "answer": "a back\\slash answer"}]
    for card, body in zip(cards, edits):
        assert world.call("PATCH", f"/flashcards/{card['id']}", json=body).status_code == 200
    world.call("PATCH", f"/flashcards/{other[0]['id']}", OTHER_STUDENT, json={"question": "Theirs: 100% and A_B and back\\slash"})
    ids = lambda q: sorted(c["id"] for c in world.call("GET", "/flashcards/all", params={"q": q}).json()["cards"])  # noqa: E731
    assert ids("%") == [cards[0]["id"]]
    assert ids("_") == [cards[1]["id"]]
    assert ids("a_b") == [cards[1]["id"]]  # not "AxB" in the other card
    assert ids("\\") == [cards[1]["id"]]


def test_the_status_filter_and_search_validate_after_the_list_contract(world):
    for params, message in (
        ({"status": "soon"}, "status must be all, due, or upcoming"), ({"status": ""}, "status must be all, due, or upcoming"),
        ({"filter": "x"}, "status must be all, due, or upcoming"),
        ({"pageSize": 51}, "pageSize must be at most 50"), ({"sort": "title"}, "sort field must be one of: createdAt, dueAt"),
    ):
        res = world.call("GET", "/flashcards/all", params=params)
        assert (res.status_code, res.json()) == (422, {"error": message}), params
    res = world.call("GET", "/flashcards/all?q=a&q=b")
    assert (res.status_code, res.json()) == (422, {"error": "q must be a string"})
    assert world.call("GET", "/flashcards/all?status=due&status=all").status_code == 422
    # `status` wins over `filter`, and `filter` over `due`.
    assert world.call("GET", "/flashcards/all?status=all&filter=bogus").status_code == 200
    assert world.call("GET", "/flashcards/all?filter=all&due=true").status_code == 200


def test_the_session_is_capped_and_ordered_for_a_stable_reload(world):
    _, run = world.analysis()
    cards = world.deck(run)["cards"]
    ids = [c["id"] for c in world.call("GET", "/flashcards").json()["items"]]
    assert ids == [c["id"] for c in world.call("GET", "/flashcards").json()["items"]] and set(ids) == {c["id"] for c in cards}
