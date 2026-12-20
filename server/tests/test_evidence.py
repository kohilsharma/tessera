"""Evidence selection and hashing against the reference (S01-14, #133).

Every expected hash, excerpt and selection comes from running the TS code, never from the code under test:
- `fixtures/ts_evidence_hashes.json`: `cd backend && NODE_ENV=test npx tsx ../server/tests/ts/evidence_fixtures.ts`
- `fixtures/ts_selection_corpus.json`: `fixtures/selection_corpus.sql` loaded into a clone, then
  `cd backend && DATABASE_URL=<clone> npx tsx ../server/tests/ts/select_evidence_dump.ts` (the eight fixture Stories kept).
The first class of test needs no database. The selection tests need Docker, like the rest of the suite.
"""

import hashlib
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher
from tessera.generation.evidence import (
    SelectedEvidence,
    content_hash_of,
    evidence_content_hash,
    evidence_data_mode,
    evidence_from_articles,
    excerpt_of,
    freeze_evidence_with,
    frozen_evidence_changed,
    select_evidence,
    utf16_len,
    without_citation_brackets,
)
from tessera.generation.verify_hashes import compare_selection, selection_json, verify_hashes
from tessera.lib.encoding import has_lone_surrogate
from tessera.lib.list_query import JS_WHITESPACE

FIXTURES = Path(__file__).parent / "fixtures"
TS = json.loads((FIXTURES / "ts_evidence_hashes.json").read_text())
CORPUS = json.loads((FIXTURES / "ts_selection_corpus.json").read_text())["stories"]


def row_from(fixture_row: dict) -> SelectedEvidence:
    return SelectedEvidence(
        evidence_id=fixture_row["evidenceId"], article_id=fixture_row["articleId"],
        article_content_hash=fixture_row["articleContentHash"], title=fixture_row["title"], url=fixture_row["url"],
        published_at=datetime.fromisoformat(fixture_row["publishedAt"].replace("Z", "+00:00")), analysis_text="",
        analysis_text_mode=fixture_row["analysisTextMode"], publisher_id=fixture_row["publisherId"],
        publisher_name=fixture_row["publisherName"], publisher_domain=fixture_row["publisherDomain"], terms_class="",
        source_rank=fixture_row["sourceRank"], selection_reason=fixture_row["selectionReason"], excerpt=fixture_row["excerpt"],
    )


# --- the engines' character classes ---------------------------------------------------------------------------------

def test_the_whitespace_set_is_the_one_node_matches_for_backslash_s_and_trim():
    assert sorted(map(ord, JS_WHITESPACE)) == TS["whitespace"]["js_class"] == TS["whitespace"]["trim"]
    assert not set("\x1c\x1d\x1e\x1f\x85") & set(JS_WHITESPACE)  # Python's \s has these, JavaScript's does not


# --- SHA-256 of an Article's text ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", TS["contentHash"])
def test_content_hash_equals_node(name):
    case = TS["contentHash"][name]
    assert content_hash_of(case["text"]) == case["hash"]


# --- excerptOf and the bracket rule ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", TS["excerpt"])
def test_excerpt_equals_node(name):
    case = TS["excerpt"][name]
    expected = case["excerpt"]
    if name == "emoji_pair_split_by_cut":  # #182: the recording ends in a lone `\ud83d` + ellipsis; ours drops that half
        expected = expected.removesuffix("\ud83d\u2026") + "\u2026"
    assert excerpt_of(case["text"]) == expected


@pytest.mark.parametrize("name", TS["brackets"])
def test_bracket_neutralising_equals_node(name):
    case = TS["brackets"][name]
    assert without_citation_brackets(case["text"]) == case["out"]


def test_excerpt_measures_in_utf16_units_not_code_points():
    text_800_emoji = "\U0001F600" * 800  # 800 code points, 1600 units
    assert len(text_800_emoji) < 1500 < utf16_len(text_800_emoji)
    assert excerpt_of(text_800_emoji).endswith("…") and utf16_len(excerpt_of(text_800_emoji)) == 1501


