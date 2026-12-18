"""The embedding bench (PV-04, #197), against real Postgres. Mock vectors are hash-random, so a Mock candidate scores near zero;
the arithmetic is checked on the stored vectors, which the fixture places on axes so the right answer is known."""

import json
import math
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import create_engine, text

from tessera.cli import main
from tessera.db.guards import Refused
from tessera.embeddings import EMBEDDING_DIMENSIONS, MockEmbeddingProvider, WrongDimensions, to_vector_literal
from tessera.embeddings.bench import (
    MAX_CHARS,
    Candidate,
    build_cases,
    load_candidates,
    parity,
    render_report,
    run_bench,
)

MOCKS = [Candidate("mockA", "mock", "mock", "plain", ""), Candidate("mockB", "mock", "mock", "plain", "")]


def axis(plane: int, off_axis: float = 0.0) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[plane * 2], vector[plane * 2 + 1] = math.cos(off_axis), math.sin(off_axis)
    return vector


class Seed:
    """Three Stories that make cases, three that must not, and one unclustered distractor with a vector."""

    def __init__(self, url) -> None:
        self.engine = create_engine(url)
        self.url = url
        self.n = 0
        self.publisher = self.sql("INSERT INTO publishers (domain, name) VALUES ('x.example', 'x') RETURNING id")[0][0]
        s1, s2, s3, s4 = (self.story(f"story {i}") for i in range(1, 5))
        self.a = [self.article(f"a{i}", s1, axis(0, 0.05 * i)) for i in range(3)]
        self.b = [self.article(f"b{i}", s2, axis(1, 0.05 * i)) for i in range(2)]
        self.accepted_alone = self.article("c-accepted", s3, axis(2))
        self.pending = self.article("c-pending", s3, axis(2, 0.1), status="pending_review")
        self.d_with = self.article("d-with", s4, axis(3))
        self.d_without = self.article("d-without", s4, None)
        self.loose = self.article("e-loose", None, axis(4))
        self.cased = [*self.a, *self.b]
        self.corpus = [*self.cased, self.accepted_alone, self.pending, self.d_with, self.loose]

    def sql(self, statement, **params):
        with self.engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.all() if result.returns_rows else None

    def story(self, title):
        self.n += 1
        now = datetime(2026, 12, 1, tzinfo=UTC)
        return self.sql('INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt") VALUES (:s, :t, \'world\', :n, :n) RETURNING id',
                        s=f"s-{self.n}", t=title, n=now)[0][0]

    def article(self, title, story, vector, status="auto_accepted", body=None):
        self.n += 1
        article = self.sql(
            'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "storyId", "storyAssignmentStatus", "storyAssignmentScore") '
            "VALUES (:p, :t, :u, :b, 'feed_excerpt', :d, :s, :st, :sc) RETURNING id",
            p=self.publisher, t=title, u=f"https://{self.n}.example/a", b=body or f"{title} body", d=datetime(2026, 12, 1, tzinfo=UTC),
            s=story, st=status if story else None, sc=1 if story else None,
        )[0][0]
        if vector is not None:
            self.sql("UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :i", v=to_vector_literal(vector), i=article)
        return article

    def held(self, candidate):
        return self.sql("SELECT count(*) FROM bench_vectors WHERE candidate = :c", c=candidate)[0][0]


@pytest.fixture
def seed(migrated_database):
    s = Seed(migrated_database)
    yield s
    s.engine.dispose()


def case_doc(seed):
    return build_cases(seed.engine)


def by_name(report):
    return {c["name"]: c for c in report["candidates"]}


# --- cases -----------------------------------------------------------------------------------------------------------------

def test_cases_are_accepted_members_with_vectors_of_a_story_with_two_such_members(seed):
    doc = case_doc(seed)
    assert doc["version"] == 1
    assert {c["article_id"]: set(c["relevant"]) for c in doc["cases"]} == {
        str(x): {str(y) for y in group if y != x} for group in (seed.a, seed.b) for x in group
    }
    assert {c["kind"] for c in doc["cases"]} == {"article"}
    assert len({c["id"] for c in doc["cases"]}) == 5


