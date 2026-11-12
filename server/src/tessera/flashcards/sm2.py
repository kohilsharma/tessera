"""Port of `backend/src/flashcards/sm2.ts`: SM-2 (SuperMemo 2, Wozniak 1987), the scheduling ADR-0021 names.

JavaScript difference kept: `Math.round` rounds halves up and Python's `round` rounds them to even, so the third-pass
interval (`interval * ease`) goes through `js_round`. Grades arrive as JSON numbers, so `4.0` is a grade as it is in JS.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from tessera.lib.encoding import js_round

MIN_REVIEW_GRADE = 0
MAX_REVIEW_GRADE = 5
PASSING_GRADE = 3  # below it the card lapsed

INITIAL_EASE_FACTOR = 2.5
MIN_EASE_FACTOR = 1.3  # below about this the interval stops growing and the card is shown forever

FIRST_INTERVAL_DAYS = 1
SECOND_INTERVAL_DAYS = 6


@dataclass(frozen=True)
class ReviewSchedule:
    repetitions: int
    ease_factor: float
    interval_days: int


def is_review_grade(value: Any) -> bool:
    """`Number.isInteger(value) && 0 <= value <= 5` for a JSON value (a JSON `true` is no number)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and float(value).is_integer()
        and MIN_REVIEW_GRADE <= value <= MAX_REVIEW_GRADE
    )


def reschedule(current: ReviewSchedule, grade: int) -> ReviewSchedule:
    """Canonical SM-2. The interval uses the ease the card had when reviewed, then the ease is updated from the grade."""
    miss = MAX_REVIEW_GRADE - grade
    ease_factor = max(MIN_EASE_FACTOR, current.ease_factor + (0.1 - miss * (0.08 + miss * 0.02)))

    if grade < PASSING_GRADE:
        return ReviewSchedule(0, ease_factor, FIRST_INTERVAL_DAYS)

    repetitions = current.repetitions + 1
    if repetitions == 1:
        interval_days = FIRST_INTERVAL_DAYS
    elif repetitions == 2:
        interval_days = SECOND_INTERVAL_DAYS
    else:
        interval_days = max(current.interval_days + 1, js_round(current.interval_days * current.ease_factor))
    return ReviewSchedule(repetitions, ease_factor, interval_days)


def due_after(reviewed_at: datetime, interval_days: int) -> datetime:
    """Whole UTC days from the review, not from the missed due date."""
    return reviewed_at + timedelta(days=interval_days)
