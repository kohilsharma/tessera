"""The reader graph (S01-12, #131): `GET /graph`, one Entity's neighbourhood and the evidence under an edge.

Ports of `backend/tests/graphView.test.ts` and `entityNeighbourhood.test.ts`; expected values are theirs. The reference
generates its graph by running the resolution pass (`runEntityResolution`), which is #141's. Here the pass's OUTPUT is
planted instead: an `entities` row per promoted name and one `entity_edges` row per (pair, Article), as the pass writes
them. What that leaves untested here is the pass, not the reader: promotion floor, folding and the pass's own edge bound
are #141's, and the cross-stack cases in `parity/cases/graph.toml` (until 43ce581) read the real corpus through both seams.
"""

import itertools
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from tessera.graph.config import (
    ENTITY_PROMOTION_FLOOR,
    VIEW_EDGE_CITATIONS,
    VIEW_EDGES_PER_ENTITY,
    VIEW_NODE_CAP,
    env_number,
)
from tessera.graph.view import _snapshot
from tessera.settings import Settings
from tests.test_auth import h  # noqa: F401  (the app, database and in-memory Clerk fixture)
from tests.test_readers import Corpus, get

FLOOR = ENTITY_PROMOTION_FLOOR
ORIGIN = datetime(2026, 8, 25, tzinfo=UTC)
_hour = itertools.count(1)  # one Article per hour from a fixed origin, so a window is a fact the fixture knows


def iso(moment: datetime) -> str:
    return f"{moment:%Y-%m-%dT%H:%M:%S}.000Z"


class Graph:
    def __init__(self, h) -> None:  # noqa: F811
        self.h = h
        self.corpus = Corpus(h)
        self.publisher = self.corpus.publisher("wire.example")
        self.ids: dict[str, str] = {}

    def entity(self, name: str, kind: str = "person") -> str:
        if name not in self.ids:
            self.ids[name] = str(self.h.sql(
                'INSERT INTO entities (kind, "canonicalName", "normalizedName") VALUES (:k, :n, :m) RETURNING id', k=kind, n=name, m=name.lower(),
            )[0][0])
        return self.ids[name]

    def article(self, title: str, **kwargs) -> tuple[str, datetime]:
        published = ORIGIN + timedelta(hours=next(_hour))
        kwargs.setdefault("mode", "metadata_only")
        kwargs.setdefault("text", None)
        return self.corpus.article(self.publisher, title=title, published=iso(published), **kwargs), published

    def edges(self, names: list[str], article_id: str) -> None:
        """One `entity_edges` row per pair, ordered by id as `CHK_entity_edges_ordered` requires."""
        ids = [self.entity(name) for name in names]
        self.h.sql(
            'INSERT INTO entity_edges ("entityAId", "entityBId", "articleId") '
            "SELECT LEAST(x.id, y.id), GREATEST(x.id, y.id), CAST(:a AS uuid) FROM entities x JOIN entities y ON x.id < y.id "
            "WHERE x.id = ANY(CAST(:ids AS uuid[])) AND y.id = ANY(CAST(:ids AS uuid[]))",
            a=article_id, ids=ids,
        )

    def co_mention(self, names: list[str], count: int, label: str | None = None, **kwargs) -> list[tuple[str, datetime, str]]:
        """`count` Articles each naming every one of `names`: how a pair earns its weight. (id, publishedAt, title)."""
        made = []
        for index in range(count):
            title = f"{label or ' + '.join(names)} {index}"
            article_id, published = self.article(title, **kwargs)
            self.edges(names, article_id)
            made.append((article_id, published, title))
        return made

    def theme(self, article_id: str, theme: str) -> None:
        self.h.sql(
            "INSERT INTO gkg_annotations (\"articleId\", kind, \"surfaceName\", \"charOffset\") VALUES (:a, 'theme', :t, 0)", a=article_id, t=theme,
        )


def crowd_names(size: int, prefix: str = "Crowd") -> list[str]:
    return [f"{prefix} {index:02d}" for index in range(size)]


@pytest.fixture
def g(h):  # noqa: F811
    for sub, role in (("user_s", "student"), ("user_i", "investor")):
        h.add_user(sub, role=role)
    return Graph(h)


