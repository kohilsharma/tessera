"""The entity resolution pass, merge review queue and Admin handlers (S01-22, #141), against real Postgres. Ports of the matching groups
of `backend/tests/entityResolution.test.ts`: the fixtures, the bars and the expected outcomes are the reference's. The two worker tests
and the trigger are in `test_graph_queue.py`; `parity/test_entity_resolution_pass.py` runs the reference's pass and this one on one clone.

Staging goes through the ingestion port's `stage_annotations`, as the reference's goes through its connector's own function, so the
occurrences under test are the ones a GKG run would have written."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.graph.config import ENTITY_MERGE_AUTO_SIMILARITY, ENTITY_MERGE_REVIEW_SIMILARITY, ENTITY_PROMOTION_FLOOR, PROMOTABLE_KINDS
from tessera.graph.merge import MergeSide, apply_entity_merge
from tessera.graph.resolution import rebuild_edges, run_entity_resolution
from tessera.ingestion.retention import prune_expired_gdelt_articles
from tessera.ingestion.run_connector import stage_annotations
from tessera.market.tickers import CURATED_TICKERS
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_clustering import World, admin, call  # noqa: F401  (`admin`: a student, an investor and an admin user)

FLOOR = ENTITY_PROMOTION_FLOOR
EDGES_PER_ENTITY = 25

# Every merge test asserts the band its pair falls in before asserting what the pass did about it: the bars are configurable, so a
# test that only asserted the outcome would start passing for the wrong reason if a default moved.
AUTO_PAIR = ("Massachusetts Institute of Technology", "Massachusets Institute of Technology")
BAND_PAIR = ("Australian Associated Press", "Australian Associated")
# Three spellings of one organization, for the case a refusal has to outlive the names it was made about: `...Commission` is in the
# band against the truncation and above the bar against the typo, and the truncation is still inside the band against the typo.
REFUSED = "Securities and Exchange Commission"
AGAINST = "Securities and Exchange"
FOLDS_INTO = "Securities and Exchange Commision"


class Graph(World):
    """World plus annotations, a pass, and the graph read back by name."""

    def __init__(self, h) -> None:  # noqa: F811
        super().__init__(h)
        self.offset = 0
        self.settings = h.client.app.state.settings

    def annotate(self, article, named: list[tuple[str, str, str | None]]) -> None:
        """`named` is (kind, name, featureId). An occurrence's offset is positional and never asserted on."""
        rows = []
        for kind, name, feature_id in named:
            self.offset += 1
            detail = {"featureId": feature_id, "countryCode": "US", "latitude": 1, "longitude": 2} if kind == "location" else None
            rows.append({"kind": kind, "surfaceName": name, "charOffset": self.offset, "locationDetail": detail})
        with Session(self.engine) as session, session.begin():
            stage_annotations(session, article, rows)

    def co_mention(self, publisher, names, count, label=None, kind="person") -> list[uuid.UUID]:
        """One Article per name set, `count` times over: the cheapest way to put a name above or below the floor."""
        label = label or "+".join(names)
        made = []
        for index in range(count):
            article = self.article(publisher, f"{label} {index}", mode="metadata_only")
            self.annotate(article, [(kind, name, None) for name in names])
            made.append(article)
        return made

    def star(self, publisher, hub, prefix, count) -> None:
        """A hub named alongside EDGES_PER_ENTITY others in every one of `count` Articles."""
        names = [hub, *(f"{prefix} {i}" for i in range(EDGES_PER_ENTITY))]
        for index in range(count):
            article = self.article(publisher, f"{prefix} article {index}", mode="metadata_only")
            self.annotate(article, [("person", name, None) for name in names])

    def merge_pair(self, publisher, pair):
        """The survivor is the better-attested side (one Article more), which is what fixes the orientation."""
        survivor, merged = pair
        return (
            self.co_mention(publisher, [survivor, "Global Newswire"], FLOOR + 1, "survivor", "organization"),
            self.co_mention(publisher, [merged, "Regional Press Club"], FLOOR, "merged", "organization"),
        )

    def resolve(self, **settings):
        config = self.settings.model_copy(update=settings) if settings else self.settings
        return run_entity_resolution(self.engine, config)

    def entities(self):
        return [tuple(r) for r in self.sql('SELECT kind, "canonicalName", "normalizedName", "featureId" FROM entities ORDER BY kind, "normalizedName", COALESCE("featureId", \'\')')]

    def names(self) -> list[str]:
        return [r[1] for r in self.entities()]

    def edges(self):
        return [tuple(r) for r in self.sql(
            "SELECT LEAST(a.\"canonicalName\", b.\"canonicalName\") || ' — ' || GREATEST(a.\"canonicalName\", b.\"canonicalName\") AS pair, "
            'COUNT(*)::int AS citations FROM entity_edges e JOIN entities a ON a.id = e."entityAId" JOIN entities b ON b.id = e."entityBId" '
            "GROUP BY 1 ORDER BY 2 DESC, 1 ASC")]

    def edge_citations(self, one, other) -> int:
        return self.sql(
            'SELECT COUNT(*)::int FROM entity_edges e JOIN entities a ON a.id = e."entityAId" JOIN entities b ON b.id = e."entityBId" '
            'WHERE (a."canonicalName" = :one AND b."canonicalName" = :other) OR (a."canonicalName" = :other AND b."canonicalName" = :one)',
            one=one, other=other)[0][0]

    def uncited_edges(self):
        """AGENTS.md: every EntityEdge carries its source Article. Asserted directly, not trusted to the cascade that keeps it true."""
        return self.sql('SELECT e.id FROM entity_edges e LEFT JOIN articles a ON a.id = e."articleId" WHERE a.id IS NULL')

    def proposals(self):
        return [tuple(r) for r in self.sql(
            'SELECT s."canonicalName", m."canonicalName", p.similarity FROM entity_merge_proposals p '
            'JOIN entities s ON s.id = p."survivorEntityId" JOIN entities m ON m.id = p."mergedEntityId" ORDER BY p.similarity DESC, 1, 2')]

    def only_proposal_id(self) -> uuid.UUID:
        return self.sql('SELECT id FROM entity_merge_proposals')[0][0]

    def aliases(self):
        return [tuple(r) for r in self.sql('SELECT "normalizedName", "targetNormalizedName" FROM entity_aliases ORDER BY 1')]

    def similarity(self, one, other) -> float:
        return self.sql("SELECT similarity(lower(:a), lower(:b))::float", a=one, b=other)[0][0]