# #182 (D55): the TS reference leaves `"a" * 1499 + "\ud83d…"` here; Postgres cannot hold that, and the freeze refuses it. The
# expected values below are derived by hand (drop the dangling high half, 1499 units) and depart from the recording on purpose.
def test_a_cut_through_an_emoji_drops_the_dangling_high_surrogate():
    assert excerpt_of("a" * 1499 + "\U0001F600" + "b" * 50) == "a" * 1499 + "\u2026"


def test_a_cut_through_an_emoji_with_a_space_in_the_last_200_units_is_what_it_was():
    # the space at unit 1400 wins over the cut, with or without the dangling half; the result is `a * 1400 + "…"`
    assert excerpt_of("a" * 1400 + " " + "a" * 98 + "\U0001F600" + "b" * 50) == "a" * 1400 + "\u2026"


# --- evidenceContentHash --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", TS["evidenceHash"])
def test_evidence_hash_equals_node(name):
    case = TS["evidenceHash"][name]
    assert evidence_content_hash([row_from(r) for r in case["rows"]]) == case["hash"]


def test_a_timestamp_with_microseconds_hashes_as_its_millisecond():
    case = TS["evidenceHash"]["three"]
    rows = [row_from(r) for r in case["rows"]]
    for row in rows:
        row.published_at += timedelta(microseconds=987)  # .100 -> .100987, never .101
    assert evidence_content_hash(rows) == case["hash"]


def test_a_float_source_rank_hashes_as_the_integer_node_prints():
    case = TS["evidenceHash"]["three"]
    rows = [row_from(r) for r in case["rows"]]
    for row in rows:
        row.source_rank = float(row.source_rank)  # 1.0 must print as 1
    assert evidence_content_hash(rows) == case["hash"]


def test_an_offset_timestamp_hashes_as_its_utc_instant():
    case = TS["evidenceHash"]["three"]
    rows = [row_from(r) for r in case["rows"]]
    rows[0].published_at = rows[0].published_at.astimezone(timezone(timedelta(hours=2)))
    assert evidence_content_hash(rows) == case["hash"]


def test_the_row_order_is_part_of_the_hash():
    rows = [row_from(r) for r in TS["evidenceHash"]["three"]["rows"]]
    assert evidence_content_hash(rows[::-1]) != TS["evidenceHash"]["three"]["hash"]


@pytest.mark.parametrize("fixture", TS["dataMode"], ids=lambda c: ",".join(c["modes"]) or "empty")
def test_data_mode_equals_node(fixture):
    rows = [SelectedEvidence("", "", "", "", "", datetime.now(UTC), "", m, "", "", "", "", 1, "", "") for m in fixture["modes"]]
    assert evidence_data_mode(rows) == fixture["mode"]


# --- selection, over the fixture corpus (needs Docker) --------------------------------------------------------------------

def load_corpus(url):
    dsn = url.render_as_string(hide_password=False).replace("+psycopg", "")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute((FIXTURES / "selection_corpus.sql").read_text())


@pytest.fixture
def corpus(migrated_database):
    load_corpus(migrated_database)
    engine = create_engine(migrated_database)
    with Session(engine) as session:
        yield session
    engine.dispose()


def fixture_id(kind: str, key: str) -> str:
    """The md5-derived ids of selection_corpus.sql: kind is s (story) or a (article)."""
    return str(uuid.UUID(hashlib.md5(f"{kind}:{key}".encode()).hexdigest()))


def story_id(slug: str) -> str:
    return fixture_id("s", slug)


@pytest.mark.parametrize("slug", [s for s in CORPUS if s != "text"])  # "text" differs on purpose, see below
def test_selection_equals_the_reference(corpus, slug):
    assert selection_json(select_evidence(corpus, story_id(slug))) == CORPUS[slug]


def test_the_comparison_helper_reports_a_difference(corpus):
    wrong = {story_id("single"): CORPUS["wire"]}
    checked, problems = compare_selection(corpus, wrong)
    assert checked == 1 and len(problems) == 1


# The rules below are read from ADR-0027 and the reference comments, as a reader's check on the TS-derived expectations above.

def titles(rows):
    return [(r.evidence_id, r.title.removeprefix("Title "), r.selection_reason, r.source_rank) for r in rows]