# --- the run ---------------------------------------------------------------------------------------------------------------

def test_a_run_scores_the_stored_vectors_exactly_and_two_mock_candidates_in_range(seed):
    doc = case_doc(seed)
    doc["cases"].append({"id": "q1", "kind": "query", "query": "anything", "relevant": [str(seed.a[0])], "expect": "answerable"})
    report = run_bench(seed.engine, doc, MOCKS, max_tokens=1)  # Mock candidates send nothing, so a one token cap holds
    current, a, b = report["candidates"]
    assert (current["recallAt5"], current["mrrAt10"], current["failed"]) == (1.0, 1.0, 0)
    assert "biased upward" in current["label"]
    for candidate in (a, b):
        assert 0 <= candidate["recallAt5"] <= 1 and 0 <= candidate["mrrAt10"] <= 1
        assert (candidate["embedded"], candidate["failed"]) == (len(seed.corpus), 0)
    assert report["cases"] == {"evaluated": 5, "skippedUnknownKinds": {"query": 1}, "skippedNotInThisCorpus": 0}
    assert report["corpus"]["articles"] == len(seed.corpus)
    assert "recall@5" in render_report(report) and "1 query" in render_report(report)


def test_a_resumed_run_embeds_only_what_a_candidate_lacks(seed):
    doc = case_doc(seed)
    run_bench(seed.engine, doc, MOCKS[:1], max_tokens=1)
    seed.sql("DELETE FROM bench_vectors WHERE candidate = 'mockA' AND article_id = :i", i=seed.loose)
    run_bench(seed.engine, doc, MOCKS[:1], max_tokens=1)
    assert seed.held("mockA") == len(seed.corpus)


def test_a_hosted_candidate_gets_the_clustering_text_cut_to_the_limit_and_the_key_stays_out_of_the_report(seed):
    seed.article("long", None, axis(5), body="x" * (MAX_CHARS + 500))
    sent = []

    def host(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        sent.extend(inputs)
        return httpx.Response(200, json={"data": [{"embedding": MockEmbeddingProvider().embed(t), "index": i} for i, t in enumerate(inputs)]})

    hosted = Candidate("hosted", "https://host/v1", "bge-m3", "plain", "BENCH_KEY")
    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        report = run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=10_000, environ={"BENCH_KEY": "sk-secret-123"}, client=client)
    assert "a0\na0 body" in sent
    assert max(len(t) for t in sent) == MAX_CHARS and report["corpus"]["truncatedArticles"] == 1
    assert report["tokenEstimate"]["estimated"] == math.ceil(sum(len(t) for t in sent) / 4)
    assert "sk-secret-123" not in json.dumps(report) + render_report(report) and "BENCH_KEY" not in json.dumps(report)


def test_the_run_refuses_over_the_token_cap_before_any_request(seed):
    calls = []

    def host(request):
        calls.append(request)
        return httpx.Response(500)

    hosted = Candidate("hosted", "https://host/v1", "m", "plain", "BENCH_KEY")
    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        with pytest.raises(Refused, match=r"over --max-tokens 1;"):
            run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=1, environ={"BENCH_KEY": "k"}, client=client)
    assert calls == [] and seed.held("hosted") == 0


def test_hosted_batches_fit_the_measured_workers_ai_context_limit(seed):
    for i in range(8):
        seed.article(f"long {i}", None, axis(5), body="x" * 6000)

    def host(request):
        inputs = json.loads(request.content)["input"]
        # This fake tokenizer uses one token per character, with padded batches.
        if max(map(len, inputs)) * len(inputs) > 60_000:
            return httpx.Response(400, text="Max context reached")
        return httpx.Response(200, json={"data": [{"embedding": axis(0), "index": i} for i in range(len(inputs))]})

    hosted = Candidate("hosted", "https://host/v1", "bge-m3", "plain", "K")
    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        report = run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=20_000, environ={"K": "k"}, client=client)
    row = by_name(report)["hosted"]
    assert (row["embedded"], row["failed"], row["lastError"]) == (len(seed.corpus) + 8, 0, "")


