"""`tessera generation-acceptance` (PV-06, #199; ADR-0045): does a synthesis candidate produce cited analyses Tessera accepts?

It runs a fixed case file (Story and Lens pairs) through `run_generation`, the seam the API calls, with the configured provider, and
reports what the GenerationRuns say. It only observes: generation, validation and prompts are untouched. It writes GenerationRuns,
so it refuses the reference database with no override.
"""

import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Lock

from sqlalchemy import URL, Engine, create_engine, text

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import REFERENCE_DATABASE, Refused, refuse_reference_database
from tessera.generation.config import GENERATION_LENSES
from tessera.generation.run import GenerationDeps, run_generation
from tessera.lib.list_query import js_trim
from tessera.lib.story_membership import accepted_membership_sql
from tessera.settings import Settings
from tessera.synthesis import SynthesisIdentity, SynthesisProvider, SynthesisRequest, create_synthesis_provider, synthesis_provider_identity

CASES_VERSION = 1
REPORT_VERSION = 1
DEFAULT_MAX_CALLS = 20
OUTPUTS_SHOWN = 10
# The failures whose answer parsed as JSON: the model spoke the format, then Tessera's checks refused the content.
PARSED_FAILURES = ("schema_violation", "invalid_citations", "below_claim_floor")


# --- cases ---------------------------------------------------------------------------------------------------------------

def build_cases(engine: Engine, count: int) -> dict:
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        stories = conn.execute(text(
            f'SELECT s.id FROM stories s WHERE (SELECT count(*) FROM articles a WHERE a."storyId" = s.id AND {accepted_membership_sql("a")}) >= 2 '
            'ORDER BY s."lastUpdatedAt" DESC, s.id LIMIT :n'
        ), {"n": count}).scalars().all()
    return {"version": CASES_VERSION, "cases": [{"storyId": str(s), "lens": lens} for s in sorted(stories, key=str) for lens in GENERATION_LENSES]}


def read_cases(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict) or doc.get("version") != CASES_VERSION or not isinstance(doc.get("cases"), list):
        raise Refused(f"{path}: not a version {CASES_VERSION} case file")
    return doc


# --- totals, shared by `run` and `stored` so both say the same thing about the same rows -----------------------------------

def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def totals(rows: list[tuple[str, str | None, float]]) -> dict:
    """`rows` are (status, failureCode, duration ms) of GenerationRuns."""
    codes: dict[str, int] = {}
    for _, code, _ in rows:
        if code:
            codes[code] = codes.get(code, 0) + 1
    completed = sum(1 for status, _, _ in rows if status == "completed")
    valid_json = completed + sum(codes.get(code, 0) for code in PARSED_FAILURES)
    durations = [ms for _, _, ms in rows]
    return {
        "attempted": len(rows), "completed": completed, "failureCodes": dict(sorted(codes.items())),
        "validJson": valid_json, "validJsonRate": _rate(valid_json, len(rows)), "citationPassRate": _rate(completed, valid_json),
        "providerErrors": codes.get("provider_error", 0),
        "meanDurationMs": round(sum(durations) / len(durations), 1) if durations else None, "maxDurationMs": max(durations, default=None),
    }


RUN_ROW_SQL = ('SELECT id, status, "failureCode", round(extract(epoch FROM "completedAt" - "startedAt") * 1000)::float8 AS ms '
               "FROM generation_runs")


# --- the run -------------------------------------------------------------------------------------------------------------

class CallCapReached(BaseException):  # noqa: N818
    """A BaseException on purpose: `generate_once` records any Exception as a provider_error run, and the cap is not the provider's failure."""


@dataclass
class CountedSynthesis:
    """The provider behind a hard cap on calls, also when several threads share it."""

    inner: SynthesisProvider
    max_calls: int
    calls: int = 0
    _lock: Lock = field(default_factory=Lock, repr=False)

    def complete(self, request: SynthesisRequest) -> str:
        with self._lock:
            if self.calls >= self.max_calls:
                raise CallCapReached()
            self.calls += 1
        return self.inner.complete(request)


def _plain(claim: dict) -> dict:
    return {"claimType": claim["claimType"], "text": claim["text"], "citations": list(claim["citations"])}


