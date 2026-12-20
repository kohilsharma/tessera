"""The generation acceptance harness (PV-06, #199; ADR-0045), against real Postgres with the Mock and scripted providers."""

import argparse
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text

from tessera.db.guards import Refused
from tessera.generation.acceptance import build_cases, run_acceptance, run_command, stored_report
from tessera.generation.run import GenerationDeps, run_generation
from tessera.settings import Settings
from tests.test_generation import INVESTOR, STUDENT, Scripted, claim, claims, publishable, vector


class Seed:
    def __init__(self, url) -> None:
        self.url, self.engine, self.n = url, create_engine(url), 0

    def sql(self, statement, **params):
        with self.engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.all() if result.returns_rows else None

    def story(self, publishers=2, updated_days_ago=0, status="auto_accepted"):
        """One accepted Article per Publisher, embedded, so evidence selection finds A1..An."""
        self.n += 1
        updated = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=updated_days_ago)
        story = str(self.sql('INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt", "lastUpdatedAt") '
                             "VALUES (:s, :t, 'world', :u, :u, :u) RETURNING id", s=f"s-{self.n}", t=f"Story {self.n}", u=updated)[0][0])
        for _ in range(publishers):
            self.n += 1
            publisher = self.sql("INSERT INTO publishers (domain, name) VALUES (:d, :d) RETURNING id", d=f"p{self.n}.example")[0][0]
            self.sql(
                'INSERT INTO articles ("publisherId", "storyId", "storyAssignmentStatus", "storyAssignmentScore", "analysisTextMode", "analysisText", '
                '"publishedAt", title, url, embedding) VALUES (:p, :s, :st, 1, \'manual_fixture\', :x, :d, :t, :u, CAST(:v AS vector))',
                p=publisher, s=story, st=status, x=f"Body text number {self.n} about the pilot line.", d=datetime(2026, 11, 1, tzinfo=UTC),
                t=f"Report {self.n}", u=f"https://{self.n}.example/a", v=vector(0, self.n),
            )
        return story

    def runs(self):
        return self.sql('SELECT status, "failureCode", provider, model FROM generation_runs ORDER BY "completedAt", id')


@pytest.fixture
def seed(migrated_database):
    s = Seed(migrated_database)
    yield s
    s.engine.dispose()


def settings_for(url, **fields) -> Settings:
    return Settings(database_url=url.render_as_string(hide_password=False), redis_url="redis://unused", _env_file=None, **fields)


def mock_deps(counting=None) -> GenerationDeps:
    from tessera.synthesis import MockSynthesisProvider

    return GenerationDeps(counting or MockSynthesisProvider(), "mock", "mock")


class Counting:
    def __init__(self, inner) -> None:
        self.inner, self.calls = inner, 0

    def complete(self, request):
        self.calls += 1
        return self.inner.complete(request)


def test_cases_are_the_n_most_recently_updated_stories_with_two_accepted_members_each_with_both_lenses(seed):
    old = seed.story(updated_days_ago=9)
    newest = seed.story(updated_days_ago=0)
    middle = seed.story(updated_days_ago=3)
    seed.story(publishers=1, updated_days_ago=0)  # one accepted member
    seed.story(status="pending_review", updated_days_ago=0)  # no accepted member
    doc = build_cases(seed.engine, 2)
    picked = sorted([newest, middle])
    assert doc["cases"] == [{"storyId": s, "lens": lens} for s in picked for lens in (STUDENT, INVESTOR)]
    assert old not in {c["storyId"] for c in doc["cases"]}


