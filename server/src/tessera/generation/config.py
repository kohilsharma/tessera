"""Port of the Lens rules in `backend/src/generation/config.ts` (the evidence bounds arrive with the writer, S01-20)."""

GENERATION_LENSES = ("student_context", "investor_implication")


def lens_for_role(role: str) -> str | None:
    """ADR-0027: a reader's Lens is their role's. An Admin has none and must name one."""
    return {"student": "student_context", "investor": "investor_implication"}.get(role)