def run_acceptance(engine: Engine, deps: GenerationDeps, cases_doc: dict, max_calls: int, extra_body: dict | None = None) -> dict:
    """`extra_body` is what the provider added to each request body (SYNTHESIS_THINKING, SYNTHESIS_EXTRA_BODY), recorded to reproduce the run."""
    counted = CountedSynthesis(deps.synth, max_calls)
    counted_deps = replace(deps, synth=counted)  # the identity, so the reuse key, is unchanged
    cases: list[dict] = []
    run_ids: list[str] = []
    views: dict[str, dict] = {}
    stopped = False
    for case in cases_doc["cases"]:
        story_id, lens = str(case["storyId"]), str(case["lens"])
        row = {"storyId": story_id, "lens": lens, "outcome": "not_run", "runId": None, "status": None, "failureCode": None, "durationMs": None}
        cases.append(row)
        # Past the cap a case is still tried: reuse is checked before any call, so a reused run is still counted.
        calls_before = counted.calls
        try:
            outcome = run_generation(engine, counted_deps, story_id, lens, None)
        except CallCapReached:
            # Its EvidenceSet was frozen and no run was written; not_run when the cap allowed this case no call at all.
            row["outcome"] = "stopped_mid_case" if counted.calls > calls_before else "not_run"
            stopped = True
            continue
        row["outcome"] = outcome.status
        if outcome.view is not None:
            run_id = str(outcome.view["id"])
            row["runId"] = run_id
            run_ids.append(run_id)
            views[run_id] = outcome.view

    by_id = {}
    if run_ids:
        with engine.connect() as conn:
            by_id = {str(r.id): r for r in conn.execute(text(f"{RUN_ROW_SQL} WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": run_ids})}
    for row in cases:
        if row["runId"]:
            stored = by_id[row["runId"]]
            row.update(status=stored.status, failureCode=stored.failureCode, durationMs=stored.ms)
    ran = [row for row in cases if row["runId"]]
    outputs = [
        {"storyId": row["storyId"], "lens": row["lens"], "runId": row["runId"], "claims": [_plain(c) for c in views[row["runId"]]["claims"]]}
        for row in ran if row["status"] == "completed"
    ][:OUTPUTS_SHOWN]
    return {
        "version": REPORT_VERSION, "provider": deps.provider, "model": deps.model, "extraBody": extra_body or {},
        "maxCalls": max_calls, "providerCalls": counted.calls,
        "reused": sum(1 for row in cases if row["outcome"] == "reused"), "stopped": stopped, "totals": totals([(r["status"], r["failureCode"], r["durationMs"]) for r in ran]),
        "cases": cases, "outputs": outputs,
    }


def stored_report(engine: Engine, provider: str, model: str) -> dict:
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(text(f"{RUN_ROW_SQL} WHERE provider = :p AND model = :m"), {"p": provider, "m": model}).all()
    return {"version": REPORT_VERSION, "provider": provider, "model": model, "totals": totals([(r.status, r.failureCode, r.ms) for r in rows])}


# --- the report ------------------------------------------------------------------------------------------------------------

def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def render_report(report: dict, title: str = "Generation acceptance") -> str:
    t = report["totals"]
    failures = ", ".join(f"{n} {code}" for code, n in t["failureCodes"].items()) or "none"
    lines = [
        f"# {title}", "",
        f"Provider `{report['provider']}`, model `{report['model']}`.", "",
        f"- Attempted (cases that ended with a run): {t['attempted']}; completed: {t['completed']}; failures: {failures}.",
        f"- Valid JSON (completed + schema_violation + invalid_citations + below_claim_floor, over attempted): {_pct(t['validJsonRate'])}.",
        f"- Citation pass (completed over valid JSON): {_pct(t['citationPassRate'])}.",
        f"- provider_error (includes timeouts): {t['providerErrors']}.",
        f"- Duration per run, ms: mean {t['meanDurationMs']}, max {t['maxDurationMs']}.",
    ]
    if "cases" not in report:
        return "\n".join(lines) + "\n"
    lines.insert(4, f"Extra body `{json.dumps(report.get('extraBody', {}), sort_keys=True)}` merged into every request this run sent (a reused run keeps whatever body made it).")
    lines.insert(5, f"Provider calls: {report['providerCalls']} of a {report['maxCalls']} cap. A reused run costs no call: {report['reused']} cases reused a run, and show that run's duration.")
    if report["stopped"]:
        lines.insert(6, "**Stopped at the call cap.** A not_run case got no call and a stopped_mid_case case was cut off mid-repair; both froze evidence and wrote no run.")
    lines += ["", "| Story | Lens | Outcome | Status | failureCode | ms |", "|---|---|---|---|---|---|"]
    lines += [f"| {c['storyId']} | {c['lens']} | {c['outcome']} | {c['status'] or ''} | {c['failureCode'] or ''} | {'' if c['durationMs'] is None else c['durationMs']} |"
              for c in report["cases"]]
    lines += ["", f"## Rendered outputs (first {OUTPUTS_SHOWN} completed)"]
    for output in report["outputs"]:
        lines += ["", f"### {output['storyId']} / {output['lens']}", ""]
        lines += [f"- [{c['claimType']}] {c['text']} ({', '.join(c['citations'])})" for c in output["claims"]]
    if not report["outputs"]:
        lines += ["", "No completed run."]
    return "\n".join(lines) + "\n"


