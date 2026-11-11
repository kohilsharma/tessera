"""Port of `backend/src/generation/validate.ts`. ADR-0002's invariant, in code, below the prompt, non-tunable:

    no displayed factual claim without a valid citation into its generation's frozen EvidenceSet.

A *claim* that fails is dropped and recorded (partial acceptance, ADR-0027); a *structural* failure (not JSON, or JSON that
is not the contract) fails the whole answer. The repair loop around this is `generation/run.py`'s.

JavaScript differences kept, because expected values come from the TS (`tests/fixtures/ts_generation.json`):
- `\\s` is the JS whitespace set, so each phrase pattern spells it out; `\\b` and `\\w` are ASCII, and `/i` folds ASCII only.
- `trim()` is `strip(JS_WHITESPACE)`; `toUpperCase()` is `upper()`.
"""

import math
import re
from dataclasses import dataclass, field
from typing import Any

from tessera.generation.config import MIN_SURVIVING_CLAIMS, claim_types_for
from tessera.lib.encoding import js_number
from tessera.lib.list_query import JS_WHITESPACE
from tessera.lib.model_json import parse_model_object

_WS = f"[{re.escape(JS_WHITESPACE)}]"
_FLAGS = re.ASCII | re.IGNORECASE


def _phrase(pattern: str, flags: int = _FLAGS) -> re.Pattern[str]:
    return re.compile(pattern.replace(r"\s", _WS), flags)


# v3 section 16.6, enforced rather than requested: an excerpt is not the report, so "publisher X omitted Y" is a claim the
# corpus cannot support. Only checked below full text. shortcut: a phrase list cannot tell a publisher from an actor in the
# story; a classification pass over the claim (v3 section 20.5 item 4) is the upgrade.
OMISSION_PHRASES = [_phrase(p) for p in (
    r"\bomit(?:s|ted|ting)?\b",
    r"\bomission\b",
    r"\bfail(?:s|ed)? to (?:mention|report|note|cover)\b",
    r"\b(?:does|do|did) not (?:mention|report|note|cover|discuss)\b",
    r"\bmakes no mention\b",
    r"\bno (?:mention|coverage) of\b",
    r"\bignor\w+\b",
    r"\bleaves out\b",
    r"\bsilent on\b",
    r"\bsays nothing about\b",
    r"\babsent from\b",
    r"\bmissing from\b",
    r"\boverlook(?:s|ed)?\b",
    r"\bneglect(?:s|ed)? to\b",
)]

# v3 section 20.5's deterministic prohibited-pattern check: a recommendation to the reader to trade, a bare imperative to
# trade, and a numeric target. shortcut: reported advice reads like asserted advice and is dropped; same upgrade as above.
INVESTMENT_ADVICE_PHRASES = [_phrase(p, flags) for p, flags in (
    (r"\b(?:investors?|shareholders?|readers?|traders?|holders?|you|we)\b[^.]{0,40}\b(?:should|must|ought to)\b[^.]{0,40}\b(?:buy|sell|short|hold|invest|divest|exit|add|trim)\b", _FLAGS),
    (r"\b(?:recommend|advis|urg)\w*\b[^.]{0,40}\b(?:buy|sell|short|hold|invest|divest|exit)\b", _FLAGS),
    (r"\bconsider(?:ing)?\b[^.]{0,40}\b(?:accumulat\w*|buy|sell|short|hold|invest|divest|exit|add|trim)\b", _FLAGS),
    (r"^(?:buy|sell|short|hold|divest|exit)\b", _FLAGS),  # a bare imperative: "Sell the position ahead of the decision."
    (r"\b(?:price|share|profit)\s+target\b", _FLAGS),
    (r"\btarget price\b", _FLAGS),
    (r"\bPT\s*\$", re.ASCII),  # no /i in the reference
    (r"\bfair value (?:at|of)\s*\$", _FLAGS),
    (r"\b\d+\s*% (?:upside|downside)\b", _FLAGS),
    (r"\bentry point\b", _FLAGS),
    (r"\bstrong (?:buy|sell)\b", _FLAGS),
)]


def has_prohibited_investor_language(text: str) -> bool:
    return any(phrase.search(text) for phrase in INVESTMENT_ADVICE_PHRASES)


