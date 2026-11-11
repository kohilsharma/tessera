"""Port of `backend/src/generation/template.ts`: ADR-0021's Admin tuning surface, and the boundary that keeps it safe (#57).

Two things live here: reading the current PromptTemplate, and deciding whether a proposed one may exist. Every refusal in
`parse_prompt_params` is a parameter that would make validation unsatisfiable, which is the only way "tune responses" could
become "disable the check that makes cheap models safe". `validate.py` does not import this module.
"""

import math
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tessera.db.models import PromptTemplate
from tessera.generation.config import (
    CORE_CLAIM_TYPES,
    DEFAULT_PROMPT_PARAMS,
    MAX_REQUESTED_CLAIMS,
    MIN_SURVIVING_CLAIMS,
    PROMPT_VERSION,
    TUNED_TEXT_MAX_LENGTH,
)
from tessera.generation.evidence import without_citation_brackets
from tessera.lib.encoding import utf16_len
from tessera.lib.list_query import JS_WHITESPACE, JS_WS_RUN

PG_UNIQUE_VIOLATION = "23505"


@dataclass(frozen=True)
class CurrentTemplate:
    version: str
    params: dict[str, Any]


# The shipped template, used when no row is current: the flagship must not be takeable down by a missing configuration row.
SHIPPED = CurrentTemplate(PROMPT_VERSION, DEFAULT_PROMPT_PARAMS)


def load_current_template(session: Session) -> CurrentTemplate:
    current = session.scalar(select(PromptTemplate).where(PromptTemplate.isCurrent.is_(True)).limit(1))
    return CurrentTemplate(current.version, current.params) if current else SHIPPED


# A label, not a paragraph: recorded on every run, shown beside a past analysis and read back out of the reuse key.
_VERSION_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def is_version_label(value: object) -> bool:
    return isinstance(value, str) and _VERSION_LABEL.fullmatch(value) is not None  # fullmatch: `$` would accept "v1\n"


def _prompt_safe_clause(value: str) -> str:
    """One line with brackets neutralised: newlines would let a tuned clause pose as further instructions, and a `[A9]` in it
    would be read back as an evidence id by the Mock."""
    return without_citation_brackets(JS_WS_RUN.sub(" ", value).strip(JS_WHITESPACE))


def _is_integer(value: object) -> bool:
    """`Number.isInteger`: `true` is not a number, `2.0` is an integer."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value) and value.is_integer())


@dataclass(frozen=True)
class ParsedParams:
    ok: bool
    params: dict[str, Any] | None = None
    error: str | None = None


def _refuse(error: str) -> ParsedParams:
    return ParsedParams(False, error=error)


def parse_prompt_params(value: object) -> ParsedParams:
    """The one place a tuned prompt is accepted or refused. The checks run in the reference's order, so the same input
    gets the same message."""
    if not isinstance(value, dict):
        return _refuse("params must be an object")
    tone, lens_emphasis = value.get("tone"), value.get("lensEmphasis")
    claim_count, surfaced = value.get("claimCount"), value.get("surfacedClaimTypes")

    if not isinstance(tone, str) or not isinstance(lens_emphasis, str):
        return _refuse("tone and lensEmphasis must both be strings, and either may be empty")
    if utf16_len(tone) > TUNED_TEXT_MAX_LENGTH or utf16_len(lens_emphasis) > TUNED_TEXT_MAX_LENGTH:
        return _refuse(f"tone and lensEmphasis are limited to {TUNED_TEXT_MAX_LENGTH} characters each")

    if not isinstance(claim_count, dict) or not _is_integer(claim_count.get("min")) or not _is_integer(claim_count.get("max")):
        return _refuse("claimCount must be an object with whole-number min and max")
    low, high = int(claim_count["min"]), int(claim_count["max"])
    # The floor is validation's own: below it every run would fail on the claim floor, whatever the model returned.
    if low < MIN_SURVIVING_CLAIMS:
        return _refuse(
            f"claimCount.min cannot be below {MIN_SURVIVING_CLAIMS}: fewer surviving claims than that is refused below the prompt, so every run would fail"
        )
    if high > MAX_REQUESTED_CLAIMS:
        return _refuse(f"claimCount.max cannot be above {MAX_REQUESTED_CLAIMS}")
    if low > high:
        return _refuse("claimCount.min cannot be above claimCount.max")

    if not isinstance(surfaced, list) or any(not (isinstance(t, str) and t in CORE_CLAIM_TYPES) for t in surfaced):
        return _refuse(f"surfacedClaimTypes must be a list drawn from: {', '.join(CORE_CLAIM_TYPES)}")
    # An analysis needs one surviving consensus claim, so a prompt that never asks for one has no publishable run.
    if "consensus" not in surfaced:
        return _refuse("surfacedClaimTypes must include consensus: an analysis is refused below the prompt without one")

    return ParsedParams(True, params={
        "tone": _prompt_safe_clause(tone),
        "lensEmphasis": _prompt_safe_clause(lens_emphasis),
        "claimCount": {"min": low, "max": high},
        # Deduplicated and in the canonical order, so two spellings of the same tuning produce the same prompt.
        "surfacedClaimTypes": [t for t in CORE_CLAIM_TYPES if t in surfaced],
    })


def create_prompt_template(session: Session, version: str, params: dict[str, Any], created_by_user_id: object) -> PromptTemplate | None:
    """Created, never current: activation is its own decision. None when the label is already used.

    The UNIQUE constraint decides this, not a prior SELECT: losing a race must not create the row that breaks it."""
    template = PromptTemplate(version=version, params=params, createdByUserId=created_by_user_id)
    session.add(template)
    try:
        session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == PG_UNIQUE_VIOLATION:
            session.rollback()
            return None
        raise
    session.refresh(template)  # createdAt and isCurrent come from the database defaults
    return template


def set_prompt_template_current(session: Session, template_id: uuid.UUID) -> PromptTemplate | None:
    """The one mutation on this table: activation. There is deliberately no deactivation; superseding a version means
    activating another. The advisory lock is the reference's own key, so a Node and a Python writer interlock."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('prompt_templates.isCurrent'))"))
    held = session.get(PromptTemplate, template_id)
    if held is None:
        return None
    session.execute(update(PromptTemplate).where(PromptTemplate.isCurrent.is_(True)).values(isCurrent=False))
    session.execute(update(PromptTemplate).where(PromptTemplate.id == held.id).values(isCurrent=True))
    session.refresh(held)
    return held
