"""Story reads every module shares: the category vocabulary, a Story by id or a 404, the accepted-member Coverage Spectrum, and a Story's Thread.

Domain modules (clustering naming, comparable Stories) and routes both read these, so they live here, not in a route.
Every count joins through accepted membership (`accepted_membership`).
"""

import uuid
from collections import defaultdict
from datetime import UTC, date
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher, Story
from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.story_membership import accepted_membership

STORY_CATEGORIES = ("politics", "business", "technology", "science", "health", "world", "sports", "entertainment")
THREAD_STEPS = 5


def story_or_404(session: Session, story_id: str) -> Story:
    """The Story a path names; a malformed id is as missing as an unknown one."""
    story = session.get(Story, uuid.UUID(story_id)) if is_uuid(story_id) else None
    if story is None:
        raise ApiError(404, "Story not found")
    return story


def spectra(session: Session, story_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, dict[str, Any]]]:
    """Per Story: its accepted Article count and coverage spectrum, from one grouped read."""
    rows = session.execute(
        select(Article.storyId, Publisher.leaning, func.count())
        .join(Publisher, Publisher.id == Article.publisherId)
        .where(Article.storyId.in_(story_ids), accepted_membership(Article))
        .group_by(Article.storyId, Publisher.leaning)
    ).all()
    counts: dict[uuid.UUID, list[tuple[str | None, int]]] = defaultdict(list)
    for story_id, leaning, count in rows:
        counts[story_id].append((leaning, count))
    return {story_id: (sum(n for _, n in counts[story_id]), build_coverage_spectrum(counts[story_id])) for story_id in story_ids}


def thread_steps(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a page shows of a Thread (epic #273), from its Stories in date order. Of Stories that began on one UTC day only the one with the most
    Publishers counts. Then at most five: the first, the newest, and the three between them with the most Publishers. The earlier one wins a tie."""
    by_day: dict[date, dict[str, Any]] = {}
    for story in stories:
        day = story["firstSeenAt"].astimezone(UTC).date()
        if day not in by_day or story["publisherCount"] > by_day[day]["publisherCount"]:
            by_day[day] = story
    days = list(by_day.values())
    between = sorted(days[1:-1], key=lambda s: -s["publisherCount"])[:THREAD_STEPS - 2]
    return [s for s in days if s in (days[0], days[-1], *between)]


def load_thread(session: Session, story: Story) -> dict[str, Any] | None:
    """The Thread a Story is in: all its Stories in date order, and the steps a page shows. None without another Story in it."""
    if story.threadId is None:
        return None
    rows = session.execute(
        select(Story.id, Story.title, Story.shortHeadline, Story.firstSeenAt, func.count(Article.publisherId.distinct()).label("publisherCount"))
        .outerjoin(Article, and_(Article.storyId == Story.id, accepted_membership(Article)))
        .where(Story.threadId == story.threadId)
        .group_by(Story.id)
        .order_by(Story.firstSeenAt, Story.id)
    ).mappings().all()
    if len(rows) < 2:
        return None
    stories = [dict(row) for row in rows]
    return {"total": len(stories), "stories": stories, "steps": thread_steps(stories)}
