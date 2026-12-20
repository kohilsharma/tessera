"""Port of `runGeneration` in `backend/src/generation/runGeneration.ts`: the flagship, as one function.

Select evidence deterministically, freeze it, ask a model for claims about it, refuse anything whose citations do not
resolve into what was frozen, and persist the whole attempt either way. Synchronous by decision (ADR-0027): one request does
the work and returns the finished run, so there is no queue, no polling, and no state a reader can catch halfway.

The order matters and the reference's is kept: dedupe in flight, select, check reuse, freeze and commit, call the provider
(holding no connection or transaction across it), validate, then revalidate membership and content in the transaction that
persists the claims.
"""

import json
import threading
import time
import uuid
from concurrent.futures import Future
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from tessera.db.models import AnalysisClaim, ClaimEvidence, GenerationRun
from tessera.generation.config import (
    DEFAULT_SYNTHESIS_MAX_TOKENS,
    DEFAULT_SYNTHESIS_TIMEOUT_MS,
    MAX_REPAIR_ATTEMPTS,
    MIN_DISTINCT_PUBLISHERS,
    NEAR_DUPLICATE_SIMILARITY,
)
from tessera.generation.evidence import (
    SelectedEvidence,
    distinct_publisher_count,
    evidence_content_hash,
    evidence_data_mode,
    freeze_evidence_with,
    frozen_evidence_changed,
    select_evidence,
    truncate_ms,
)
from tessera.generation.prompt import analysis_request, repair_request
from tessera.generation.template import CurrentTemplate, load_current_template
from tessera.generation.validate import ParsedClaim, validate_analysis
from tessera.generation.view import load_generation_view
from tessera.lib.encoding import without_lone_surrogates
from tessera.lib.text_modes import carries_full_permitted_text
from tessera.synthesis.base import SynthesisProvider

CONTENT_CHANGED_MESSAGE = "An Article's text changed, or it left this Story, after its evidence was frozen"


@dataclass(frozen=True)
class GenerationDeps:
    synth: SynthesisProvider
    # The provider origin and model that answered. Both are recorded and both take part in reuse, because model ids are not
    # globally unique.
    provider: str
    model: str
    max_tokens: int | float = DEFAULT_SYNTHESIS_MAX_TOKENS
    timeout_ms: int | float = DEFAULT_SYNTHESIS_TIMEOUT_MS
    near_duplicate_similarity: float = NEAR_DUPLICATE_SIMILARITY


@dataclass(frozen=True)
class GenerationOutcome:
    # no_evidence: a Story with no accepted member carrying analysis text (refused rather than prompted over).
    # insufficient_publishers: v3 section 16.2's minimum, checked after the wire-copy collapse and before anything is frozen.
    # produced: a run this request made (completed or failed). reused: a completed run an earlier request made.
    status: str
    view: dict[str, Any] | None = None
    publisher_count: int | None = None


# ADR-0027's reuse key, whole: the Story, the Lens, the prompt version, the provider origin and model that would answer,
# and the evidence hash. A completed run only: asking again after a failure must reach the provider, or a bad minute would
# cache itself. The provider is in the key because otherwise a clone with no key persists `[mock synthesis]` claims as a
# completed run. Copied from the reference, both NOT EXISTS clauses included: a legacy run with no provenance snapshot is
# never reused, and neither is one holding a core claim type its prompt version no longer surfaces.
REUSABLE_RUN_SQL = text("""
    SELECT r."id" FROM "generation_runs" r
      JOIN "evidence_sets" e ON e."id" = r."evidenceSetId"
      JOIN "prompt_templates" t ON t."version" = r."promptVersion"
     WHERE r."storyId" = CAST(:story_id AS uuid) AND r."lens" = :lens AND r."promptVersion" = :prompt_version
       AND r."provider" = :provider AND r."model" = :model
       AND r."status" = 'completed' AND e."contentHash" = :evidence_hash
       AND NOT EXISTS (
         SELECT 1 FROM "evidence_set_articles" legacy
          WHERE legacy."evidenceSetId" = e."id" AND legacy."titleSnapshot" IS NULL
       )
       AND NOT EXISTS (
         SELECT 1 FROM "analysis_claims" c
          WHERE c."generationRunId" = r."id"
            AND c."claimType" IN ('consensus', 'source_specific', 'contradiction')
            AND NOT (t."params"->'surfacedClaimTypes' ? c."claimType")
       )
     ORDER BY r."completedAt" DESC
     LIMIT 1
""")


def reusable_run_id(session: Session, story_id: str, lens: str, prompt_version: str, provider: str, model: str, evidence_hash: str) -> str | None:
    row = session.execute(REUSABLE_RUN_SQL, {
        "story_id": story_id, "lens": lens, "prompt_version": prompt_version, "provider": provider, "model": model,
        "evidence_hash": evidence_hash,
    }).first()
    return str(row[0]) if row else None