def test_a_failed_request_counts_as_failed_embeddings_and_a_wrong_width_stops_the_run(seed):
    hosted = Candidate("hosted", "https://host/v1", "bge-m3", "plain", "BENCH_KEY")
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, text="bad key"))) as client:
        report = run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=10_000, environ={"BENCH_KEY": "sk-1"}, client=client)
    row = by_name(report)["hosted"]
    assert (row["embedded"], row["failed"], row["recallAt5"]) == (0, len(seed.corpus), 0.0)
    assert "400 bad key" in row["lastError"]

    echo = lambda r: httpx.Response(401, text="invalid key sk-secret-123")  # noqa: E731
    with httpx.Client(transport=httpx.MockTransport(echo)) as client:
        report = run_bench(seed.engine, case_doc(seed), [Candidate("echo", "https://host/v1", "m", "plain", "K")], max_tokens=10_000,
                           environ={"K": "sk-secret-123"}, client=client)
    assert "sk-secret-123" not in json.dumps(report) and "invalid key ***" in by_name(report)["echo"]["lastError"]

    wide = lambda r: httpx.Response(200, json={"data": [{"embedding": [0.5] * 1025}] * len(json.loads(r.content)["input"])})  # noqa: E731
    with httpx.Client(transport=httpx.MockTransport(wide)) as client:
        with pytest.raises(WrongDimensions, match="bge-m3 returned 1025 dimensions"):
            run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=10_000, environ={"BENCH_KEY": "k"}, client=client)


def test_a_hosted_candidate_without_its_key_is_refused_and_never_becomes_the_mock(seed):
    hosted = Candidate("hosted", "https://host/v1", "m", "plain", "BENCH_KEY")
    with pytest.raises(Refused, match="BENCH_KEY is not set"):
        run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=10_000, environ={})


def test_the_candidate_file_is_validated(tmp_path):
    def write(entries):
        path = tmp_path / "c.json"
        path.write_text(json.dumps(entries))
        return str(path)

    good = {"name": "bge", "api_base": "https://h/v1", "model": "m", "input_style": "plain", "api_key_env": "K"}
    assert load_candidates(write([good, {"name": "mock1", "api_base": "mock"}])) == [
        Candidate("bge", "https://h/v1", "m", "plain", "K"), Candidate("mock1", "mock", "mock", "plain", ""),
    ]
    for bad, message in [
        ({**good, "input_style": "suffix"}, "input_style must be one of"),
        ({**good, "api_key_env": ""}, "missing api_key_env"),
        ({**good, "name": "current"}, "reserved or repeated"),
    ]:
        with pytest.raises(Refused, match=message):
            load_candidates(write([bad]))


# --- parity ----------------------------------------------------------------------------------------------------------------

def test_parity_of_a_candidate_with_itself_passes_at_one_and_different_vector_spaces_fail(seed):
    run_bench(seed.engine, case_doc(seed), MOCKS, max_tokens=1)
    same = parity(seed.engine, "mockA", "mockA")
    assert (same["pass"], same["min"], same["p1"], same["mean"], same["compared"], same["below"]) == (True, 1.0, 1.0, 1.0, len(seed.corpus), [])
    assert parity(seed.engine, "mockA", "mockB")["pass"] is True  # the Mock is a function of the text alone
    apart = parity(seed.engine, "current", "mockA")
    assert apart["pass"] is False and len(apart["below"]) == len(seed.corpus) and apart["min"] < 0.99
    with pytest.raises(Refused, match="no vectors for candidate 'nobody'"):
        parity(seed.engine, "mockA", "nobody")


def test_parity_on_a_clone_that_never_ran_the_bench_is_a_refusal(seed):
    with pytest.raises(Refused, match="no vectors for candidate 'a'"):
        parity(seed.engine, "a", "b")


