"""Port of `backend/src/flashcards/search.ts`: a deck from a search, frozen into its own EvidenceSet (ADR-0034).

The search is the shared hybrid search (it joins through accepted membership, so the firehose never becomes study material)
and the evidence is frozen by the shared freeze. JavaScript differences kept: `split(/\\s+/)` and `trim()` use the JS
whitespace set, `toLocaleDateString("en-GB", {day, month: "short"})` is `D Mon`, and the cache key is hashed from UTF-8.
"""

import hashlib
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tessera.db.models import Article, Publisher
from tessera.flashcards.deck import now_ms
from tessera.generation.evidence import SelectedEvidence, evidence_from_articles, freeze_evidence_with
from tessera.lib.js_coerce import js_to_string
from tessera.lib.hybrid_search import SearchFilters, hybrid_search_article_ids
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN
from tessera.lib.encoding import utf8, without_lone_surrogates
from tessera.lib.model_json import parse_model_object
from tessera.lib.text_modes import may_serve_text
from tessera.synthesis import SynthesisProvider, SynthesisRequest

CARD_COUNTS = (5, 10, 20)
ANSWER_LENGTHS = ("one_word", "one_line", "full")
# en-GB short months as Node 22 (ICU) prints them: September is "Sept". The reference formats in the server's local time zone;
# this reads the UTC date, which is the same wherever the server runs in UTC (discrepancy list).
SHORT_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec")


class EmptyDeckError(Exception):
    """A total miss from the provider, distinct from a gap in an otherwise usable answer. The route states it as a 502."""

    def __init__(self) -> None:
        super().__init__("The card writer returned nothing usable, so no deck was made. Try again in a moment.")


def trim_answer(answer: str, length: str) -> str:
    if length == "one_word":
        words = JS_WS_RUN.split(answer.strip(JS_WHITESPACE))
        return words[0] if words else answer
    if length == "one_line":
        for index, char in enumerate(answer):
            if char in "\n.!?":
                return answer[:index].strip(JS_WHITESPACE)
        return answer.strip(JS_WHITESPACE)
    return answer


def parse_cards(raw: str, rows: list[SelectedEvidence], length: str) -> list[dict[str, Any]]:
    parsed = parse_model_object(raw)
    model = parsed["cards"] if parsed and isinstance(parsed.get("cards"), list) else []
    ids = [row.evidence_id for row in rows]
    cards = []
    for index, row in enumerate(rows):
        card = model[index] if index < len(model) and isinstance(model[index], dict) else {}
        raw_citations = card.get("citations")
        citations = list(dict.fromkeys(text for text in map(js_to_string, raw_citations) if text in ids)) if isinstance(raw_citations, list) else []
        question = card["question"].strip(JS_WHITESPACE) if isinstance(card.get("question"), str) else ""
        answer = card["answer"].strip(JS_WHITESPACE) if isinstance(card.get("answer"), str) else ""
        # A card the model wrote but cited nothing for is dropped, not pinned to the row it sat beside: inventing the citation
        # would be the same claim through another door.
        if not citations and (question or answer):
            continue
        # Our own answer is the row's excerpt, which only its Publisher's Terms Class can clear for a reader. A card it does not
        # clear is dropped, not served (a deliberate divergence from the reference, which served it).
        if not answer and not may_serve_text(row.terms_class, row.analysis_text_mode):
            continue
        published = row.published_at
        cards.append({
            "question": question or f"What did {row.publisher_name} report on {published.day} {SHORT_MONTHS[published.month - 1]}?",
            "answer": trim_answer(answer or row.excerpt, length),
            "citations": citations or [row.evidence_id],
            # Whether the model wrote this question, so a deck with a gap differs from a deck the provider never answered.
            "modelWritten": bool(question),
        })
    return cards


def generate_search_deck(
    session: Session, provider: SynthesisProvider, owner_id: uuid.UUID, query: str, query_vector: str | None, count: int, answer_length: str,
    max_distance: float,
) -> list[str]:
    """The ids of the cards made, in order. Raises EmptyDeckError when the provider answered nothing usable."""
    hits, _ = hybrid_search_article_ids(session, query, SearchFilters(1, count, "relevance", "desc", None, None, None, None), query_vector, max_distance)
    rows = (
        session.execute(
            select(Article, Publisher).join(Publisher, Publisher.id == Article.publisherId).where(Article.id.in_([uuid.UUID(article_id) for article_id, _ in hits]))
        ).all()
        if hits
        else []
    )
    by_id = {str(article.id): (article, publisher) for article, publisher in rows}
    articles = [by_id[article_id] for article_id, _ in hits if article_id in by_id]
    if not articles:
        return []
    selected = evidence_from_articles(articles, "centroid_rank")
    prompt = "\n".join(f"[{row.evidence_id}] {row.title}: {row.excerpt}" for row in selected) + f"\nAnswer length: {answer_length}"
    content_hash = hashlib.sha256(utf8(prompt) + utf8(f"\0{count}\0{answer_length}")).hexdigest()
    cached = session.execute(text('SELECT "response" FROM "flashcard_generation_cache" WHERE "contentHash" = :hash'), {"hash": content_hash}).first()
    cards = parse_cards(cached.response, selected, answer_length) if cached else []
    # The key does not cover Terms Classes, so a narrowed Publisher can leave a cached response with no card to serve. That
    # asks the provider again, or the search would fail without a call until its evidence changed.
    if not any(card["modelWritten"] for card in cards):
        session.commit()  # no connection is held across a model call
        raw = provider.complete(SynthesisRequest(
            task="flashcard_cards", json=True, max_tokens=count * 100,
            system="Write concise study flashcards. Every card must cite one or more evidence ids.", prompt=prompt,
        ))
        cards = parse_cards(raw, selected, answer_length)
        # One row the model skipped is a card with our own question, but a provider that wrote no question at all (a rate limit
        # answering `{}`) has not produced a deck, and every card would be filler.
        if not any(card["modelWritten"] for card in cards):
            raise EmptyDeckError()
        # Cached only once it has proven usable, or a rate limit's empty answer would replay the failure forever.
        session.execute(
            text('''INSERT INTO "flashcard_generation_cache" ("contentHash", "response", "createdAt")
                    VALUES (:hash, :response, date_trunc('milliseconds', now()))
                    ON CONFLICT ("contentHash") DO UPDATE SET "response" = EXCLUDED."response"'''),
            {"hash": content_hash, "response": without_lone_surrogates(raw)},
        )
    evidence_set = freeze_evidence_with(session, None, selected)
    article_of = {row.evidence_id: row.article_id for row in selected}
    ids = []
    for card in cards[:count]:
        card_id = session.execute(text("""
            INSERT INTO "flashcards" ("ownerId", "generationRunId", "claimId", "evidenceSetId", "question", "answer", "dueAt", "createdAt")
            VALUES (:owner, NULL, NULL, :evidence_set, :question, :answer, :due, date_trunc('milliseconds', now())) RETURNING "id"
        """), {
            "owner": owner_id, "evidence_set": evidence_set.id, "question": without_lone_surrogates(card["question"]),
            "answer": without_lone_surrogates(card["answer"]), "due": now_ms(),
        }).scalar_one()
        session.execute(
            text('INSERT INTO "flashcard_citations" ("flashcardId", "evidenceId", "articleId") VALUES (:card, :evidence, :article)'),
            [{"card": card_id, "evidence": evidence_id, "article": uuid.UUID(article_of[evidence_id])} for evidence_id in card["citations"]],
        )
        ids.append(card_id)
    session.commit()
    return ids