@dataclass
class RunFields:
    storyId: uuid.UUID
    evidenceSetId: Any
    lens: str
    promptVersion: str
    provider: str
    model: str
    triggeredByUserId: Any
    startedAt: datetime
    rawResponse: str | None = None
    validationResult: dict[str, Any] | None = None


def _scrubbed(value: Any) -> Any:
    """Provider text can carry a lone surrogate (a `\\ud800` escape). Postgres refuses it in text and jsonb, so every string
    that reaches a run row is cleaned, as Node's driver does for text (U+FFFD). Node would fail the jsonb column; this does not."""
    if isinstance(value, str):
        return without_lone_surrogates(value)
    if isinstance(value, dict):
        return {key: _scrubbed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrubbed(item) for item in value]
    return value


def insert_run(session: Session, fields: RunFields, *, failure_code: str | None = None, failure_message: str | None = None) -> GenerationRun:
    run = GenerationRun(
        storyId=fields.storyId, evidenceSetId=fields.evidenceSetId, lens=fields.lens, promptVersion=fields.promptVersion,
        provider=fields.provider, model=fields.model, triggeredByUserId=fields.triggeredByUserId, startedAt=fields.startedAt,
        rawResponse=_scrubbed(fields.rawResponse), validationResult=_scrubbed(fields.validationResult),
        completedAt=truncate_ms(datetime.now(UTC)),
        status="failed" if failure_code else "completed", failureCode=failure_code, failureMessage=_scrubbed(failure_message),
    )
    session.add(run)
    session.flush()
    return run


def persist_claims(session: Session, run_id: Any, claims: list[ParsedClaim], frozen: list[SelectedEvidence]) -> None:
    article_by_evidence_id = {row.evidence_id: uuid.UUID(row.article_id) for row in frozen}
    for display_order, claim in enumerate(claims):
        saved = AnalysisClaim(
            generationRunId=run_id, claimType=claim.claim_type, text=without_lone_surrogates(claim.text), displayOrder=display_order,
        )
        session.add(saved)
        session.flush()
        # Validation has already resolved every id into the frozen set, so the lookup cannot miss: the index is that guarantee.
        session.add_all(
            ClaimEvidence(claimId=saved.id, evidenceId=c.evidence_id, articleId=article_by_evidence_id[c.evidence_id], relationship=c.relationship)
            for c in claim.citations
        )
        session.flush()


def _now_ms() -> float:
    return time.time() * 1000


def _accumulate(total: dict[str, Any] | None, latest: dict[str, Any], repair_attempts: int) -> dict[str, Any]:
    if total is None:
        return {**latest, "repairAttempts": repair_attempts}
    return {
        "claimsReturned": total["claimsReturned"] + latest["claimsReturned"],
        "claimsAccepted": total["claimsAccepted"] + latest["claimsAccepted"],
        "claimsRejected": total["claimsRejected"] + latest["claimsRejected"],
        "unknownEvidenceIds": list(dict.fromkeys([*total["unknownEvidenceIds"], *latest["unknownEvidenceIds"]])),
        "repairAttempts": repair_attempts,
        "issues": [*total["issues"], *latest["issues"]],
    }


def _view_of(engine: Engine, run_id: Any) -> dict[str, Any]:
    with Session(engine) as session:
        return load_generation_view(session, session.get(GenerationRun, run_id))