def test_a_run_reports_the_stored_runs_and_a_second_run_reuses_every_one_without_a_call(seed, tmp_path):
    for days in range(3):
        seed.story(updated_days_ago=days)
    doc = build_cases(seed.engine, 3)
    counting = Counting(mock_deps().synth)
    first = run_acceptance(seed.engine, mock_deps(counting), doc, max_calls=20)
    assert counting.calls == 6 and first["providerCalls"] == 6 and not first["stopped"]
    runs = seed.runs()
    assert len(runs) == 6 and {r.status for r in runs} == {"completed"}
    assert first["totals"] == stored_report(seed.engine, "mock", "mock")["totals"]
    assert first["totals"]["attempted"] == 6 and first["totals"]["validJsonRate"] == 1 and first["totals"]["citationPassRate"] == 1
    assert len(first["outputs"]) == 6 and all(o["claims"] for o in first["outputs"])

    counting.calls = 0
    second = run_acceptance(seed.engine, mock_deps(counting), doc, max_calls=20)
    assert counting.calls == 0 and second["providerCalls"] == 0
    assert [c["outcome"] for c in second["cases"]] == ["reused"] * 6 and second["reused"] == 6
    assert second["totals"] == first["totals"]
    assert len(seed.runs()) == 6
    json.dumps(second)  # report.json must serialize: no UUID or datetime left in it


def test_max_calls_one_stops_after_one_provider_call_and_says_so(seed):
    seed.story()
    seed.story(updated_days_ago=1)
    counting = Counting(mock_deps().synth)
    report = run_acceptance(seed.engine, mock_deps(counting), build_cases(seed.engine, 2), max_calls=1)
    assert counting.calls == 1 and report["providerCalls"] == 1 and report["stopped"]
    assert [c["outcome"] for c in report["cases"]] == ["produced", "not_run", "not_run", "not_run"]
    assert len(seed.runs()) == 1
    from tessera.generation.acceptance import render_report

    assert "stopped" in render_report(report).lower()


def test_cases_past_the_cap_still_count_a_reused_run(seed):
    seed.story()
    doc = build_cases(seed.engine, 1)
    run_acceptance(seed.engine, mock_deps(), {"version": 1, "cases": doc["cases"][:1]}, max_calls=20)
    report = run_acceptance(seed.engine, mock_deps(), doc, max_calls=0)
    assert [c["outcome"] for c in report["cases"]] == ["reused", "not_run"] and report["reused"] == 1 and report["stopped"]
    assert report["providerCalls"] == 0