def test_a_wire_copy_is_skipped_and_the_ends_still_come_first(corpus):
    assert titles(select_evidence(corpus, story_id("wire"))) == [("A1", "w1", "earliest_reporting", 3), ("A2", "w4", "latest_reporting", 4)]


def test_a_latest_end_that_copies_the_earliest_falls_to_the_next_latest(corpus):
    assert [r.title for r in select_evidence(corpus, story_id("wire-end"))] == ["Title x1", "Title x2"]


def test_the_per_publisher_cap_counts_the_forced_ends(corpus):
    rows = select_evidence(corpus, story_id("cap"))
    assert sum(r.publisher_domain == "p1.example" for r in rows) == 2


def test_a_story_holds_at_most_ten(corpus):
    assert len(select_evidence(corpus, story_id("ten"))) == 10


def test_pending_blank_unembedded_and_textless_articles_are_not_evidence(corpus):
    assert sorted(r.title for r in select_evidence(corpus, story_id("excluded"))) == ["Title e1", "Title e2"]


def test_a_story_of_one_is_its_own_earliest_reporting(corpus):
    assert titles(select_evidence(corpus, story_id("single"))) == [("A1", "s1", "earliest_reporting", 1)]


def test_the_same_millisecond_is_ordered_by_id_not_by_microsecond(corpus):
    earliest = [r for r in select_evidence(corpus, story_id("ties")) if r.selection_reason == "earliest_reporting"][0]
    assert earliest.article_id == min(r.article_id for r in select_evidence(corpus, story_id("ties")))


# --- freezing, re-checking, and the audit over what was frozen ----------------------------------------------------------

def test_a_frozen_set_recomputes_to_its_stored_hash_and_the_audit_is_clean(corpus):
    selected = select_evidence(corpus, story_id("cap"))
    frozen = freeze_evidence_with(corpus, story_id("cap"), selected)
    corpus.commit()
    assert frozen.contentHash == evidence_content_hash(selected)
    report = verify_hashes(corpus)
    assert (report.sets, report.sets_matched, report.rows, report.rows_matched, report.problems) == (1, 1, 4, 4, [])


def test_the_story_whose_cut_lands_in_an_emoji_freezes_and_the_audit_is_clean(corpus):
    selected = select_evidence(corpus, story_id("text"))
    assert not any(has_lone_surrogate(r.excerpt) for r in selected)
    freeze_evidence_with(corpus, story_id("text"), selected)
    corpus.commit()
    report = verify_hashes(corpus)
    assert (report.sets, report.sets_matched, report.rows_matched, report.problems) == (1, 1, report.rows, [])


def test_the_text_story_differs_from_the_reference_in_one_excerpt_only(corpus):
    """The recording's A3 excerpt ends in a lone high surrogate before the ellipsis; ours drops that half (#182). Every other row, and every other story, is equal."""
    recorded, mine = CORPUS["text"], selection_json(select_evidence(corpus, story_id("text")))
    assert [r for r in mine["rows"] if r["evidenceId"] != "A3"] == [r for r in recorded["rows"] if r["evidenceId"] != "A3"]
    (old,), (new,) = ([r["excerpt"] for r in v["rows"] if r["evidenceId"] == "A3"] for v in (recorded, mine))
    assert old.endswith("\ud83d\u2026") and new == old.removesuffix("\ud83d\u2026") + "\u2026"
    assert mine["contentHash"] != recorded["contentHash"]


def test_comparing_to_the_whole_recording_flags_the_text_story_and_nothing_else(corpus):
    """`verify-evidence --ts-selection` against the recorded dump: the one expected difference (#182), no other."""
    checked, problems = compare_selection(corpus, {story_id(slug): rec for slug, rec in CORPUS.items()})
    assert checked == len(CORPUS) and len(problems) == 1 and problems[0].startswith(f"story {story_id('text')}:")


def test_freezing_still_refuses_a_lone_surrogate_in_another_field_and_writes_nothing(corpus):
    selected = select_evidence(corpus, story_id("cap"))
    selected[0] = replace(selected[0], title="Title \ud83d")
    with pytest.raises(ValueError, match="lone surrogate"):
        freeze_evidence_with(corpus, story_id("cap"), selected)
    assert corpus.execute(text("SELECT count(*) FROM evidence_sets")).scalar_one() == 0


