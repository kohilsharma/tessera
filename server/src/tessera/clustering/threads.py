"""Which earlier Story does a Story continue (ADR-0047)? Similarity proposes, a model labels the proposals, code picks one or none.

`tessera thread-acceptance` measures `earlier_stories` and `pick_earlier_story` against a list marked by hand; those two only read.
`join_threads` runs them for each new Story at the end of a clustering pass and stores the answer: Stories with one `threadId` are a Thread.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from tessera.clustering.config import THREAD_MAX_CANDIDATES, THREAD_PICK_TIMEOUT_MS, THREAD_RETRY_HOURS, THREAD_SIMILARITY_FLOOR
from tessera.clustering.merge import forget_thread_of_merged, in_thread_sql, retag_merges
from tessera.lib.model_json import parse_model_object
from tessera.synthesis import SynthesisProvider, SynthesisRequest

log = logging.getLogger("tessera.clustering")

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
    """The nearest Stories first seen before this one, nearest first, without those an Admin took out of a Thread. A `mixed` centroid has no one model, so it matches nothing.
    Ordered by the score and not by `<=>`: the HNSW index would filter after its approximate search and lose candidates.
    shortcut: reads every centroid, 0.07 s at 10,000 Stories and 0.9 at 100,000; from there use the index with `hnsw.iterative_scan = strict_order`."""
    with engine.connect() as conn:
        rows = conn.execute(
            text('SELECT * FROM (SELECT e."id", e."title", e."firstSeenAt", 1 - (e."embedding" <=> s."embedding") AS similarity '
                 'FROM "stories" s JOIN "stories" e ON e."firstSeenAt" < s."firstSeenAt" AND e."embeddingModel" = s."embeddingModel" '
                 'WHERE s."id" = :id AND s."embeddingModel" <> \'mixed\' AND e."embedding" IS NOT NULL AND s."embedding" IS NOT NULL AND e."threadRemovedAt" IS NULL '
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
        repeatable=True,  # later passes ask again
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


def askable_story_sql(alias: str) -> str:
    """Not answered about yet, and its centroid can be compared; without one it waits, since "no candidates" would count as an answer."""
    return (f'{alias}."threadAskedAt" IS NULL AND {alias}."threadRemovedAt" IS NULL AND {alias}."embedding" IS NOT NULL AND {alias}."embeddingModel" <> \'mixed\' '
            f'AND NOT {curated_story_sql(alias)}')


def ask_and_join(engine: Engine, model: SynthesisProvider, story: DatedStory) -> None:
    """Asks about one Story and stores the answer. A failed or unusable call raises, and the Story stays unasked."""
    picked = pick_earlier_story(model, story, earlier_stories(engine, story.id))
    ids = [story.id, *([picked.id] if picked else [])]
    with engine.begin() as conn:
        # Both Stories and everything already in a Thread with either, in one id order as a merge locks its two.
        rows = {r.id: r for r in conn.execute(
            text('SELECT "id", "threadId", "threadAskedAt", "threadRemovedAt" FROM "stories" WHERE "id" = ANY(CAST(:ids AS uuid[])) '
                 'OR "threadId" IN (SELECT "threadId" FROM "stories" WHERE "id" = ANY(CAST(:ids AS uuid[]))) ORDER BY "id" FOR UPDATE'), {"ids": ids})}
        if any(i not in rows or rows[i].threadRemovedAt for i in ids) or rows[story.id].threadAskedAt is not None:
            return  # one of them was merged away or removed by an Admin while the model was answering
        conn.execute(text('UPDATE "stories" SET "threadAskedAt" = date_trunc(\'milliseconds\', now()) WHERE "id" = :id'), {"id": story.id})
        if picked is None:
            return
        own, theirs = rows[story.id].threadId, rows[picked.id].threadId
        thread = theirs or own or uuid.uuid4()
        # The asking Story can have a Thread already: its own call failed at first, and a later Story continued it. Those come along.
        conn.execute(text('UPDATE "stories" SET "threadId" = :thread WHERE "id" = ANY(CAST(:ids AS uuid[]))'), {"thread": thread, "ids": list(rows)})
        if own and own != thread:
            retag_merges(conn, own, thread)


def join_threads(engine: Engine, model: SynthesisProvider) -> None:
    """Asks about each new Story once, oldest first so that a Thread grows in order. One that fails waits for the next pass."""
    with engine.connect() as conn:
        waiting = conn.execute(
            text(f'SELECT s."id", s."title", s."firstSeenAt" FROM "stories" s WHERE {askable_story_sql("s")} '
                 'AND s."createdAt" > now() - make_interval(hours => :hours) ORDER BY s."firstSeenAt", s."id"'), {"hours": THREAD_RETRY_HOURS}).all()
    for row in waiting:
        try:
            ask_and_join(engine, model, DatedStory(row.id, row.title, row.firstSeenAt))
        except Exception as exc:  # noqa: BLE001  includes the timeout and a provider that isn't configured
            log.warning("[clustering] story %s has no answer about a Thread yet: %s", row.id, exc)


def remove_from_thread(engine: Engine, story_id: uuid.UUID) -> bool:
    """An Admin's correction, for good: from here on no pass asks about the Story or offers it to another one, and no merge puts it in a Thread.
    False if it is in no Thread."""
    with engine.begin() as conn:
        thread_id = conn.execute(text(f'SELECT s."threadId" FROM "stories" s WHERE s."id" = :id AND {in_thread_sql("s")} FOR UPDATE'), {"id": story_id}).scalar_one_or_none()
        if thread_id is None:
            return False
        conn.execute(text('UPDATE "stories" SET "threadId" = NULL, "threadRemovedAt" = date_trunc(\'milliseconds\', now()) WHERE "id" = :id'), {"id": story_id})
        forget_thread_of_merged(conn, story_id, thread_id)
    return True
