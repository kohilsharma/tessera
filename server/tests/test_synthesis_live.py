"""The one live synthesis check (ADR-0027, ADR-0033), skipped unless SYNTHESIS_LIVE_SMOKE=1.

It reaches the configured provider, so it needs a paid key and the founder's go-ahead. Everything else about the
generation contract is driven by Mock transcripts and the reference's fixtures; this notices when a real cheap model
stops satisfying it. Credentials are read from server/.env by hand: no other test may read that file.
"""

import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dotenv import dotenv_values

from tessera.generation.config import DEFAULT_PROMPT_PARAMS, DEFAULT_SYNTHESIS_TIMEOUT_MS
from tessera.generation.evidence import SelectedEvidence
from tessera.generation.prompt import analysis_request
from tessera.generation.validate import validate_analysis
from tessera.settings import Settings
from tessera.synthesis import synthesis_extra_body
from tessera.synthesis.openai import OpenAICompatibleSynthesisProvider

pytestmark = pytest.mark.skipif(os.environ.get("SYNTHESIS_LIVE_SMOKE") != "1", reason="set SYNTHESIS_LIVE_SMOKE=1 to reach a provider")


def _row(n: int, publisher: str, domain: str, title: str, day: int, excerpt: str) -> SelectedEvidence:
    return SelectedEvidence(
        evidence_id=f"A{n}", article_id=f"{n}" * 8 + "-1111-4111-8111-" + f"{n}" * 12, article_content_hash=f"live-smoke-a{n}",
        title=title, url=f"https://{domain}/{n}", published_at=datetime(2026, 1, day, tzinfo=UTC), analysis_text=excerpt,
        analysis_text_mode="feed_excerpt", publisher_id=f"{n + 1}" * 8 + "-2222-4222-8222-" + f"{n + 1}" * 12, publisher_name=publisher,
        publisher_domain=domain, terms_class="licensed", source_rank=n, selection_reason="earliest_reporting" if n == 1 else "latest_reporting",
        excerpt=excerpt,
    )


EVIDENCE = [
    _row(1, "Northwind Ledger", "northwind.example", "Pilot line targets 2027 output", 2,
         "The company said its pilot line will reach volume output in 2027, describing the timetable as unchanged. "
         "Two people familiar with the plan said the subsidy application is still pending."),
    _row(2, "Harbour Dispatch", "harbour.example", "Subsidy timing still unresolved", 8,
         "Officials would not say when the subsidy decision will land. The company repeated its 2027 target "
         "for the pilot line and declined to comment on hiring."),
]


def test_real_provider_answers_the_real_prompt_with_claims_that_pass_the_contract():
    env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    names = ("SYNTHESIS_API_BASE", "SYNTHESIS_API_KEY", "SYNTHESIS_MODEL", "SYNTHESIS_ALLOWED_ORIGIN")
    api_base, api_key, model, allowed_origin = ((env.get(k) or "").strip() for k in names)
    if not (api_base and api_key and model and allowed_origin):
        raise RuntimeError(f"SYNTHESIS_LIVE_SMOKE needs {', '.join(names)} in server/.env")
    # The same constructor arguments create_synthesis_provider passes, so the smoke tests the provider as generation builds it.
    extras = Settings(database_url="postgresql://unused", redis_url="redis://unused", _env_file=None,
                      synthesis_thinking=env.get("SYNTHESIS_THINKING") or "", synthesis_extra_body=env.get("SYNTHESIS_EXTRA_BODY") or "")
    provider = OpenAICompatibleSynthesisProvider(api_key, model, api_base, allowed_origin, synthesis_extra_body(extras))
    frozen = {row.evidence_id: row.publisher_id for row in EVIDENCE}
    request = replace(analysis_request(EVIDENCE, "student_context", "feed_excerpt", DEFAULT_PROMPT_PARAMS), timeout_ms=DEFAULT_SYNTHESIS_TIMEOUT_MS)

    validated = validate_analysis(
        provider.complete(request), "student_context", frozen,
        full_permitted_text=False, surfaced_claim_types=DEFAULT_PROMPT_PARAMS["surfacedClaimTypes"],
    )

    # The message is part of the assertion: what a drifting model did wrong is the point of running this.
    assert (validated.failure_message if not validated.ok else "") == ""
    assert len(validated.claims) >= 2
    for claim in validated.claims:
        assert claim.citations
        assert all(c.evidence_id in frozen for c in claim.citations)