@pytest.fixture
def g(h):  # noqa: F811
    graph = Graph(h)
    yield graph
    # Every candidate name a pass considered ends either promoted or below the floor, or an operator reading a run is reading a number
    # that means nothing. Asserted for every run the suite persists, not only the ones a test thought to check.
    assert h.sql('SELECT id FROM entity_resolution_runs WHERE promoted + "belowFloor" <> considered') == []


# --- the pass -------------------------------------------------------------------------------------------------------------

def test_a_name_that_clears_the_floor_is_promoted_one_that_does_not_is_not_and_a_theme_never(g):
    publisher = g.publisher("floor.example")
    g.co_mention(publisher, ["Ada Lovelace"], FLOOR)
    g.co_mention(publisher, ["Passing Mention"], FLOOR - 1)
    for article in g.co_mention(publisher, ["Grace Hopper"], FLOOR):
        g.annotate(article, [("theme", "TAX_FNCACT", None)])  # as many Articles as anything else: only ADR-0028's exclusion keeps it out
    run = g.resolve()
    assert run["status"] == "succeeded" and g.names() == ["Ada Lovelace", "Grace Hopper"]
    assert (run["considered"], run["promoted"], run["belowFloor"]) == (3, 2, 1)  # the Theme is excluded before the floor
    assert "theme" not in PROMOTABLE_KINDS


def test_case_punctuation_and_whitespace_fold_onto_one_entity_displayed_by_its_commonest_form(g):
    publisher = g.publisher("fold.example")
    # Five Articles spelling one person five ways: no single spelling clears the floor, only the fold puts them above it together.
    for spelling in ["Jean-Luc Bernard", "jean luc bernard", "JEAN-LUC BERNARD", "Jean  Luc Bernard", "Jean-Luc Bernard"]:
        g.annotate(g.article(publisher, f"bernard {spelling}", mode="metadata_only"), [("person", spelling, None)])
    run = g.resolve()
    assert g.entities() == [("person", "Jean-Luc Bernard", "jean luc bernard", None)]  # the commonest form, not the fold
    assert (run["considered"], run["promoted"]) == (1, 1)


def test_the_fold_keeps_accented_letters_apart_from_their_bare_forms(g):
    """`[:alnum:]` and not `a-z0-9`: the latter folds `José` to `jos` and invents the duplicate the fold exists to remove."""
    publisher = g.publisher("accent.example")
    g.co_mention(publisher, ["José Álvarez"], FLOOR)
    g.resolve()
    assert [r[2] for r in g.entities()] == ["josé álvarez"]


def test_a_locations_featureid_is_kept_and_one_name_in_two_places_is_two_entities(g):
    publisher = g.publisher("gazetteer.example")
    for feature_id in ("FEAT-IL", "FEAT-MO"):
        for index in range(FLOOR):
            g.annotate(g.article(publisher, f"springfield {feature_id} {index}", mode="metadata_only"), [("location", "Springfield", feature_id)])
    g.co_mention(publisher, ["Springfield"], FLOOR, "person springfield")  # kind is part of identity: not folded into either place
    for index in range(FLOOR - 1):
        g.annotate(g.article(publisher, f"smallville {index}", mode="metadata_only"), [("location", "Smallville", "FEAT-KS")])
    run = g.resolve()
    assert g.entities() == [
        ("location", "Springfield", "springfield", "FEAT-IL"),
        ("location", "Springfield", "springfield", "FEAT-MO"),
        ("person", "Springfield", "springfield", None),
    ]
    assert (run["considered"], run["promoted"], run["belowFloor"]) == (4, 3, 1)