def graph(g, sub="user_s", **params):
    res = get(g.h, "/graph", sub=sub, **params)
    assert res.status_code == 200
    return res.json()


def neighbourhood(g, name_or_id, sub="user_s", **params):
    entity_id = g.ids.get(name_or_id, name_or_id)
    res = get(g.h, f"/graph/entities/{entity_id}", sub=sub, **params)
    assert res.status_code == 200
    return res.json()


def citations(g, a, b, sub="user_s", **params):
    res = get(g.h, f"/graph/entities/{g.ids.get(a, a)}/edges/{g.ids.get(b, b)}", sub=sub, **params)
    assert res.status_code == 200
    return res.json()


def labelled(body):
    """An edge read as the two names on its ends, so an assertion reads as the graph rather than as a pair of uuids."""
    name = {node["id"]: node["canonicalName"] for node in body["nodes"]}
    return [{"pair": " — ".join(sorted([name.get(e["entityAId"], e["entityAId"]), name.get(e["entityBId"], e["entityBId"])])), "weight": e["weight"]} for e in body["edges"]]


def drawn(body):
    return [node["canonicalName"] for node in body["nodes"]]


# --- access -------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["/graph", f"/graph/entities/{uuid.uuid4()}", f"/graph/entities/{uuid.uuid4()}/edges/{uuid.uuid4()}"])
def test_every_reader_handler_is_401_signed_out_and_open_to_each_role(g, path):
    assert get(g.h, path, sub=None).status_code == 401
    # an unknown entity is the same 404 for either role; /graph is 200 for both
    assert get(g.h, path, sub="user_s").status_code == get(g.h, path, sub="user_i").status_code != 401


# --- GET /graph ---------------------------------------------------------------------------------

def test_the_global_graph_draws_each_entity_with_the_reporting_behind_it(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR + 2)
    g.co_mention(["Ada Lovelace", "Grace Hopper"], FLOOR)
    body = graph(g)
    # Ada first: she is in both runs of reporting, which is what "most present" means.
    assert [(n["canonicalName"], n["articleCount"], n["kind"]) for n in body["nodes"]] == [
        ("Ada Lovelace", 2 * FLOOR + 2, "person"), ("Charles Babbage", FLOOR + 2, "person"), ("Grace Hopper", FLOOR, "person"),
    ]
    assert list(body) == ["retainedDays", "promotionFloor", "entityCount", "articleCount", "from", "to", "nodes", "edges"]
    assert list(body["nodes"][0]) == ["id", "kind", "canonicalName", "articleCount"]
    assert list(body["edges"][0]) == ["entityAId", "entityBId", "weight"]


def test_the_global_graph_omits_common_demonyms_from_the_picture_and_its_counts(g):
    for index in range(FLOOR):
        article_id, _ = g.article(f"demonym {index}")
        g.edges(["Ada Lovelace", "American"], article_id)
    g.entity("American", "location")  # same normalized name either way; the exclusion is by normalizedName
    g.co_mention(["Ada Lovelace", "Grace Hopper"], FLOOR)
    body = graph(g)
    assert drawn(body) == ["Ada Lovelace", "Grace Hopper"]
    assert labelled(body) == [{"pair": "Ada Lovelace — Grace Hopper", "weight": FLOOR}]
    assert body["entityCount"] == 2 and body["articleCount"] == FLOOR


def test_an_edge_weighs_the_articles_that_co_mention_the_pair_and_none_is_drawn_to_an_undrawn_node(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR + 2)
    g.co_mention(["Ada Lovelace", "Grace Hopper"], FLOOR)
    body = graph(g, sub="user_i")
    assert labelled(body) == [
        {"pair": "Ada Lovelace — Charles Babbage", "weight": FLOOR + 2}, {"pair": "Ada Lovelace — Grace Hopper", "weight": FLOOR},
    ]
    ids = {n["id"] for n in body["nodes"]}
    assert all(e["entityAId"] in ids and e["entityBId"] in ids for e in body["edges"])


