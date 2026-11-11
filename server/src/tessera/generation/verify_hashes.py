"""Read-only audit of stored hashes against this port (S01-14). Run on a restored clone, never on the reference.

Three recomputations, each from stored text only:
- every EvidenceSet's `contentHash` from its frozen rows (the `*Snapshot` columns);
- every frozen row's `articleContentHash` from the Article's current `analysisText`;
- every frozen excerpt from that text, where the content hash proves the text is unchanged.
And, given the TS `selectEvidence` output for the same database, Python selection for the same Stories.

The whole run is one `SET TRANSACTION READ ONLY` transaction, so a bug here cannot write.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.generation.evidence import (
    SelectedEvidence,
    content_hash_of,
    evidence_content_hash,
    excerpt_of,
    select_evidence,
)
from tessera.lib.encoding import iso_ms


@dataclass
class HashReport:
    sets: int = 0
    sets_matched: int = 0
    sets_not_recomputable: int = 0  # a null snapshot column: frozen before snapshots existed
    rows: int = 0
    rows_matched: int = 0
    rows_text_changed: int = 0  # the Article's text or mode moved since the freeze (ADR-0024); expected after enrichment
    rows_not_recomputable: int = 0  # the Article has no text now, or the row has no mode snapshot
    problems: list[str] = field(default_factory=list)  # every mismatch that is not explained


@contextmanager
def _read_only(session: Session) -> Iterator[None]:
    session.execute(text("SET TRANSACTION READ ONLY"))
    try:
        yield
    finally:
        session.rollback()


def verify_hashes(session: Session) -> HashReport:
    report = HashReport()
    with _read_only(session):
        _verify_sets(session, report)
        _verify_rows(session, report)
    return report


def _verify_sets(session: Session, report: HashReport) -> None:
    sets = session.execute(text('SELECT "id", "contentHash" FROM "evidence_sets" ORDER BY "createdAt", "id"')).all()
    for set_id, stored in sets:
        report.sets += 1
        rows = session.execute(text("""
            SELECT "evidenceId", "articleId", "articleContentHash", "titleSnapshot", "urlSnapshot", "publishedAtSnapshot",
                   "analysisTextModeSnapshot", "publisherIdSnapshot", "publisherNameSnapshot", "publisherDomainSnapshot",
                   "sourceRank", "selectionReason", "includedExcerptSnapshot"
              FROM "evidence_set_articles" WHERE "evidenceSetId" = :id ORDER BY "sourceRank", "evidenceId"
        """), {"id": set_id}).all()
        if any(value is None for row in rows for value in row):
            report.sets_not_recomputable += 1
            continue
        selected = [
            SelectedEvidence(
                evidence_id=r[0], article_id=str(r[1]), article_content_hash=r[2], title=r[3], url=r[4], published_at=r[5],
                analysis_text="", analysis_text_mode=r[6], publisher_id=str(r[7]), publisher_name=r[8], publisher_domain=r[9],
                terms_class="", source_rank=r[10], selection_reason=r[11], excerpt=r[12],
            )
            for r in rows
        ]
        if evidence_content_hash(selected) == stored:
            report.sets_matched += 1
        else:
            report.problems.append(f"evidence_set {set_id}: stored {stored}, recomputed {evidence_content_hash(selected)}")


def _verify_rows(session: Session, report: HashReport) -> None:
    rows = session.execute(text("""
        SELECT e."evidenceSetId", e."evidenceId", e."articleContentHash", e."includedExcerptSnapshot",
               e."analysisTextModeSnapshot", a."analysisText", a."analysisTextMode"
          FROM "evidence_set_articles" e JOIN "articles" a ON a."id" = e."articleId"
         ORDER BY e."evidenceSetId", e."sourceRank"
    """)).all()
    for set_id, evidence_id, stored_hash, stored_excerpt, snapshot_mode, current_text, current_mode in rows:
        report.rows += 1
        where = f"evidence_set {set_id} {evidence_id}"
        if current_text is None:
            report.rows_not_recomputable += 1
        elif content_hash_of(current_text) == stored_hash:
            report.rows_matched += 1
            if excerpt_of(current_text) != stored_excerpt:
                report.problems.append(f"{where}: text unchanged but excerpt differs")
        elif snapshot_mode is None:
            report.rows_not_recomputable += 1  # frozen before snapshots existed: drift cannot be told from a port bug
        elif current_mode != snapshot_mode:
            report.rows_text_changed += 1
        else:
            # Same mode, different hash: either the text changed within a rung or the port is wrong. Never silent.
            report.problems.append(f"{where}: articleContentHash differs and the mode did not move ({current_mode})")


def row_json(row: SelectedEvidence) -> dict[str, Any]:
    return {
        "evidenceId": row.evidence_id, "articleId": row.article_id, "articleContentHash": row.article_content_hash,
        "title": row.title, "url": row.url, "publishedAt": iso_ms(row.published_at), "analysisTextMode": row.analysis_text_mode,
        "publisherId": row.publisher_id, "publisherName": row.publisher_name, "publisherDomain": row.publisher_domain,
        "termsClass": row.terms_class, "sourceRank": row.source_rank, "selectionReason": row.selection_reason, "excerpt": row.excerpt,
    }


def selection_json(rows: list[SelectedEvidence]) -> dict[str, Any]:
    return {"rows": [row_json(r) for r in rows], "contentHash": evidence_content_hash(rows)}


def compare_selection(session: Session, ts_selection: dict[str, Any]) -> tuple[int, list[str]]:
    """`ts_selection` maps storyId to `{rows, contentHash}` as `tests/ts/select_evidence_dump.ts` prints it."""
    problems: list[str] = []
    with _read_only(session):
        for story_id, expected in ts_selection.items():
            mine = select_evidence(session, story_id)
            got = selection_json(mine)
            if got != expected:
                problems.append(f"story {story_id}: TS {[r['articleId'][:8] + r['evidenceId'] for r in expected['rows']]} "
                                f"hash {expected['contentHash'][:12]}, Python {[r['articleId'][:8] + r['evidenceId'] for r in got['rows']]} "
                                f"hash {got['contentHash'][:12]}")
    return len(ts_selection), problems
