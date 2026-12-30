"""The synthesis, validation, prompt and template ports against the reference (S01-15, #134). No database.

Every expected value comes from running the TS code (`cd backend && NODE_ENV=test npx tsx ../server/tests/ts/generation_fixtures.ts`
writes `fixtures/ts_generation.json`); nothing here is computed by the code under test.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from tessera.generation.evidence import SelectedEvidence
from tessera.generation.prompt import analysis_request, build_analysis_prompt, repair_request
from tessera.generation.template import is_version_label, parse_prompt_params
from tessera.generation.validate import has_prohibited_investor_language, validate_analysis
from tessera.lib.encoding import dumps
from tessera.lib.model_json import parse_model_object
from tessera.synthesis import MockSynthesisProvider, SynthesisRequest

TS = json.loads((Path(__file__).parent / "fixtures" / "ts_generation.json").read_text())


def _doubles(value):
    """JSON.stringify prints Infinity as null; compare numbers as doubles, as JavaScript holds them."""
    if isinstance(value, dict):
        return {k: _doubles(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_doubles(v) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return None if value in (float("inf"), float("-inf")) else float(value)
    return value


@pytest.mark.parametrize("name", TS["models"])
def test_parse_model_object_matches_the_reference(name):
    case = TS["models"][name]
    assert _doubles(parse_model_object(case["raw"])) == _doubles(case["parsed"])


@pytest.mark.parametrize("name", TS["validation"])
def test_validate_analysis_matches_the_reference(name):
    case = TS["validation"][name]
    inp, expected = case["input"], case["expected"]
    got = validate_analysis(
        inp["raw"], inp["lens"], {k: v for k, v in case["frozen"]},
        full_permitted_text=inp["fullPermittedText"], surfaced_claim_types=inp["surfacedClaimTypes"],
    )
    assert got.ok == expected["ok"]
    assert got.result == expected["result"]
    if expected["ok"]:
        assert [
            {"claimType": c.claim_type, "text": c.text, "citations": [{"evidenceId": x.evidence_id, "relationship": x.relationship} for x in c.citations]}
            for c in got.claims
        ] == expected["claims"]
    else:
        assert (got.failure_code, got.failure_message) == (expected["failureCode"], expected["failureMessage"])


def test_every_validation_case_in_the_reference_ran_through_both_outcomes():
    oks = {c["expected"]["ok"] for c in TS["validation"].values()}
    codes = {c["expected"].get("failureCode") for c in TS["validation"].values()}
    assert oks == {True, False}
    assert {"unparseable_output", "schema_violation", "invalid_citations", "below_claim_floor"} <= codes


@pytest.mark.parametrize("fixture", TS["advice"], ids=lambda c: repr(c["text"][:30]))
def test_prohibited_investor_language_matches_the_reference(fixture):
    assert has_prohibited_investor_language(fixture["text"]) == fixture["prohibited"]


@pytest.mark.parametrize("name", TS["params"])
def test_parse_prompt_params_matches_the_reference(name):
    case = TS["params"][name]
    got = parse_prompt_params(json.loads(case["json"]))
    expected = case["result"]
    assert got.ok == expected["ok"]
    if expected["ok"]:
        assert got.params == expected["params"]
        assert dumps(got.params) == dumps(expected["params"])
    else:
        assert got.error == expected["error"]


@pytest.mark.parametrize("fixture", TS["versionLabels"], ids=lambda c: repr(c["version"][:20]))
def test_version_labels_match_the_reference(fixture):
    assert is_version_label(fixture["version"]) == fixture["valid"]


@pytest.mark.parametrize("fixture", TS["nonStringVersions"], ids=lambda c: c["json"])
def test_non_string_versions_are_not_labels(fixture):
    assert is_version_label(json.loads(fixture["json"])) == fixture["valid"]


def _evidence(rows):
    return [
        SelectedEvidence(
            evidence_id=r["evidenceId"], article_id=r["articleId"], article_content_hash=r["articleContentHash"], title=r["title"], url=r["url"],
            published_at=datetime.fromisoformat(r["publishedAt"].replace("Z", "+00:00")), analysis_text="", analysis_text_mode=r["analysisTextMode"],
            publisher_id=r["publisherId"], publisher_name=r["publisherName"], publisher_domain=r["publisherDomain"], terms_class=r["termsClass"],
            source_rank=r["sourceRank"], selection_reason=r["selectionReason"], excerpt=r["excerpt"],
        )
        for r in rows
    ]


def _shape(request: SynthesisRequest) -> dict:
    return {"task": request.task, "system": request.system, "prompt": request.prompt, "json": request.json, "maxTokens": request.max_tokens}


@pytest.mark.parametrize("index", range(len(TS["prompts"])))
def test_prompts_match_the_reference(index):
    case = TS["prompts"][index]
    rows = _evidence(TS["evidenceSets"][case["set"]])
    params = TS["paramSets"][case["params"]]
    assert _shape(analysis_request(rows, case["lens"], case["mode"], params)) == case["request"]
    assert (
        _shape(repair_request(rows, case["lens"], case["mode"], params, 'It said [A1] and "x"\n' + "y" * 1100 + "[A2]", "claim 1 cited no evidence id; no consensus claim survived"))
        == case["repair"]
    )


@pytest.mark.parametrize("index", range(len(TS["repairs"])))
def test_repair_prompts_truncate_and_neutralise_like_the_reference(index):
    case = TS["repairs"][index]
    rows = _evidence(TS["evidenceSets"]["three"])
    got = repair_request(rows, "student_context", "licensed_full_text", TS["paramSets"]["default"], case["rejected"], "claim 1 cited no evidence id")
    assert _shape(got) == case["request"]


def test_build_analysis_prompt_is_what_the_request_carries():
    rows = _evidence(TS["evidenceSets"]["three"])
    params = TS["paramSets"]["default"]
    assert analysis_request(rows, "student_context", "licensed_full_text", params).prompt == build_analysis_prompt(rows, "student_context", "licensed_full_text", params)


def _mock_request(raw: dict) -> SynthesisRequest:
    return SynthesisRequest(prompt=raw["prompt"], json=raw.get("json", False), task=raw.get("task"))


@pytest.mark.parametrize("name", TS["mock"])
def test_mock_matches_the_reference(name):
    case = TS["mock"][name]
    answer = MockSynthesisProvider().complete(_mock_request(case["request"]))
    if name.startswith("story_name"):  # since S05-02 a name comes with a short headline and a Grave answer, which the reference never had
        named = json.loads(answer)
        assert (named.pop("grave"), type(named.pop("shortHeadline"))) == (False, str)
        answer = dumps(named)
    assert answer == case["answer"]


@pytest.mark.parametrize("index", range(len(TS["mockOnPrompts"])))
def test_mock_answers_the_real_prompts_like_the_reference(index):
    case = TS["mockOnPrompts"][index]
    rows = _evidence(TS["evidenceSets"][case["set"]])
    request = analysis_request(rows, case["lens"], case["mode"], TS["paramSets"][case["params"]])
    assert MockSynthesisProvider().complete(request) == case["answer"]