def test_the_global_graph_is_bounded_and_states_the_working_set_it_was_drawn_from(g):
    names = crowd_names(VIEW_NODE_CAP + 2)
    g.co_mention(names, FLOOR, "crowd")
    body = graph(g)
    assert len(body["nodes"]) == VIEW_NODE_CAP
    assert body["entityCount"] == len(names)
    assert all(n["canonicalName"] in names for n in body["nodes"])
    assert len(body["edges"]) <= VIEW_NODE_CAP * VIEW_EDGES_PER_ENTITY
    ids = {n["id"] for n in body["nodes"]}
    assert all(e["entityAId"] in ids and e["entityBId"] in ids for e in body["edges"])


def test_the_global_graph_ignores_every_parameter_a_caller_could_widen_a_bound_with(g):
    g.co_mention(crowd_names(VIEW_NODE_CAP + 2), FLOOR, "crowd")
    bounded = graph(g)
    asked = graph(g, nodes="5000", limit="5000", pageSize="5000", edgesPerEntity="500", depth="9", theme="ECON_STOCKMARKET")
    assert asked == bounded and len(asked["nodes"]) == VIEW_NODE_CAP


def test_a_nodes_own_strongest_co_mention_is_kept_even_where_the_other_end_has_stronger_ones(g):
    # A hub named beside more satellites than the per-node bound; each satellite's one tie is the hub, so the bound applied
    # from both ends must keep every one of them.
    satellites = [f"Satellite {index}" for index in range(VIEW_EDGES_PER_ENTITY + 3)]
    for index, satellite in enumerate(satellites):
        g.co_mention(["Wire Service", satellite], FLOOR + index, satellite)
    body = graph(g)
    reach = {i for e in body["edges"] for i in (e["entityAId"], e["entityBId"])}
    assert [n for n in body["nodes"] if n["id"] not in reach] == []
    assert len(body["edges"]) == len(satellites)


def test_the_corpus_window_is_stated_over_the_reporting_its_edges_cite_and_nothing_else(g):
    cited = g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    alone, alone_published = g.article("one name only")  # cites no edge, so it must not stretch the window
    body = graph(g)
    assert body["articleCount"] == len(cited)
    assert body["from"] == iso(cited[0][1]) and body["to"] == iso(cited[-1][1])
    assert body["to"] < iso(alone_published)
    assert (body["retainedDays"], body["promotionFloor"]) == (g.h.client.app.state.settings.retention_window_days, FLOOR) == (7, 5)


def test_a_student_and_an_investor_read_one_graph(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    assert graph(g, sub="user_s") == graph(g, sub="user_i")


def test_a_graph_with_nothing_in_it_answers_rather_than_errors(g):
    body = graph(g)
    assert (body["nodes"], body["edges"], body["entityCount"], body["articleCount"], body["from"], body["to"]) == ([], [], 0, 0, None, None)
    assert body["promotionFloor"] == FLOOR


def test_a_promoted_name_nothing_co_cites_is_counted_and_draws_nothing(g):
    g.entity("Ada Lovelace")
    body = graph(g)
    assert (body["entityCount"], body["nodes"], body["edges"], body["articleCount"], body["from"]) == (1, [], [], 0, None)


# --- GET /graph/entities/:id --------------------------------------------------------------------

@pytest.mark.parametrize("bad", [str(uuid.uuid4()), "not-a-uuid"])
def test_a_name_the_graph_does_not_have_and_an_id_that_is_not_one_are_both_404(g, bad):
    res = get(g.h, f"/graph/entities/{bad}")
    assert (res.status_code, res.json()) == (404, {"error": "Entity not found"})


def test_the_neighbourhood_draws_the_focus_the_names_one_hop_from_it_and_the_reporting_behind_each(g):
    strong = g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR + 2)
    weak = g.co_mention(["Ada Lovelace", "Grace Hopper"], FLOOR)
    body = neighbourhood(g, "Ada Lovelace")
    # The focus first, then its ties strongest first.
    assert drawn(body) == ["Ada Lovelace", "Charles Babbage", "Grace Hopper"]
    assert body["focus"] == {
        "id": g.ids["Ada Lovelace"], "kind": "person", "canonicalName": "Ada Lovelace", "articleCount": 2 * FLOOR + 2,
        "from": iso(strong[0][1]), "to": iso(weak[-1][1]), "aliases": [],
    }
    assert labelled(body) == [
        {"pair": "Ada Lovelace — Charles Babbage", "weight": FLOOR + 2}, {"pair": "Ada Lovelace — Grace Hopper", "weight": FLOOR},
    ]
    assert (body["neighbourCount"], body["depth"], body["retainedDays"], body["promotionFloor"], body["theme"], body["themes"]) == (2, 1, 7, FLOOR, None, [])
    assert list(body) == ["retainedDays", "promotionFloor", "depth", "focus", "theme", "themes", "neighbourCount", "nodes", "edges"]


