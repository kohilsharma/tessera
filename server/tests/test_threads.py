"""Picking the earlier Story a new one continues (S05-01, #274; ADR-0047), against real Postgres with a stand-in model.

Vectors are the fixture, as in `test_clustering.py`: a centroid `acos(s)` off the axis has similarity `s` with the asking Story."""

import argparse
import json
import math
import re
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tessera.clustering.thread_acceptance import measure, read_marks, render, run_command
from tessera.clustering.threads import DatedStory, EarlierStory, UnusablePick, earlier_stories, pick_earlier_story
from tessera.db.guards import Refused
from tessera.embeddings import to_vector_literal
from tessera.settings import Settings
from tessera.synthesis import MockSynthesisProvider
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import World, axis_vector
from tests.test_generation import Scripted
from tests.test_generation_acceptance import settings_for

MODEL = "model-a"
MARKS = Path(__file__).parent / "fixtures" / "thread_marks.json"


def on(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


class Stories(World):
    def add(self, title: str, seen: datetime, similarity: float | None = 1.0, model: str | None = MODEL, curated: bool = False):
        """A Story whose centroid scores `similarity` against the axis; None leaves it without a centroid."""
        story = self.story(title, seen)
        if similarity is not None:
            self.sql('UPDATE stories SET embedding = CAST(:v AS vector), "embeddingModel" = :m WHERE id = :i',
                     v=to_vector_literal(axis_vector(0, math.acos(similarity))), m=model, i=story)
        if curated:
            self.article(self.publisher(f"{self.n}.curated.example"), title, mode="manual_fixture", story=story)
        return story

    def near(self, story) -> list[str]:
        return [c.title for c in earlier_stories(self.engine, story)]


@pytest.fixture
def s(h):  # noqa: F811
    return Stories(h)


# --- the candidates ----------------------------------------------------------------------------------------------------------

def test_candidates_are_earlier_stories_nearest_first_with_their_dates_and_scores(s):
    s.add("far", on(1), 0.7)
    s.add("near", on(2), 0.9)
    s.add("middle", on(3), 0.8)
    asking = s.add("asking", on(4))
    s.add("later", on(5), 0.99)
    s.add("same moment", on(4), 0.99)
    found = earlier_stories(s.engine, asking)
    assert [(c.title, c.firstSeenAt) for c in found] == [("near", on(2)), ("middle", on(3)), ("far", on(1))]
    assert [c.similarity for c in found] == pytest.approx([0.9, 0.8, 0.7], abs=1e-5)


def test_at_most_eight_candidates_the_nearest_ones(s):
    for i in range(10):
        s.add(f"n{i}", on(1, i), 0.9 - i / 100)
    assert s.near(s.add("asking", on(4))) == [f"n{i}" for i in range(8)]


def test_a_story_below_the_similarity_floor_is_no_candidate(s):
    s.add("just above", on(1), 0.601)
    s.add("just below", on(2), 0.599)
    assert s.near(s.add("asking", on(4))) == ["just above"]


def test_centroids_of_another_a_mixed_or_an_unknown_model_are_never_compared(s):
    s.add("same model", on(1), 0.7)
    s.add("other model", on(1), 0.9, model="model-b")
    s.add("no model recorded", on(1), 0.9, model=None)
    s.add("no centroid", on(1), None)
    s.add("mixed", on(1), 0.9, model="mixed")
    assert s.near(s.add("asking", on(4))) == ["same model"]
    # Two mixtures share a label, not a model.
    assert s.near(s.add("asking, mixed", on(4), model="mixed")) == []
    assert s.near(s.add("asking, no centroid", on(4), None)) == []


def test_the_curated_corpus_is_closed_in_both_directions(s):
    s.add("real", on(1), 0.7)
    s.add("curated", on(2), 0.9, curated=True)
    assert s.near(s.add("asking", on(4))) == ["real"]
    assert s.near(s.add("asking, curated", on(4), curated=True)) == []


# --- the pick ----------------------------------------------------------------------------------------------------------------

ASKING = DatedStory(uuid.uuid4(), "Death toll in the blast rises", on(22))
BLAST = EarlierStory(uuid.uuid4(), "Blast at a factory", on(12), 0.8)
FLOOD = EarlierStory(uuid.uuid4(), "Flood in the valley", on(14), 0.7)
TRIAL = EarlierStory(uuid.uuid4(), "Trial of a mayor", on(3), 0.65)


def listed(request) -> list[str]:
    """The candidate titles as this call lists them."""
    return re.findall(r"^\d+\. \S+: (.+)$", request.prompt, re.M)


class Labels:
    """Labels candidates by title, whatever their number; a title it wasn't given is unrelated. One dict per call, the last one repeats."""

    def __init__(self, *calls: dict[str, str]) -> None:
        self.calls, self.requests = calls, []

    def complete(self, request) -> str:
        self.requests.append(request)
        kinds = self.calls[min(len(self.requests), len(self.calls)) - 1]
        return answer(*[kinds.get(title, "unrelated") for title in listed(request)])


def answer(*kinds) -> str:
    return json.dumps({"event": "a blast", "relations": {str(n): kind for n, kind in enumerate(kinds, 1)}})


def test_the_model_labels_candidates_from_titles_and_dates_only():
    model = Labels({"Blast at a factory": "follow_up"})
    assert pick_earlier_story(model, ASKING, [FLOOD, BLAST]) == BLAST
    request = model.requests[0]
    assert (request.task, request.json) == ("thread_pick", True)
    for shown in ("Death toll in the blast rises", "2026-12-22", "1. 2026-12-14: Flood in the valley", "2. 2026-12-12: Blast at a factory"):
        assert shown in request.prompt
    for hidden in (str(BLAST.id), "0.8", "0.7"):
        assert hidden not in request.prompt


def test_the_list_is_shown_nearest_farthest_and_oldest_first():
    model = Labels({"Blast at a factory": "same_event"})
    assert pick_earlier_story(model, ASKING, [BLAST, FLOOD, TRIAL]) == BLAST
    assert [listed(r) for r in model.requests] == [
        [BLAST.title, FLOOD.title, TRIAL.title], [TRIAL.title, FLOOD.title, BLAST.title], [TRIAL.title, BLAST.title, FLOOD.title]]


@pytest.mark.parametrize("changed", [1, 2])
def test_a_link_that_one_order_does_not_repeat_is_no_link(changed):
    calls = [{BLAST.title: "follow_up"}] * 3
    calls[changed] = {BLAST.title: "same_topic", FLOOD.title: "follow_up"}
    assert pick_earlier_story(Labels(*calls), ASKING, [BLAST, FLOOD, TRIAL]) is None


def test_no_link_in_the_first_order_ends_it_after_one_call():
    model = Labels({BLAST.title: "same_topic"})
    assert pick_earlier_story(model, ASKING, [BLAST, FLOOD, TRIAL]) is None
    assert len(model.requests) == 1


def test_the_same_event_goes_before_a_follow_up_and_then_the_nearest():
    both = {BLAST.title: "follow_up", FLOOD.title: "same_event", TRIAL.title: "same_event"}
    assert pick_earlier_story(Labels(both), ASKING, [BLAST, FLOOD, TRIAL]) == FLOOD


def test_the_strongest_label_any_order_gave_ranks_a_link():
    blast = {BLAST.title: "follow_up"}
    calls = [{**blast, FLOOD.title: "same_event"}, {**blast, FLOOD.title: "reaction"}, {**blast, FLOOD.title: "reaction"}]
    assert pick_earlier_story(Labels(*calls), ASKING, [BLAST, FLOOD, TRIAL]) == FLOOD


def test_one_candidate_has_one_order_and_needs_one_call():
    model = Labels({BLAST.title: "reaction"})
    assert pick_earlier_story(model, ASKING, [BLAST]) == BLAST
    assert len(model.requests) == 1


def test_no_candidates_means_none_without_a_call():
    model = Labels({})
    assert pick_earlier_story(model, ASKING, []) is None
    assert model.requests == []


@pytest.mark.parametrize("raw", [
    "no idea", "{}", '{"relations": null}', '{"relations": ["follow_up", "unrelated"]}',
    answer("follow_up"), answer("follow_up", "unrelated", "follow_up"), answer("follow_up", "maybe"), answer("follow_up", None), answer("follow_up", ["unrelated"]),
    '{"relations": {"0": "follow_up", "1": "unrelated"}}', '{"relations": {"1": "unrelated", "2": "unrelated", "Blast at a factory": "follow_up"}}',
])
def test_an_answer_that_does_not_label_exactly_the_listed_candidates_is_refused(raw):
    with pytest.raises(UnusablePick):
        pick_earlier_story(Scripted(raw), ASKING, [BLAST, FLOOD])


def test_a_failed_call_is_the_callers_to_handle_even_after_a_good_one():
    with pytest.raises(RuntimeError, match="host down"):
        pick_earlier_story(Scripted(answer("follow_up", "unrelated"), RuntimeError("host down")), ASKING, [BLAST, FLOOD])


def test_the_mock_never_makes_a_connection():
    assert pick_earlier_story(MockSynthesisProvider(), ASKING, [BLAST, FLOOD]) is None


# --- the measurement -----------------------------------------------------------------------------------------------------------

class ByTitle:
    """Links each asking Story to the candidate it is given, in every order, so calls may arrive in any order. An unlisted Story gets none."""

    def __init__(self, picks: dict[str, str | Exception]) -> None:
        self.picks, self.asked = picks, []

    def complete(self, request) -> str:
        title = request.prompt.splitlines()[1].split(": ", 1)[1]
        self.asked.append(title)
        wanted = self.picks.get(title)
        if isinstance(wanted, Exception):
            raise wanted
        if wanted and wanted.startswith("{"):
            return wanted
        return answer(*["follow_up" if shown == wanted else "same_topic" for shown in listed(request)])


def marks(*rows) -> dict:
    return {"version": 2, "stories": [{"id": str(i), "title": title, "affair": affair, "part": part} for i, title, affair, part in rows]}


@pytest.fixture
def affairs(s):
    """For prompt work: a blast and an unrelated flood. For the bar: Stories that continue the blast, or don't."""
    rows = []

    def add(title, seen, affair, similarity=1.0):
        rows.append((s.add(title, seen, similarity), title, affair, "tuning" if seen < on(15) else "bar"))

    add("blast", on(1), "the blast")
    add("flood", on(2), None)
    add("blast again", on(3), "the blast")
    add("blast toll", on(16), "the blast")
    add("other blast", on(17), None)
    add("blast trial", on(18), "the blast")
    add("blast song", on(19), "the blast", similarity=0.1)  # nothing is near it
    s.marks = marks(*rows)
    return s


def run(s, picks, max_calls=100, part="all"):
    model = ByTitle(picks)
    return measure(s.engine, model, s.marks, max_calls, part), model


def test_right_wrong_missed_and_out_of_reach_are_counted_apart_for_each_part(affairs):
    report, _ = run(affairs, {"blast again": "blast", "blast toll": "blast again", "other blast": "blast"})
    before, bar = report["parts"]["tuning"], report["parts"]["bar"]
    assert (before["picks"], before["right"], before["continuing"], before["found"]) == (1, 1, 1, 1)
    assert (bar["picks"], bar["right"], bar["wrong"]) == (2, 1, 1)
    # Three continue the blast: one found, one missed, one no model could find.
    assert (bar["continuing"], bar["found"], bar["missed"], bar["outOfReach"]) == (3, 1, 1, 1)
    assert bar["verdict"] == "not met"
    page = render({"provider": "p", "model": "m", "extraBody": {}, **report})
    for line in ("blast toll (2026-12-16) -> blast again (2026-12-03)", "other blast (2026-12-17) -> blast (2026-12-01)",
                 "blast trial (2026-12-18) -> blast toll (2026-12-16)", "blast song (2026-12-19) -> blast trial (2026-12-18)"):
        assert line in page
    json.dumps(report)


def test_every_marked_link_that_was_not_offered_is_listed_also_when_others_were(affairs):
    verdict = affairs.add("blast verdict", on(20))  # near every blast but the song
    affairs.marks["stories"].append({"id": str(verdict), "title": "blast verdict", "affair": "the blast", "part": "bar"})
    report, _ = run(affairs, {})
    page = render({"provider": "p", "model": "m", "extraBody": {}, **report})
    not_offered = page.split("### Marked links not among the candidates")[1].split("###")[0]
    assert "blast verdict (2026-12-20) -> blast song (2026-12-19)" in not_offered and "-> blast trial" in not_offered
    assert "blast verdict (2026-12-20) -> blast trial" not in not_offered


def test_a_wrong_pick_for_a_story_that_continues_something_is_wrong_and_missed(affairs):
    bar = run(affairs, {"blast toll": "flood"})[0]["parts"]["bar"]
    assert (bar["picks"], bar["wrong"], bar["found"], bar["missed"]) == (1, 1, 0, 2)


def test_the_bar_needs_nine_of_ten_right_and_half_found(affairs):
    met = run(affairs, {"blast toll": "blast", "blast trial": "blast"})[0]["parts"]["bar"]
    assert (met["right"], met["wrong"], met["found"], met["continuing"], met["verdict"]) == (2, 0, 2, 3, "met")
    assert run(affairs, {"blast toll": "blast"})[0]["parts"]["bar"]["verdict"] == "not met"  # all right, a third found
    assert run(affairs, {})[0]["parts"]["bar"]["verdict"] == "not met"  # no pick is not a perfect score


def test_practice_stories_never_get_a_verdict(affairs):
    report, _ = run(affairs, {"blast again": "blast"}, part="tuning")
    assert (report["parts"]["tuning"]["right"], report["parts"]["tuning"]["verdict"]) == (1, "practice")
    assert "**met**" not in render({"provider": "p", "model": "m", "extraBody": {}, **report})


def test_the_cap_is_on_calls_and_an_incomplete_run_gets_no_verdict(affairs):
    picks = {"blast toll": "blast", "blast trial": "blast"}
    report, model = run(affairs, picks, max_calls=4, part="bar")  # it needs five
    assert len(model.asked) == 4 and report["calls"] == 4
    assert report["parts"]["bar"]["notAsked"] > 0 and report["parts"]["bar"]["verdict"] == "incomplete"
    # One order for "flood", two for the four others; "blast" has nothing earlier and "blast song" nothing near.
    report, model = run(affairs, {}, max_calls=0)
    assert model.asked == [] and report["callsAtMost"] == 9
    # Five Stories, and a second order only for the two with a link.
    assert run(affairs, picks, max_calls=7)[0]["parts"]["bar"]["verdict"] == "met"


def test_a_failed_call_leaves_no_verdict_and_an_unusable_answer_counts_as_no_link(affairs):
    failed = run(affairs, {"blast toll": RuntimeError("host down")})[0]["parts"]["bar"]
    assert failed["failed"] == 1 and failed["verdict"] == "incomplete"
    unusable = run(affairs, {"blast toll": '{"relations": {"99": "follow_up"}}'})[0]["parts"]["bar"]
    assert unusable["unusable"] == 1 and unusable["picks"] == 0 and unusable["verdict"] == "not met"


def test_one_part_can_be_asked_alone_so_the_prompt_is_never_tried_on_the_test(affairs):
    report, model = run(affairs, {}, part="tuning")
    assert set(model.asked) == {"flood", "blast again"} and set(report["parts"]) == {"tuning"}
    for row in affairs.marks["stories"]:
        row["part"] = "tuning"
    with pytest.raises(Refused, match="no Story"):
        run(affairs, {}, part="bar")


def test_a_changed_id_is_found_by_title_and_a_list_that_does_not_fit_is_refused(affairs):
    for row in affairs.marks["stories"]:
        row["id"] = str(uuid.uuid4())
    assert run(affairs, {"blast toll": "blast"})[0]["parts"]["bar"]["right"] == 1
    affairs.add("not on the list", on(20))
    with pytest.raises(Refused, match="not on the list"):
        run(affairs, {})


def test_an_unmarked_story_does_not_borrow_the_mark_of_one_with_its_title(affairs):
    affairs.add("blast toll", on(20))
    with pytest.raises(Refused, match="1 Stories without a mark .*blast toll"):
        run(affairs, {})


@pytest.mark.parametrize("wrong", [{"part": "Bar"}, {"affair": ""}])
def test_a_mark_with_an_unknown_part_or_an_empty_affair_is_refused(affairs, tmp_path, wrong):
    affairs.marks["stories"][0].update(wrong)
    path = tmp_path / "marks.json"
    path.write_text(json.dumps(affairs.marks))
    with pytest.raises(Refused, match="blast"):
        read_marks(str(path))


def test_the_command_writes_a_report_and_nothing_to_the_database(affairs, tmp_path, capsys):
    path, out = tmp_path / "marks.json", tmp_path / "report"
    path.write_text(json.dumps(affairs.marks))
    args = argparse.Namespace(marks=str(path), out=str(out), max_calls=10, part="all")
    url = affairs.engine.url
    before = affairs.sql("SELECT xmin::text, * FROM stories ORDER BY id")
    assert run_command(args, settings_for(url, synthesis_provider="mock")) == 0
    assert affairs.sql("SELECT xmin::text, * FROM stories ORDER BY id") == before
    assert json.loads((out / "report.json").read_text())["model"] == "mock" and "# Thread acceptance" in (out / "report.md").read_text()

    assert run_command(args, settings_for(url)) == 1
    assert "SYNTHESIS_PROVIDER=mock" in capsys.readouterr().err


def test_the_reference_is_refused_even_with_the_override(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TESSERA_ALLOW_REFERENCE", "1")
    reference = Settings(database_url="postgresql://tessera:tessera@127.0.0.1:1/tessera", redis_url="redis://unused", _env_file=None, synthesis_provider="mock")
    assert run_command(argparse.Namespace(marks=str(MARKS), out=str(tmp_path), max_calls=1, part="all"), reference) == 1
    assert "restored clone" in capsys.readouterr().err


def test_the_committed_list_marks_every_story_once_and_every_affair_joins_two():
    rows = json.loads(MARKS.read_text())["stories"]
    assert len(rows) == len({r["id"] for r in rows}) == len({r["title"] for r in rows}) == 304
    assert Counter(r["part"] for r in rows) == {"tuning": 304}  # every answer has been read: the next test needs new Stories
    assert min(Counter(r["affair"] for r in rows if r["affair"]).values()) >= 2
