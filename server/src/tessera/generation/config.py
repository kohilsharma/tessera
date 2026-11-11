"""Port of `backend/src/generation/config.ts`: the Lens rules and the evidence bounds. The synthesis constants (claim floor,
repair attempts, prompt version, token and time budgets) arrive with the writer, S01-20."""

GENERATION_LENSES = ("student_context", "investor_implication")


def lens_for_role(role: str) -> str | None:
    """ADR-0027: a reader's Lens is their role's. An Admin has none and must name one."""
    return {"student": "student_context", "investor": "investor_implication"}.get(role)


# v3 section 16.2's evidence bounds (`backend/src/generation/config.ts`). Fixed constants, not env knobs.
MAX_EVIDENCE_ARTICLES = 10
MAX_ARTICLES_PER_PUBLISHER = 2
NEAR_DUPLICATE_SIMILARITY = 0.97  # ADR-0027's wire-copy floor
MIN_DISTINCT_PUBLISHERS = 2
EXCERPT_CHARS = 1500  # UTF-16 code units, as JavaScript counts them
