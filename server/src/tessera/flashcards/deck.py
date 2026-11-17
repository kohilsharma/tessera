"""Port of `backend/src/flashcards/deck.ts`: the Student half of ADR-0021, over machinery that already exists.

A card is a question in front of a validated AnalysisClaim (or, for a search deck, in front of its own frozen EvidenceSet), so
there is no second pipeline and no second citation check. The SQL is the reference's, with `$n` turned into named binds.
Numbers and timestamps leave as the driver gives them; the response encoder prints them the way Express does.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.flashcards.questions import write_questions
from tessera.flashcards.sm2 import ReviewSchedule, due_after, reschedule
from tessera.generation.evidence import truncate_ms
from tessera.lib.encoding import utf8, without_lone_surrogates
from tessera.lib.like_pattern import LIKE_ESCAPE, like_contains
from tessera.lib.list_query import js_trim
from tessera.synthesis import SynthesisProvider

# How many due cards one study session serves: a session length, not a page size.
STUDY_SESSION_LIMIT = 20

CARD_COLUMNS = """f."id", f."question", f."claimId", f."repetitions", f."easeFactor",
        f."intervalDays", f."dueAt", f."lastReviewedAt", f."generationRunId",
        COALESCE(c."claimType", 'source_specific') AS "claimType",
        COALESCE(NULLIF(f."answer", ''), c."text") AS "answer",
        COALESCE(r."storyId", es."storyId") AS "storyId",
        COALESCE(s."title", 'Search study set') AS "storyTitle\""""

CARD_JOINS = """FROM "flashcards" f
       LEFT JOIN "analysis_claims" c ON c."id" = f."claimId"
       LEFT JOIN "generation_runs" r ON r."id" = f."generationRunId"
       LEFT JOIN "stories" s ON s."id" = r."storyId"
       LEFT JOIN "evidence_sets" es ON es."id" = f."evidenceSetId\""""

# A card is readable only when its citation resolves inside the EvidenceSet it owns. Keep it beside every count and page query
# so a damaged row cannot make the dashboard promise cards the reader will later drop.
VALID_CARD_CITATION = """(
  EXISTS (
    SELECT 1
      FROM "flashcard_citations" fc
      JOIN "evidence_sets" fes ON fes."id" = f."evidenceSetId"
      JOIN "evidence_set_articles" fesa
        ON fesa."evidenceSetId" = fes."id" AND fesa."evidenceId" = fc."evidenceId"
     WHERE fc."flashcardId" = f."id"
  )
  OR EXISTS (
    SELECT 1
      FROM "analysis_claims" vc
      JOIN "generation_runs" vr ON vr."id" = vc."generationRunId"
      JOIN "claim_evidence" vce ON vce."claimId" = vc."id"
      JOIN "evidence_set_articles" vesa
        ON vesa."evidenceSetId" = vr."evidenceSetId" AND vesa."evidenceId" = vce."evidenceId"
     WHERE vc."id" = f."claimId"
  )
)"""

CARD_NOT_FOUND = "Flashcard not found"


