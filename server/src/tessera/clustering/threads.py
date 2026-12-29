"""Which earlier Story does a Story continue (ADR-0047)? Similarity proposes, a model labels the proposals, code picks one or none.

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

# How a new Story may relate to an earlier one, as the prompt words it. The first three make a link, the strongest first.
KINDS = {
    "same_event": "both report one and the same event",
    "follow_up": "the new story is what happened next in the earlier story's own event or dispute: a result, an inquiry, a court step, a new toll, "
                 "a successor, the next step in the same matter",
    "reaction": "in the new story somebody responds to the earlier story's event",
    "same_topic": "the same country, person, company, war or kind of event, but a separate event",
    "unrelated": "none of these",
}
LINKS = ("same_event", "follow_up", "reaction")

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
    Ordered by the score and not by `<=>`: the HNSW index would filter after its approximate search and lose candidates.
    shortcut: reads every centroid, 0.07 s at 10,000 Stories and 0.9 at 100,000; from there use the index with `hnsw.iterative_scan = strict_order`."""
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
    """The model answered, but didn't label exactly the listed candidates. Never read as none: a caller may ask again."""


def listings(candidates: list[EarlierStory]) -> list[tuple[EarlierStory, ...]]:
    """The orders the candidates are shown in: nearest, farthest and oldest first. Orders that come out the same are asked once."""
    return list(dict.fromkeys((tuple(candidates), tuple(reversed(candidates)), tuple(sorted(candidates, key=lambda c: c.firstSeenAt)))))


def _prompt(story: DatedStory, listing: tuple[EarlierStory, ...]) -> str:
    return "\n".join([
        "A new story:",
        f"{story.firstSeenAt:%Y-%m-%d}: {story.title}",
        "",
        "Earlier stories:",
        *[f"{n}. {c.firstSeenAt:%Y-%m-%d}: {c.title}" for n, c in enumerate(listing, 1)],
        "",
        "For each earlier story, say how the new one relates to it. Use exactly one of:",
        *[f"{kind}: {meaning}" for kind, meaning in KINDS.items()],
        "",
        "A war, a trade dispute, a company or a politician is a topic: two separate events in it are same_topic. When in doubt, use same_topic.",
        'Answer with {"event": the event behind the new story, in at most ten words, "relations": {"1": kind, "2": kind, ...}}.',
    ])


def _links(model: SynthesisProvider, story: DatedStory, listing: tuple[EarlierStory, ...]) -> dict[uuid.UUID, int]:
    """One call: the candidates it links, each with the strength of its label (0 is the strongest)."""
    raw = model.complete(SynthesisRequest(
        task="thread_pick", system=SYSTEM, prompt=_prompt(story, listing), json=True, max_tokens=300, temperature=0, timeout_ms=THREAD_PICK_TIMEOUT_MS,
    ))
    relations = (parse_model_object(raw) or {}).get("relations")
    numbers = [str(n) for n in range(1, len(listing) + 1)]
    if not isinstance(relations, dict) or set(relations) != set(numbers) or not all(isinstance(k, str) and k in KINDS for k in relations.values()):
        raise UnusablePick(f"not one label for each of the {len(listing)} candidates: {raw[:200]!r}")
    return {c.id: LINKS.index(relations[n]) for n, c in zip(numbers, listing) if relations[n] in LINKS}


def pick_earlier_story(model: SynthesisProvider, story: DatedStory, candidates: list[EarlierStory]) -> EarlierStory | None:
    """The same question once per listing, up to three calls: a link counts only if every order repeats it, because a doubtful one changes with
    the order. Stops as soon as no link is left. Then the strongest label any order gave wins, then the nearest. A failed call raises what the
    provider raised.
    shortcut: uncached, so a retry after a failed call pays for the good ones again. Cache on a content hash (AGENTS.md) if retries add up."""
    agreed = {c.id: len(LINKS) for c in candidates}
    for listing in listings(candidates):
        if not agreed:
            break
        links = _links(model, story, listing)
        agreed = {i: min(strength, links[i]) for i, strength in agreed.items() if i in links}
    return min((c for c in candidates if c.id in agreed), key=lambda c: agreed[c.id], default=None)
