"""JavaScript's `String(value)` and `Number(value)` for the JSON values a request or a model answer can hold.

Python differences kept in view: an integer literal too large for a double is `Infinity` in JS (`float()` would raise), and an
array stringifies as its elements joined by commas. Objects have no useful string here: `repr` never equals an evidence id, as
`[object Object]` cannot.
"""

import math
from typing import Any

from tessera.lib.list_query import parse_number


def js_to_string(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, list):
        return ",".join("" if item is None else js_to_string(item) for item in value)
    return str(value)


def js_to_number(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return float(bool(value))
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            return math.inf if value > 0 else -math.inf
    if isinstance(value, float):
        return value
    return parse_number(js_to_string(value)) if isinstance(value, (str, list)) else math.nan


def is_js_integer(value: Any) -> bool:
    """`Number.isInteger(value)` for a JSON value (a JSON `true` is no number)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or value.is_integer()
