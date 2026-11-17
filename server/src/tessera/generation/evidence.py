"""Port of `backend/src/generation/evidence.ts`: deterministic evidence selection, the excerpt, and the hashes built from them.

ADR-0027: no model participates in choosing evidence. The hashes are SHA-256 over byte sequences JavaScript built, and a
frozen EvidenceSet's `contentHash` is the reuse key of every GenerationRun, so every function here is held to the TS
bytes by `tests/test_evidence.py` (expected values written by `tests/ts/evidence_fixtures.ts`).

Where JavaScript and Python differ, and what this module does about it:
- `\\s` and `trim()`: JS_WHITESPACE, the exact set (Python's `\\s` adds \\x1c-\\x1f and \\x85 and lacks \\ufeff).
- `length` and `slice`: UTF-16 code units. `utf16_len` and `utf16_prefix` measure and cut the same way, so a cut can leave
  a lone high surrogate exactly as it does in JS. `excerpt_of` is the one place that departs (#182): it drops a dangling high
  half, because the freeze refuses such a row (it would hash as a `\\ud83d` escape; Postgres would store U+FFFD) and so no
  stored set holds one. The reference's excerpt for that Story differs from ours in that one code unit.
- Dates: a `Date` has millisecond precision, so every timestamp is truncated to it on the way in (never rounded).
- `JSON.stringify` and `hash.update(string)`: `dumps` and `utf8` in `lib/encoding.py`.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.db.models import Article, EvidenceSet, EvidenceSetArticle, Publisher
from tessera.generation.config import (
    EXCERPT_CHARS,
    MAX_ARTICLES_PER_PUBLISHER,
    MAX_EVIDENCE_ARTICLES,
    NEAR_DUPLICATE_SIMILARITY,
)
from tessera.lib.corpus_counts import ANALYSIS_TEXT_MODES
from tessera.lib.encoding import dumps, has_lone_surrogate, utf8, utf16_len, utf16_prefix
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN
from tessera.lib.story_membership import accepted_centroid_sql, accepted_membership_sql

# `manual_fixture` has no rung on the enrichment ladder (ADR-0024); for an EvidenceSet it counts as full text (ADR-0027).
EVIDENCE_TEXT_MODE_RANK = {"metadata_only": 0, "feed_excerpt": 1, "api_content": 2, "licensed_full_text": 3, "manual_fixture": 3}

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Postgres `[:space:]`, passed as a bind so SQLAlchemy does not read `:space` in the regex as a parameter.
NON_SPACE = "[^[:space:]]"


@dataclass
class SelectedEvidence:
    """A row of the set before it is frozen: what the prompt needs and what the frozen row stores, deliberately one object."""

    evidence_id: str
    article_id: str
    article_content_hash: str
    title: str
    url: str
    published_at: datetime
    analysis_text: str
    analysis_text_mode: str
    publisher_id: str
    publisher_name: str
    publisher_domain: str
    terms_class: str
    source_rank: int
    selection_reason: str
    excerpt: str


def truncate_ms(moment: datetime) -> datetime:
    """A JS Date holds milliseconds; node-postgres truncates a microsecond timestamp to them."""
    moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def epoch_ms(moment: datetime) -> int:
    return (truncate_ms(moment) - _EPOCH) // timedelta(milliseconds=1)


def content_hash_of(analysis_text: str) -> str:
    return hashlib.sha256(utf8(analysis_text)).hexdigest()


def evidence_content_hash(selected: list[SelectedEvidence]) -> str:
    """ADR-0027's reuse key, evidence half: the exact frozen rows in evidence-id order, each `JSON.stringify(array) + "\\n"`."""
    digest = hashlib.sha256()
    for row in selected:
        digest.update(utf8(dumps([
            row.evidence_id, row.article_id, row.article_content_hash, row.title, row.url, row.published_at,
            row.analysis_text_mode, row.publisher_id, row.publisher_name, row.publisher_domain,
            row.source_rank, row.selection_reason, row.excerpt,
        ]) + "\n"))
    return digest.hexdigest()


def without_citation_brackets(value: str) -> str:
    return value.replace("[", "(").replace("]", ")")


def excerpt_of(analysis_text: str) -> str:
    collapsed = without_citation_brackets(JS_WS_RUN.sub(" ", analysis_text).strip(JS_WHITESPACE))
    if utf16_len(collapsed) <= EXCERPT_CHARS:
        return collapsed
    cut = utf16_prefix(collapsed, EXCERPT_CHARS)
    if "\ud800" <= cut[-1] <= "\udbff":
        cut = cut[:-1]  # the cut split a surrogate pair; 1499 units, before the space search and the ellipsis
    last_space = cut.rfind(" ")  # a code-point index; the unit index is measured below
    at_space = cut[:last_space] if last_space >= 0 and utf16_len(cut[:last_space]) > EXCERPT_CHARS - 200 else cut
    return f"{at_space}…"


