"""PV-22 (#215): `tessera embedding-calibrate` maps each similarity knob onto a new embedding model by quantile matching."""

import argparse
import math
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text

from tessera.embeddings import to_vector_literal
from tessera.embeddings.calibrate import (
    Calibration,
    Undefined,
    calibrate,
    draw_pairs,
    map_by_quantile,
    render_report,
    run_command,
)
from tests.conftest import _database
from tests.test_clustering import axis_vector

NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)

# --- the mapping ----------------------------------------------------------------------------------------------------------


def test_the_new_value_keeps_the_share_at_or_above_the_old_one():
    mapped = map_by_quantile([0.5, 0.6, 0.7, 0.8, 0.9], [0.3, 0.4, 0.5, 0.6, 0.7], 0.75)

    assert (mapped.new_value, mapped.old_count, mapped.new_count) == (0.6, 2, 2)


def test_an_observation_equal_to_the_old_value_counts_as_at_or_above():
    mapped = map_by_quantile([0.5, 0.85, 0.85, 0.9], [0.1, 0.2, 0.3, 0.4], 0.85)

    assert (mapped.new_value, mapped.old_count) == (0.2, 3)


def test_ties_on_the_new_side_make_the_achieved_share_differ_from_the_target():
    mapped = map_by_quantile([0.1, 0.2, 0.3, 0.4], [0.5, 0.9, 0.9, 0.9], 0.35)

    assert mapped.new_value == 0.9
    assert (mapped.old_share, mapped.new_share) == (0.25, 0.75)


def test_lists_of_different_sizes_round_the_count_up():
    # 1 of 4 is 2.5 of 10: the third largest, so the new value admits at least the old share.
    mapped = map_by_quantile([0.1, 0.2, 0.3, 0.4], [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10], 0.4)

    assert (mapped.new_value, mapped.new_count) == (0.08, 3)


def test_a_distance_maps_on_the_share_at_or_below():
    mapped = map_by_quantile([0.2, 0.4, 0.6, 0.8], [0.3, 0.5, 0.7, 0.9], 0.6, at_or_above=False)

    assert (mapped.new_value, mapped.old_count, mapped.new_count) == (0.7, 3, 3)


@pytest.mark.parametrize(("old", "new", "value"), [
    ([0.1, 0.2], [0.3, 0.4], 0.5),  # nothing at or above: share 0
    ([0.1, 0.2], [0.3, 0.4], 0.1),  # everything at or above: share 1
    ([], [0.3, 0.4], 0.5),
    ([0.1, 0.2], [], 0.15),
    ([0.1, 0.2, 0.3, 0.4], [0.5, 0.6], 0.2),  # 3 of 4 rounds up to both new observations: new share 1
])
def test_a_share_of_zero_or_one_or_an_empty_list_is_undefined(old, new, value):
    with pytest.raises(Undefined):
        map_by_quantile(old, new, value)


# --- the command, on two clones -------------------------------------------------------------------------------------------
#
# Every vector lies in one plane at an angle, so a cosine is the cosine of an angle difference. Story S1's centroid sits at 0
# degrees and is the only centroid; S2's three accepted members carry the near-duplicate pairs; A1 to A4 belong to no Story.

OLD_ANGLES = {"A1": 10, "A2": 25, "A3": 35, "A4": 60, "B1": 90, "B2": 91, "B3": 110}
NEW_ANGLES = {"A1": 20, "A2": 40, "A3": 50, "A4": 70, "B1": 90, "B2": 92, "B3": 120}


def cos_deg(degrees: float) -> float:
    return math.cos(math.radians(degrees))


def key(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"pv-22/{name}"))


def build_clone(url, model: str, angles: dict[str, float], *, legacy_article: str | None = None) -> None:
    engine = create_engine(url)
    with engine.begin() as conn:
        def sql(statement: str, **params):
            return conn.execute(text(statement), params)

        publisher = sql("INSERT INTO publishers (domain, name) VALUES ('one.example', 'One') RETURNING id").scalar_one()
        for story in ("S1", "S2"):
            sql('INSERT INTO stories (id, slug, title, category, "firstSeenAt", "lastSeenAt") VALUES (:i, :t, :t, \'world\', :n, :n)',
                i=key(story), t=story, n=NOW)
        sql('UPDATE stories SET embedding = CAST(:v AS vector), "embeddingModel" = :m WHERE id = :i',
            v=to_vector_literal(axis_vector(0)), m=model, i=key("S1"))
        for name, degrees in angles.items():
            member = name.startswith("B")
            sql('INSERT INTO articles (id, "publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", embedding, '
                '"embeddingModel", "storyId", "storyAssignmentStatus", "storyAssignmentScore") VALUES (:i, :p, :t, :u, :b, '
                '\'feed_excerpt\', :n, CAST(:v AS vector), :m, :s, :st, :sc)',
                i=key(name), p=publisher, t=name, b=f"{name} body", u=f"https://one.example/{name}", n=NOW,
                v=to_vector_literal(axis_vector(0, math.radians(degrees))), m="legacy" if name == legacy_article else model,
                s=key("S2") if member else None, st="auto_accepted" if member else None, sc=1 if member else None)
    engine.dispose()