def generate_once(engine: Engine, deps: GenerationDeps, story_id: str, lens: str, triggered_by_user_id: Any, template: CurrentTemplate) -> GenerationOutcome:
    with Session(engine) as session:
        selected = select_evidence(session, story_id, deps.near_duplicate_similarity)
        if not selected:
            return GenerationOutcome("no_evidence")
        publisher_count = distinct_publisher_count(selected)
        if publisher_count < MIN_DISTINCT_PUBLISHERS:
            return GenerationOutcome("insufficient_publishers", publisher_count=publisher_count)
        data_mode = evidence_data_mode(selected)

        # Reuse is checked before anything is written: an EvidenceSet is only frozen for a run that is actually going to happen.
        # shortcut: reuse is all that stands between a reader and an unbounded bill; the 10/minute limit on this route is the
        # ceiling. A per-user budget beside the other operator controls is the upgrade.
        reused = reusable_run_id(session, story_id, lens, template.version, deps.provider, deps.model, evidence_content_hash(selected))
        if reused:
            return GenerationOutcome("reused", view=load_generation_view(session, session.get(GenerationRun, reused)))

        evidence_set = freeze_evidence_with(session, story_id, selected)
        session.commit()  # the freeze is durable before the provider is called, and no transaction is held across the call
        evidence_set_id = evidence_set.id

    started_at = truncate_ms(datetime.now(UTC))
    base = RunFields(
        storyId=uuid.UUID(story_id), evidenceSetId=evidence_set_id, lens=lens,
        # The version that produced this run, whatever is current later: a past analysis stays traceable to its parameters.
        promptVersion=template.version, provider=deps.provider, model=deps.model, triggeredByUserId=triggered_by_user_id,
        startedAt=started_at,
    )

    def save(fields: RunFields, **failure: str) -> Any:
        with Session(engine) as session:
            run = insert_run(session, fields, **failure)
            session.commit()
            return run.id

    # ADR-0027's repair loop: the first ask, then up to two more, each re-prompting with the specific validation error. One
    # deadline across all of them: each call gets an equal share of what remains, reserving time for both required repairs.
    deadline = _now_ms() + deps.timeout_ms
    frozen_evidence = {row.evidence_id: row.publisher_id for row in selected}
    full_permitted_text = carries_full_permitted_text(data_mode)
    raw, refusal = "", None
    # What the run knows so far, carried across attempts: a provider that throws on a repair must not erase the answer that
    # provoked the repair, the only record a claim was ever returned and dropped.
    recorded = base
    accumulated: dict[str, Any] | None = None

    repair_attempts = 0
    while True:
        ask = (
            analysis_request(selected, lens, data_mode, template.params, deps.max_tokens)
            if refusal is None
            else repair_request(selected, lens, data_mode, template.params, raw, refusal, deps.max_tokens)
        )
        attempts_left = 1 + MAX_REPAIR_ATTEMPTS - repair_attempts
        try:
            raw = deps.synth.complete(replace(ask, timeout_ms=max(1, int((deadline - _now_ms()) // attempts_left))))
        except Exception as exc:  # includes the timeout. The message is recorded for an Admin and never returned.
            run_id = save(recorded, failure_code="provider_error", failure_message=str(exc) or type(exc).__name__)
            return GenerationOutcome("produced", view=_view_of(engine, run_id))

        validated = validate_analysis(raw, lens, frozen_evidence, full_permitted_text=full_permitted_text, surfaced_claim_types=template.params["surfacedClaimTypes"])
        accumulated = _accumulate(accumulated, validated.result, repair_attempts)
        with_answer = replace(base, rawResponse=raw, validationResult=accumulated)

        if not validated.ok:
            if repair_attempts < MAX_REPAIR_ATTEMPTS:
                refusal, recorded = validated.failure_message, with_answer
                repair_attempts += 1
                continue
            run_id = save(with_answer, failure_code=validated.failure_code, failure_message=validated.failure_message)
            return GenerationOutcome("produced", view=_view_of(engine, run_id))

        with Session(engine) as session:
            # v3 section 16.5's last check, inside the transaction that would otherwise persist the claims: an Article whose
            # text changed, or which left this Story, while the model was answering makes the analysis a description of
            # something Tessera no longer holds.
            if frozen_evidence_changed(session, story_id, selected):
                run = insert_run(session, with_answer, failure_code="content_changed", failure_message=CONTENT_CHANGED_MESSAGE)
            else:
                run = insert_run(session, with_answer)
                persist_claims(session, run.id, validated.claims, selected)
            session.commit()
            run_id = run.id
        return GenerationOutcome("produced", view=_view_of(engine, run_id))


# shortcut: in-flight requests are coalesced in this process (one uvicorn worker, ADR-0015), which avoids holding a database
# connection across a model call. With more than one API process two identical requests could each pay for a run; a
# distributed request lock (advisory lock or Redis) is the upgrade if the API is ever scaled out.
_in_flight: dict[str, Future[GenerationOutcome]] = {}
_in_flight_lock = threading.Lock()


def run_generation(engine: Engine, deps: GenerationDeps, story_id: str, lens: str, triggered_by_user_id: Any) -> GenerationOutcome:
    # Read once per request and carried through the whole run: an Admin activating a different version mid-flight must not
    # leave one attempt asking under one prompt and its repair under another.
    with Session(engine) as session:
        template = load_current_template(session)
    key = json.dumps([story_id, lens, template.version, deps.provider, deps.model])  # a delimiter join could alias on a "|" in an origin
    with _in_flight_lock:
        pending = _in_flight.get(key)
        mine: Future[GenerationOutcome] | None = None
        if pending is None:
            mine = _in_flight[key] = Future()
    if pending is not None:
        outcome = pending.result()  # a leader that raised raises here too
        # A refusal is the same refusal for both callers, and has no run to call reused.
        return GenerationOutcome("reused", view=outcome.view) if outcome.status == "produced" else outcome
    assert mine is not None
    try:
        outcome = generate_once(engine, deps, story_id, lens, triggered_by_user_id, template)
        mine.set_result(outcome)
        return outcome
    except BaseException as exc:
        mine.set_exception(exc)
        raise
    finally:
        with _in_flight_lock:
            if _in_flight.get(key) is mine:
                del _in_flight[key]
