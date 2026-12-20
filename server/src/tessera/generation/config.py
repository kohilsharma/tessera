"""Port of `backend/src/generation/config.ts`: the Lens rules, the evidence bounds and the writer's fixed constants.

The token and time budgets are env-tunable in the reference (`SYNTHESIS_MAX_TOKENS`, `SYNTHESIS_TIMEOUT_MS`); here they are
`Settings` fields, and the defaults below are what an unset or invalid value falls back to. The near-duplicate floor is the
`EVIDENCE_NEAR_DUPLICATE_SIMILARITY` setting too, calibrated per embedding model (ADR-0045); its default is below."""

GENERATION_LENSES = ("student_context", "investor_implication")
CORE_CLAIM_TYPES = ("consensus", "source_specific", "contradiction")


def claim_types_for(lens: str) -> list[str]:
    """What a run under one Lens may return: the three core types and that Lens only (ADR-0010)."""
    return [*CORE_CLAIM_TYPES, lens]


def lens_for_role(role: str) -> str | None:
    """ADR-0027: a reader's Lens is their role's. An Admin has none and must name one."""
    return {"student": "student_context", "investor": "investor_implication"}.get(role)


# v3 section 16.2's evidence bounds (`backend/src/generation/config.ts`). Fixed constants, except the near-duplicate floor's default.
MAX_EVIDENCE_ARTICLES = 10
MAX_ARTICLES_PER_PUBLISHER = 2
NEAR_DUPLICATE_SIMILARITY = 0.97  # ADR-0027's wire-copy floor
MIN_DISTINCT_PUBLISHERS = 2
EXCERPT_CHARS = 1500  # UTF-16 code units, as JavaScript counts them

# ADR-0027's floor under partial acceptance: dropping an invalid claim keeps the invariant without throwing away good ones.
MIN_SURVIVING_CLAIMS = 2
# Repair, not escalation (ADR-0027): two more attempts, each re-prompting with the specific validation error.
MAX_REPAIR_ATTEMPTS = 2
# The shipped PromptTemplate's version label; recorded on every run and part of the reuse key. Both stacks seed it in a migration.
PROMPT_VERSION = "2026-09-03"
MAX_REQUESTED_CLAIMS = 8  # the ceiling on a tuned claim count
TUNED_TEXT_MAX_LENGTH = 240  # UTF-16 code units per tuned free-text field
DEFAULT_SYNTHESIS_MAX_TOKENS = 4_000
DEFAULT_SYNTHESIS_TIMEOUT_MS = 180_000  # the whole request's budget for model calls, repairs included
DEFAULT_PROMPT_PARAMS = {
    "tone": "",
    "claimCount": {"min": 3, "max": 6},
    "lensEmphasis": "",
    "surfacedClaimTypes": list(CORE_CLAIM_TYPES),
}