def distinct_publisher_count(selected: list[SelectedEvidence]) -> int:
    return len({row.publisher_id for row in selected})


def weakest_analysis_text_mode(modes: list[str]) -> str | None:
    """ADR-0027: the set's rung is its weakest member's; the ladder's own order breaks a tie."""
    return min(modes, key=lambda m: (EVIDENCE_TEXT_MODE_RANK[m], ANALYSIS_TEXT_MODES.index(m)), default=None)


def evidence_data_mode(selected: list[SelectedEvidence]) -> str:
    return weakest_analysis_text_mode([row.analysis_text_mode for row in selected]) or "metadata_only"


def _pair_key(left: str, right: str) -> str:
    return f"{left}|{right}" if left < right else f"{right}|{left}"


def ranked_candidates(session: Session, story_id: str) -> list[SelectedEvidence]:
    """Eligible members, ranked by distance to the accepted centroid. Emptiness is tested, not NULL, and a missing vector
    fails closed (#54). `evidence_id`, `article_content_hash`, `selection_reason` and `excerpt` are filled in later."""
    rows = session.execute(text(f"""
        SELECT a."id" AS "articleId", a."title", a."url", a."publishedAt", a."analysisText", a."analysisTextMode",
               p."id" AS "publisherId", p."name" AS "publisherName", p."domain" AS "publisherDomain", p."termsClass",
               a."embedding" <=> {accepted_centroid_sql("s")} AS distance
          FROM "articles" a
          JOIN "publishers" p ON p."id" = a."publisherId"
          JOIN "stories" s ON s."id" = a."storyId"
         WHERE a."storyId" = :story_id
           AND {accepted_membership_sql("a")}
           AND a."analysisText" ~ :non_space
           AND a."embedding" IS NOT NULL
         ORDER BY distance ASC, a."publishedAt" ASC, a."id" ASC
    """), {"story_id": story_id, "non_space": NON_SPACE}).mappings().all()
    return [
        SelectedEvidence(
            evidence_id="", article_id=str(r["articleId"]), article_content_hash="", title=r["title"], url=r["url"],
            published_at=truncate_ms(r["publishedAt"]), analysis_text=r["analysisText"],
            analysis_text_mode=r["analysisTextMode"], publisher_id=str(r["publisherId"]), publisher_name=r["publisherName"],
            publisher_domain=r["publisherDomain"], terms_class=r["termsClass"], source_rank=index + 1,
            selection_reason="", excerpt="",
        )
        for index, r in enumerate(rows)
    ]


def near_duplicate_pairs(session: Session, article_ids: list[str]) -> set[str]:
    """ADR-0027's wire-copy collapse: the pairs above the similarity floor, in the space clustering scores in."""
    if len(article_ids) < 2:
        return set()
    rows = session.execute(text("""
        SELECT a."id" AS "leftId", b."id" AS "rightId"
          FROM "articles" a
          JOIN "articles" b ON b."id" > a."id" AND b."id" = ANY(CAST(:ids AS uuid[])) AND b."embedding" IS NOT NULL
         WHERE a."id" = ANY(CAST(:ids AS uuid[])) AND a."embedding" IS NOT NULL
           AND (a."embedding" <=> b."embedding") < :floor
    """), {"ids": article_ids, "floor": 1 - NEAR_DUPLICATE_SIMILARITY}).all()
    return {_pair_key(str(left), str(right)) for left, right in rows}


def apply_bounds(ranked: list[SelectedEvidence], duplicates: set[str]) -> list[tuple[SelectedEvidence, str]]:
    """v3 section 16.2's bounds over the ranking: the two forced ends first, then centroid rank under the per-publisher cap."""
    # JS compares Dates in ms and ids with localeCompare; a lowercase UUID orders the same either way.
    by_time = sorted(ranked, key=lambda c: (epoch_ms(c.published_at), c.article_id))
    selected: dict[str, tuple[SelectedEvidence, str]] = {}
    per_publisher: dict[str, int] = {}

    def take(candidate: SelectedEvidence, reason: str) -> None:
        if candidate.article_id in selected:
            return
        # The collapse applies whichever rule pulled a candidate in, the forced ends included.
        if any(_pair_key(held, candidate.article_id) in duplicates for held in selected):
            return
        selected[candidate.article_id] = (candidate, reason)
        per_publisher[candidate.publisher_id] = per_publisher.get(candidate.publisher_id, 0) + 1

    if by_time:
        take(by_time[0], "earliest_reporting")
    for index in range(len(by_time) - 1, 0, -1):
        before = len(selected)
        take(by_time[index], "latest_reporting")
        if len(selected) > before:
            break

    for candidate in ranked:
        if len(selected) >= MAX_EVIDENCE_ARTICLES:
            break
        if per_publisher.get(candidate.publisher_id, 0) >= MAX_ARTICLES_PER_PUBLISHER:
            continue
        take(candidate, "centroid_rank")

    return sorted(selected.values(), key=lambda pair: pair[0].source_rank)