def test_an_entity_leaves_the_working_set_once_its_articles_have_aged_out(g):
    publisher = g.publisher("rolling.example")
    articles = g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR)
    first = g.resolve()
    assert (first["promoted"], first["edgesBuilt"], first["demoted"]) == (2, 1, 0)
    g.sql("DELETE FROM articles WHERE id = :i", i=articles[0])  # what the Retention Window does: the Article goes, and its annotations
    second = g.resolve()
    assert (second["considered"], second["promoted"], second["belowFloor"], second["demoted"]) == (2, 0, 2, 2)
    assert g.entities() == [] and g.edges() == []


def test_every_edge_is_cited_to_an_article_and_none_is_left_uncited_when_articles_are_deleted(g):
    publisher = g.publisher("citations.example")
    shared = g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR + 2)
    g.resolve()
    assert g.edges() == [("Ada Lovelace — Grace Hopper", FLOOR + 2)] and g.uncited_edges() == []
    g.sql("DELETE FROM articles WHERE id = :i", i=shared[0])  # one citation withdrawn: the edge is weaker, and still an edge
    assert g.edge_citations("Ada Lovelace", "Grace Hopper") == FLOOR + 1 and g.uncited_edges() == []
    g.sql("DELETE FROM articles WHERE id = ANY(CAST(:ids AS uuid[]))", ids=[str(i) for i in shared[1:]])  # every citation withdrawn
    assert g.edges() == [] and g.uncited_edges() == []  # the edge stops existing without waiting for a pass


def test_an_edge_row_is_one_per_ordered_pair_per_article_and_the_pair_is_in_postgres_uuid_order(g):
    publisher = g.publisher("shape.example")
    g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper", "Katherine Johnson"], FLOOR)
    g.resolve()
    assert g.sql('SELECT COUNT(*), COUNT(DISTINCT ("entityAId", "entityBId", "articleId")), bool_and("entityAId" < "entityBId") FROM entity_edges') == [(3 * FLOOR, 3 * FLOOR, True)]
    assert g.sql('SELECT "entityAId", "entityBId", "articleId" FROM entity_edges LIMIT 1')[0][2] is not None


def test_a_pair_outside_the_strongest_edges_per_entity_of_both_its_ends_is_dropped(g):
    publisher = g.publisher("bound.example")
    # Two dense clusters, each hub holding EDGES_PER_ENTITY neighbours at the same weight, and one Article naming both hubs together.
    g.star(publisher, "Hub One", "Alpha", FLOOR)
    g.star(publisher, "Hub Two", "Beta", FLOOR)
    bridge = g.article(publisher, "bridge", mode="metadata_only")
    g.annotate(bridge, [("person", "Hub One", None), ("person", "Hub Two", None)])
    run = g.resolve()
    assert run["promoted"] == 2 + 2 * EDGES_PER_ENTITY
    assert g.edge_citations("Hub One", "Hub Two") == 0  # each hub's weakest of EDGES_PER_ENTITY + 1 neighbours, so outside both bounds
    assert g.edge_citations("Hub One", "Alpha 0") == FLOOR
    within_cluster = (EDGES_PER_ENTITY + 1) * EDGES_PER_ENTITY // 2
    assert run["edgesBuilt"] == 2 * within_cluster and len(g.edges()) == 2 * within_cluster


def test_a_pair_inside_only_the_weaker_ends_bound_is_kept_so_no_entity_loses_its_own_strongest_edge(g):
    publisher = g.publisher("union.example")
    g.star(publisher, "Hub One", "Alpha", FLOOR + 1)
    outsider = g.co_mention(publisher, ["Hub One", "Lone Witness"], FLOOR, "lone")
    g.resolve()
    # Bounding from the hub's side alone would delete the only edge `Lone Witness` has.
    assert g.edge_citations("Hub One", "Lone Witness") == len(outsider)
    assert g.edge_citations("Hub One", "Alpha 0") == FLOOR + 1


def test_a_rerun_over_unchanged_annotations_keeps_the_same_entity_ids_and_edges(g):
    publisher = g.publisher("idempotent.example")
    g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper", "Katherine Johnson"], FLOOR)
    first = g.resolve()
    before, edges_before = g.sql("SELECT id, \"canonicalName\" FROM entities ORDER BY id"), g.edges()
    second = g.resolve()
    # The same ids, not merely the same names: refusals and the read paths reference Entities by id.
    assert g.sql("SELECT id, \"canonicalName\" FROM entities ORDER BY id") == before and g.edges() == edges_before
    assert second["demoted"] == 0
    for key in ("considered", "promoted", "belowFloor", "edgesBuilt", "annotationsRead"):
        assert second[key] == first[key]


def test_a_pass_rewrites_only_the_edges_that_changed(g):
    publisher = g.publisher("difference.example")
    kept = g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR + 1)
    g.resolve()
    rows = {r.articleId: r.id for r in g.sql('SELECT id, "articleId" FROM entity_edges')}

    gone = kept.pop()
    g.sql('DELETE FROM gkg_annotations WHERE "articleId" = :a', a=gone)
    added = g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], 1, "added")
    run = g.resolve()

    after = {r.articleId: r.id for r in g.sql('SELECT id, "articleId" FROM entity_edges')}
    assert set(after) == {*kept, *added} and run["edgesBuilt"] == 1
    # The same row ids: a citation that still holds was left alone, not deleted and written again.
    assert all(after[article] == rows[article] for article in kept)