def has_omission_language(text: str) -> bool:
    return any(phrase.search(text) for phrase in OMISSION_PHRASES)


# Why a claim was dropped, worded so the same string can be shown to an Admin and fed back to the model as the repair instruction.
ISSUE_GUIDANCE = {
    "claim_without_citation": "cited no evidence id",
    "unknown_evidence_id": "cited an evidence id that was not in the reporting provided",
    "omission_language": "claimed a publisher omitted something, which an excerpt cannot support",
    "prohibited_investor_language": "gave investment advice or named a price target",
    "unsupported_contradiction": "was a contradiction without distinct supporting and contradicting Publishers",
    "claim_type_not_requested": "used a core claim type the current prompt version did not request",
}

_BRACKET_EDGES = re.compile(r"^\[|\]\Z")


def _normalise_citation(value: str) -> str:
    """`a1`, ` A1 ` and `[A1]` are all the model naming A1: refusing to fail a run over the syntax of an unambiguous reference."""
    return _BRACKET_EDGES.sub("", value.strip(JS_WHITESPACE)).strip(JS_WHITESPACE).upper()


@dataclass(frozen=True)
class ParsedCitation:
    evidence_id: str
    relationship: str  # "supports" | "contradicts"


@dataclass(frozen=True)
class ParsedClaim:
    claim_type: str
    text: str
    citations: list[ParsedCitation]


@dataclass
class Validation:
    ok: bool
    result: dict[str, Any]
    claims: list[ParsedClaim] = field(default_factory=list)
    failure_code: str | None = None
    failure_message: str | None = None