def write_report(out: str, report: dict, markdown: str) -> None:
    directory = Path(out)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (directory / "report.md").write_text(markdown, encoding="utf-8")


# --- the command, and what `tessera thread-acceptance` shares with it ----------------------------------------------------------

def clone_url(settings: Settings) -> URL:
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    if url.database == REFERENCE_DATABASE:  # a harness is for clones, and `run` writes GenerationRuns: no override, not even TESSERA_ALLOW_REFERENCE
        raise Refused(f"refusing to touch the database named '{REFERENCE_DATABASE}': run the harness on a restored clone")
    return url


def named_synthesis(settings: Settings, max_calls: int) -> tuple[SynthesisProvider, SynthesisIdentity, dict]:
    """The configured provider, who it is, and what it adds to each request body (the Mock sends no body).
    Refuses a Mock that nobody named, and a negative cap."""
    if max_calls < 0:
        raise Refused("--max-calls must be 0 or more")
    identity = synthesis_provider_identity(settings)
    if identity.provider == "mock" and js_trim(settings.synthesis_provider).lower() != "mock":  # ADR-0033: never a silent fallback
        raise Refused("the synthesis provider resolves to the Mock because no key is set; set SYNTHESIS_PROVIDER=mock to mean it")
    synth = create_synthesis_provider(settings)
    return synth, identity, getattr(synth, "extra_body", {})


def run_command(args, settings: Settings | None = None) -> int:
    try:
        settings = settings or Settings()  # type: ignore[call-arg]
        url = clone_url(settings)
        deps = None
        if args.acceptance_command == "run":
            synth, identity, extra_body = named_synthesis(settings, args.max_calls)
            # As the API builds them (routes/generation.py), so a candidate is measured on the path readers use.
            deps = GenerationDeps(synth, identity.provider, identity.model,
                                  settings.synthesis_max_tokens, settings.synthesis_timeout_ms,
                                  settings.evidence_near_duplicate_similarity)
            cases_doc = read_cases(args.cases)
        engine = create_engine(url)
        try:
            if args.acceptance_command == "cases":
                doc = build_cases(engine, args.count)
                Path(args.out).parent.mkdir(parents=True, exist_ok=True)
                Path(args.out).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
                print(f"wrote {len(doc['cases'])} cases to {args.out}")
                return 0
            if args.acceptance_command == "run":
                report = run_acceptance(engine, deps, cases_doc, args.max_calls, extra_body)
                write_report(args.out, report, render_report(report))
                t = report["totals"]
                print(f"{t['attempted']} runs, {t['completed']} completed, {report['providerCalls']} provider calls"
                      + (" (stopped at the cap)" if report["stopped"] else "") + f"; wrote {args.out}/report.md and report.json")
                return 0
            report = stored_report(engine, args.provider, args.model)
            write_report(args.out, report, render_report(report, "Generation acceptance: stored runs"))
            print(f"{report['totals']['attempted']} stored runs for {args.provider} {args.model}; wrote {args.out}/report.md and report.json")
            return 0
        finally:
            engine.dispose()
    except (Refused, ValueError, OSError, json.JSONDecodeError) as problem:
        print(f"refused: {problem}" if isinstance(problem, Refused) else f"failed: {problem}", file=sys.stderr)
        return 1