def test_a_prune_during_a_pass_skips_its_turn_and_neither_fails(g, monkeypatch):
    """2026-12-24: the prune's cascade and the pass's own delete of EntityEdges deadlocked, and Postgres cancelled the pass."""
    aged = g.co_mention(g.publisher("aged.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    g.sql("UPDATE articles SET \"createdAt\" = now() - interval '30 days'")
    pruned_during_the_pass = []

    def prune_then_rebuild(conn, edges_per_entity):
        pruned_during_the_pass.append(prune_expired_gdelt_articles(g.engine, 2))
        return rebuild_edges(conn, edges_per_entity)

    monkeypatch.setattr("tessera.graph.resolution.rebuild_edges", prune_then_rebuild)
    run = g.resolve()

    assert (run["status"], run["errorSummary"], pruned_during_the_pass) == ("succeeded", None, [None])
    assert g.edges() == [("Ada Lovelace — Grace Hopper", FLOOR)]
    assert prune_expired_gdelt_articles(g.engine, 2) == len(aged) and g.edges() == []


def test_a_database_failure_is_recorded_as_the_bare_database_message(g, monkeypatch):
    def break_sql(conn):
        conn.execute(text("SELECT 1 FROM no_such_table"))

    monkeypatch.setattr("tessera.graph.resolution.read_counts", break_sql)
    run = g.resolve()
    monkeypatch.undo()
    # node-postgres `err.message` is the primary message only: no LINE/caret context, no "[SQL:" wrapper.
    assert (run["status"], run["errorSummary"]) == ("failed", 'relation "no_such_table" does not exist')


def test_a_failed_pass_is_persisted_with_its_reason_and_leaves_the_graph_the_last_one_built(g, monkeypatch):
    publisher = g.publisher("failure.example")
    g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR)
    g.resolve()
    survived = g.entities()

    def refuse(_conn):
        raise RuntimeError("could not serialize access due to concurrent update")

    monkeypatch.setattr("tessera.graph.resolution.read_counts", refuse)
    run = g.resolve()
    monkeypatch.undo()
    assert (run["status"], run["errorSummary"]) == ("failed", "could not serialize access due to concurrent update")
    assert run["completedAt"] is not None
    # One transaction, so a failure is a rollback: a reader sees the graph the last successful pass left, never half of a rebuild.
    assert g.entities() == survived and g.edges() == [("Ada Lovelace — Grace Hopper", FLOOR)]


def test_a_pass_that_failed_after_counting_reports_nothing_promoted_because_nothing_was(g):
    """The failure above never reaches the counting. This one has counted its candidates and promoted them, and *then* throws: a
    CHECK the edge insert cannot satisfy fails the pass at its last step, the only one whose size is the square of the window."""
    publisher = g.publisher("rollback.example")
    g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR)
    g.sql('ALTER TABLE entity_edges ADD CONSTRAINT "CHK_test_refuse" CHECK (false)')
    try:
        run = g.resolve()
    finally:
        g.sql('ALTER TABLE entity_edges DROP CONSTRAINT "CHK_test_refuse"')
    assert run["status"] == "failed"
    # What the pass read is true either way, so a failed run still states the size of its input.
    assert (run["considered"], run["annotationsRead"]) == (2, 2 * FLOOR)
    # What it wrote is not: the rollback means no name is an Entity, so the ledger says so.
    assert (run["promoted"], run["belowFloor"], run["demoted"], run["edgesBuilt"]) == (0, 2, 0, 0) and g.entities() == []


def test_one_entity_is_resolved_across_the_curated_corpus_and_the_firehose_and_cites_both(g):
    """ADR-0029: the Curated Corpus is closed to clustering and *open* to resolution: the permanent half of a graph whose firehose half rolls over."""
    publisher = g.publisher("both.example")
    g.co_mention(publisher, ["Ada Lovelace", "Grace Hopper"], FLOOR - 1)
    story = g.story("Curated coverage", datetime(2026, 8, 31, 9, tzinfo=UTC))
    curated = g.article(publisher, "Curated reporting naming both", mode="manual_fixture", story=story)
    g.annotate(curated, [("person", "Ada Lovelace", None), ("person", "Grace Hopper", None)])
    g.resolve()
    assert g.names() == ["Ada Lovelace", "Grace Hopper"]  # the fixture Article is the fifth citation: without it neither clears the floor
    assert g.edges() == [("Ada Lovelace — Grace Hopper", FLOOR)]
    assert curated in [r[0] for r in g.sql('SELECT "articleId" FROM entity_edges')]


def test_a_curated_organization_is_given_its_ticker_and_nothing_else_is(g):
    publisher = g.publisher("ticker.example")
    g.co_mention(publisher, ["Apple", "Tim Quill"], FLOOR, "apple", "organization")
    g.co_mention(publisher, ["Apple"], FLOOR, "person apple", "person")  # a person named like a curated organization has no ticker
    g.resolve()
    assert g.sql('SELECT kind, "normalizedName", ticker FROM entities ORDER BY kind, "normalizedName"') == [
        ("organization", "apple", "AAPL"), ("organization", "tim quill", None), ("person", "apple", None)]
    assert CURATED_TICKERS["apple"] == "AAPL"


