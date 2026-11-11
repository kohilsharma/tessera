"""The shared JSON encoder must print what Express's JSON.stringify prints (epic #119, "Parity")."""

import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from tessera.lib.encoding import dumps


def test_timestamp_truncates_to_milliseconds_and_ends_in_z():
    moment = datetime(2026, 11, 5, 10, 0, 0, 123987, tzinfo=UTC)
    assert dumps({"at": moment}) == '{"at":"2026-11-05T10:00:00.123Z"}'


def test_timestamp_is_not_rounded_up():
    assert dumps(datetime(2026, 11, 5, 10, 0, 59, 999999, tzinfo=UTC)) == '"2026-11-05T10:00:59.999Z"'


def test_timestamp_keeps_three_digits_when_milliseconds_are_zero():
    assert dumps(datetime(2026, 11, 5, 10, 0, 0, tzinfo=UTC)) == '"2026-11-05T10:00:00.000Z"'


def test_timestamp_with_offset_is_converted_to_utc():
    plus_two = timezone(timedelta(hours=2))
    assert dumps(datetime(2026, 11, 5, 12, 0, 0, 5000, tzinfo=plus_two)) == '"2026-11-05T10:00:00.005Z"'


def test_naive_timestamp_is_read_as_utc():
    assert dumps(datetime(2026, 11, 5, 10, 0, 0)) == '"2026-11-05T10:00:00.000Z"'


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.0, "1"),
        (-0.0, "0"),
        (12.0, "12"),
        (0.5, "0.5"),
        (1e16, "10000000000000000"),
        (1e21, "1e+21"),
        (1.5e-7, "1.5e-7"),
        (0.00001, "0.00001"),
        (123456789.125, "123456789.125"),
        (float("nan"), "null"),
        (float("inf"), "null"),
    ],
)
def test_floats_print_the_way_javascript_prints_numbers(value, expected):
    assert dumps(value) == expected


def test_integer_valued_float_inside_a_structure_is_an_integer():
    assert dumps({"count": 3.0, "ratio": 0.25}) == '{"count":3,"ratio":0.25}'


def test_ints_bools_and_none_pass_through():
    assert dumps([1, True, False, None]) == "[1,true,false,null]"


def test_output_is_compact_keeps_key_order_and_does_not_escape_unicode():
    assert dumps({"b": 1, "a": "café"}) == '{"b":1,"a":"café"}'


def test_uuid_and_decimal_become_strings():
    assert dumps([UUID(int=1), Decimal("1.50")]) == '["00000000-0000-0000-0000-000000000001","1.50"]'


def test_output_is_valid_json():
    assert json.loads(dumps({"s": 'quote " and \\ and \n', "n": [1.0, None]})) == {"s": 'quote " and \\ and \n', "n": [1, None]}


def test_unknown_type_is_an_error_not_a_silent_str():
    with pytest.raises(TypeError):
        dumps({"x": object()})


# S01-14. Expected values below were printed by Node 22 (`JSON.stringify`, `Date.toISOString`, `Buffer.from`).

def test_lone_surrogates_print_as_lowercase_escapes_and_a_pair_stays_whole():
    assert dumps("a\ud83db \x7f\ude00") == '"a\\ud83db \x7f\\ude00"'
    assert dumps("\U0001F600") == '"\U0001F600"'
    assert dumps({"k\ud83d": 1}) == '{"k\\ud83d":1}'


def test_node_hashes_a_lone_surrogate_as_the_replacement_character():
    from tessera.lib.encoding import utf8

    assert utf8("a\ud83d").hex() == "61efbfbd"


def test_years_below_1000_keep_four_digits():
    assert dumps(datetime(5, 1, 1, tzinfo=UTC)) == '"0005-01-01T00:00:00.000Z"'
    assert dumps(datetime(999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)) == '"0999-12-31T23:59:59.999Z"'
