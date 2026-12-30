"""The clustering pass's constants, from `backend/src/clustering/config.ts`. `Settings` reads the three env knobs through `env_number`."""

import math

from tessera.lib.list_query import JS_WHITESPACE, parse_number


def env_number(key: str, raw: str | int | float, fallback: int | float, *, low: float, high: float) -> int | float:
    """`envNumber`: any finite number in range, not only whole ones; blank is the fallback; out of range or malformed refuses."""
    text = str(raw)
    if text.strip(JS_WHITESPACE) == "":
        return fallback
    value = parse_number(text)
    if not math.isfinite(value) or value < low or value > high:
        raise ValueError(f'{key} must be a number between {low:g} and {high:g}, got "{text}"')
    return int(value) if value.is_integer() else value


def recency_window_hours(raw: str) -> int | float:
    """`envNumber("CLUSTERING_RECENCY_WINDOW_HOURS", 168, { min: 1, max: 24 * 365 })`."""
    return env_number("CLUSTERING_RECENCY_WINDOW_HOURS", raw, 168, low=1, high=24 * 365)


def similarity_threshold(raw: str) -> int | float:
    """ADR-0026's only calibration knob. Err tight: false merges corrupt later synthesis while misses stay Unclustered."""
    return env_number("CLUSTERING_SIMILARITY_THRESHOLD", raw, 0.85, low=0, high=1)


def embed_batch_size(raw: str) -> int | float:
    """A request payload bound only (ADR-0025 counts requests): a run drains every eligible Article whatever it is set to."""
    return env_number("CLUSTERING_EMBED_BATCH_SIZE", raw, 32, low=1, high=256)


def review_threshold(similarity: float) -> float:
    """Fixed policy beneath the one knob: borderline assignments are proposals for an Admin, not another tuned decision."""
    return max(0, similarity - 0.1)


# What a Story is called when the naming call does not answer usefully (#51): the medoid's own title, and the broadest category.
DEFAULT_STORY_CATEGORY = "world"

# One small call per new Story. Bounded rather than tunable: past this the medoid title is the better answer.
STORY_NAMING_TIMEOUT_MS = 15_000

# Shared with the Mock so its deterministic answer always passes naming validation (UTF-16 code units, as the reference counts).
STORY_NAME_MAX_LENGTH = 120

# A Thread's step and the landing page are laid out for this much (ADR-0046); a longer short headline is refused.
SHORT_HEADLINE_MAX_LENGTH = 40
SHORT_HEADLINE_WORDS = range(3, 7)

# What a Story's earlier ones must reach to be offered to the model that picks its Thread (ADR-0047). Fixed, not tuned:
# `tessera thread-acceptance` measures with these.
THREAD_MAX_CANDIDATES = 8
THREAD_SIMILARITY_FLOOR = 0.60
THREAD_PICK_TIMEOUT_MS = 15_000

# A Story whose pick failed is asked about again in later passes, for this long after it was created.
THREAD_RETRY_HOURS = 48