def test_the_audit_flags_a_tampered_hash_and_a_changed_text(corpus):
    freeze_evidence_with(corpus, story_id("wire"), select_evidence(corpus, story_id("wire")))
    corpus.execute(text("UPDATE evidence_sets SET \"contentHash\" = repeat('0', 64)"))
    corpus.execute(text("UPDATE articles SET \"analysisText\" = 'rewritten' WHERE id = :id"), {"id": fixture_id("a", "w1")})
    corpus.commit()
    report = verify_hashes(corpus)
    assert report.sets_matched == 0 and len(report.problems) == 2  # the set, and the row whose mode did not move


def test_a_row_without_a_mode_snapshot_whose_text_moved_is_not_recomputable_not_a_problem(corpus):
    freeze_evidence_with(corpus, story_id("wire"), select_evidence(corpus, story_id("wire")))
    corpus.execute(text('UPDATE evidence_set_articles SET "titleSnapshot" = NULL, "urlSnapshot" = NULL, "publishedAtSnapshot" = NULL, "analysisTextModeSnapshot" = NULL, "publisherIdSnapshot" = NULL, "publisherNameSnapshot" = NULL, "publisherDomainSnapshot" = NULL'))
    corpus.execute(text("UPDATE articles SET \"analysisText\" = 'rewritten' WHERE id = :id"), {"id": fixture_id("a", "w1")})
    corpus.commit()
    report = verify_hashes(corpus)
    assert (report.sets_not_recomputable, report.rows_not_recomputable, report.problems) == (1, 1, [])


def test_both_audits_open_with_set_transaction_read_only_and_leave_nothing_behind(corpus):
    from sqlalchemy import event

    seen: list[str] = []
    event.listen(corpus.get_bind(), "before_cursor_execute", lambda conn, cur, stmt, *_: seen.append(stmt))
    for audit in (verify_hashes, lambda s: compare_selection(s, {})):
        seen.clear()
        audit(corpus)
        assert seen[0] == "SET TRANSACTION READ ONLY"
    assert not corpus.in_transaction()


def test_frozen_evidence_changed_sees_text_membership_and_absence(corpus):
    selected = select_evidence(corpus, story_id("excluded"))
    assert frozen_evidence_changed(corpus, story_id("excluded"), selected) is False
    corpus.rollback()
    assert frozen_evidence_changed(corpus, story_id("wire"), selected) is True  # not members of that Story
    corpus.rollback()
    corpus.execute(text('UPDATE articles SET "analysisText" = \'new body\' WHERE id = :id'), {"id": selected[0].article_id})
    assert frozen_evidence_changed(corpus, story_id("excluded"), selected) is True
    corpus.rollback()
    corpus.execute(text("UPDATE articles SET \"storyAssignmentStatus\" = 'pending_review' WHERE id = :id"), {"id": selected[1].article_id})
    assert frozen_evidence_changed(corpus, story_id("excluded"), selected) is True
    corpus.rollback()


def test_evidence_from_articles_falls_back_to_the_title_and_ranks_in_the_order_given(corpus):
    articles = []
    for key, body in (("e5", None), ("e1", "Body one.")):
        a = corpus.get(Article, uuid.UUID(fixture_id("a", key)))
        articles.append((a, corpus.get(Publisher, a.publisherId)))
    rows = evidence_from_articles(articles, "centroid_rank")
    assert [(r.evidence_id, r.source_rank, r.excerpt) for r in rows] == [("A1", 1, "Title e5"), ("A2", 2, "Eligible one.")]
    assert rows[0].article_content_hash == content_hash_of("Title e5")


def test_a_floor_of_one_collapses_no_wire_copy(corpus):
    # EVIDENCE_NEAR_DUPLICATE_SIMILARITY (PV-23): at 1 no pair is strictly closer than distance 0, so all four reports stay.
    assert sorted(r.title for r in select_evidence(corpus, story_id("wire"), near_duplicate_similarity=1)) == [
        "Title w1", "Title w2", "Title w3", "Title w4"]
