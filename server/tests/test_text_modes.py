"""The Analysis Text Mode ladder and Terms Class serving rule, asked directly (CONTEXT.md, ADR-0024, ADR-0027, ADR-0032)."""

import pytest

from tessera.lib.text_modes import (
    ANALYSIS_TEXT_MODES,
    EXTRACTABLE_TERMS_CLASSES,
    TERMS_CLASSES,
    carries_full_permitted_text,
    is_stronger_text_mode,
    may_serve_text,
    weakest_analysis_text_mode,
)

# Written out, so a rung or class dropped from the module fails here instead of shrinking the matrix.
MODES = ("metadata_only", "feed_excerpt", "api_content", "licensed_full_text", "manual_fixture")
CLASSES = ("open_metadata", "syndicated_excerpt", "internal_only", "licensed")
SERVED = {("licensed", mode) for mode in MODES} | {("syndicated_excerpt", "feed_excerpt")}


def test_the_ladder_and_classes_are_the_documented_ones():
    assert (ANALYSIS_TEXT_MODES, TERMS_CLASSES) == (MODES, CLASSES)


@pytest.mark.parametrize("terms", CLASSES)
@pytest.mark.parametrize("mode", MODES)
def test_terms_class_clears_rungs_for_serving(terms, mode):
    assert may_serve_text(terms, mode) is ((terms, mode) in SERVED)


def test_enrichment_only_moves_up_and_never_touches_manual_fixture():
    assert is_stronger_text_mode("api_content", "feed_excerpt")
    assert not is_stronger_text_mode("feed_excerpt", "api_content")
    assert not is_stronger_text_mode("feed_excerpt", "feed_excerpt")
    assert not is_stronger_text_mode("licensed_full_text", "manual_fixture")
    assert not is_stronger_text_mode("manual_fixture", "metadata_only")


def test_an_evidence_set_takes_its_weakest_mode_and_counts_manual_fixture_as_full_text():
    assert weakest_analysis_text_mode([]) is None
    assert weakest_analysis_text_mode(["api_content", "feed_excerpt", "licensed_full_text"]) == "feed_excerpt"
    # A tie on rank goes to the ladder's own order: licensed_full_text sits before manual_fixture.
    assert weakest_analysis_text_mode(["manual_fixture", "licensed_full_text"]) == "licensed_full_text"
    assert weakest_analysis_text_mode(["manual_fixture"]) == "manual_fixture"
    assert [m for m in ANALYSIS_TEXT_MODES if carries_full_permitted_text(m)] == ["licensed_full_text", "manual_fixture"]


def test_extraction_skips_the_class_it_would_cost_a_serving_right():
    assert EXTRACTABLE_TERMS_CLASSES == ["open_metadata", "internal_only", "licensed"]
