"""New Stories join Threads by themselves (S05-02, #275; ADR-0047): the naming call's short headline and Grave answer, the Thread a pass
builds, merges, the reader's view, the Admin's removal and the one-time fill. Through `run_clustering`, the API and the command, on real Postgres.

Every event's vector shares one axis and adds its own, so any two events score 0.7: apart as Stories, near enough to be offered as earlier ones."""

import argparse
import json
import math
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from tessera.clustering.merge import retag_merges, unmerge_story
from tessera.clustering.thread_fill import run_command as fill
from tessera.embeddings import EMBEDDING_DIMENSIONS
from tessera.jobs import run_delivery
from tessera.settings import Settings
from tessera.synthesis import MockSynthesisProvider, SynthesisRequest
from tessera.synthesis.openai import OpenAICompatibleSynthesisProvider
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import World, admin, call, hours_ago, merge  # noqa: F401
from tests.test_jobs import r  # noqa: F401


class Model:
    """Names a Story after its first headline and links each asking Story to the title it is given. An Exception is raised, a string returned as is."""

    def __init__(self, links: dict | None = None, **label) -> None:
        self.links, self.label, self.tasks, self.asked = links or {}, {"grave": False, **label}, [], []

    def complete(self, request) -> str:
        self.tasks.append(request.task)
        if request.task == "story_name":
            if "raw" in self.label:
                return self.label["raw"]
            headline = re.search(r"^- (.+)$", request.prompt, re.M).group(1)
            return json.dumps({"title": headline, "category": "world", **self.label})
        title = request.prompt.splitlines()[1].split(": ", 1)[1]
        self.asked.append(title)
        wanted = self.links.get(title)
        if isinstance(wanted, Exception):
            raise wanted
        if wanted and wanted.startswith("{"):
            return wanted
        listed = re.findall(r"^(\d+)\. \S+: (.+)$", request.prompt, re.M)
        return json.dumps({"relations": {n: "follow_up" if shown == wanted else "same_topic" for n, shown in listed}})


class Events(World):
    events = 0

    def event(self, title: str, hours: float, *more: str, mode: str = "feed_excerpt") -> None:
        """Reporting on one event from as many Publishers as there are headlines, two at least, not yet clustered."""
        self.events += 1
        vector = [0.0] * EMBEDDING_DIMENSIONS
        vector[0], vector[self.events] = math.sqrt(0.7), math.sqrt(0.3)
        for i, headline in enumerate([title, *(more or (f"{title} again",))]):
            self.n += 1
            self.article(self.publisher(f"p{self.n}.example"), headline, mode=mode, vector=vector, published=hours_ago(hours) + timedelta(seconds=i))
        self.sql("UPDATE articles SET \"embeddingModel\" = 'mock'")

    def run(self, model=None):
        run = self.cluster(namer=model or Model())
        assert run["status"] == "succeeded", run["errorSummary"]
        return run

    def id(self, title: str):
        return self.sql("SELECT id FROM stories WHERE title = :t", t=title)[0][0]

    def label(self, title: str):
        return tuple(self.sql('SELECT "shortHeadline", grave FROM stories WHERE title = :t', t=title)[0])

    def threads(self) -> list[list[str]]:
        """Every Thread of two or more as its titles in date order: what a reader can meet."""
        rows = self.sql('SELECT array_agg(title ORDER BY "firstSeenAt") FROM stories WHERE "threadId" IS NOT NULL GROUP BY "threadId" HAVING count(*) > 1')
        return sorted(titles for (titles,) in rows)


@pytest.fixture
def w(h):  # noqa: F811
    return Events(h)


# --- the short headline and Grave ------------------------------------------------------------------------------------------

def test_the_naming_call_also_gives_the_short_headline_and_whether_the_story_is_grave(w):
    w.event("Nvidia cuts the pay of its chief", 2)
    model = Model(shortHeadline="Nvidia cuts chief's pay")
    w.run(model)
    assert w.label("Nvidia cuts the pay of its chief") == ("Nvidia cuts chief's pay", False)
    assert model.tasks == ["story_name"]


@pytest.mark.parametrize("short", [
    "NATO court stops the tariffs", "Twenty loses in court", "US court stops the tariffs", "U.S. court stops the tariffs", "Court stops 1,200 tariffs", "Court stops 1200 tariffs", "Trump loses in court",
])
def test_a_short_headline_may_use_what_any_accepted_headline_says(w, short):
    w.event("Court in U.S. stops Trump’s tariffs", 2, "The US loses 1,200 tariffs", "Nato loses 20 tariffs")
    w.run(Model(shortHeadline=short))
    assert w.label("Court in U.S. stops Trump’s tariffs")[0] == short


