"""Story reads every module shares: the category vocabulary, a Story by id or a 404, and the accepted-member Coverage Spectrum.

Domain modules (clustering naming, comparable Stories) and routes both read these, so they live here, not in a route.
Every count joins through accepted membership (`accepted_membership`).
"""

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher, Story
from tessera.lib.coverage_spectrum import build_coverage_spectrum
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid
from tessera.lib.story_membership import accepted_membership

STORY_CATEGORIES = ("politics", "business", "technology", "science", "health", "world", "sports", "entertainment")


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