# --- merges ---------------------------------------------------------------------------------------------------------------

def test_a_pair_above_the_automatic_bar_is_merged_by_the_pass_and_remembered_by_name(g):
    publisher = g.publisher("auto.example")
    g.merge_pair(publisher, AUTO_PAIR)
    assert g.similarity(*AUTO_PAIR) >= ENTITY_MERGE_AUTO_SIMILARITY
    run = g.resolve()
    assert AUTO_PAIR[0] in g.names() and AUTO_PAIR[1] not in g.names()  # one name where the annotations hold two: the better-attested one
    assert g.aliases() == [(AUTO_PAIR[1].lower(), AUTO_PAIR[0].lower())]  # the alias is the merge: without it the next pass promotes the typo again
    assert g.proposals() == []
    assert (run["merged"], run["proposed"], run["promoted"]) == (1, 0, 4)  # both spellings were promoted before either was merged


def test_a_merged_names_reporting_is_carried_onto_the_survivors_edges(g):
    g.merge_pair(g.publisher("carry.example"), AUTO_PAIR)
    g.resolve()
    assert g.edges() == [(f"Global Newswire — {AUTO_PAIR[0]}", FLOOR + 1), (f"{AUTO_PAIR[0]} — Regional Press Club", FLOOR)]
    assert g.uncited_edges() == []


def test_a_merge_outlasts_the_pass_that_made_it(g):
    g.merge_pair(g.publisher("lasting.example"), AUTO_PAIR)
    first = g.resolve()
    second = g.resolve()
    assert AUTO_PAIR[1] not in g.names()
    # The merged spelling folds into the survivor before the floor is applied, so the second pass considers one name fewer.
    assert (second["considered"], second["merged"], second["proposed"]) == (first["considered"] - 1, 0, 0)
    assert g.edges() == [(f"Global Newswire — {AUTO_PAIR[0]}", FLOOR + 1), (f"{AUTO_PAIR[0]} — Regional Press Club", FLOOR)]


def test_a_pair_in_the_band_beneath_the_bar_is_held_as_a_proposal_and_changes_nothing(g):
    g.merge_pair(g.publisher("band.example"), BAND_PAIR)
    similarity = g.similarity(*BAND_PAIR)
    assert ENTITY_MERGE_REVIEW_SIMILARITY <= similarity < ENTITY_MERGE_AUTO_SIMILARITY
    run = g.resolve()
    # v3 §18.5: a wrong merge is more harmful than an unresolved duplicate, so the graph reads exactly as it would without the proposal.
    assert g.names() == [BAND_PAIR[1], BAND_PAIR[0], "Global Newswire", "Regional Press Club"] and g.aliases() == []
    assert g.edges() == [(f"{BAND_PAIR[0]} — Global Newswire", FLOOR + 1), (f"{BAND_PAIR[1]} — Regional Press Club", FLOOR)]
    [(survivor, merged, stored)] = g.proposals()  # oriented by attestation, so the queue and an accept agree on which name remains
    assert (survivor, merged, stored) == (BAND_PAIR[0], BAND_PAIR[1], pytest.approx(similarity, abs=1e-5))
    assert (run["merged"], run["proposed"]) == (0, 1)


def test_a_bar_that_the_real_column_rounds_to_is_met_as_it_is_in_the_reference(g):
    """The reference's untyped `$1` meets the `real` similarity as `real`; a float8 bind would put a stored 0.9::real (0.89999998)
    below a bar of 0.9 and turn an automatic merge into a proposal. The bar here is the pair's own score plus a float8 sliver that
    `real` rounds away."""
    g.merge_pair(g.publisher("real.example"), BAND_PAIR)
    stored = g.sql("SELECT similarity(:a, :b)::float", a=BAND_PAIR[0].lower(), b=BAND_PAIR[1].lower())[0][0]
    run = g.resolve(graph_entity_merge_auto_similarity=stored + 1e-9)
    assert (run["merged"], run["proposed"]) == (1, 0)


def test_a_pair_exactly_on_the_review_bar_survives_the_index_shortlist(g):
    """`%` compares in float8, so with the bar itself as its threshold it would drop a pair whose `real` score rounds to the bar."""
    g.merge_pair(g.publisher("tie.example"), BAND_PAIR)
    stored = g.sql("SELECT similarity(:a, :b)::float", a=BAND_PAIR[0].lower(), b=BAND_PAIR[1].lower())[0][0]
    assert g.resolve(graph_entity_merge_review_similarity=stored + 1e-9)["proposed"] == 1


def test_a_held_pair_is_re_oriented_when_attestation_moves_rather_than_left_behind(g):
    publisher = g.publisher("reorient.example")
    g.merge_pair(publisher, BAND_PAIR)
    g.resolve()
    assert [(s, m) for s, m, _ in g.proposals()] == [(BAND_PAIR[0], BAND_PAIR[1])]
    # The weaker spelling overtakes: two more Articles name it, so it is the better attested side and the pair is oriented the other way round.
    g.co_mention(publisher, [BAND_PAIR[1], "Regional Press Club"], 2, "overtake", "organization")
    second = g.resolve()
    assert second["proposed"] == 1  # one proposal, not two: a proposal is derived, so the pair no longer staged stops being one
    assert [(s, m) for s, m, _ in g.proposals()] == [(BAND_PAIR[1], BAND_PAIR[0])]


