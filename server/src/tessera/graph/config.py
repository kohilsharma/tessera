"""The graph's read-side bounds: port of the constants `loadGraphView` uses from `backend/src/graph/config.ts`.

Nothing here takes a caller's number, so `GET /graph` needs no parameters. Same env names and the same range checks as
the reference, which refuses to start on a bad value; so does this module, at import. The write-side constants
(`EDGES_PER_ENTITY`, the merge similarities) arrive with the resolution pass (#141).
"""

import math
import os

from tessera.lib.list_query import parse_number

# shortcut: the process environment only. The reference loads `.env` into `process.env` first; here a GRAPH_* value
# written only in server/.env is not seen (tests must not read server/.env). Upgrade by moving these into `Settings`.
_ENV = os.environ


def env_number(key: str, fallback: int, *, low: int, high: int) -> int:
    raw = _ENV.get(key)
    if raw is None or raw.strip() == "":
        return fallback
    value = parse_number(raw)
    if not math.isfinite(value) or value != int(value) or value < low or value > high:
        raise ValueError(f'{key} must be an integer between {low} and {high}, got "{raw}"')
    return int(value)


# CONTEXT.md "Entity Promotion Floor" (ADR-0028): distinct Articles a surface name must appear in to be an Entity.
ENTITY_PROMOTION_FLOOR = env_number("GRAPH_ENTITY_PROMOTION_FLOOR", 5, low=1, high=1000)

# Read-side quality bound: GKG types common demonyms as locations and their broad co-occurrence crowds the picture.
GRAPH_EXCLUDED_NORMALIZED_NAMES = (
    "american", "americans", "australian", "british", "canadian", "canadians",
    "chinese", "french", "iranian", "russian", "spanish",
)  # fmt: skip
GRAPH_EXCLUDED_NAMES_SQL = "ARRAY[" + ",".join(f"'{name}'" for name in GRAPH_EXCLUDED_NORMALIZED_NAMES) + "]::text[]"

# What one screen holds: 50 names, each keeping its strongest 6 ties from both ends.
VIEW_NODE_CAP = env_number("GRAPH_VIEW_NODES", 50, low=1, high=200)
VIEW_EDGES_PER_ENTITY = env_number("GRAPH_VIEW_EDGES_PER_ENTITY", 6, low=1, high=100)

# One hop is what "neighbourhood" means; not an env knob.
NEIGHBOURHOOD_DEPTH = 1

# A facet list is only a filter while a reader can take it in at a glance; a drawer lists the newest reporting.
VIEW_THEME_FACETS = env_number("GRAPH_VIEW_THEME_FACETS", 12, low=1, high=100)
VIEW_EDGE_CITATIONS = env_number("GRAPH_VIEW_EDGE_CITATIONS", 20, low=1, high=200)

# `backend/src/ingestion/retention.ts`: the firehose half ages out after this many days..
GDELT_RETENTION_DAYS = 7