def test_two_hosts_serving_the_same_vectors_agree(seed):
    def host(request):
        inputs = json.loads(request.content)["input"]
        return httpx.Response(200, json={"data": [{"embedding": MockEmbeddingProvider().embed(t), "index": i} for i, t in enumerate(inputs)]})

    hosted = Candidate("hosted", "https://host/v1", "m", "plain", "K")
    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        run_bench(seed.engine, case_doc(seed), [hosted, *MOCKS[:1]], max_tokens=10_000, environ={"K": "k"}, client=client)
    assert parity(seed.engine, "hosted", "mockA")["pass"] is True


# --- the command -----------------------------------------------------------------------------------------------------------

def test_the_command_refuses_the_reference_database(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:1/tessera")
    monkeypatch.delenv("TESSERA_ALLOW_REFERENCE", raising=False)
    for argv in (["cases", "--out", "c.json"], ["run", "--cases", "c.json", "--candidates", "k.json", "--out", "o"],
                 ["parity", "--a", "x", "--b", "y", "--out", "o"]):
        assert main(["embedding-bench", *argv]) == 1
        assert "refusing to touch the database named 'tessera'" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []

    monkeypatch.setenv("TESSERA_ALLOW_REFERENCE", "1")  # stack.env sets it; the bench still refuses
    for argv in (["cases", "--out", "c.json"], ["parity", "--a", "x", "--b", "y", "--out", "o"]):
        assert main(["embedding-bench", *argv]) == 1
        assert "refusing to touch the database named 'tessera'" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_one_bad_article_fails_alone_and_pruned_articles_leave_the_bench(seed):
    def host(request):
        inputs = json.loads(request.content)["input"]
        if any(t.startswith("b0\n") for t in inputs):
            return httpx.Response(400, text="too long")
        return httpx.Response(200, json={"data": [{"embedding": MockEmbeddingProvider().embed(t), "index": i} for i, t in enumerate(inputs)]})

    hosted = Candidate("hosted", "https://host/v1", "m", "plain", "K")
    with httpx.Client(transport=httpx.MockTransport(host)) as client:
        row = by_name(run_bench(seed.engine, case_doc(seed), [hosted], max_tokens=10_000, environ={"K": "k"}, client=client))["hosted"]
    assert (row["embedded"], row["failed"]) == (len(seed.corpus) - 1, 1) and "too long" in row["lastError"]

    run_bench(seed.engine, case_doc(seed), MOCKS[:1], max_tokens=1)
    seed.sql("UPDATE articles SET embedding = NULL WHERE id = :i", i=seed.loose)
    run_bench(seed.engine, case_doc(seed), MOCKS[:1], max_tokens=1)
    assert seed.held("mockA") == len(seed.corpus) - 1
    assert parity(seed.engine, "mockA", "mockA")["compared"] == len(seed.corpus) - 1


def test_the_three_commands_end_to_end_on_a_clone(seed, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", seed.url.render_as_string(hide_password=False))
    (tmp_path / "k.json").write_text(json.dumps([{"name": "mockA", "api_base": "mock"}, {"name": "mockB", "api_base": "mock"}]))

    assert main(["embedding-bench", "cases", "--out", "c.json"]) == 0
    assert len(json.loads((tmp_path / "c.json").read_text())["cases"]) == 5
    assert main(["embedding-bench", "run", "--cases", "c.json", "--candidates", "k.json", "--out", "out"]) == 0
    report = json.loads((tmp_path / "out" / "report.json").read_text())
    assert [c["name"] for c in report["candidates"]] == ["current", "mockA", "mockB"]
    assert "recall@5" in (tmp_path / "out" / "report.md").read_text()
    assert main(["embedding-bench", "parity", "--a", "mockA", "--b", "mockA", "--out", "out"]) == 0
    assert json.loads((tmp_path / "out" / "parity.json").read_text())["min"] == 1.0
    assert main(["embedding-bench", "parity", "--a", "current", "--b", "mockA", "--out", "out"]) == 1
    assert main(["embedding-bench", "run", "--cases", "c.json", "--candidates", "k.json", "--out", "out", "--max-tokens", "1"]) == 0
    capsys.readouterr()