@pytest.mark.parametrize("short", [
    "Court stops Biden tariffs",  # a foreign name
    "Judges stop the tariffs",  # the first word counts too
    "Court stops 15 tariffs", "Court stops three tariffs", "Court stops fifty tariffs", "Court stops ninety-nine tariffs",  # a foreign number, in either spelling
    "Court told US to stop", "WHO told us to stop",  # "us" and "Who" in a headline aren't the country and the organization
    "Court stops tariffs in Trump-Xi row",
    "Court stops tariffs in May", "Court stops 5 bn tariffs",  # "may" and "5 million" say neither
    "Court stops",  # too few words
    "Court stops it all in a go",  # too many
    "Court stops extraordinarily unconstitutional",  # 44 characters
    "", None, 7, ["Court stops tariffs"],
])
def test_a_short_headline_with_a_foreign_name_or_number_or_a_wrong_length_is_empty(w, short):
    w.event("Court stops Trump tariffs", 2, "Judge told us to stop it", "Who told the judge?", "It may cost 5 million")
    w.run(Model(shortHeadline=short))
    assert w.label("Court stops Trump tariffs") == (None, False)  # the good title and the Grave answer stay


@pytest.mark.parametrize(("title", "answer", "grave"), [
    ("Ministers agree on a budget", {"grave": False}, False),
    ("Ministers agree on a budget", {"grave": True}, True),
    ("Two killed as a bridge falls", {"grave": False}, True),  # the word list alone is enough
    ("New tariffs in the trade war", {"grave": False}, False),  # nobody is shot in a trade war
    ("Ministers agree on a budget", {"grave": "no"}, True),  # not an answer
    ("Ministers agree on a budget", {"grave": None}, True),
    ("Ministers agree on a budget", {"raw": "Sure! Here is a title."}, True),
])
def test_grave_comes_from_the_model_or_the_word_list_and_silence_is_grave(w, title, answer, grave):
    w.event(title, 2)
    w.run(Model(**answer))
    assert w.label(title)[1] is grave


def test_a_bad_title_does_not_cost_the_short_headline_nor_the_other_way_round(w):
    w.event("Ministers agree on a budget", 2)
    w.run(Model(category="POLITICS", shortHeadline="Ministers agree on budget"))
    assert w.sql("SELECT title, category FROM stories") == [("Ministers agree on a budget", "world")]
    assert w.label("Ministers agree on a budget") == ("Ministers agree on budget", False)


def test_the_mock_gives_every_story_a_usable_label(w):
    w.event("Nvidia cuts the pay of its chief executive again", 2)
    w.run(MockSynthesisProvider())
    assert w.label("[mock] Nvidia cuts the pay of its chief executive again") == ("[mock] Nvidia cuts the pay of", False)


# --- the Threads a pass builds ---------------------------------------------------------------------------------------------

NOVEMBER, DECEMBER, JANUARY = "Nvidia's chief is paid less", "Nvidia's chief sells shares", "Nvidia's chief steps down"


def test_a_new_story_and_the_one_it_continues_start_a_thread_and_the_next_one_joins_it(w):
    w.event(NOVEMBER, 30)
    w.run()
    w.event(DECEMBER, 20)
    w.event("A comet passes", 15)
    w.run(Model({DECEMBER: NOVEMBER}))
    assert w.threads() == [[NOVEMBER, DECEMBER]]
    w.event(JANUARY, 2)
    model = Model({JANUARY: DECEMBER})
    w.run(model)
    assert w.threads() == [[NOVEMBER, DECEMBER, JANUARY]]
    assert set(model.asked) == {JANUARY}  # a Story that was answered about, also with none, isn't asked about again


def test_stories_of_one_pass_can_continue_each_other(w):
    w.event(JANUARY, 2)
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run(Model({DECEMBER: NOVEMBER, JANUARY: DECEMBER}))
    assert w.threads() == [[NOVEMBER, DECEMBER, JANUARY]]


