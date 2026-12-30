"""Port of `backend/src/synthesis/MockSynthesisProvider.ts`. ADR-0003 requires a deterministic Mock so the whole suite runs with
no API key. It answers in the shape the caller asked for, by task, reading its only input (the prompt) back.

JavaScript differences kept: `/m` anchors and `.` know four line terminators (Python's know one), `\\d` and `\\b` are ASCII,
`/i` folds ASCII only, and `slice` counts UTF-16 units. Answers are built with the house `dumps` (`JSON.stringify`).
"""

import re

from tessera.clustering.config import SHORT_HEADLINE_WORDS, STORY_NAME_MAX_LENGTH
from tessera.lib.encoding import dumps, utf16_prefix
from tessera.synthesis.base import SynthesisRequest

_EOL = "\n\r  "
_LINE_START = rf"(?:^|(?<=[{_EOL}]))"
_BULLET = re.compile(rf"{_LINE_START}- ([^{_EOL}]+)")
_NUMBERED = re.compile(rf"{_LINE_START}([0-9]+)\. ")
_CARD_ID = re.compile(r"\[(A[0-9]+)\]")
_ANY_ID = re.compile(r"\[([a-z0-9-]{1,64})\]", re.ASCII | re.IGNORECASE)
_LENS = re.compile(r"\b(student_context|investor_implication)\b", re.ASCII)


class MockSynthesisProvider:
    def complete(self, request: SynthesisRequest) -> str:
        prompt, task = request.prompt, request.task
        # The `[mock]` prefix says out loud that no model chose the name.
        if task == "story_name":
            match = _BULLET.search(prompt)
            headline = match.group(1) if match else "unnamed cluster"
            title = f"[mock] {headline}"
            # Not Grave, or no test Story could be shown where Grave ones are kept out.
            return dumps({"title": utf16_prefix(title, STORY_NAME_MAX_LENGTH), "category": "world",
                          "shortHeadline": " ".join(title.split()[:SHORT_HEADLINE_WORDS[-1]]), "grave": False})
        if task == "thread_pick":
            # A connection the Mock made up would look like a finding.
            return dumps({"relations": {m.group(1): "unrelated" for m in _NUMBERED.finditer(prompt)}})
        if task == "flashcard_questions":
            numbers = [int(m.group(1)) for m in _NUMBERED.finditer(prompt)]
            return dumps({"questions": [{"number": n, "question": f"[mock] what does claim {n} state?"} for n in numbers]})
        if task == "flashcard_cards":
            ids = [m.group(1) for m in _CARD_ID.finditer(prompt)]
            # No evidence id in the question or answer: both are reader-facing, and the chip labels a citation by publisher and date.
            return dumps({"cards": [
                {"question": "[mock] recall the reporting", "answer": "[mock] facts from the selected reporting", "citations": [i]} for i in ids
            ]})
        if task == "market_read":
            ids = [m.group(1) for m in _CARD_ID.finditer(prompt)]
            return dumps({
                "read": "[mock market read] The reporting and supplied indicators are presented together without a causal conclusion.",
                "citations": list(dict.fromkeys(ids)),
            })
        if not request.json:
            return f"[mock synthesis] {utf16_prefix(prompt, 120)}"
        # Echoing the evidence ids found in the prompt keeps the Mock honest about ADR-0002: a claim carries citations or it is not a claim.
        ids = [m.group(1) for m in _ANY_ID.finditer(prompt)]
        lens_match = _LENS.search(prompt)
        lens = lens_match.group(1) if lens_match else None
        return dumps({"claims": [
            {"text": "[mock synthesis] deterministic claim over the frozen evidence set.", "claim_type": "consensus", "citations": ids[:2]},
            *([{"text": f"[mock synthesis] deterministic {lens} claim.", "claim_type": lens, "citations": [ids[0]]}] if lens and ids else []),
        ]})
