"""The clustering pass's read-side constant, from `backend/src/clustering/config.ts`.

The rest of that file (similarity threshold, batch size, the review band) arrives with the pass itself (#140).
"""

import math

from tessera.lib.list_query import JS_WHITESPACE, parse_number


def recency_window_hours(raw: str) -> int | float:
    """`envNumber("CLUSTERING_RECENCY_WINDOW_HOURS", 168, { min: 1, max: 24 * 365 })`: any finite number in range, not only whole ones."""
    if raw.strip(JS_WHITESPACE) == "":
        return 168
    value = parse_number(raw)
    if not math.isfinite(value) or value < 1 or value > 24 * 365:
        raise ValueError(f'CLUSTERING_RECENCY_WINDOW_HOURS must be a number between 1 and {24 * 365}, got "{raw}"')
    return int(value) if value.is_integer() else value

STORY_NAME_MAX_LENGTH = 120  # UTF-16 code units, as `backend/src/clustering/config.ts` counts them
