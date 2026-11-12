"""Port of `backend/src/flashcards/questions.ts`: the one model call a deck makes, and the only part of a card a model writes.

The answer is the claim and the citations are the claim's, both written below the prompt by validation (ADR-0002), so this
call cannot produce an ungrounded card however it answers. Claim text goes out, never evidence excerpts (ADR-0018, ADR-0003).

JavaScript differences kept: `\\s` is the JS whitespace set, `length` counts UTF-16 units, and `Number.isInteger` accepts `1.0`.
"""

import logging
from typing import Any

from tessera.lib.encoding import utf16_len
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN
from tessera.lib.model_json import parse_model_object
from tessera.synthesis import SynthesisProvider, SynthesisRequest

QUESTION_TIMEOUT_MS = 15_000
QUESTION_MAX_LENGTH = 200

# What a card asks when the model does not answer usefully: a duller question in front of the right answer.
FALLBACK_QUESTION = {
    "consensus": "What do these outlets agree on?",
    "source_specific": "What does only one outlet report?",
    "contradiction": "Where does the reporting disagree?",
    "student_context": "What background does this story need?",
    "investor_implication": "What does this reporting imply for a market read?",
}

SYSTEM = (
    "You write revision questions for a study tool. Each question is answered by the statement it is "
    "written for. Answer with a JSON object only."
)


def prompt_for(claims: list[dict[str, Any]]) -> str:
    """Claims are numbered from 1 in order and the answer is keyed by number, so a skipped one costs one fallback."""
    return "\n".join([
        "Each numbered statement below is the answer to a revision question. Write the question.",
        "",
        *(f"{index + 1}. ({claim['claimType']}) {claim['text']}" for index, claim in enumerate(claims)),
        "",
        'Answer with {"questions": [{"number": integer, "question": string}]}, one entry per statement.',
        f"Each question must be answerable by its own statement and nothing else, at most {QUESTION_MAX_LENGTH} characters,",
        "and must not contain the answer.",
    ])


def parse_questions(answer: str) -> dict[int, str]:
    questions: dict[int, str] = {}
    parsed = parse_model_object(answer)
    rows = parsed.get("questions") if parsed else None
    if not isinstance(rows, list):
        return questions
    for row in rows:
        if not isinstance(row, dict):
            continue
        number, question = row.get("number"), row.get("question")
        text = JS_WS_RUN.sub(" ", question).strip(JS_WHITESPACE) if isinstance(question, str) else ""
        whole = isinstance(number, (int, float)) and not isinstance(number, bool) and float(number).is_integer()
        if not whole or text == "" or utf16_len(text) > QUESTION_MAX_LENGTH:
            continue
        questions[int(number)] = text
    return questions


def write_questions(provider: SynthesisProvider, claims: list[dict[str, Any]]) -> list[str]:
    """One question per claim, in order. Never raises and never returns short: an unanswered claim keeps its fallback."""
    fallbacks = [FALLBACK_QUESTION[claim["claimType"]] for claim in claims]
    if not claims:
        return []
    written: dict[int, str] = {}
    try:
        written = parse_questions(provider.complete(SynthesisRequest(
            task="flashcard_questions", system=SYSTEM, prompt=prompt_for(claims), json=True, max_tokens=600, timeout_ms=QUESTION_TIMEOUT_MS,
        )))
    except Exception as err:  # noqa: BLE001  (includes the timeout: a deck of fallbacks beats a refused request)
        logging.getLogger("tessera").warning("[flashcards] questions fall back: %s", err)
    return [written.get(index + 1, fallback) for index, fallback in enumerate(fallbacks)]
