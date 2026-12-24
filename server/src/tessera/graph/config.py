"""The graph's read-side defaults and validation, from `backend/src/graph/config.ts`.

Nothing here takes a caller's number, so `GET /graph` needs no parameters. `Settings` loads and validates the bounds
from the environment or dotenv at app creation. The write-side constants
(`EDGES_PER_ENTITY`, the merge similarities) belong to the resolution pass (#141) and are read through `Settings` too.
"""

import math

from tessera.lib.list_query import JS_WHITESPACE, parse_number


def env_number(key: str, raw: str | int, fallback: int, *, low: int, high: int) -> int:
    raw = str(raw)
    if raw.strip(JS_WHITESPACE) == "":
        return fallback
    value = parse_number(raw)
    if not math.isfinite(value) or value != int(value) or value < low or value > high:
        raise ValueError(f'{key} must be an integer between {low} and {high}, got "{raw}"')
    return int(value)


def env_fraction(key: str, raw: str | int | float, fallback: float) -> float:
    """`envFraction`: a number greater than 0 and at most 1; blank is the fallback."""
    text = str(raw)
    if text.strip(JS_WHITESPACE) == "":
        return fallback
    value = parse_number(text)
    if not math.isfinite(value) or value <= 0 or value > 1:
        raise ValueError(f'{key} must be a number greater than 0 and at most 1, got "{text}"')
    return int(value) if value.is_integer() else value


# CONTEXT.md "Entity Promotion Floor" (ADR-0028): distinct Articles a surface name must appear in to be an Entity.
ENTITY_PROMOTION_FLOOR = 5

# Read-side quality bound: GKG types common demonyms as locations and their broad co-occurrence crowds the picture.
GRAPH_EXCLUDED_NORMALIZED_NAMES = (
    "american", "americans", "australian", "british", "canadian", "canadians",
    "chinese", "french", "iranian", "russian", "spanish",
)  # fmt: skip
GRAPH_EXCLUDED_NAMES_SQL = "ARRAY[" + ",".join(f"'{name}'" for name in GRAPH_EXCLUDED_NORMALIZED_NAMES) + "]::text[]"

# Write side: the pass keeps a pair only if it is among the strongest EDGES_PER_ENTITY of either end.
EDGES_PER_ENTITY = 25

# Held for the length of a graph pass and of a retention prune: both delete EntityEdges (the prune by cascade) in their own order, so
# running together they deadlock, and the pass could cite an Article the prune has just removed.
PASS_OR_PRUNE_LOCK_SQL = "hashtextextended('tessera.graph.pass_or_prune', 0)"

# Names that look like each other (#67): at or above AUTO the pass merges; in the band down to REVIEW it holds a proposal.
ENTITY_MERGE_AUTO_SIMILARITY = 0.9
ENTITY_MERGE_REVIEW_SIMILARITY = 0.6

# Articles sampled behind each side of a merge proposal.
PROPOSAL_SAMPLE_ARTICLES = 3

PROMOTABLE_KINDS = ["person", "organization", "location"]

# What one screen holds: 50 names, each keeping its strongest 6 ties from both ends.
VIEW_NODE_CAP = 50
VIEW_EDGES_PER_ENTITY = 6

# One hop is what "neighbourhood" means; not an env knob.
NEIGHBOURHOOD_DEPTH = 1

# A facet list is only a filter while a reader can take it in at a glance; a drawer lists the newest reporting.
VIEW_THEME_FACETS = 12
VIEW_EDGE_CITATIONS = 20
