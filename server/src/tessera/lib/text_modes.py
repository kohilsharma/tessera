"""CONTEXT.md "Analysis Text Mode" and "Terms Class": the ladder, and what each Publisher's Terms Class lets Tessera serve.

The ladder's order and every serving right are decided here, so a new kind of text lands in one place (ADR-0024, ADR-0027,
ADR-0032); code that only names one rung, such as a `metadata_only` check, says so where it runs. The rules are the reference's (`backend/src/entities/Article.ts`, `mayServeText`).
"""

# Weakest first. `manual_fixture` (the Curated Corpus) is a mode but sits outside the ladder.
ANALYSIS_TEXT_MODES = ("metadata_only", "feed_excerpt", "api_content", "licensed_full_text", "manual_fixture")
TERMS_CLASSES = ("open_metadata", "syndicated_excerpt", "internal_only", "licensed")

# Two questions about one ladder, which answer `manual_fixture` differently on purpose: enrichment never moves an Article to
# or from it (ADR-0024), while an EvidenceSet counts it as full text (ADR-0027).
_ENRICHMENT_RANK = {"metadata_only": 0, "feed_excerpt": 1, "api_content": 2, "licensed_full_text": 3}
_EVIDENCE_RANK = {**_ENRICHMENT_RANK, "manual_fixture": 3}

# A Story forms only from Articles on the ladder that carry text, so the Curated Corpus stays closed (ADR-0026).
CLUSTERABLE_TEXT_MODES = ["feed_excerpt", "api_content", "licensed_full_text"]


def is_stronger_text_mode(candidate: str, held: str) -> bool:
    """Whether Enrichment may raise `held` to `candidate`: modes only move up, and never to or from `manual_fixture`."""
    return candidate in _ENRICHMENT_RANK and held in _ENRICHMENT_RANK and _ENRICHMENT_RANK[candidate] > _ENRICHMENT_RANK[held]


def weakest_analysis_text_mode(modes: list[str]) -> str | None:
    """ADR-0027: an EvidenceSet's rung is its weakest member's; the ladder's own order breaks a tie."""
    return min(modes, key=lambda m: (_EVIDENCE_RANK[m], ANALYSIS_TEXT_MODES.index(m)), default=None)


def carries_full_permitted_text(mode: str) -> bool:
    """`carriesFullPermittedText`: the whole permitted report, not an excerpt, so an omission may be claimed."""
    return _EVIDENCE_RANK[mode] >= _EVIDENCE_RANK["licensed_full_text"]


def may_serve_text(terms_class: str, mode: str) -> bool:
    """`licensed` clears every rung, `syndicated_excerpt` the feed excerpt alone, the rest nothing. Every reader that emits
    stored text asks this first."""
    return terms_class == "licensed" or (terms_class == "syndicated_excerpt" and mode == "feed_excerpt")


# Extraction raises `feed_excerpt` to `api_content`. Storing the body is cleared for every class (ADR-0032), but raising the
# rung must not cost an Article a serving right it has: `syndicated_excerpt` clears the excerpt and nothing stronger, so it is out.
EXTRACTABLE_TERMS_CLASSES = [
    c for c in TERMS_CLASSES if not may_serve_text(c, "feed_excerpt") or may_serve_text(c, "api_content")
]
