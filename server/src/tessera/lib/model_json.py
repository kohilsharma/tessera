"""Port of `backend/src/lib/modelJson.ts`: the one place that turns a model's answer into a JSON object.

Three tolerances, in order (ADR-0003: none of it is leniency about the schema; validation still runs on what comes back):
reasoning blocks are removed first, then a fenced block is preferred over the outermost braces.

JavaScript differences kept: `\\s` is the JS whitespace set (not Python's), `JSON.parse` refuses `NaN` and `Infinity`, and every
number is a double (`parse_int=float`), so a 20-digit integer loses digits and `1e400` is infinity, as in JS.
"""

import json
import re
from typing import Any

from tessera.lib.list_query import JS_WHITESPACE

_WS = f"[{re.escape(JS_WHITESPACE)}]"
_CLOSED_THINKING = re.compile(r"<(thought|think)>[\s\S]*?</\1>")
_OPEN_THINKING = re.compile(r"<(?:thought|think)>[\s\S]*\Z")
_FENCE = re.compile(f"```(?:json)?{_WS}*([\\s\\S]*?)```")
_BRACES = re.compile(r"\{[\s\S]*\}")


def _without_thinking(raw: str) -> str:
    return _OPEN_THINKING.sub("", _CLOSED_THINKING.sub("", raw)).strip(JS_WHITESPACE)


def _refuse_constant(name: str) -> Any:
    raise ValueError(name)  # JSON.parse has no NaN, Infinity or -Infinity


def parse_model_object(raw: str) -> dict[str, Any] | None:
    thought = _without_thinking(raw)
    fence, braces = _FENCE.search(thought), _BRACES.search(thought)
    for candidate in (fence.group(1) if fence else None, braces.group(0) if braces else None):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate.strip(JS_WHITESPACE), parse_int=float, parse_constant=_refuse_constant)
        except (ValueError, RecursionError):
            continue  # a fence can hold a truncated object; try the next tolerance
        if isinstance(parsed, dict):
            return parsed
    return None