def citations_for(session: Session, owner_id: uuid.UUID, claim_ids: list[str], card_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Two queries and a group, not one join: a card has up to ten citations and joining them would multiply the deck.

    The join into the owning EvidenceSet is the invariant holding at the last point before a reader sees anything: a citation
    that does not resolve into its own frozen set is not rendered, and a card left with none is not served."""
    by_claim: dict[str, list[dict[str, Any]]] = {}
    if not claim_ids and not card_ids:
        return by_claim
    rows = session.execute(text("""
        SELECT ce."claimId", ce."evidenceId", ce."articleId",
               esa."titleSnapshot" AS "title", esa."publisherNameSnapshot" AS "publisherName",
               esa."publishedAtSnapshot" AS "publishedAt"
          FROM "claim_evidence" ce
          JOIN "analysis_claims" c ON c."id" = ce."claimId"
          JOIN "generation_runs" r ON r."id" = c."generationRunId"
          JOIN "evidence_set_articles" esa
            ON esa."evidenceSetId" = r."evidenceSetId" AND esa."evidenceId" = ce."evidenceId"
         WHERE ce."claimId" = ANY(CAST(:claim_ids AS uuid[]))
           AND EXISTS (
             SELECT 1 FROM "flashcards" owned
              WHERE owned."claimId" = ce."claimId" AND owned."ownerId" = :owner
           )
         UNION ALL
         SELECT fc."flashcardId" AS "claimId", fc."evidenceId", fc."articleId",
                esa."titleSnapshot" AS "title", esa."publisherNameSnapshot" AS "publisherName",
                esa."publishedAtSnapshot" AS "publishedAt"
           FROM "flashcard_citations" fc
           JOIN "flashcards" f ON f."id" = fc."flashcardId" AND f."ownerId" = :owner
           JOIN "evidence_sets" es ON es."id" = f."evidenceSetId"
           JOIN "evidence_set_articles" esa ON esa."evidenceSetId" = es."id" AND esa."evidenceId" = fc."evidenceId"
         WHERE fc."flashcardId" = ANY(CAST(:card_ids AS uuid[]))
         ORDER BY "title" ASC
    """), {"claim_ids": claim_ids, "owner": owner_id, "card_ids": card_ids}).mappings().all()
    for row in rows:
        citation = {key: value for key, value in row.items() if key != "claimId"}
        by_claim.setdefault(str(row["claimId"]), []).append(citation)
    return by_claim


def with_citations(session: Session, owner_id: uuid.UUID, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    citations = citations_for(
        session, owner_id, [str(row["claimId"]) for row in rows if row["claimId"]], [str(row["id"]) for row in rows]
    )
    cards = []
    for row in rows:
        card = {key: value for key, value in row.items() if key != "claimId"}
        card["citations"] = citations.get(str(row["claimId"] or row["id"]), [])
        if card["citations"]:
            cards.append(card)
    return cards


def card_rows(session: Session, where: str, params: dict[str, Any], tail: str = "") -> list[dict[str, Any]]:
    return [dict(row) for row in session.execute(text(f"SELECT {CARD_COLUMNS} {CARD_JOINS} WHERE {where} {tail}"), params).mappings().all()]


def load_study_summary(session: Session, owner_id: uuid.UUID) -> dict[str, Any]:
    """Both counts, because the two empty states are different facts: no cards (a deck to make) and nothing due (finished)."""
    return dict(session.execute(text(f"""
        SELECT COUNT(*)::int AS "totalCount",
               (COUNT(*) FILTER (WHERE "dueAt" <= now()))::int AS "dueCount",
               MIN("dueAt") FILTER (WHERE "dueAt" > now()) AS "nextDueAt"
          FROM "flashcards" f
         WHERE f."ownerId" = :owner AND {VALID_CARD_CITATION}
    """), {"owner": owner_id}).mappings().one())


def load_study_deck(session: Session, owner_id: uuid.UUID) -> dict[str, Any]:
    """This owner's due cards, soonest first, id after dueAt so a session is stable across a reload."""
    rows = card_rows(
        session, f'f."ownerId" = :owner AND f."dueAt" <= now() AND {VALID_CARD_CITATION}', {"owner": owner_id},
        f'ORDER BY f."dueAt" ASC, f."id" ASC LIMIT {STUDY_SESSION_LIMIT}',
    )
    return {"items": with_citations(session, owner_id, rows), **load_study_summary(session, owner_id)}


def load_all_cards(session: Session, owner_id: uuid.UUID, *, page: int, page_size: int, sort_by: str, sort_dir: str, status: str, query: str | None) -> dict[str, Any]:
    """`sort_by` is one of the route's two allowed columns, so it is safe to put in the SQL."""
    params: dict[str, Any] = {"owner": owner_id}
    conditions = ['f."ownerId" = :owner', VALID_CARD_CITATION]
    if status == "due":
        conditions.append('f."dueAt" <= now()')
    if status == "upcoming":
        conditions.append('f."dueAt" > now()')
    if query is not None and js_trim(query):
        params["like"] = like_contains(js_trim(query).lower())
        like = f"LIKE :like ESCAPE '{LIKE_ESCAPE}'"
        conditions.append(f'(LOWER(f."question") {like} OR LOWER(f."answer") {like})')
    where = " AND ".join(conditions)
    total = session.execute(text(f'SELECT COUNT(*)::int AS "total" FROM "flashcards" f WHERE {where}'), params).scalar_one()
    rows = card_rows(
        session, where, {**params, "limit": page_size, "offset": (page - 1) * page_size},
        f'ORDER BY f."{sort_by}" {"ASC" if sort_dir == "asc" else "DESC"}, f."id" ASC LIMIT :limit OFFSET :offset',
    )
    cards = with_citations(session, owner_id, rows)
    return {"cards": cards, "page": page, "pageSize": page_size, "total": total, "totalPages": max(1, -(-total // page_size))}


def load_card(session: Session, owner_id: uuid.UUID, card_id: uuid.UUID) -> dict[str, Any] | None:
    rows = card_rows(session, 'f."ownerId" = :owner AND f."id" = :id', {"owner": owner_id, "id": card_id})
    return (with_citations(session, owner_id, rows) or [None])[0]


def edit_card(session: Session, owner_id: uuid.UUID, card_id: uuid.UUID, fields: dict[str, str]) -> dict[str, Any] | None:
    """`fields` holds only `question` and `answer`, both already trimmed. Editing never touches citations."""
    if fields:
        sets = ", ".join(f'"{key}" = :{key}' for key in fields)
        session.execute(
            text(f'UPDATE "flashcards" SET {sets} WHERE "id" = :id AND "ownerId" = :owner'),
            {**{key: without_lone_surrogates(value) for key, value in fields.items()}, "id": card_id, "owner": owner_id},
        )
        session.commit()
    return load_card(session, owner_id, card_id)


def delete_card(session: Session, owner_id: uuid.UUID, card_id: uuid.UUID) -> None:
    """Deletes the owner's card, if there is one; the review rows and citations go with it (ON DELETE CASCADE).

    The reference answers 204 whether or not a row went (D78): its `result.length > 0` test is over TypeORM's
    `[rows, count]` pair, which is never empty. This reports nothing for the same reason, so the route cannot say 404."""
    session.execute(text('DELETE FROM "flashcards" WHERE "id" = :id AND "ownerId" = :owner'), {"id": card_id, "owner": owner_id})
    session.commit()


def load_card_history(session: Session, owner_id: uuid.UUID, card_id: uuid.UUID) -> list[dict[str, Any]] | None:
    if session.execute(text('SELECT 1 FROM "flashcards" WHERE "id" = :id AND "ownerId" = :owner'), {"id": card_id, "owner": owner_id}).first() is None:
        return None
    return [dict(row) for row in session.execute(text("""
        SELECT "grade", "repetitions", "easeFactor", "intervalDays", "dueAt", "reviewedAt"
          FROM "flashcard_reviews" WHERE "flashcardId" = :id AND "ownerId" = :owner ORDER BY "reviewedAt" DESC
    """), {"id": card_id, "owner": owner_id}).mappings().all()]


def load_run_deck(session: Session, owner_id: uuid.UUID, generation_run_id: uuid.UUID) -> list[dict[str, Any]]:
    """A deck for one analysis, whatever its cards' schedules."""
    rows = card_rows(session, 'f."ownerId" = :owner AND f."generationRunId" = :run', {"owner": owner_id, "run": generation_run_id}, 'ORDER BY c."displayOrder" ASC')
    return with_citations(session, owner_id, rows)


def question_content_hash(claim: dict[str, Any]) -> str:
    """Questions are a model-derived view of immutable claim text; the cache is keyed by the bytes that decide the question."""
    return hashlib.sha256(utf8(claim["claimType"]) + b"\0" + utf8(claim["text"])).hexdigest()


def cached_questions(session: Session, hashes: list[str]) -> dict[str, str]:
    if not hashes:
        return {}
    rows = session.execute(
        text('SELECT "contentHash", "question" FROM "flashcard_question_cache" WHERE "contentHash" = ANY(:hashes)'), {"hashes": hashes}
    ).all()
    return {content_hash: question for content_hash, question in rows}


def now_ms() -> datetime:
    """A JS `new Date()`: millisecond precision, which the Node reader and the hashes both depend on."""
    return truncate_ms(datetime.now(UTC))


def generate_deck(session: Session, provider: SynthesisProvider, owner_id: uuid.UUID, generation_run_id: uuid.UUID) -> list[dict[str, Any]]:
    """Idempotent by the unique index on (ownerId, claimId): asking again adds the claims that are new and leaves every
    existing card, with the review history behind it, alone. Only claims that carry a citation get a card (ADR-0021)."""
    claims = [dict(row) for row in session.execute(text("""
        SELECT c."id", c."claimType", c."text", r."evidenceSetId"
          FROM "analysis_claims" c
          JOIN "generation_runs" r ON r."id" = c."generationRunId"
         WHERE c."generationRunId" = :run
           AND EXISTS (SELECT 1 FROM "claim_evidence" ce WHERE ce."claimId" = c."id")
           AND NOT EXISTS (SELECT 1 FROM "flashcards" f WHERE f."claimId" = c."id" AND f."ownerId" = :owner)
         ORDER BY c."displayOrder" ASC
    """), {"run": generation_run_id, "owner": owner_id}).mappings().all()]

    if claims:
        hashes = [question_content_hash(claim) for claim in claims]
        questions = cached_questions(session, hashes)
        misses = [claim for claim, content_hash in zip(claims, hashes, strict=True) if content_hash not in questions]
        if misses:
            session.commit()  # no connection is held across a model call
            written = [without_lone_surrogates(question) for question in write_questions(provider, misses)]
            session.execute(
                text("""INSERT INTO "flashcard_question_cache" ("contentHash", "question", "createdAt")
                        SELECT *, date_trunc('milliseconds', now()) FROM unnest(CAST(:hashes AS varchar[]), CAST(:questions AS text[]))
                        ON CONFLICT ("contentHash") DO NOTHING"""),
                {"hashes": [question_content_hash(claim) for claim in misses], "questions": written},
            )
            # Re-read after the conflict-safe insert: if another request won the same hash, every Student receives its question.
            questions = cached_questions(session, hashes)
        # The index decides, not the read above: two requests racing for one deck both see no cards, and the second insert
        # is a no-op rather than a 500.
        session.execute(
            text("""INSERT INTO "flashcards" ("ownerId", "generationRunId", "claimId", "evidenceSetId", "answer", "question", "dueAt", "createdAt")
                    VALUES (:owner, :run, :claim, :evidence_set, :answer, :question, :due, date_trunc('milliseconds', now()))
                    ON CONFLICT DO NOTHING"""),
            [
                {"owner": owner_id, "run": generation_run_id, "claim": claim["id"], "evidence_set": claim["evidenceSetId"],
                 "answer": claim["text"], "question": questions[content_hash], "due": now_ms()}
                for claim, content_hash in zip(claims, hashes, strict=True)
            ],
        )
        session.commit()
    return load_run_deck(session, owner_id, generation_run_id)


def review_card(session: Session, owner_id: uuid.UUID, card_id: uuid.UUID, grade: int) -> dict[str, Any] | None:
    """Records an outcome. None means no such card for this owner: a wrong id or somebody else's, both a 404.

    The row is locked and re-read rather than computed from what the client sent, so two reviews landing together apply in
    some order. The review row and the schedule it produced are one transaction: the card keeps only its current schedule."""
    reviewed_at = now_ms()
    current = session.execute(
        text('SELECT "repetitions", "easeFactor", "intervalDays" FROM "flashcards" WHERE "id" = :id AND "ownerId" = :owner FOR UPDATE'),
        {"id": card_id, "owner": owner_id},
    ).first()
    if current is None:
        session.rollback()
        return None
    following = reschedule(ReviewSchedule(current.repetitions, current.easeFactor, current.intervalDays), grade)
    due_at = due_after(reviewed_at, following.interval_days)
    values = {
        "id": card_id, "owner": owner_id, "repetitions": following.repetitions, "ease": following.ease_factor,
        "interval": following.interval_days, "due": due_at, "reviewed": reviewed_at, "grade": grade,
    }
    session.execute(text("""
        UPDATE "flashcards"
           SET "repetitions" = :repetitions, "easeFactor" = :ease, "intervalDays" = :interval, "dueAt" = :due, "lastReviewedAt" = :reviewed
         WHERE "id" = :id AND "ownerId" = :owner
    """), values)
    session.execute(text("""
        INSERT INTO "flashcard_reviews" ("flashcardId", "ownerId", "grade", "repetitions", "easeFactor", "intervalDays", "dueAt", "reviewedAt")
        VALUES (:id, :owner, :grade, :repetitions, :ease, :interval, :due, :reviewed)
    """), values)
    session.commit()
    # The same reader every other path uses, so the reviewed card comes back with the citations the surface just revealed.
    return (with_citations(session, owner_id, card_rows(session, 'f."id" = :id AND f."ownerId" = :owner', {"id": card_id, "owner": owner_id})) or [None])[0]