def test_two_names_that_merely_share_a_kind_propose_nothing(g):
    g.co_mention(g.publisher("distinct.example"), ["Ada Lovelace", "Grace Hopper"], FLOOR)
    assert g.similarity("Ada Lovelace", "Grace Hopper") < ENTITY_MERGE_REVIEW_SIMILARITY
    run = g.resolve()
    assert g.proposals() == [] and run["proposed"] == 0


def test_a_perfect_name_match_across_kinds_is_never_merged(g):
    publisher = g.publisher("kinds.example")
    g.co_mention(publisher, ["Bloomberg", "Ada Lovelace"], FLOOR, "person side", "person")
    g.co_mention(publisher, ["Bloomberg", "Global Newswire"], FLOOR, "org side", "organization")
    run = g.resolve()
    assert g.names().count("Bloomberg") == 2 and (run["merged"], run["proposed"]) == (0, 0)


def test_the_merge_seam_refuses_a_cross_kind_fold_not_only_in_the_pairs_the_pass_stages(g):
    publisher = g.publisher("seam.example")
    g.co_mention(publisher, ["Bloomberg", "Ada Lovelace"], FLOOR, "person side", "person")
    g.co_mention(publisher, ["Bloomberg", "Global Newswire"], FLOOR, "org side", "organization")
    g.resolve()
    as_org, as_person = [MergeSide(r[0], r[1], r[2], r[3]) for r in g.sql(
        'SELECT id, kind, "normalizedName", COALESCE("featureId", \'\') FROM entities WHERE "canonicalName" = \'Bloomberg\' ORDER BY kind')]
    with pytest.raises(ValueError, match="across kinds or FeatureIDs"), g.engine.begin() as conn:
        apply_entity_merge(conn, as_org, as_person)
    assert g.names().count("Bloomberg") == 2 and g.aliases() == []


def test_an_accepted_merge_survives_entity_id_churn(g):
    """The memory is the alias by normalized name, never the Entity id: delete every Entity between passes and the merged spelling
    still folds into the survivor when both are promoted afresh under new ids."""
    g.merge_pair(g.publisher("churn.example"), AUTO_PAIR)
    g.resolve()
    ids = {r[0] for r in g.sql("SELECT id FROM entities")}
    g.sql("DELETE FROM entities")  # an Entity recreated under a new id, as a demotion and a re-promotion do
    again = g.resolve()
    assert {r[0] for r in g.sql("SELECT id FROM entities")}.isdisjoint(ids)
    assert AUTO_PAIR[1] not in g.names() and AUTO_PAIR[0] in g.names()
    assert (again["merged"], again["proposed"]) == (0, 0) and g.aliases() == [(AUTO_PAIR[1].lower(), AUTO_PAIR[0].lower())]


def test_an_admin_accepted_merge_also_survives_entity_id_churn(admin, g):
    one_proposal(g, "accept-churn.example")
    assert decide(admin, g.only_proposal_id(), "accept").status_code == 200
    ids = {r[0] for r in g.sql("SELECT id FROM entities")}
    g.sql("DELETE FROM entities")
    again = g.resolve()
    assert {r[0] for r in g.sql("SELECT id FROM entities")}.isdisjoint(ids)
    assert BAND_PAIR[1] not in g.names() and BAND_PAIR[0] in g.names()
    assert (again["merged"], again["proposed"]) == (0, 0) and g.aliases() == [(BAND_PAIR[1].lower(), BAND_PAIR[0].lower())]


# --- the review queue and its decision --------------------------------------------------------------------------------------

def one_proposal(g, domain: str):
    g.merge_pair(g.publisher(domain), BAND_PAIR)
    g.resolve()


def decide(admin, proposal, decision, sub="user_a"):  # noqa: F811
    return call(admin, "PATCH", f"/graph/merge-proposals/{proposal}", sub=sub, json={"decision": decision})


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/graph/merge-proposals", None),
    ("PATCH", "/graph/merge-proposals/00000000-0000-4000-8000-000000000000", {"decision": "accept"}),
    ("POST", "/graph/resolution-runs", None),
])
def test_every_admin_handler_is_admin_only(admin, method, path, body):
    kw = {} if body is None else {"json": body}
    assert call(admin, method, path, sub=None, **kw).status_code == 401
    assert [call(admin, method, path, sub=sub, **kw).status_code for sub in ("user_s", "user_i")] == [403, 403]


