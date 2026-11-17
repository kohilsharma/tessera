"""Port of `backend/src/clustering/naming.ts` (#51): the one non-deterministic step in clustering, and the one allowed to fail quietly.

Re-running a pass reproduces membership but not titles: a model names each *new* Story once. Naming never runs for a Story that
already exists, so nothing an operator is looking at is renamed underneath them. A cluster with a medoid title is a worse-labelled
Story, not a broken one, so every failure lands back on the medoid title and the default category.
"""

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Engine

from tessera.clustering.config import STORY_NAME_MAX_LENGTH, STORY_NAMING_TIMEOUT_MS
from tessera.lib.encoding import utf16_len
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN
from tessera.lib.model_json import parse_model_object
from tessera.lib.story_read import STORY_CATEGORIES
from tessera.synthesis import SynthesisProvider, SynthesisRequest

log = logging.getLogger("tessera.clustering")

# Only headlines go to the provider: Article bodies are internal-only (ADR-0018) and naming does not need them. Eight of them: past
# that a cluster's extra headlines restate the same event and only cost tokens.
MAX_HEADLINES = 8
# The prompt asks for 90; naming *accepts* up to STORY_NAME_MAX_LENGTH, because refusing a good 95-character title in favour of the
# medoid's makes the Story worse to serve a rule nobody reads.
ASKED_TITLE_LENGTH = 90

SYSTEM = "You name clusters of news reporting for a news analysis system. Answer with a JSON object only."


@dataclass(frozen=True)
class StoryName:
    title: str
    category: str


def story_slug(title: str, medoid_id: uuid.UUID | str) -> str:
    stem = unicodedata.normalize("NFKD", title.lower())
    stem = re.sub(r"[^a-z0-9]+", "-", stem)
    stem = re.sub(r"^-+|-+$", "", stem)[:60]
    stem = re.sub(r"-+$", "", stem)
    # The medoid's id keeps the slug unique whatever the model answers, and no two Stories share a medoid Article.
    return f"{stem or 'story'}-{str(medoid_id)[:8]}"


def prompt_for(headlines: list[str]) -> str:
    return "\n".join([
        "These headlines all report the same event:",
        *[f"- {headline}" for headline in headlines[:MAX_HEADLINES]],
        "",
        'Answer with {"title": string, "category": string}.',
        f"title: a neutral headline naming the event itself, at most {ASKED_TITLE_LENGTH} characters, no publisher name and no opinion.",
        f"category: exactly one of {', '.join(STORY_CATEGORIES)}.",
    ])


def parse_name(answer: str) -> StoryName | None:
    parsed = parse_model_object(answer)
    if not parsed:
        return None
    title, category = parsed.get("title"), parsed.get("category")
    trimmed = JS_WS_RUN.sub(" ", title).strip(JS_WHITESPACE) if isinstance(title, str) else ""
    if trimmed == "" or utf16_len(trimmed) > STORY_NAME_MAX_LENGTH:
        return None
    # The vocabulary is closed (stories_category_check). An invented category is not repaired into a neighbour: the whole answer goes
    # back and a Story is never half a model's judgement and half ours.
    if not isinstance(category, str) or category not in STORY_CATEGORIES:
        return None
    return StoryName(trimmed, category)


def name_new_story(engine: Engine, namer: SynthesisProvider, story_id: uuid.UUID, medoid_id: uuid.UUID, headlines: list[str]) -> StoryName | None:
    """One call per newly created Story, made after its transaction has committed: a model call inside the seeding transaction would
    hold row locks on every member for the length of a network round trip."""
    try:
        answer = namer.complete(SynthesisRequest(
            task="story_name", system=SYSTEM, prompt=prompt_for(headlines), json=True, max_tokens=200, timeout_ms=STORY_NAMING_TIMEOUT_MS,
        ))
        named = parse_name(answer)
        if named is None:
            log.warning("[clustering] story %s keeps its medoid title: unusable naming answer", story_id)
            return None
        with engine.begin() as conn:
            conn.execute(
                text('UPDATE "stories" SET "title" = :title, "slug" = :slug, "category" = :category WHERE "id" = :id'),
                {"id": story_id, "title": named.title, "slug": story_slug(named.title, medoid_id), "category": named.category},
            )
        return named
    except Exception as exc:  # noqa: BLE001  includes the timeout: any failure keeps the medoid title
        log.warning("[clustering] story %s keeps its medoid title: %s", story_id, exc)
        return None