def test_a_thread_changes_no_membership_no_centroid_and_no_title(w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run()
    seen = lambda: (w.sql('SELECT id, title, slug, embedding::text, "lastUpdatedAt" FROM stories ORDER BY id'),  # noqa: E731
                    w.sql('SELECT id, "storyId", "storyAssignmentStatus", "storyAssignmentScore" FROM articles ORDER BY id'))
    before = seen()
    w.sql('UPDATE stories SET "threadAskedAt" = NULL')
    w.run(Model({DECEMBER: NOVEMBER}))
    assert w.threads() == [[NOVEMBER, DECEMBER]] and seen() == before


@pytest.mark.parametrize("problem", [RuntimeError("host down"), '{"relations": {"9": "follow_up"}}', "{no json"])
def test_a_failed_or_refused_answer_fails_no_pass_and_is_asked_again(w, problem):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run(Model({DECEMBER: problem}))
    assert w.threads() == []
    w.run(Model({DECEMBER: NOVEMBER}))
    assert w.threads() == [[NOVEMBER, DECEMBER]]


def test_a_failed_pick_is_given_up_48_hours_after_the_story_was_created(w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run(Model({DECEMBER: RuntimeError("host down")}))
    w.sql("UPDATE stories SET \"createdAt\" = now() - interval '47 hours'")
    model = Model({DECEMBER: RuntimeError("host down")})
    w.run(model)
    assert model.asked == [DECEMBER]
    w.sql("UPDATE stories SET \"createdAt\" = now() - interval '49 hours'")
    model = Model({DECEMBER: NOVEMBER})
    w.run(model)
    assert model.asked == [] and w.threads() == []


def test_a_story_whose_call_failed_brings_the_thread_it_started_meanwhile_along(w):
    """DECEMBER's own call failed, JANUARY then started a Thread with it. The answer that comes later must not tear them apart."""
    w.event("Nvidia's chief is hired", 40)
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event(JANUARY, 2)
    w.run(Model({NOVEMBER: "Nvidia's chief is hired", DECEMBER: RuntimeError("host down"), JANUARY: DECEMBER}))
    assert w.threads() == [["Nvidia's chief is hired", NOVEMBER], [DECEMBER, JANUARY]]
    w.run(Model({DECEMBER: NOVEMBER}))
    assert w.threads() == [["Nvidia's chief is hired", NOVEMBER, DECEMBER, JANUARY]]


@pytest.mark.parametrize("lost", ["story_name", "thread_pick"])
def test_a_lost_answer_does_not_stop_the_passes_after_it(h, r, w, lost):  # noqa: F811
    """In a worker: the receipt of a pass whose paid answer got lost blocks the next one, unless the call says it may be repeated."""
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    names = Model()

    def host(request):
        prompt = json.loads(request.content)["messages"][-1]["content"]
        task = "thread_pick" if "Earlier stories:" in prompt else "story_name"
        if task == lost:
            raise httpx.ReadTimeout("the host never answered")
        return httpx.Response(200, json={"choices": [{"message": {"content": names.complete(SynthesisRequest(prompt, task=task))}}]})

    def deliver(task_id, namer):
        run_delivery(h._engine, r, "tessera:clustering:run:clustering-run", task_id, lambda: w.run(namer))

    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        deliver("first", OpenAICompatibleSynthesisProvider("fake", "model", "https://host.example/v1", "https://host.example", client=client))
    assert h.sql("SELECT status FROM job_deliveries") == [("completed",)]
    if lost == "thread_pick":
        deliver("second", Model({DECEMBER: NOVEMBER}))
        assert w.threads() == [[NOVEMBER, DECEMBER]]


def test_an_incomplete_provider_block_fails_no_pass(w):
    from tessera.clustering.tasks import DeferredNamer
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run(DeferredNamer(Settings(database_url="postgresql://unused/x", redis_url="redis://unused", _env_file=None, synthesis_provider="openai")))
    assert w.sql('SELECT title, grave, "threadAskedAt" IS NULL FROM stories WHERE title = :t', t=DECEMBER) == [(DECEMBER, None, True)]


def test_trouble_with_threads_as_a_whole_fails_no_pass(w, monkeypatch):
    def broken(*_):
        raise RuntimeError("no such column")
    monkeypatch.setattr("tessera.clustering.run.join_threads", broken)
    w.event(NOVEMBER, 30)
    assert w.run()["storiesCreated"] == 1


def test_the_curated_corpus_is_closed_to_threads_in_both_directions(w):
    curated = w.story("Curated affair", hours_ago(30))
    w.event("Curated affair", 30, mode="manual_fixture")
    w.sql("UPDATE articles SET \"storyId\" = :s, \"storyAssignmentStatus\" = 'auto_accepted'", s=curated)
    w.event(DECEMBER, 20)
    model = Model({DECEMBER: "Curated affair"})
    w.run(model)
    assert model.asked == [] and w.threads() == []
    later = w.story("Curated sequel", hours_ago(1))
    w.event("Curated sequel", 1, mode="manual_fixture")
    w.sql("UPDATE articles SET \"storyId\" = :s, \"storyAssignmentStatus\" = 'auto_accepted' WHERE title LIKE 'Curated sequel%'", s=later)
    model = Model({"Curated sequel": DECEMBER})
    w.run(model)
    assert model.asked == [] and w.threads() == []


# --- the reader's view -----------------------------------------------------------------------------------------------------

DAY_ONE = datetime(2026, 12, 1, 9, tzinfo=UTC)


def thread_with(w, *stories: tuple[int, int, int]) -> list[str]:
    """One Thread of Stories given as (day of December, hour, Publishers); returns the id of each."""
    ids = []
    for n, (day, hour, publishers) in enumerate(stories, 1):
        story = w.story(f"Story {n}", DAY_ONE.replace(day=day, hour=hour))
        for p in range(publishers):
            w.article(w.publisher(f"s{n}p{p}.example"), f"Story {n} report {p}", story=story)
        ids.append(str(story))
    w.sql("UPDATE stories SET \"threadId\" = gen_random_uuid(), \"shortHeadline\" = 'Short ' || title")
    w.sql('UPDATE stories SET "threadId" = (SELECT "threadId" FROM stories LIMIT 1)')
    return ids


def thread_of(admin, story, sub="user_s"):
    res = call(admin, "GET", f"/stories/{story}", sub=sub)
    assert res.status_code == 200
    return res.json()["thread"]


def test_a_thread_of_seven_shows_the_first_the_newest_and_the_three_between_with_the_most_publishers(admin, w):
    ids = thread_with(w, (1, 9, 1), (2, 9, 2), (3, 9, 5), (4, 9, 3), (5, 9, 2), (6, 9, 4), (7, 9, 1))
    thread = thread_of(admin, ids[3])
    assert (thread["total"], [s["title"][-1] for s in thread["stories"]]) == (7, list("1234567"))
    assert [s["title"][-1] for s in thread["steps"]] == list("13467")
    assert thread["steps"][1] == {
        "id": ids[2], "title": "Story 3", "shortHeadline": "Short Story 3", "firstSeenAt": "2026-12-03T09:00:00.000Z", "publisherCount": 5}


def test_of_two_stories_of_one_day_the_one_with_more_publishers_is_the_step(admin, w):
    ids = thread_with(w, (1, 9, 1), (2, 1, 2), (2, 23, 3), (3, 0, 1))
    thread = thread_of(admin, ids[0])
    assert (thread["total"], [s["title"][-1] for s in thread["steps"]]) == (4, list("134"))


def test_a_thread_counts_only_publishers_of_accepted_reporting(admin, w):
    ids = thread_with(w, (1, 9, 1), (2, 9, 2))
    w.article(w.publisher("pending.example"), "held for review", story=ids[0], status="pending_review")
    w.article(w.sql("SELECT id FROM publishers WHERE domain = 's2p0.example'")[0][0], "a second report of the same Publisher", story=ids[1])
    assert [s["publisherCount"] for s in thread_of(admin, ids[0])["stories"]] == [1, 2]


def test_a_story_without_a_thread_or_alone_in_one_has_null(admin, w):
    alone, without = w.story("Alone", DAY_ONE), w.story("Without", DAY_ONE)
    w.sql('UPDATE stories SET "threadId" = gen_random_uuid() WHERE id = :i', i=alone)
    assert thread_of(admin, alone) is None and thread_of(admin, without) is None


# --- the Admin takes a Story out -------------------------------------------------------------------------------------------

def test_a_story_an_admin_removed_stays_out_and_is_never_asked_about_again(admin, w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event(JANUARY, 2)
    # NOVEMBER's Thread was started by DECEMBER; JANUARY's own call failed, so it is still to be asked about.
    w.run(Model({DECEMBER: NOVEMBER, JANUARY: RuntimeError("host down")}))
    w.sql('UPDATE stories SET "threadId" = (SELECT "threadId" FROM stories WHERE title = :n) WHERE title = :j', n=NOVEMBER, j=JANUARY)
    for title in (DECEMBER, JANUARY):
        assert call(admin, "DELETE", f"/stories/{w.id(title)}/thread").status_code == 204
        assert thread_of(admin, w.id(title)) is None
    model = Model({DECEMBER: NOVEMBER, JANUARY: NOVEMBER})
    w.run(model)
    assert model.asked == [] and w.threads() == []


def test_a_removed_story_is_not_offered_to_later_ones(admin, w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.run(Model({DECEMBER: NOVEMBER}))
    call(admin, "DELETE", f"/stories/{w.id(DECEMBER)}/thread")
    w.event(JANUARY, 2)
    model = Model({JANUARY: DECEMBER})
    w.run(model)
    assert model.asked == [JANUARY] and w.threads() == []


def test_a_removed_story_does_not_come_back_through_one_that_is_still_to_be_asked(admin, w):
    """DECEMBER's own call failed, and it came into NOVEMBER's Thread by a merge. NOVEMBER is then removed."""
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event(JANUARY, 2)
    w.run(Model({DECEMBER: RuntimeError("host down"), JANUARY: NOVEMBER}))
    merge(admin, w.id(DECEMBER), w.id(JANUARY))
    assert w.threads() == [[NOVEMBER, DECEMBER]]
    call(admin, "DELETE", f"/stories/{w.id(NOVEMBER)}/thread")
    w.run(Model({DECEMBER: NOVEMBER}))
    assert w.threads() == []


class Meanwhile(Model):
    """What an Admin does while the model is answering the first pick."""

    def __init__(self, links, act) -> None:
        super().__init__(links)
        self.act = act

    def complete(self, request) -> str:
        if request.task == "thread_pick" and self.act:
            act, self.act = self.act, None
            assert act().is_success
        return super().complete(request)


@pytest.mark.parametrize(("act", "threads"), [
    (lambda admin, w: call(admin, "DELETE", f"/stories/{w.id(NOVEMBER)}/thread"), [["A comet passes", "The comet returns"]]),
    (lambda admin, w: merge(admin, w.id("A comet passes"), w.id(NOVEMBER)), [["A comet passes", "The comet returns"]]),
    (lambda admin, w: merge(admin, w.id("A comet passes"), w.id(DECEMBER)), [["A comet passes", "The comet returns"], ["October", NOVEMBER]]),
    (lambda admin, w: merge(admin, w.id(DECEMBER), w.id("The comet returns")), [["A comet passes", DECEMBER], ["October", NOVEMBER]]),
], ids=["removes the picked Story", "merges the picked Story away", "merges the asking Story away", "merges a Thread into the asking Story"])
def test_what_an_admin_does_while_the_model_answers_stands(admin, w, act, threads):
    for title, hours in (("A comet passes", 50), ("The comet returns", 45), ("October", 40), (NOVEMBER, 30)):
        w.event(title, hours)
    w.run(Model({"The comet returns": "A comet passes", NOVEMBER: "October"}))
    w.event(DECEMBER, 20)
    w.run(Meanwhile({DECEMBER: NOVEMBER}, lambda: act(admin, w)))
    assert [sorted(t) for t in w.threads()] == [sorted(t) for t in threads]


def test_only_an_admin_can_remove_a_story_from_a_thread(admin, w):
    ids = thread_with(w, (1, 9, 1), (2, 9, 1))
    assert [call(admin, "DELETE", f"/stories/{ids[0]}/thread", sub=sub).status_code for sub in (None, "user_s", "user_i")] == [401, 403, 403]
    assert thread_of(admin, ids[0])["total"] == 2


def test_removing_what_is_in_no_thread_is_404(admin, w):
    story, alone = w.story("Without", DAY_ONE), w.story("Alone", DAY_ONE)
    w.sql('UPDATE stories SET "threadId" = gen_random_uuid() WHERE id = :i', i=alone)  # what a merge or a removal leaves behind
    for path in (f"/stories/{alone}/thread", f"/stories/{story}/thread", "/stories/not-an-id/thread", "/stories/00000000-0000-4000-8000-000000000000/thread"):
        assert call(admin, "DELETE", path).status_code == 404
    assert w.sql('SELECT count(*) FROM stories WHERE "threadRemovedAt" IS NOT NULL') == [(0,)]


# --- merge and unmerge -----------------------------------------------------------------------------------------------------

THREADS = 'SELECT title, "firstSeenAt", "lastSeenAt", "createdAt", "threadId", "threadAskedAt", "threadRemovedAt", "shortHeadline", grave FROM stories ORDER BY title'


def unmerge(admin, w, oldest=False):
    record = w.sql('SELECT id FROM story_merge_records ORDER BY "createdAt"')[0 if oldest else -1][0]
    assert call(admin, "POST", f"/clustering/merges/{record}/unmerge").status_code == 200


@pytest.fixture
def affairs(admin, w):
    """Two Threads, [A1, A2] and [B1, B2], and two Stories in none, each with a short headline of its own and every other one Grave."""
    links = {"A2 goes on": "A1 begins", "B2 goes on": "B1 begins"}
    for n, title in enumerate(("A1 begins", "B1 begins", "A2 goes on", "B2 goes on", "C is alone", "D is alone")):
        w.event(title, 40 - n * 5)
    w.run(Model(links))
    w.sql("UPDATE stories SET \"shortHeadline\" = 'Short ' || title, grave = title LIKE '%1%' OR title LIKE 'C%', \"createdAt\" = date_trunc('second', now() - interval '9 days')")
    assert w.threads() == [["A1 begins", "A2 goes on"], ["B1 begins", "B2 goes on"]]
    return w


@pytest.mark.parametrize(("survivor", "merged", "threads"), [
    ("A2 goes on", "B2 goes on", [["A1 begins", "A2 goes on"]]),  # the survivor's Thread stays; B1, left alone, is in none
    ("C is alone", "B2 goes on", [["A1 begins", "A2 goes on"], ["B1 begins", "C is alone"]]),  # it had none, so it takes the merged Story's
    ("B2 goes on", "C is alone", [["A1 begins", "A2 goes on"], ["B1 begins", "B2 goes on"]]),
    ("A1 begins", "A2 goes on", [["B1 begins", "B2 goes on"]]),  # both were the whole Thread
    ("B2 goes on", "A1 begins", [["B1 begins", "B2 goes on"]]),  # B2 becomes the older of the two for as long as it lasts
    ("C is alone", "D is alone", [["A1 begins", "A2 goes on"], ["B1 begins", "B2 goes on"]]),
])
def test_a_merge_keeps_threads_right_and_an_unmerge_puts_everything_back(admin, affairs, survivor, merged, threads):
    w = affairs
    before = w.sql(THREADS)
    label = w.label(survivor)
    assert merge(admin, w.id(survivor), w.id(merged)).status_code == 200
    assert [sorted(t) for t in w.threads()] == threads and w.label(survivor) == label
    unmerge(admin, w)
    assert w.sql(THREADS) == before


def test_a_story_left_alone_by_a_merge_can_take_another_thread_and_gets_its_own_back(admin, affairs):
    w = affairs
    before = w.sql(THREADS)
    merge(admin, w.id("A1 begins"), w.id("B2 goes on"))  # B1 is alone now
    assert w.threads() == [["A1 begins", "A2 goes on"]]
    merge(admin, w.id("B1 begins"), w.id("A2 goes on"))
    assert w.threads() == [["A1 begins", "B1 begins"]]
    for _ in range(2):
        unmerge(admin, w)
    assert w.sql(THREADS) == before


@pytest.mark.parametrize(("survivor", "merged", "between"), [
    ("C is alone", ("B1 begins", "B2 goes on"), [["A1 begins", "A2 goes on"], ["B1 begins", "C is alone"]]),  # both brought the same Thread
    ("C is alone", ("B2 goes on", "A2 goes on"), [["A1 begins", "C is alone"], ["B1 begins", "B2 goes on"]]),  # now A2's, as if B2 had never been in it
    ("A1 begins", ("A2 goes on", "B2 goes on"), [["A1 begins", "B1 begins"]]),  # left alone by the first, it took the second one's
])
def test_merges_into_one_story_can_be_taken_back_in_either_order(admin, affairs, survivor, merged, between):
    w = affairs
    before = w.sql(THREADS)
    for oldest in (False, True):
        for title in merged:
            merge(admin, w.id(survivor), w.id(title))
        unmerge(admin, w, oldest)
        if oldest:
            assert [sorted(t) for t in w.threads()] == between
        unmerge(admin, w)
        assert w.sql(THREADS) == before


def test_a_merge_does_not_put_a_removed_story_back_and_an_unmerge_keeps_the_removal(admin, affairs):
    w = affairs
    w.sql("UPDATE stories SET \"threadId\" = (SELECT \"threadId\" FROM stories WHERE title = 'A1 begins') WHERE title = 'C is alone'")
    call(admin, "DELETE", f"/stories/{w.id('A2 goes on')}/thread")
    before, threads = w.sql(THREADS), w.threads()
    assert threads == [["A1 begins", "C is alone"], ["B1 begins", "B2 goes on"]]
    for survivor, merged in (("A2 goes on", "C is alone"), ("D is alone", "A2 goes on")):
        merge(admin, w.id(survivor), w.id(merged))
        assert not any(survivor in thread for thread in w.threads())
        unmerge(admin, w)
        assert w.sql(THREADS) == before


def test_an_unmerge_and_a_pass_that_joins_two_threads_do_not_deadlock(admin, affairs):
    """Such a pass holds the Stories and then changes the records of their merges."""
    w = affairs
    merge(admin, w.id("C is alone"), w.id("B2 goes on"))
    record = w.sql("SELECT id FROM story_merge_records")[0][0]
    with admin._engine.begin() as held, ThreadPoolExecutor(1) as pool:
        held.execute(text("SELECT id FROM stories ORDER BY id FOR UPDATE"))
        answer = pool.submit(unmerge_story, admin._engine, None, record)
        while not w.sql("SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"):
            assert not answer.done()
        held.execute(text("SET LOCAL lock_timeout = '2s'"))
        retag_merges(held, w.sql("SELECT \"threadId\" FROM stories WHERE title = 'B1 begins'")[0][0], uuid.uuid4())
        held.commit()
        assert answer.result(5)["status"] == "unmerged"


def test_an_unmerge_follows_what_happened_to_the_thread_since(admin, affairs):
    """An Admin removed the merged Story from the Thread it brought along: taking the merge back doesn't put either half in again."""
    w = affairs
    merge(admin, w.id("C is alone"), w.id("B2 goes on"))
    call(admin, "DELETE", f"/stories/{w.id('C is alone')}/thread")
    unmerge(admin, w)
    assert w.threads() == [["A1 begins", "A2 goes on"]]


def test_a_survivor_that_takes_a_thread_is_asked_for_itself_only_after_the_unmerge(admin, w):
    w.event("Another affair", 40)
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event(JANUARY, 2)
    w.run(Model({DECEMBER: NOVEMBER, JANUARY: RuntimeError("host down")}))
    merge(admin, w.id(JANUARY), w.id(DECEMBER))
    model = Model({JANUARY: "Another affair"})
    w.run(model)
    assert model.asked == [] and w.threads() == [[NOVEMBER, JANUARY]]
    unmerge(admin, w)
    assert w.threads() == [[NOVEMBER, DECEMBER]]
    w.run(model)
    assert w.threads() == [["Another affair", JANUARY], [NOVEMBER, DECEMBER]]


def test_an_unmerge_does_not_give_an_old_story_another_48_hours(admin, w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event("A comet passes", 5)
    w.run(Model({DECEMBER: RuntimeError("host down")}))
    w.sql("UPDATE stories SET \"createdAt\" = now() - interval '9 days'")
    merge(admin, w.id("A comet passes"), w.id(DECEMBER))
    unmerge(admin, w)
    model = Model({DECEMBER: NOVEMBER})
    w.run(model)
    assert model.asked == []


def test_an_unmerged_story_returns_to_a_thread_that_joined_another_meanwhile(admin, w):
    w.event(NOVEMBER, 30)
    w.event(DECEMBER, 20)
    w.event(JANUARY, 10)
    w.event("A comet passes", 5)
    w.run(Model({DECEMBER: RuntimeError("host down"), JANUARY: DECEMBER}))
    w.sql('UPDATE stories SET "threadId" = gen_random_uuid() WHERE title IN (:n, \'A comet passes\')', n=NOVEMBER)
    w.sql('INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt", "threadId") SELECT \'x\', \'Comet two\', \'world\', now(), now(), "threadId" '
          "FROM stories WHERE title = 'A comet passes'")
    merge(admin, w.id("A comet passes"), w.id(JANUARY))  # has a Thread of its own, and keeps it
    w.run(Model({DECEMBER: NOVEMBER}))
    unmerge(admin, w)
    assert [NOVEMBER, DECEMBER, JANUARY] in w.threads()


def test_a_merge_recorded_before_threads_existed_can_still_be_taken_back(admin, affairs):
    w = affairs
    merge(admin, w.id("C is alone"), w.id("D is alone"))
    w.sql("UPDATE story_merge_records SET \"mergedStory\" = \"mergedStory\" - 'threadId' - 'threadAskedAt' - 'threadRemovedAt' - 'shortHeadline' - 'grave' - 'createdAt', \"survivorThread\" = NULL")
    unmerge(admin, w)
    assert w.label("D is alone") == (None, None)


# --- the one-time fill -----------------------------------------------------------------------------------------------------

@pytest.fixture
def old(w):
    """Three Stories of one affair from before this ticket: named, never labelled and never asked about."""
    for title, hours in ((JANUARY, 2), (NOVEMBER, 30), (DECEMBER, 20)):
        w.event(title, hours)
    w.run()
    w.sql("UPDATE stories SET \"threadAskedAt\" = NULL, \"shortHeadline\" = NULL, grave = NULL, \"createdAt\" = now() - interval '9 days', title = title || '!'")
    return w


LINKS = {f"{DECEMBER}!": f"{NOVEMBER}!", f"{JANUARY}!": f"{DECEMBER}!"}


def fill_with(w, monkeypatch, model, max_calls) -> int:
    monkeypatch.setattr("tessera.synthesis.capped.create_synthesis_provider", lambda _settings: model)
    url = w.engine.url.render_as_string(hide_password=False)
    settings = Settings(database_url=url, redis_url="redis://unused", _env_file=None, synthesis_provider="mock")
    return fill(argparse.Namespace(max_calls=max_calls), settings)


def test_the_fill_stops_at_its_cap_and_goes_on_from_there(old, monkeypatch, capsys):
    w, calls = old, []
    for cap in (3, 3):
        model = Model(LINKS, shortHeadline="Nvidia's chief again")
        assert fill_with(w, monkeypatch, model, cap) == 0
        calls.append(model.tasks)
    # Oldest first: NOVEMBER has no earlier Story to be asked about, DECEMBER has one, JANUARY two, shown in two orders.
    assert calls == [["story_name", "story_name", "thread_pick"], ["story_name", "thread_pick", "thread_pick"]]
    assert w.threads() == [[f"{NOVEMBER}!", f"{DECEMBER}!", f"{JANUARY}!"]]
    assert w.sql('SELECT DISTINCT grave FROM stories') == [(False,)]
    assert "3 calls" in capsys.readouterr().out
    model = Model(LINKS)
    assert fill_with(w, monkeypatch, model, 50) == 0 and model.tasks == []


def test_a_cap_that_cuts_a_pick_short_leaves_the_story_for_the_next_run(old, monkeypatch):
    w = old
    assert fill_with(w, monkeypatch, Model(LINKS), 5) == 0  # JANUARY's second order is the sixth call
    assert w.threads() == [[f"{NOVEMBER}!", f"{DECEMBER}!"]]
    model = Model(LINKS)
    assert fill_with(w, monkeypatch, model, 5) == 0 and model.tasks == ["thread_pick", "thread_pick"]
    assert w.threads() == [[f"{NOVEMBER}!", f"{DECEMBER}!", f"{JANUARY}!"]]


def test_a_cap_too_small_for_one_story_is_refused_since_it_could_never_finish(old, monkeypatch, capsys):
    for cap in (1, 2, -1):
        model = Model(LINKS)
        assert fill_with(old, monkeypatch, model, cap) == 1 and model.tasks == []
    assert capsys.readouterr().err.count("refused: ") == 3


def test_a_cap_of_zero_asks_nothing_and_says_how_many_calls_a_run_needs_at_most(old, monkeypatch, capsys):
    model = Model(LINKS)
    assert fill_with(old, monkeypatch, model, 0) == 0
    assert model.tasks == [] and "3 Stories" in (out := capsys.readouterr().out) and "6 calls at most" in out


def test_the_fill_never_renames_a_story_and_skips_the_curated_corpus_and_removed_stories(old, monkeypatch):
    w = old
    curated = w.story("Curated affair", hours_ago(1))
    w.article(w.publisher("curated.example"), "Curated affair", mode="manual_fixture", story=curated)
    w.sql('UPDATE stories SET "threadRemovedAt" = now() WHERE title = :t', t=f"{DECEMBER}!")
    before = w.sql("SELECT id, title, slug, category FROM stories ORDER BY id")
    model = Model({**LINKS, f"{JANUARY}!": None})
    assert fill_with(w, monkeypatch, model, 50) == 0
    assert w.sql("SELECT id, title, slug, category FROM stories ORDER BY id") == before
    assert set(model.asked) == {f"{JANUARY}!"} and w.label("Curated affair") == (None, None) and w.threads() == []


def test_the_fill_goes_past_a_failed_call_but_stops_when_nothing_answers(old, monkeypatch, capsys):
    w = old
    assert fill_with(w, monkeypatch, Model({**LINKS, f"{DECEMBER}!": RuntimeError("timed out")}), 50) == 0
    assert w.threads() == [[f"{DECEMBER}!", f"{JANUARY}!"]]
    assert fill_with(w, monkeypatch, Model(LINKS), 50) == 0
    assert w.threads() == [[f"{NOVEMBER}!", f"{DECEMBER}!", f"{JANUARY}!"]]

    class Down:
        calls = 0

        def complete(self, _request):
            self.calls += 1
            raise RuntimeError("host down")

    w.sql('UPDATE stories SET "threadAskedAt" = NULL, grave = NULL')
    down = Down()
    assert fill_with(w, monkeypatch, down, 50) == 1
    assert down.calls == 5 and "host down" in capsys.readouterr().err


def test_the_fill_refuses_the_reference_database_and_a_mock_nobody_named(old, monkeypatch, capsys):
    settings = Settings(database_url="postgresql://x@localhost/tessera", redis_url="redis://unused", _env_file=None, synthesis_provider="mock")
    monkeypatch.delenv("TESSERA_ALLOW_REFERENCE", raising=False)
    assert fill(argparse.Namespace(max_calls=3), settings) == 1
    unnamed = Settings(database_url=old.engine.url.render_as_string(hide_password=False), redis_url="redis://unused", _env_file=None)
    assert fill(argparse.Namespace(max_calls=3), unnamed) == 1
    assert capsys.readouterr().err.count("refused: ") == 2