def test_the_queue_shows_both_surface_names_their_kind_and_the_reporting_behind_each_side(admin, g):
    one_proposal(g, "queue.example")
    res = call(admin, "GET", "/graph/merge-proposals")
    assert res.status_code == 200
    body = res.json()
    assert list(body) == ["items", "page", "pageSize", "total", "totalPages", "retainedDays"]
    assert (body["page"], body["total"], body["totalPages"], body["retainedDays"]) == (1, 1, 1, 7)
    [proposal] = body["items"]
    assert list(proposal) == ["id", "similarity", "kind", "survivor", "merged"] and proposal["kind"] == "organization"
    assert ENTITY_MERGE_REVIEW_SIMILARITY <= proposal["similarity"] < ENTITY_MERGE_AUTO_SIMILARITY
    # The surface forms GDELT used, not the fold the similarity was measured over.
    assert (proposal["survivor"]["canonicalName"], proposal["survivor"]["articleCount"]) == (BAND_PAIR[0], FLOOR + 1)
    assert (proposal["merged"]["canonicalName"], proposal["merged"]["articleCount"]) == (BAND_PAIR[1], FLOOR)
    assert list(proposal["survivor"]) == ["id", "kind", "canonicalName", "articleCount", "articles"]
    survivor, merged = proposal["survivor"]["articles"], proposal["merged"]["articles"]
    assert 0 < len(survivor) <= 3 and 0 < len(merged) <= 3  # sampled, so the queue does not read the whole retained window
    assert all(list(a) == ["id", "title", "url", "publishedAt", "story"] for a in survivor + merged)
    assert {a["title"] for a in survivor}.isdisjoint({a["title"] for a in merged})  # each side's sample is that side's own reporting


def test_the_queue_states_the_corpus_it_read_and_labels_a_sample_a_reader_could_open_as_a_story(admin, g):
    """Membership LABELS a citation here and never filters one: the reporting a fold is decided on is mostly firehose reporting."""
    publisher = g.publisher("labelled.example")
    survivor_articles, _ = g.merge_pair(publisher, BAND_PAIR)
    story = g.story("The Newswire Fold", datetime(2026, 8, 25, tzinfo=UTC))
    pending, accepted = survivor_articles[-2:]
    g.sql('UPDATE articles SET "publishedAt" = :d, "storyId" = :s, "storyAssignmentStatus" = \'auto_accepted\' WHERE id = :i', d=datetime(2026, 9, 1, 10, tzinfo=UTC), s=story, i=accepted)
    g.sql('UPDATE articles SET "publishedAt" = :d, "storyId" = :s, "storyAssignmentStatus" = \'pending_review\' WHERE id = :i', d=datetime(2026, 9, 1, 9, tzinfo=UTC), s=story, i=pending)
    g.resolve()
    body = call(admin, "GET", "/graph/merge-proposals").json()
    sampled = {a["id"]: a["story"] for p in body["items"] for a in p["survivor"]["articles"] + p["merged"]["articles"]}
    assert sampled[str(accepted)]["id"] == str(story) and sampled[str(accepted)]["title"] == "The Newswire Fold"
    assert str(pending) in sampled and sampled[str(pending)] is None  # present but unlabelled: filtered out, it would not be in the sample at all


def test_the_queue_sorts_by_similarity_descending_by_default_and_a_bad_sort_is_422(admin, g):
    publisher = g.publisher("sorted.example")
    g.merge_pair(publisher, BAND_PAIR)
    g.co_mention(publisher, [REFUSED, "Bureau Wire"], FLOOR + 1, "second", "organization")
    g.co_mention(publisher, [AGAINST, "Wire Bureau"], FLOOR, "second-b", "organization")
    g.resolve()
    scores = [i["similarity"] for i in call(admin, "GET", "/graph/merge-proposals").json()["items"]]
    assert len(scores) == 2 and scores == sorted(scores, reverse=True) and scores[0] != scores[1]
    assert [i["similarity"] for i in call(admin, "GET", "/graph/merge-proposals?sort=similarity:asc").json()["items"]] == scores[::-1]
    res = call(admin, "GET", "/graph/merge-proposals?sort=canonicalName")
    assert res.status_code == 422 and "error" in res.json()
    assert call(admin, "GET", "/graph/merge-proposals?pageSize=1&page=2").json()["items"][0]["similarity"] == scores[1]


def test_accepting_merges_both_names_carrying_their_edges_with_the_citations_intact(admin, g):
    one_proposal(g, "accept.example")
    proposal = g.only_proposal_id()
    res = decide(admin, str(proposal).upper(), "accept")  # echoed as the caller spelled it
    assert (res.status_code, res.json()) == (200, {
        "proposalId": str(proposal).upper(), "decision": "accept",
        "survivorEntityId": str(g.sql('SELECT id FROM entities WHERE "canonicalName" = :n', n=BAND_PAIR[0])[0][0]),
        "mergedEntityId": res.json()["mergedEntityId"]})
    assert BAND_PAIR[0] in g.names() and BAND_PAIR[1] not in g.names()
    # No pass has run since the accept, so these are the carried rows.
    assert g.edges() == [(f"{BAND_PAIR[0]} — Global Newswire", FLOOR + 1), (f"{BAND_PAIR[0]} — Regional Press Club", FLOOR)]
    assert g.uncited_edges() == [] and g.proposals() == []
    assert g.aliases() == [(BAND_PAIR[1].lower(), BAND_PAIR[0].lower())]


