"""PV-05 (#198): every stored vector records its embedding model, and `tessera re-embed` moves a corpus onto one (ADR-0040).

Mock provider only: the real re-embedding runs on clones in PV-22 and PV-23.
"""

import argparse
import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import create_engine, text

from tessera.clustering.run import ClusteringDeps, recompute_story_centroids, run_clustering
from tessera.db.engine import alembic_config
from tessera.embeddings import MockEmbeddingProvider, embedding_text, to_vector_literal
from tessera.embeddings.reembed import counts_by_model, reembed_articles, run_command
from tessera.settings import Settings
from tests.test_clustering import StubNamer, axis_vector

NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)


class World:
    def __init__(self, url) -> None:
        self.url, self.engine = url, create_engine(url)

    def sql(self, statement: str, **params):
        with self.engine.begin() as conn:
            result = conn.execute(text(statement), params)
            return result.fetchall() if result.returns_rows else None

    def publisher(self, domain: str):
        return self.sql("INSERT INTO publishers (domain, name) VALUES (:d, :d) RETURNING id", d=domain)[0][0]

    def story(self, title: str):
        return self.sql('INSERT INTO stories (slug, title, category, "firstSeenAt", "lastSeenAt") VALUES (:t, :t, \'world\', :n, :n) RETURNING id',
                        t=title, n=NOW)[0][0]

    def article(self, publisher, title, model=None, story=None, status=None, score=None):
        """With `model`, a stored vector from that model (an axis vector, so it is not the Mock's)."""
        article = self.sql(
            'INSERT INTO articles ("publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", "storyId", '
            '"storyAssignmentStatus", "storyAssignmentScore") VALUES (:p, :t, :u, :b, \'feed_excerpt\', :n, :s, :st, :sc) RETURNING id',
            p=publisher, t=title, u=f"https://{uuid.uuid4().hex}.example/a", b=f"{title} body", n=NOW, s=story, st=status, sc=score)[0][0]
        if model:
            self.sql('UPDATE articles SET embedding = CAST(:v AS vector), "embeddingModel" = :m WHERE id = :i',
                     v=to_vector_literal(axis_vector(0)), m=model, i=article)
        return article

    def one(self, table: str, id_, *columns: str):
        return self.sql(f'SELECT {", ".join(f"\"{c}\"" for c in columns)} FROM "{table}" WHERE id = :i', i=id_)[0]


@pytest.fixture
def w(migrated_database):
    return World(migrated_database)


def settings_for(url, **fields) -> Settings:
    return Settings(database_url=url.render_as_string(hide_password=False), redis_url="redis://unused", _env_file=None, **fields)


def command_args(**fields) -> argparse.Namespace:
    return argparse.Namespace(**{"apply": False, "batch": 32, "allow_mock": True, **fields})


# --- the revision ---------------------------------------------------------------------------------------------------------

def test_revision_0005_adds_the_column_and_marks_only_existing_vectors_legacy(empty_database):
    command.upgrade(alembic_config(empty_database), "0004")
    w = World(empty_database)
    publisher = w.publisher("one.example")
    with_vector, without = w.article(publisher, "has vector"), w.article(publisher, "no vector")
    w.sql('UPDATE articles SET embedding = CAST(:v AS vector) WHERE id = :i', v=to_vector_literal(axis_vector(0)), i=with_vector)
    centroid, bare = w.story("has centroid"), w.story("no centroid")
    w.sql('UPDATE stories SET embedding = CAST(:v AS vector) WHERE id = :i', v=to_vector_literal(axis_vector(0)), i=centroid)

    command.upgrade(alembic_config(empty_database), "head")

    assert w.one("articles", with_vector, "embeddingModel") == ("legacy",)
    assert w.one("articles", without, "embeddingModel") == (None,)
    assert w.one("stories", centroid, "embeddingModel") == ("legacy",)
    assert w.one("stories", bare, "embeddingModel") == (None,)


# --- the writers ----------------------------------------------------------------------------------------------------------

