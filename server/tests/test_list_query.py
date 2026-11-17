"""Number coercion shared by pagination, cache TTLs and provider retry delays."""

import json
import math
from pathlib import Path

import pytest
from starlette.datastructures import QueryParams

from tessera.lib.list_query import parse_number, positive_int, single


# Expected results from Node's Number() and the reference parsePositiveInt guard.
@pytest.mark.parametrize(("raw", "expected"), [("0x10", 16), ("0o10", 8), ("0b10", 2), ("\ufeff12\ufeff", 12)])
def test_pagination_accepts_javascript_numeric_strings(raw, expected):
    errors = []
    assert positive_int(QueryParams({"page": raw}), 7, errors, "page") == expected
    assert errors == []


@pytest.mark.parametrize("raw", ["+0x10", "-0x10", "\u0661\u0662", "\uff11\uff12", "\u008512\u0085", "\x1c12\x1c", "1_000", "2.9", "Infinity"])
def test_pagination_rejects_invalid_or_non_integer_numbers(raw):
    errors = []
    assert positive_int(QueryParams({"page": raw}), 7, errors, "page") == 7
    assert errors == ["page must be a positive integer"]


@pytest.mark.parametrize(("raw", "expected"), [("", 0), ("-0", -0.0), ("+.5", 0.5), ("1.", 1), ("1.e2", 100), (".1E+2", 10), ("-Infinity", -math.inf)])
def test_number_parses_the_javascript_decimal_grammar(raw, expected):
    result = parse_number(raw)
    assert result == expected and math.copysign(1, result) == math.copysign(1, expected)


@pytest.mark.parametrize("raw", ["0x", "0o08", "0b2", "1 2", "inf", "1e"])
def test_number_refuses_incomplete_or_python_only_numeric_syntax(raw):
    assert math.isnan(parse_number(raw))


@pytest.mark.parametrize("raw", ["1e309", "0x" + "f" * 300])
def test_number_overflow_is_infinity_as_in_javascript(raw):
    assert parse_number(raw) == math.inf


def test_number_and_string_query_coercion_matches_express():
    # Expected values were recorded from Express 4's query parser and the reference `parsePositiveInt`; the header names the generator.
    recorded = json.loads((Path(__file__).parent / "fixtures" / "ts_list_query_coercion.json").read_text())
    for case in recorded["cases"]:
        query, expected = case["query"], case["expected"]
        params, errors = QueryParams(query), []
        actual = {"page": positive_int(params, 7, errors, "page"), "errors": errors, "single": single(params, "page")}
        assert actual == expected, query
