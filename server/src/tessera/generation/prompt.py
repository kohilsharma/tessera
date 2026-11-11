"""Port of `backend/src/generation/prompt.ts`. ADR-0027: nothing this prompt says is load-bearing. Everything that makes a
cheap model's answer safe to display is enforced in `validate.py`, below this.

The prompt text is the contract with the Mock too: `MockSynthesisProvider` reads the evidence ids back out of the first
bracketed tokens it finds, so `[A1]` must appear before any other bracket. No bracketed word appears below the evidence.
"""

from dataclasses import replace

from tessera.generation.config import DEFAULT_SYNTHESIS_MAX_TOKENS
from tessera.generation.evidence import EVIDENCE_TEXT_MODE_RANK, SelectedEvidence, utf16_prefix, without_citation_brackets
from tessera.lib.encoding import iso_ms
from tessera.synthesis.base import SynthesisRequest

SYSTEM = (
    "You are an analyst for a news intelligence system. You compare how several publishers reported one "
    "event, and you cite the reporting you used. Answer with a JSON object only."
)

LENS_INSTRUCTION = {
    "student_context": (
        "student_context: the background a newcomer to this story needs in order to follow it — what the "
        "terms mean, why it matters, what came before."
    ),
    "investor_implication": (
        "investor_implication: what this reporting implies for a business or market read, stated as an "
        "implication of the evidence and never as advice to buy, sell or hold."
    ),
}

CLAIM_TYPE_DESCRIPTION = {
    "consensus": "consensus: something the reporting agrees on.",
    "source_specific": "source_specific: something only one publisher reports.",
    "contradiction": "contradiction: a point where the reporting disagrees.",
}

CLAIM_SHAPE = '{"text": string, "claim_type": string, "citations": array of evidence ids}'

CONTRADICTION_SCHEMA = (
    ' For a contradiction, use {"text": string, "claim_type": "contradiction", "sides": '
    '{"supports": array of evidence ids, "contradicts": array of evidence ids}}.'
)
CONTRADICTION_GUIDANCE = [
    "For a contradiction, write text as one factual proposition. Put reporting affirming it in supports and reporting opposing it in contradicts.",
    "Each contradiction side must cite at least one listed evidence id, and the two sides must come from different publishers.",
]

# v3 section 16.6's wording, carried whenever the set's weakest rung is below full text (ADR-0024, ADR-0027).
EXCERPT_WORDING = [
    "The reporting above is an excerpt of each report, not its full text.",
    "So never say that a publisher omitted, ignored or failed to mention something. Where a detail "
    "appears in some of the reporting and not the rest, write it as: not found in the available excerpt, "
    "or present in some of the selected reporting and not the rest, or a coverage difference "
    "within the selected evidence set.",
]


def carries_full_permitted_text(data_mode: str) -> bool:
    """`carriesFullPermittedText` in `backend/src/entities/Article.ts`: the whole permitted report, not an excerpt."""
    return EVIDENCE_TEXT_MODE_RANK[data_mode] >= EVIDENCE_TEXT_MODE_RANK["licensed_full_text"]


def build_analysis_prompt(evidence: list[SelectedEvidence], lens: str, data_mode: str, params: dict) -> str:
    blocks = [
        f"[{row.evidence_id}] {without_citation_brackets(row.publisher_name)} — "
        f'"{without_citation_brackets(row.title)}" '
        f"({iso_ms(row.published_at)[:10]})\n{row.excerpt}"
        for row in evidence
    ]
    surfaced = params["surfacedClaimTypes"]
    contradictions = "contradiction" in surfaced
    claim_types = ", ".join([*surfaced, lens])
    publishers = len({row.publisher_name for row in evidence})
    return "\n".join([
        f"Reporting on one story, from {publishers} publisher(s):",
        "",
        *blocks,
        "",
        'Answer with a JSON object {"claims": [...]}. '
        + (f"For every claim except a contradiction, use {CLAIM_SHAPE}." if contradictions else f"For every claim, use {CLAIM_SHAPE}.")
        + (CONTRADICTION_SCHEMA if contradictions else ""),
        f"claim_type must be one of: {claim_types}.",
        " ".join(CLAIM_TYPE_DESCRIPTION[t] for t in surfaced),
        # Emphasis, not substitution: the Lens itself is derived from the reader's role and is not tunable (ADR-0027).
        LENS_INSTRUCTION[lens] + (f" {params['lensEmphasis']}" if params["lensEmphasis"] else ""),
        "citations must be evidence ids from the reporting above, written without brackets, for example A1.",
        "Every non-contradiction claim must cite at least one evidence id, and may cite only ids listed above."
        if contradictions
        else "Every claim must cite at least one evidence id, and may cite only ids listed above.",
        *(CONTRADICTION_GUIDANCE if contradictions else []),
        "State nothing that the cited reporting does not support.",
        # v3 section 20.5's first control; the check that enforces it is in validate.py, under every Lens.
        "Never advise buying, selling or holding anything, and never give a price target.",
        *([] if carries_full_permitted_text(data_mode) else EXCERPT_WORDING),
        *([f"Write in this tone: {params['tone']}"] if params["tone"] else []),
        f"Return between {params['claimCount']['min']} and {params['claimCount']['max']} claims: "
        f"at least one consensus claim and exactly one {lens} claim.",
    ])


def analysis_request(
    evidence: list[SelectedEvidence], lens: str, data_mode: str, params: dict, max_tokens: int = DEFAULT_SYNTHESIS_MAX_TOKENS
) -> SynthesisRequest:
    return SynthesisRequest(
        task="synthesis", system=SYSTEM, prompt=build_analysis_prompt(evidence, lens, data_mode, params), json=True, max_tokens=max_tokens,
    )


def repair_request(
    evidence: list[SelectedEvidence], lens: str, data_mode: str, params: dict, rejected_answer: str, validation_error: str,
    max_tokens: int = DEFAULT_SYNTHESIS_MAX_TOKENS,
) -> SynthesisRequest:
    """ADR-0027's repair: the whole task restated (the evidence must be present for a citation to resolve) plus the specific
    error and the rejected answer, bracket-neutralised and truncated like the evidence."""
    prompt = "\n".join([
        build_analysis_prompt(evidence, lens, data_mode, params),
        "",
        "Your previous answer was rejected and is not being used. What was wrong with it:",
        validation_error,
        "",
        "The answer that was rejected:",
        without_citation_brackets(utf16_prefix(rejected_answer, 1000)),
        "",
        "Answer again, correcting exactly those problems and keeping to the contract above.",
    ])
    return replace(analysis_request(evidence, lens, data_mode, params, max_tokens), prompt=prompt)