def select_evidence(session: Session, story_id: str) -> list[SelectedEvidence]:
    """Rank, collapse, bound, snapshot. An empty list is a Story with nothing to analyse, which the caller refuses."""
    ranked = ranked_candidates(session, story_id)
    bounded = apply_bounds(ranked, near_duplicate_pairs(session, [row.article_id for row in ranked]))
    return [
        replace(
            candidate, evidence_id=f"A{index + 1}", article_content_hash=content_hash_of(candidate.analysis_text),
            selection_reason=reason, excerpt=excerpt_of(candidate.analysis_text),
        )
        for index, (candidate, reason) in enumerate(bounded)
    ]


def evidence_from_articles(articles: list[tuple[Article, Publisher]], selection_reason: str) -> list[SelectedEvidence]:
    """A row per Article in the order given, for a caller that chose its reporting by another rule (market read, search deck)."""
    rows = []
    for index, (article, publisher) in enumerate(articles):
        analysis_text = article.analysisText if article.analysisText is not None else article.title
        rows.append(SelectedEvidence(
            evidence_id=f"A{index + 1}", article_id=str(article.id), article_content_hash=content_hash_of(analysis_text),
            title=article.title, url=article.url, published_at=truncate_ms(article.publishedAt), analysis_text=analysis_text,
            analysis_text_mode=article.analysisTextMode, publisher_id=str(article.publisherId), publisher_name=publisher.name,
            publisher_domain=publisher.domain, terms_class=publisher.termsClass, source_rank=index + 1,
            selection_reason=selection_reason, excerpt=excerpt_of(analysis_text),
        ))
    return rows


def freeze_evidence_with(session: Session, story_id: str | None, selected: list[SelectedEvidence]) -> EvidenceSet:
    """The freeze itself, inside the caller's transaction: a set is whole or absent.

    Refuses a row holding a lone surrogate (an excerpt cut through an emoji). The reference hashes it as a `\\ud83d` escape
    but Postgres stores U+FFFD, so the frozen row could never reproduce its set's hash (discrepancy list, S01-14)."""
    for row in selected:
        if any(has_lone_surrogate(value) for value in (row.title, row.url, row.publisher_name, row.publisher_domain, row.excerpt)):
            raise ValueError(f"evidence {row.evidence_id} ({row.article_id}) has a lone surrogate; its frozen snapshot would not reproduce the hash")
    evidence_set = EvidenceSet(
        storyId=uuid.UUID(story_id) if story_id else None, contentHash=evidence_content_hash(selected),
        articleCount=len(selected), distinctPublisherCount=distinct_publisher_count(selected), dataMode=evidence_data_mode(selected),
    )
    session.add(evidence_set)
    session.flush()
    session.add_all(
        EvidenceSetArticle(
            evidenceSetId=evidence_set.id, articleId=uuid.UUID(row.article_id), evidenceId=row.evidence_id,
            articleContentHash=row.article_content_hash, sourceRank=row.source_rank, selectionReason=row.selection_reason,
            includedExcerptSnapshot=row.excerpt, titleSnapshot=row.title, urlSnapshot=row.url,
            publishedAtSnapshot=row.published_at, analysisTextModeSnapshot=row.analysis_text_mode,
            publisherIdSnapshot=uuid.UUID(row.publisher_id), publisherNameSnapshot=row.publisher_name,
            publisherDomainSnapshot=row.publisher_domain,
        )
        for row in selected
    )
    session.flush()
    return evidence_set


def frozen_evidence_changed(session: Session, story_id: str, frozen: list[SelectedEvidence]) -> bool:
    """v3 section 16.5's last rejection: an `articleContentHash` that no longer matches, or a member that no longer is one.
    Locked in id order, the order every membership writer uses."""
    rows = session.execute(text(f"""
        SELECT "id", "analysisText", ("storyId" = :story_id AND {accepted_membership_sql('"articles"')}) AS member
          FROM "articles" WHERE "id" = ANY(CAST(:ids AS uuid[])) ORDER BY "id" FOR UPDATE
    """), {"ids": [row.article_id for row in frozen], "story_id": story_id}).mappings().all()
    held: dict[str, Any] = {str(r["id"]): r for r in rows}
    for row in frozen:
        current = held.get(row.article_id)
        if current is None or not current["member"]:
            return True
        if current["analysisText"] is None or content_hash_of(current["analysisText"]) != row.article_content_hash:
            return True
    return False