def test_the_reference_is_refused_even_with_the_override(seed, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TESSERA_ALLOW_REFERENCE", "1")
    reference = Settings(database_url="postgresql://tessera:tessera@127.0.0.1:1/tessera", redis_url="redis://unused", _env_file=None,
                         synthesis_provider="mock")
    assert run_command(args(acceptance_command="stored", provider="mock", model="mock", out=str(tmp_path)), reference) == 1
    assert "restored clone" in capsys.readouterr().err  # the harness's own refusal, not a failed connection


def test_a_repair_that_would_exceed_the_cap_is_never_sent_and_records_no_run(seed):
    story = seed.story()
    bad = claims(claim("consensus", ["A9"]))
    scripted = Scripted(bad, bad, bad)
    report = run_acceptance(seed.engine, GenerationDeps(scripted, "mock", "mock"), {"version": 1, "cases": [{"storyId": story, "lens": STUDENT}]}, max_calls=2)
    assert len(scripted.requests) == 2 and report["providerCalls"] == 2 and report["stopped"]
    assert report["cases"][0]["outcome"] == "stopped_mid_case"
    assert seed.runs() == []  # the cap is not a provider_error


def test_stored_reports_a_seeded_mix_of_completed_and_failed_runs(seed):
    stories = [seed.story(updated_days_ago=i) for i in range(5)]
    answers = [
        publishable(),  # completed
        RuntimeError("host down"),  # provider_error
        "not json",  # unparseable_output, after two repairs
        claims(claim("consensus", ["A9"])),  # invalid_citations, after two repairs
    ]
    for story, answer in zip(stories, answers):
        repeats = 1 if answer is answers[0] or isinstance(answer, Exception) else 3
        run_generation(seed.engine, GenerationDeps(Scripted(*[answer] * repeats), "https://host.example", "m1"), story, STUDENT, None)
    run_generation(seed.engine, GenerationDeps(Scripted(publishable()), "https://other.example", "m1"), stories[4], STUDENT, None)

    report = stored_report(seed.engine, "https://host.example", "m1")
    totals = report["totals"]
    assert totals["attempted"] == 4 and totals["completed"] == 1
    assert totals["failureCodes"] == {"provider_error": 1, "unparseable_output": 1, "invalid_citations": 1}
    assert totals["providerErrors"] == 1
    assert totals["validJsonRate"] == pytest.approx(2 / 4)  # completed + invalid_citations
    assert totals["citationPassRate"] == pytest.approx(1 / 2)
    assert totals["meanDurationMs"] is not None and totals["maxDurationMs"] >= totals["meanDurationMs"]


def args(**fields):
    return argparse.Namespace(**fields)


def test_the_command_writes_cases_and_a_report_and_refuses_an_implicit_mock_and_the_reference(seed, tmp_path, capsys):
    seed.story()
    cases = tmp_path / "cases.json"
    explicit = settings_for(seed.url, synthesis_provider="mock")
    assert run_command(args(acceptance_command="cases", count=5, out=str(cases)), explicit) == 0
    out = tmp_path / "report"
    assert run_command(args(acceptance_command="run", cases=str(cases), out=str(out), max_calls=20), explicit) == 0
    assert json.loads((out / "report.json").read_text())["totals"]["completed"] == 2
    assert "Rendered outputs" in (out / "report.md").read_text()
    assert run_command(args(acceptance_command="stored", provider="mock", model="mock", out=str(tmp_path / "stored")), explicit) == 0

    assert run_command(args(acceptance_command="run", cases=str(cases), out=str(out), max_calls=20), settings_for(seed.url)) == 1
    assert "SYNTHESIS_PROVIDER=mock" in capsys.readouterr().err
    reference = Settings(database_url="postgresql://tessera:tessera@127.0.0.1:1/tessera", redis_url="redis://unused", _env_file=None,
                         synthesis_provider="mock")
    for command in (args(acceptance_command="cases", count=1, out=str(cases)), args(acceptance_command="stored", provider="mock", model="mock", out=str(out))):
        assert run_command(command, reference) == 1


def test_a_case_file_of_another_version_is_refused(tmp_path):
    from tessera.generation.acceptance import read_cases

    path = tmp_path / "c.json"
    path.write_text('{"version": 9, "cases": []}')
    with pytest.raises(Refused):
        read_cases(str(path))


def test_a_run_records_the_extra_body_it_sent_so_it_can_be_reproduced(seed, tmp_path, monkeypatch):
    from tessera.synthesis import MockSynthesisProvider, create_synthesis_provider

    seed.story()
    cases = tmp_path / "cases.json"
    real = dict(synthesis_api_key="sk", synthesis_api_base="https://api.example.com/v1", synthesis_allowed_origin="https://api.example.com",
                synthesis_model="m1", synthesis_thinking="disabled", synthesis_extra_body='{"chat_template_kwargs": {"enable_thinking": false}}')
    assert run_command(args(acceptance_command="cases", count=5, out=str(cases)), settings_for(seed.url, **real)) == 0
    def offline(settings):  # no network, but the body the real provider would add
        stub = MockSynthesisProvider()
        stub.extra_body = getattr(create_synthesis_provider(settings), "extra_body", {})
        return stub

    monkeypatch.setattr("tessera.generation.acceptance.create_synthesis_provider", offline)
    out = tmp_path / "report"
    assert run_command(args(acceptance_command="run", cases=str(cases), out=str(out), max_calls=20), settings_for(seed.url, **real)) == 0
    sent = {"thinking": {"type": "disabled"}, "chat_template_kwargs": {"enable_thinking": False}}
    assert json.loads((out / "report.json").read_text())["extraBody"] == sent
    assert f"Extra body `{json.dumps(sent, sort_keys=True)}`" in (out / "report.md").read_text()

    mock = tmp_path / "mock"  # the Mock sends nothing, so it records nothing even when the setting is present
    assert run_command(args(acceptance_command="run", cases=str(cases), out=str(mock), max_calls=20),
                       settings_for(seed.url, synthesis_provider="mock", synthesis_extra_body='{"top_k": 5}')) == 0
    assert json.loads((mock / "report.json").read_text())["extraBody"] == {}