def test_one_hop_is_bounded_by_the_same_rules_the_global_view_is(g):
    names = crowd_names(VIEW_NODE_CAP + 2)
    g.co_mention(names, FLOOR, "crowd")
    body = neighbourhood(g, names[0], sub="user_i")
    assert body["neighbourCount"] == len(names) - 1
    assert len(body["nodes"]) == min(body["neighbourCount"] + 1, VIEW_NODE_CAP) == VIEW_NODE_CAP
    focus = body["focus"]["id"]
    ties = [e for e in body["edges"] if focus in (e["entityAId"], e["entityBId"])]
    # Every name drawn is drawn because it ties to the focus; the interlinks are held to the view's per-node bound.
    assert len(ties) == len(body["nodes"]) - 1
    assert len(body["edges"]) - len(ties) <= (len(body["nodes"]) - 1) * VIEW_EDGES_PER_ENTITY


def test_every_tie_to_the_focus_is_kept_even_where_both_ends_have_stronger_ones(g):
    orbit = crowd_names(VIEW_EDGES_PER_ENTITY + 2, "Orbit")
    for satellite in orbit:
        g.co_mention(["Wire Service", satellite], FLOOR, satellite)
    g.co_mention(orbit, FLOOR + 5, "orbit")  # harder than any of them was reported with the focus
    body = neighbourhood(g, "Wire Service")
    focus = body["focus"]["id"]
    assert body["neighbourCount"] == len(orbit)
    assert len([e for e in body["edges"] if focus in (e["entityAId"], e["entityBId"])]) == len(orbit)
    assert len(orbit) < len(body["edges"]) <= len(body["nodes"]) * VIEW_EDGES_PER_ENTITY


def test_a_theme_narrows_the_neighbourhood_and_is_never_drawn(g):
    market = g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    disaster = g.co_mention(["Ada Lovelace", "Grace Hopper"], FLOOR)
    for article_id, *_ in market:
        g.theme(article_id, "ECON_STOCKMARKET")
    for article_id, *_ in disaster:
        g.theme(article_id, "MANMADE_DISASTER")
    body = neighbourhood(g, "Ada Lovelace", theme="ECON_STOCKMARKET")
    assert body["theme"] == "ECON_STOCKMARKET"
    assert drawn(body) == ["Ada Lovelace", "Charles Babbage"]
    assert labelled(body) == [{"pair": "Ada Lovelace — Charles Babbage", "weight": FLOOR}]
    assert g.h.sql("SELECT count(*) FROM entities WHERE \"canonicalName\" = 'ECON_STOCKMARKET'")[0][0] == 0
    # The vocabulary is computed over the focus's whole reporting, so a reader who narrows can still reach the others.
    assert body["themes"] == [{"theme": "ECON_STOCKMARKET", "articleCount": FLOOR}, {"theme": "MANMADE_DISASTER", "articleCount": FLOOR}]


def test_a_facet_reweights_an_edge_and_restates_the_focus_window_by_its_own_citations(g):
    pair = ["Ada Lovelace", "Charles Babbage"]
    under = g.co_mention(pair, FLOOR, "under")
    outside = g.co_mention(pair, 3, "outside")
    for article_id, *_ in under:
        g.theme(article_id, "ECON_STOCKMARKET")
    for article_id, *_ in outside:
        g.theme(article_id, "MANMADE_DISASTER")
    whole = neighbourhood(g, "Ada Lovelace")
    faceted = neighbourhood(g, "Ada Lovelace", theme="ECON_STOCKMARKET")
    assert whole["theme"] is None
    assert labelled(whole) == [{"pair": "Ada Lovelace — Charles Babbage", "weight": FLOOR + 3}]
    assert labelled(faceted) == [{"pair": "Ada Lovelace — Charles Babbage", "weight": FLOOR}]
    assert faceted["focus"]["articleCount"] == FLOOR
    assert (faceted["focus"]["from"], faceted["focus"]["to"]) == (iso(under[0][1]), iso(under[-1][1]))
    assert whole["focus"]["to"] == iso(outside[-1][1])


