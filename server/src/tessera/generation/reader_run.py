"""Port of `backend/src/generation/readerRun.ts`: the rule every door into a past analysis applies, in one place.

A Lens is the reader's role (ADR-0027), so serving a reader claims written under the other Lens would let them read as somebody
else. An Admin has no Lens of their own and owns no artefacts (ADR-0004), so they reach none of these doors. A failed run is
refused too: it has no claims. Saving into a Brief is the second door, flashcards the third.
"""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from tessera.db.models import GenerationRun
from tessera.generation.config import lens_for_role
from tessera.lib.errors import ApiError
from tessera.lib.list_query import is_uuid


def load_reader_run(session: Session, generation_run_id: Any, role: str) -> GenerationRun:
    """The completed run under the reader's own Lens; raises the reference's 422 otherwise."""
    if not isinstance(generation_run_id, str) or not is_uuid(generation_run_id):
        raise ApiError(422, "generationRunId must be a valid analysis id")
    run = session.get(GenerationRun, uuid.UUID(generation_run_id))
    if run is None:
        raise ApiError(422, "generationRunId must reference an existing analysis")
    if run.status != "completed":
        raise ApiError(422, "Only a completed analysis can be used")
    if run.lens != lens_for_role(role):
        raise ApiError(422, "This analysis was written for a different Lens than your own")
    return run