@pytest.fixture
def new_database(postgres, migrated_template):
    yield from _database(postgres, migrated_template)


def url_text(url) -> str:
    return url.render_as_string(hide_password=False)


def test_the_four_knobs_map_onto_the_new_model(migrated_database, new_database, tmp_path):
    build_clone(migrated_database, "legacy", OLD_ANGLES)
    build_clone(new_database, "bge-m3", NEW_ANGLES)

    old_engine, new_engine = create_engine(migrated_database), create_engine(new_database)
    result = calibrate(old_engine, new_engine)

    knobs = {k.name: k.mapped for k in result.knobs}
    # Highest similarity to S1 under old: A1 and A2 are at or above 0.85, A3 joins them at 0.75 (B1 to B3 sit near 0 or below).
    assert knobs["threshold"].new_value == pytest.approx(cos_deg(40), abs=1e-6)  # A2 under new, the second highest
    assert knobs["review_floor"].new_value == pytest.approx(cos_deg(50), abs=1e-6)
    assert (knobs["threshold"].old_count, knobs["review_floor"].old_count, knobs["threshold"].old_total) == (2, 3, 7)
    # S2's three member pairs: only B1-B2 (1 degree apart) is at or above 0.97; under new that pair is 2 degrees apart.
    assert knobs["near_duplicate"].new_value == pytest.approx(cos_deg(2), abs=1e-6)
    assert (knobs["near_duplicate"].old_count, knobs["near_duplicate"].old_total) == (1, 3)
    # Seven Articles make 21 pairs, all taken. Distance 0.6 is 66.4 degrees: 16 old pairs are that close; the 16th closest new pair
    # is 52 degrees apart (A2-B2).
    assert (knobs["search_cutoff"].old_count, knobs["search_cutoff"].old_total) == (16, 21)
    assert knobs["search_cutoff"].new_value == pytest.approx(1 - cos_deg(52), abs=1e-6)
    # The band is now cos 40 - cos 50, about 0.123: more than 0.02 off the fixed 0.1, so the founder decides.
    assert any("band" in flag for flag in result.flags)

    assert run_command(argparse.Namespace(old=url_text(migrated_database), new=url_text(new_database), out=str(tmp_path))) == 0
    report = (tmp_path / "report.md").read_text()
    assert f"{cos_deg(40):.4f}" in report and "Deciles" in report


def test_a_partly_re_embedded_new_clone_is_refused(migrated_database, new_database, tmp_path, capsys):
    build_clone(migrated_database, "legacy", OLD_ANGLES)
    build_clone(new_database, "bge-m3", NEW_ANGLES, legacy_article="A3")

    assert run_command(argparse.Namespace(old=url_text(migrated_database), new=url_text(new_database), out=str(tmp_path))) == 1
    assert "one embedding model" in capsys.readouterr().err
    assert not (tmp_path / "report.md").exists()


def test_the_reference_database_is_refused(tmp_path, capsys):
    url = "postgresql://tessera:tessera@localhost:1/tessera"
    assert run_command(argparse.Namespace(old=url, new=url, out=str(tmp_path))) == 1
    assert "refused" in capsys.readouterr().err


def test_a_malformed_url_is_refused_without_a_traceback(tmp_path, capsys):
    assert run_command(argparse.Namespace(old="not a url", new="not a url", out=str(tmp_path))) == 1
    assert "refused" in capsys.readouterr().err


def test_sampled_pairs_are_distinct_and_the_same_on_every_draw():
    ids = [f"a{i:02d}" for i in range(30)]  # 435 pairs, so 100 are sampled
    pairs = draw_pairs(ids, 100, 215)

    assert pairs == draw_pairs(ids, 100, 215)
    assert len(set(pairs)) == 100 and all(left < right for left, right in pairs)


def test_an_undefined_knob_is_reported_and_the_command_stops(migrated_database, new_database, tmp_path, capsys):
    # S2's members 15 and 30 degrees apart: no pair at or above 0.97 under old, so the near-duplicate floor has no share to keep.
    build_clone(migrated_database, "legacy", {**OLD_ANGLES, "B2": 105, "B3": 120})
    build_clone(new_database, "bge-m3", NEW_ANGLES)

    assert run_command(argparse.Namespace(old=url_text(migrated_database), new=url_text(new_database), out=str(tmp_path))) == 1
    assert "no mapping for near_duplicate" in capsys.readouterr().err
    assert "| 0.97 | **undefined** | 0 of 3 observations" in (tmp_path / "report.md").read_text()


def test_an_empty_distribution_renders_a_whole_row():
    report = render_report(Calibration("old", "new", [], {"Accepted member pair similarity": ([], [0.5])}, 0, []), "a", "b")

    rows = [line for line in report.splitlines() if line.startswith("| Accepted member pair similarity")]
    assert [row.count("|") for row in rows] == [15, 15]