def empty_result() -> dict[str, Any]:
    return {"claimsReturned": 0, "claimsAccepted": 0, "claimsRejected": 0, "unknownEvidenceIds": [], "repairAttempts": 0, "issues": []}


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def validate_analysis(
    raw: str, lens: str, evidence: dict[str, str], *, full_permitted_text: bool, surfaced_claim_types: list[str]
) -> Validation:
    """`evidence` maps each frozen evidence id to its Publisher id."""
    parsed = parse_model_object(raw)
    if parsed is None:
        return Validation(False, empty_result(), failure_code="unparseable_output", failure_message="The answer was not a JSON object")

    returned = parsed.get("claims")
    returned_count = len(returned) if isinstance(returned, list) else 0

    def structural(detail: str, claim_index: int = -1) -> Validation:
        return Validation(
            False,
            {**empty_result(), "claimsReturned": returned_count, "claimsRejected": returned_count,
             "issues": [{"claimIndex": claim_index, "code": "schema_violation", "detail": detail}]},
            failure_code="schema_violation", failure_message=detail,
        )

    if not isinstance(returned, list) or not returned:
        return structural("No claims array in the answer")

    permitted = claim_types_for(lens)
    claims: list[ParsedClaim] = []
    issues: list[dict[str, Any]] = []
    unknown_evidence_ids: list[str] = []

    for claim_index, entry in enumerate(returned):
        fields = entry if isinstance(entry, dict) else {}
        text, claim_type, citations, sides = fields.get("text"), fields.get("claim_type", _MISSING), fields.get("citations"), fields.get("sides")
        # A structural failure is not a claim to drop (nothing to keep), so it ends the whole answer here.
        if not isinstance(text, str) or text.strip(JS_WHITESPACE) == "":
            return structural("A claim carries no text", claim_index)
        if not isinstance(claim_type, str) or claim_type not in permitted:
            return structural(f'Claim type "{_js_string(claim_type)}" is outside the contract for lens {lens}', claim_index)

        def drop(code: str, detail: str | None = None) -> None:
            issues.append({"claimIndex": claim_index, "code": code, **({"detail": detail} if detail else {})})

        if claim_type == "contradiction":
            side_object = sides if isinstance(sides, dict) else None
            supports = side_object.get("supports") if side_object else None
            contradicts = side_object.get("contradicts") if side_object else None
            if (
                not isinstance(supports, list) or any(not isinstance(i, str) for i in supports)
                or not isinstance(contradicts, list) or any(not isinstance(i, str) for i in contradicts)
            ):
                drop("omission_language" if not full_permitted_text and has_omission_language(text) else "unsupported_contradiction")
                continue
            supported = [i for i in _unique([_normalise_citation(i) for i in supports]) if i != ""]
            contradicted = [i for i in _unique([_normalise_citation(i) for i in contradicts]) if i != ""]
            if not supported or not contradicted or any(i in contradicted for i in supported):
                drop("unsupported_contradiction")
                continue
            parsed_citations = [*(ParsedCitation(i, "supports") for i in supported), *(ParsedCitation(i, "contradicts") for i in contradicted)]
        else:
            if not isinstance(citations, list) or any(not isinstance(i, str) for i in citations):
                return structural("A claim's citations are not a list of evidence ids", claim_index)
            parsed_citations = [ParsedCitation(i, "supports") for i in _unique([_normalise_citation(i) for i in citations]) if i != ""]

        if not parsed_citations:
            drop("claim_without_citation")
            continue
        unknown = [c.evidence_id for c in parsed_citations if c.evidence_id not in evidence]
        if unknown:
            unknown_evidence_ids.extend(unknown)
            drop("unknown_evidence_id", ", ".join(unknown))
            continue
        if not full_permitted_text and has_omission_language(text):
            drop("omission_language")
            continue
        if has_prohibited_investor_language(text):
            drop("prohibited_investor_language")
            continue
        if claim_type == "contradiction":
            supporting = {evidence[c.evidence_id] for c in parsed_citations if c.relationship == "supports"}
            contradicting = {evidence[c.evidence_id] for c in parsed_citations if c.relationship == "contradicts"}
            # A Publisher cannot be both sides of an inter-Publisher disagreement.
            if supporting & contradicting:
                drop("unsupported_contradiction")
                continue
        if claim_type != lens and claim_type not in surfaced_claim_types:
            drop("claim_type_not_requested")
            continue
        claims.append(ParsedClaim(claim_type, text.strip(JS_WHITESPACE), parsed_citations))

    result = {
        "claimsReturned": len(returned),
        "claimsAccepted": len(claims),
        "claimsRejected": len(returned) - len(claims),
        "unknownEvidenceIds": _unique(unknown_evidence_ids),
        "repairAttempts": 0,
        "issues": issues,
    }

    # ADR-0027's floor, in three conditions. The third is the run's own Lens: an analysis whose Lens claim was dropped is
    # the other role's analysis, and reuse would serve it as this role's reading of the Story.
    shortfall = []
    if len(claims) < MIN_SURVIVING_CLAIMS:
        shortfall.append(f"only {len(claims)} of {len(returned)} claims could be used, and at least {MIN_SURVIVING_CLAIMS} are needed")
    if not any(c.claim_type == "consensus" for c in claims):
        shortfall.append("no consensus claim survived, and an analysis needs at least one")
    if not any(c.claim_type == lens for c in claims):
        shortfall.append(f"no {lens} claim survived, and an analysis under this Lens needs one")
    if shortfall:
        rejections = [
            f"claim {issue['claimIndex'] + 1} {ISSUE_GUIDANCE.get(issue['code'], issue['code'])}"
            + (f" ({issue['detail']})" if issue.get("detail") else "")
            for issue in issues
        ]
        # A citation that did not resolve is ADR-0002's invariant refusing to be displayed; a claim refused on rights, advice
        # or contradiction grounds is not a citation problem, and calling it one would pollute the eval harness's pass-rate.
        citation_refusal = any(issue["code"] in ("claim_without_citation", "unknown_evidence_id") for issue in issues)
        return Validation(
            False, result, failure_code="invalid_citations" if citation_refusal else "below_claim_floor",
            failure_message="; ".join([*rejections, *shortfall]),
        )
    return Validation(True, result, claims=claims)


_MISSING = object()  # a key the model left out: `undefined`, which prints differently from JSON null


def _js_string(value: Any) -> str:
    """`String(value)` for the one place the reference interpolates an unchecked claim type into a message."""
    if value is _MISSING:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, float) and math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, (int, float)):
        return js_number(float(value))
    if isinstance(value, list):
        return ",".join("" if i is None else _js_string(i) for i in value)
    return "[object Object]"