def test_a_theme_the_focus_was_never_reported_under_answers_an_empty_neighbourhood(g):
    for article_id, *_ in g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR):
        g.theme(article_id, "ECON_STOCKMARKET")
    body = neighbourhood(g, "Ada Lovelace", sub="user_i", theme="WATER_SECURITY")
    assert body["theme"] == "WATER_SECURITY"
    assert drawn(body) == ["Ada Lovelace"] and body["edges"] == [] and body["neighbourCount"] == 0
    assert (body["focus"]["articleCount"], body["focus"]["from"]) == (0, None)
    assert [f["theme"] for f in body["themes"]] == ["ECON_STOCKMARKET"]


@pytest.mark.parametrize("theme", ["", " \t ", ["a", "b"]])
def test_an_unusable_theme_falls_back_to_the_whole_picture(g, theme):
    # Blank under JS trim(), and a repeated key (an array in Express): neither is a string, so neither narrows.
    for article_id, *_ in g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR):
        g.theme(article_id, "a")
    assert neighbourhood(g, "Ada Lovelace", theme=theme)["theme"] is None


def test_a_theme_is_passed_and_echoed_untrimmed(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    assert neighbourhood(g, "Ada Lovelace", theme=" padded ")["theme"] == " padded "


def test_the_neighbourhood_ignores_every_parameter_a_caller_could_widen_a_bound_with(g):
    g.co_mention(crowd_names(VIEW_NODE_CAP + 2), FLOOR, "crowd")
    bounded = neighbourhood(g, "Crowd 00")
    asked = neighbourhood(g, "Crowd 00", nodes="5000", limit="5000", edgesPerEntity="500", depth="9")
    assert asked == bounded and asked["depth"] == 1


def test_a_student_and_an_investor_read_one_neighbourhood(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    assert neighbourhood(g, "Ada Lovelace", sub="user_s") == neighbourhood(g, "Ada Lovelace", sub="user_i")


def test_a_name_nothing_co_cites_answers_the_focus_alone(g):
    g.entity("Ada Lovelace")
    body = neighbourhood(g, "Ada Lovelace")
    assert drawn(body) == ["Ada Lovelace"] and body["edges"] == [] and body["neighbourCount"] == 0
    assert (body["focus"]["articleCount"], body["focus"]["from"], body["focus"]["to"], body["themes"]) == (0, None, None, [])


def test_the_neighbourhood_states_the_names_folded_into_the_focus(g):
    spelled, mistyped = "Massachusetts Institute of Technology", "Massachusets Institute of Technology"
    g.co_mention([spelled, "Ada Lovelace"], 2 * FLOOR + 1, "spelled")
    g.h.sql(
        "INSERT INTO entity_aliases (kind, \"normalizedName\", \"featureKey\", \"targetNormalizedName\") VALUES ('person', :a, '', :t)",
        a=mistyped.lower(), t=spelled.lower(),
    )
    body = neighbourhood(g, spelled)
    assert body["focus"]["canonicalName"] == spelled
    assert body["focus"]["aliases"] == ["massachusets institute of technology"]
    assert labelled(body) == [{"pair": f"Ada Lovelace — {spelled}", "weight": 2 * FLOOR + 1}]


def test_the_read_runs_in_one_repeatable_read_snapshot_even_after_the_user_lookup_began_a_transaction(g):
    # `current_user` has already begun a READ COMMITTED transaction on the request's session; the level cannot change
    # mid-transaction, so the seam ends it first.
    with Session(g.h.client.app.state.engine) as session:
        session.execute(text("SELECT 1"))
        assert session.execute(text("SHOW transaction_isolation")).scalar() == "read committed"
        conn = _snapshot(session)
        assert conn.execute(text("SHOW transaction_isolation")).scalar() == "repeatable read"


def test_a_request_never_holds_two_pooled_connections_at_once(g):
    # A second connection per request would starve the pool (5 + 10 by default) once that many requests overlap.
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    engine = g.h.client.app.state.engine
    held, peak = [0], [0]

    def checkout(*_):
        held[0] += 1
        peak[0] = max(peak[0], held[0])

    def checkin(*_):
        held[0] -= 1

    event.listen(engine, "checkout", checkout)
    event.listen(engine, "checkin", checkin)
    try:
        assert graph(g)["nodes"]
        neighbourhood(g, "Ada Lovelace")
        citations(g, "Ada Lovelace", "Charles Babbage")
    finally:
        event.remove(engine, "checkout", checkout)
        event.remove(engine, "checkin", checkin)
    assert peak[0] == 1


# --- GET /graph/entities/:id/edges/:other -------------------------------------------------------

def test_an_edge_opens_the_reporting_it_was_observed_in_newest_first_and_either_way_round(g):
    cited = g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    alone, _ = g.article("one name only")  # why Ada is in the graph at all, and not evidence for this pair
    g.edges(["Ada Lovelace", "Grace Hopper"], alone)
    body = citations(g, "Ada Lovelace", "Charles Babbage")
    assert body["weight"] == FLOOR
    assert [c["title"] for c in body["citations"]] == [title for *_, title in reversed(cited)]
    assert "one name only" not in [c["title"] for c in body["citations"]]
    assert body["citations"][0]["publisher"] == {"id": g.publisher, "name": "wire.example", "domain": "wire.example"}
    assert citations(g, "Charles Babbage", "Ada Lovelace") == body


def test_a_citation_names_the_story_it_was_accepted_into_and_nothing_for_firehose_or_pending_reporting(g):
    story = g.corpus.story("Ada and Babbage")
    accepted, _ = g.article("accepted", story=story, status="auto_accepted")
    pending, _ = g.article("pending", story=story, status="pending_review")
    firehose, _ = g.article("firehose")  # in no Story at all: the graph reads the retained firehose (ADR-0028)
    for article_id in (accepted, pending, firehose):
        g.edges(["Ada Lovelace", "Charles Babbage"], article_id)
    body = citations(g, "Ada Lovelace", "Charles Babbage", sub="user_i")
    by_title = {c["title"]: c["story"] for c in body["citations"]}
    slug = g.h.sql("SELECT slug FROM stories WHERE id = :s", s=story)[0][0]
    # Membership LABELS, never filters: all three Articles are cited.
    assert body["weight"] == 3 and set(by_title) == {"accepted", "pending", "firehose"}
    assert by_title["accepted"] == {"id": story, "slug": slug, "title": "Ada and Babbage"}
    assert by_title["pending"] is None and by_title["firehose"] is None


def test_an_edges_citations_are_metadata_even_where_the_publisher_cleared_its_text(g):
    licensed = g.corpus.publisher("licensed.example", terms="licensed")
    body_text = "The licensed body of the report, which no graph surface may serve."
    for index in range(FLOOR):
        article_id = g.corpus.article(licensed, title=f"licensed {index}", mode="licensed_full_text", text=body_text, published=iso(ORIGIN + timedelta(hours=next(_hour))))
        g.edges(["Ada Lovelace", "Charles Babbage"], article_id)
    res = get(g.h, f"/graph/entities/{g.ids['Ada Lovelace']}/edges/{g.ids['Charles Babbage']}")
    body = res.json()
    assert len(body["citations"]) == FLOOR and body["citations"][0]["analysisTextMode"] == "licensed_full_text"
    assert list(body["citations"][0]) == ["id", "title", "url", "publishedAt", "analysisTextMode", "publisher", "story"]
    assert "licensed body" not in res.text


def test_the_list_a_drawer_opens_is_bounded_and_states_the_weight_it_was_bounded_out_of(g):
    cited = g.co_mention(["Ada Lovelace", "Charles Babbage"], VIEW_EDGE_CITATIONS + 3)
    body = citations(g, "Ada Lovelace", "Charles Babbage")
    assert body["weight"] == VIEW_EDGE_CITATIONS + 3 and len(body["citations"]) == VIEW_EDGE_CITATIONS
    assert body["citations"][0]["title"] == cited[-1][2]  # bounded off the old end


def test_a_pair_with_no_edge_a_self_pair_and_a_bad_id_are_all_404(g):
    g.co_mention(["Ada Lovelace", "Charles Babbage"], FLOOR)
    g.co_mention(["Grace Hopper", "Charles Babbage"], FLOOR)
    ada, grace = g.ids["Ada Lovelace"], g.ids["Grace Hopper"]
    for other in (grace, ada, str(uuid.uuid4()), "not-a-uuid"):
        res = get(g.h, f"/graph/entities/{ada}/edges/{other}")
        assert (res.status_code, res.json()) == (404, {"error": "Edge not found"})


def test_the_facet_carries_into_the_drawer_so_the_weight_stated_is_the_list_served(g):
    pair = ["Ada Lovelace", "Charles Babbage"]
    under = g.co_mention(pair, FLOOR, "under")
    outside = g.co_mention(pair, 3, "outside")
    for article_id, *_ in under:
        g.theme(article_id, "ECON_STOCKMARKET")
    for article_id, *_ in outside:
        g.theme(article_id, "MANMADE_DISASTER")
    body = citations(g, "Ada Lovelace", "Charles Babbage", theme="ECON_STOCKMARKET")
    assert body["weight"] == FLOOR
    assert [c["title"] for c in body["citations"]] == [title for *_, title in reversed(under)]


# --- config -------------------------------------------------------------------------------------

def test_a_bad_bound_refuses_to_load_like_the_reference():
    with pytest.raises(ValueError, match='GRAPH_VIEW_NODES must be an integer between 1 and 200, got "201"'):
        env_number("GRAPH_VIEW_NODES", "201", 50, low=1, high=200)
    assert env_number("GRAPH_VIEW_NODES", "  ", 50, low=1, high=200) == 50
    with pytest.raises(ValueError):
        env_number("GRAPH_VIEW_NODES", "2.5", 50, low=1, high=200)


def test_dotenv_graph_settings_reach_all_three_read_handlers(g, tmp_path, monkeypatch):
    values = {
        "graph_entity_promotion_floor": 7, "graph_view_nodes": 3, "graph_view_edges_per_entity": 1,
        "graph_view_theme_facets": 1, "graph_view_edge_citations": 2, "retention_window_days": 2,
    }
    for field in values:
        monkeypatch.delenv(field.upper(), raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("\n".join(f"{field.upper()}={value}" for field, value in values.items()))
    original = g.h.client.app.state.settings
    configured = Settings(**original.model_dump(exclude=set(values)), _env_file=dotenv)
    assert {field: getattr(configured, field) for field in values} == values
    g.h.client.app.state.settings = configured

    for article_id, *_ in g.co_mention(["Ada", "Babbage", "Grace", "Hopper"], 4):
        g.theme(article_id, "A")
        g.theme(article_id, "B")
    body = graph(g)
    assert (body["promotionFloor"], body["retainedDays"]) == (7, 2) and len(body["nodes"]) == 3
    assert len(body["edges"]) < 3  # one strongest tie per end, rather than the default six
    body = neighbourhood(g, "Ada")
    assert (body["promotionFloor"], body["retainedDays"]) == (7, 2)
    assert len(body["nodes"]) == 3 and len(body["themes"]) == 1
    evidence = citations(g, "Ada", "Babbage")
    assert evidence["weight"] == 4 and len(evidence["citations"]) == 2
    g.h.add_user("user_a", role="admin")
    queue = get(g.h, "/graph/merge-proposals", sub="user_a")
    assert queue.status_code == 200 and queue.json()["retainedDays"] == 2


@pytest.mark.parametrize("raw, expected", [("\ufeff", 50), ("\u001c", None), ("201", None), ("2.5", None), ("0x10", 16)])
def test_graph_settings_keep_javascript_number_and_whitespace_rules(raw, expected):
    kwargs = {"database_url": "postgresql://unused/isolated", "redis_url": "redis://localhost/0", "_env_file": None}
    if expected is None:
        with pytest.raises(ValueError, match="GRAPH_VIEW_NODES must be an integer between 1 and 200"):
            Settings(**kwargs, graph_view_nodes=raw)
    else:
        assert Settings(**kwargs, graph_view_nodes=raw).graph_view_nodes == expected
