"""Port of `backend/src/synthesis/SynthesisProvider.ts`. ADR-0003: services select a model by env config and never hardcode one.

The interface is narrow on purpose, one call, text in and text out: everything that makes synthesis trustworthy (the frozen
EvidenceSet, the validate-and-repair loop, citation validation) is enforced above this seam, in our code (ADR-0002).
"""

from dataclasses import dataclass
from typing import Literal, Protocol

Task = Literal["synthesis", "story_name", "thread_pick", "flashcard_questions", "flashcard_cards", "market_read"]


@dataclass(frozen=True)
class SynthesisRequest:
    prompt: str
    system: str | None = None
    json: bool = False  # ask the endpoint for a JSON object; ADR-0003 does not trust it to conform, validation still runs
    max_tokens: int | None = None
    temperature: float | None = None
    # What is being asked, for the Mock (which answers in the shape the caller expects) and for logs. Absent reads as synthesis.
    task: Task | None = None
    # Total budget for the call including retries, in milliseconds.
    timeout_ms: float | None = None
    # A lost answer is no reason to stop the job's next run until somebody reconciles it (`lib.openai_compatible.post_json_with_retry`).
    repeatable: bool = False


class SynthesisProvider(Protocol):
    def complete(self, request: SynthesisRequest) -> str: ...
