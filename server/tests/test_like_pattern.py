"""`like_contains`: the one place a reader's text becomes a LIKE pattern, so `%`, `_` and `\\` are literal (#183)."""

import pytest

from tessera.lib.like_pattern import LIKE_ESCAPE, like_contains


@pytest.mark.parametrize(("term", "pattern"), [
    ("plain", "%plain%"),
    ("", "%%"),
    ("100%", r"%100\%%"),
    ("a_c", r"%a\_c%"),
    ("a\\b", r"%a\\b%"),
    ("\\%_", r"%\\\%\_%"),  # the backslash is escaped first, so it is not doubled again
])
def test_wildcards_and_the_escape_character_are_escaped_in_a_contains_pattern(term, pattern):
    assert like_contains(term) == pattern


def test_the_escape_character_is_one_backslash():
    assert LIKE_ESCAPE == "\\" and len(LIKE_ESCAPE) == 1
