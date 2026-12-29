"""Which earlier Story does a Story continue (ADR-0047)? Similarity proposes, a model picks one of the proposals or none.

`tessera thread-acceptance` measures this very path against a list marked by hand. Nothing here writes to the database.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from tessera.clustering.config import THREAD_MAX_CANDIDATES, THREAD_PICK_TIMEOUT_MS, THREAD_SIMILARITY_FLOOR
from tessera.lib.model_json import parse_model_object
from tessera.synthesis import SynthesisProvider, SynthesisRequest

SYSTEM = "You connect news stories that belong to one affair, for a news analysis system. Answer with a JSON object only."


@dataclass(frozen=True)
class DatedStory:
    id: uuid.UUID
    title: str
    firstSeenAt: datetime


@dataclass(frozen=True)
class EarlierStory(DatedStory):
    similarity: float


def curated_story_sql(alias: str) -> str:
    return f'EXISTS (SELECT 1 FROM "articles" a WHERE a."storyId" = {alias}."id" AND a."analysisTextMode" = \'manual_fixture\')'


def earlier_stories(engine: Engine, story_id: uuid.UUID) -> list[EarlierStory]:
    """The nearest Stories first seen before this one, nearest first. A `mixed` centroid has no one model, so it matches nothing.
    Ordered by the score and not by `<=>`: the HNSW index would filter after its approximate search and lose candidates."""
    with engine.connect() as conn:
        rows = conn.execute(
            text('SELECT * FROM (SELECT e."id", e."title", e."firstSeenAt", 1 - (e."embedding" <=> s."embedding") AS similarity '
                 'FROM "stories" s JOIN "stories" e ON e."firstSeenAt" < s."firstSeenAt" AND e."embeddingModel" = s."embeddingModel" '
                 'WHERE s."id" = :id AND s."embeddingModel" <> \'mixed\' AND e."embedding" IS NOT NULL AND s."embedding" IS NOT NULL '
                 f'AND NOT {curated_story_sql("s")} AND NOT {curated_story_sql("e")}) near '
                 'WHERE similarity >= :floor ORDER BY similarity DESC, "firstSeenAt" DESC, "id" LIMIT :limit'),
            {"id": story_id, "floor": THREAD_SIMILARITY_FLOOR, "limit": THREAD_MAX_CANDIDATES},
        ).all()
    return [EarlierStory(r.id, r.title, r.firstSeenAt, float(r.similarity)) for r in rows]


class UnusablePick(ValueError):
    """The model answered, but not with a candidate or a clear none. Never read as none: a caller may ask again."""


def _prompt(story: DatedStory, candidates: list[EarlierStory]) -> str:
    return "\n".join([
        "A new story:",
        f"{story.firstSeenAt:%Y-%m-%d}: {story.title}",
        "",
        "Earlier stories:",
        *[f"{n}. {c.firstSeenAt:%Y-%m-%d}: {c.title}" for n, c in enumerate(candidates, 1)],
        "",
        "Which earlier story does the new one continue? It continues one only when both are about the same affair: the same event, or "
        "something that follows from that very event, such as a reaction to it, an inquiry, a court step, a result or a successor. "
        "Two stories about the same event count as one affair.",
        "The same country, person, company or topic is not enough. A war, a trade dispute or a company is a topic: two separate events in it "
        "are two affairs. When in doubt, answer null.",
        "If several belong to the affair, choose the closest one.",
        'Answer with {"event": the event behind the new story, in at most ten words, "continues": the number of the earlier story, or null}.',
    ])


def pick_earlier_story(model: SynthesisProvider, story: DatedStory, candidates: list[EarlierStory]) -> EarlierStory | None:
    """At most one call. None is the model's answer (or there was nothing to ask about); a failed call raises what the provider raised."""
    if not candidates:
        return None
    raw = model.complete(SynthesisRequest(
        task="thread_pick", system=SYSTEM, prompt=_prompt(story, candidates), json=True, max_tokens=200, temperature=0, timeout_ms=THREAD_PICK_TIMEOUT_MS,
    ))
    parsed = parse_model_object(raw)
    if parsed is None or "continues" not in parsed:
        raise UnusablePick(f"not an answer: {raw[:200]!r}")
    number = parsed["continues"]
    if number is None:
        return None
    # Every number parses as a float; `in range` refuses fractions, infinity and a place outside the list.
    if not isinstance(number, float) or number not in range(1, len(candidates) + 1):
        raise UnusablePick(f"not one of the {len(candidates)} candidates: {number!r}")
    return candidates[int(number) - 1]