def test_clustering_records_mock_on_the_articles_it_embeds(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    story = w.story("An event")
    member = w.article(first, "member", model="legacy", story=story, status="auto_accepted", score=1)
    fresh = w.article(second, "fresh")

    run_clustering(w.engine, ClusteringDeps(MockEmbeddingProvider(), StubNamer()))

    assert w.one("articles", fresh, "embeddingModel") == ("mock",)
    assert w.one("articles", member, "embeddingModel") == ("legacy",)  # already embedded: clustering leaves it alone
    assert w.one("stories", story, "embeddingModel") == ("legacy",)


def test_a_centroid_names_the_one_model_its_members_share_else_mixed_and_null_when_empty(w):
    publisher = w.publisher("one.example")
    shared, mixed, unrecorded, empty = w.story("shared"), w.story("mixed"), w.story("unrecorded"), w.story("empty")
    for story, models in ((shared, ("m1", "m1")), (mixed, ("m1", "m2")), (unrecorded, ("m1", "m1")), (empty, ())):
        for i, model in enumerate(models):
            w.article(publisher, f"{story}-{i}", model=model, story=story, status="auto_accepted", score=1)
    # A pending proposal is not a member: its model must not turn a one-model Story into a mixed one.
    w.article(publisher, "proposal", model="m9", story=shared, status="pending_review", score=0.8)

    w.sql('UPDATE articles SET "embeddingModel" = NULL WHERE "storyId" = :s AND title LIKE \'%-0\'', s=unrecorded)  # a vector with no recorded model

    recompute_story_centroids(w.engine)

    assert [w.one("stories", s, "embeddingModel")[0] for s in (shared, mixed, unrecorded, empty)] == ["m1", "mixed", "mixed", None]


# --- the command ----------------------------------------------------------------------------------------------------------

def test_apply_moves_every_vector_to_the_mock_and_leaves_membership_alone(w):
    first, second = w.publisher("one.example"), w.publisher("two.example")
    story = w.story("An event")
    accepted = w.article(first, "accepted", model="legacy", story=story, status="auto_accepted", score=0.9)
    pending = w.article(second, "proposal", model="legacy", story=story, status="pending_review", score=0.7)
    loose = w.article(second, "loose", model="legacy")
    unembedded = w.article(second, "never embedded")
    recompute_story_centroids(w.engine)
    assert w.one("stories", story, "embeddingModel") == ("legacy",)
    membership = {a: w.one("articles", a, "storyId", "storyAssignmentStatus", "storyAssignmentScore") for a in (accepted, pending, loose)}

    assert run_command(command_args(apply=True), settings_for(w.url, embedding_provider="mock")) == 0

    assert counts_by_model(w.engine) == {"mock": 3}
    mock = MockEmbeddingProvider()
    for id_, title in ((accepted, "accepted"), (pending, "proposal"), (loose, "loose")):
        expected = to_vector_literal(mock.embed(embedding_text(title, f"{title} body")))
        assert w.sql('SELECT embedding = CAST(:v AS vector), "embeddingModel" FROM articles WHERE id = :i', v=expected, i=id_) == [(True, "mock")]
    assert w.one("articles", unembedded, "embedding", "embeddingModel") == (None, None)
    assert {a: w.one("articles", a, "storyId", "storyAssignmentStatus", "storyAssignmentScore") for a in membership} == membership
    # The centroid is the accepted member's new vector alone: the pending proposal stays out of it.
    assert w.one("stories", story, "embeddingModel") == ("mock",)
    assert w.sql('SELECT s.embedding = a.embedding FROM stories s, articles a WHERE s.id = :s AND a.id = :a', s=story, a=accepted)[0][0]


def test_a_dry_run_changes_nothing(w, capsys):
    w.article(w.publisher("one.example"), "legacy one", model="legacy")

    assert run_command(command_args(), settings_for(w.url, embedding_provider="mock")) == 0

    assert counts_by_model(w.engine) == {"legacy": 1}
    assert "legacy: 1" in capsys.readouterr().out


class FailsOnSecondBatch(MockEmbeddingProvider):
    def __init__(self) -> None:
        self.requests: list[int] = []

    def embed_batch(self, texts, kind="passage"):
        self.requests.append(len(texts))
        if len(self.requests) == 2:
            raise RuntimeError("429 rate limited")
        return super().embed_batch(texts, kind)


class Counting(MockEmbeddingProvider):
    def __init__(self) -> None:
        self.requests: list[int] = []

    def embed_batch(self, texts, kind="passage"):
        self.requests.append(len(texts))
        return super().embed_batch(texts, kind)


def test_a_rerun_after_an_interrupted_batch_re_embeds_only_the_rest(w):
    publisher = w.publisher("one.example")
    for i in range(5):
        w.article(publisher, f"legacy {i}", model="legacy")

    with pytest.raises(RuntimeError, match="429"):
        reembed_articles(w.engine, FailsOnSecondBatch(), batch_size=2)
    assert counts_by_model(w.engine) == {"mock": 2, "legacy": 3}  # the first batch committed; the failed one wrote nothing

    resumed = Counting()
    assert reembed_articles(w.engine, resumed, batch_size=2) == 3
    assert resumed.requests == [2, 1]
    assert counts_by_model(w.engine) == {"mock": 5}


def test_refuses_the_mock_without_allow_mock(w, capsys):
    w.article(w.publisher("one.example"), "legacy one", model="legacy")

    assert run_command(command_args(apply=True, allow_mock=False), settings_for(w.url, embedding_provider="mock")) == 1

    assert "Mock" in capsys.readouterr().err
    assert counts_by_model(w.engine) == {"legacy": 1}


def test_refuses_a_batch_size_below_one(w, capsys):
    assert run_command(command_args(batch=0), settings_for(w.url, embedding_provider="mock")) == 1
    assert "--batch" in capsys.readouterr().err


def test_refuses_the_reference_database_by_name_even_with_the_override(monkeypatch, capsys):
    monkeypatch.setenv("TESSERA_ALLOW_REFERENCE", "1")
    reference = Settings(database_url="postgresql://tessera:tessera@127.0.0.1:1/tessera", redis_url="redis://unused",
                         embedding_provider="mock", _env_file=None)

    assert run_command(command_args(apply=True), reference) == 1

    assert "refused" in capsys.readouterr().err