def test_refusing_leaves_both_names_standing_and_records_it_against_the_reviewer(admin, g):
    one_proposal(g, "refuse.example")
    proposal, before = g.only_proposal_id(), g.edges()
    admin_id = g.sql("SELECT id FROM users WHERE role = 'admin'")[0][0]
    res = decide(admin, proposal, "refuse")
    assert res.status_code == 200 and (res.json()["proposalId"], res.json()["decision"]) == (str(proposal), "refuse")
    assert g.names() == [BAND_PAIR[1], BAND_PAIR[0], "Global Newswire", "Regional Press Club"]
    assert g.edges() == before and g.aliases() == []
    # Keyed on the normalized names, ordered, and attributed to the Admin who refused it.
    assert g.sql('SELECT "normalizedNameA", "normalizedNameB", "refusedByUserId" FROM entity_merge_refusals') == [(BAND_PAIR[1].lower(), BAND_PAIR[0].lower(), admin_id)]
    assert g.proposals() == []  # only the proposal goes; nothing about the graph did


def test_a_refused_pair_is_never_proposed_again_even_after_both_names_leave_the_working_set(admin, g):
    publisher = g.publisher("remembered.example")
    g.merge_pair(publisher, BAND_PAIR)
    g.resolve()
    decide(admin, g.only_proposal_id(), "refuse")
    assert (g.resolve()["proposed"], g.proposals()) == (0, [])  # the immediate case: the next pass re-derives the same candidate pair
    # And the case the refusal is keyed by name for: every Article ages out, both Entities are demoted under their ids, and the same
    # names are reported again from scratch, with new Article rows and new Entity ids.
    g.sql("DELETE FROM articles")
    assert g.resolve()["demoted"] == 4 and g.entities() == []
    g.merge_pair(publisher, BAND_PAIR)
    rebuilt = g.resolve()
    assert (rebuilt["promoted"], rebuilt["proposed"], g.proposals()) == (4, 0, [])


def test_a_pair_stays_refused_after_one_of_its_names_has_been_folded_into_a_third_spelling(admin, g):
    publisher = g.publisher("chained.example")
    assert ENTITY_MERGE_REVIEW_SIMILARITY <= g.similarity(REFUSED, AGAINST) < ENTITY_MERGE_AUTO_SIMILARITY
    g.merge_pair(publisher, (REFUSED, AGAINST))
    g.resolve()
    decide(admin, g.only_proposal_id(), "refuse")
    # A third spelling, better attested than the refused name and above the bar against it, so the next pass folds the refused name
    # away by itself. What is left is a pair whose names the refusal row does not hold.
    assert g.similarity(FOLDS_INTO, REFUSED) >= ENTITY_MERGE_AUTO_SIMILARITY and g.similarity(FOLDS_INTO, AGAINST) >= ENTITY_MERGE_REVIEW_SIMILARITY
    g.co_mention(publisher, [FOLDS_INTO, "Bureau Wire"], FLOOR + 3, "typo", "organization")
    run = g.resolve()
    assert run["merged"] == 1 and g.aliases() == [(REFUSED.lower(), FOLDS_INTO.lower())]
    # The memory is read through the fold, and in the same pass that wrote it, not an hour later.
    assert (run["proposed"], g.proposals()) == (0, [])


def test_a_held_pairs_id_survives_the_pass_that_re_derives_it_so_a_decision_still_lands(admin, g):
    one_proposal(g, "stable.example")
    proposal = g.only_proposal_id()
    assert g.resolve()["proposed"] == 1 and g.only_proposal_id() == proposal  # an id regenerated hourly would 404 every decision made against an older queue
    assert decide(admin, proposal, "accept").status_code == 200 and BAND_PAIR[1] not in g.names()


def test_a_decision_it_cannot_act_on_is_404_and_one_it_does_not_know_is_422(admin, g):
    one_proposal(g, "unknown.example")
    proposal = g.only_proposal_id()
    unknown = decide(admin, proposal, "maybe")
    assert (unknown.status_code, unknown.json()) == (422, {"error": "decision must be one of: accept, refuse"})
    assert decide(admin, "not-a-uuid", "maybe").status_code == 422  # the decision is checked before the id
    assert decide(admin, proposal, "refuse").status_code == 200
    assert (decide(admin, proposal, "refuse").status_code, decide(admin, "not-a-uuid", "refuse").json()) == (404, {"error": "Merge proposal not found"})
    for body in (None, [], {"decision": ["accept"]}):
        res = call(admin, "PATCH", f"/graph/merge-proposals/{proposal}", json=body)
        assert (res.status_code, res.json()) == (422, {"error": "decision must be one of: accept, refuse"})


def test_an_empty_queue_is_an_empty_page(admin):
    assert call(admin, "GET", "/graph/merge-proposals").json() == {"items": [], "page": 1, "pageSize": 20, "total": 0, "totalPages": 1, "retainedDays": 7}


def test_the_settings_refuse_a_review_bar_that_is_not_below_the_automatic_one(g):
    for bad in ({"graph_entity_merge_review_similarity": 0.9}, {"graph_entity_merge_auto_similarity": 0.5}):
        with pytest.raises(ValueError, match="must be below"):
            type(g.settings)(**{**g.settings.model_dump(), **bad}, _env_file=None)
    for raw in ("0", "1.5", "nope"):
        with pytest.raises(ValueError, match="greater than 0 and at most 1"):
            type(g.settings)(**{**g.settings.model_dump(), "graph_entity_merge_auto_similarity": raw}, _env_file=None)
