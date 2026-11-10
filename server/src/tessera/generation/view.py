"""Port of `loadGenerationView` in `backend/src/generation/runGeneration.ts`: one reader for a past analysis.

The join to the run's own frozen rows is the invariant holding a second time, at the last point before a reader sees
anything: a citation that does not resolve into this run's EvidenceSet is not returned, and a claim left with none is
not shown at all (ADR-0010, ADR-0027).
"""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tessera.db.models import AnalysisClaim, ClaimEvidence, EvidenceSet, EvidenceSetArticle, GenerationRun, Publisher
from tessera.lib.public_views import may_serve_text


def load_generation_view(session: Session, run: GenerationRun) -> dict[str, Any]:
    evidence_set = session.get(EvidenceSet, run.evidenceSetId)
    # Ordered by rank, which is the order the evidence ids were assigned in, so A1 comes before A10.
    rows = session.execute(
        select(EvidenceSetArticle, Publisher.termsClass)
        .join(Publisher, Publisher.id == EvidenceSetArticle.publisherIdSnapshot)
        .where(EvidenceSetArticle.evidenceSetId == run.evidenceSetId)
        .order_by(EvidenceSetArticle.sourceRank)
    ).all()
    if evidence_set is None or len(rows) != evidence_set.articleCount:
        raise RuntimeError(f"GenerationRun {run.id} has no frozen provenance snapshot")

    # Citations come back in evidence-rank order, so a set of ten does not read A1, A10, A2.
    cited = session.execute(
        select(AnalysisClaim, ClaimEvidence.evidenceId, ClaimEvidence.relationship)
        .join(ClaimEvidence, ClaimEvidence.claimId == AnalysisClaim.id)
        .join(
            EvidenceSetArticle,
            (EvidenceSetArticle.evidenceSetId == run.evidenceSetId) & (EvidenceSetArticle.evidenceId == ClaimEvidence.evidenceId),
        )
        .where(AnalysisClaim.generationRunId == run.id)
        .order_by(AnalysisClaim.displayOrder, AnalysisClaim.id, EvidenceSetArticle.sourceRank)
    ).all()
    by_claim: dict[uuid.UUID, tuple[AnalysisClaim, list[tuple[str, str | None]]]] = {}
    for claim, evidence_id, relationship in cited:
        by_claim.setdefault(claim.id, (claim, []))[1].append((evidence_id, relationship))

    claims = []
    for claim, citations in by_claim.values():
        ids = [evidence_id for evidence_id, _ in citations]
        sides = None
        if claim.claimType == "contradiction" and all(relationship is not None for _, relationship in citations):
            both = [
                {"relationship": side, "citations": [e for e, r in citations if r == side]}
                for side in ("supports", "contradicts")
            ]
            both = [side for side in both if side["citations"]]
            sides = both if len(both) == 2 else None
        claims.append({"id": claim.id, "claimType": claim.claimType, "text": claim.text, "citations": ids, "citationSides": sides})

    return {
        "id": run.id,
        "storyId": run.storyId,
        "lens": run.lens,
        "promptVersion": run.promptVersion,
        "status": run.status,
        "failureCode": run.failureCode,
        "articleCount": evidence_set.articleCount,
        "distinctPublisherCount": evidence_set.distinctPublisherCount,
        "evidence": [
            {
                "evidenceId": row.evidenceId,
                "articleId": row.articleId,
                "title": row.titleSnapshot,
                "url": row.urlSnapshot,
                "publishedAt": row.publishedAtSnapshot,
                "sourceRank": row.sourceRank,
                "selectionReason": row.selectionReason,
                # Rights are decided at serve time: the snapshot is what the analysis rests on either way.
                "excerpt": row.includedExcerptSnapshot if may_serve_text(terms_class, row.analysisTextModeSnapshot) else None,
                "publisher": {"id": row.publisherIdSnapshot, "name": row.publisherNameSnapshot, "domain": row.publisherDomainSnapshot},
            }
            for row, terms_class in rows
        ],
        "claims": claims,
        "completedAt": run.completedAt,
    }
