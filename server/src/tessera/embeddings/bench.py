"""`tessera embedding-bench` (PV-04, #197; ADR-0045): which embedding model finds the Articles a reader should see together, measured on
a clone of Tessera's own data, and whether two hosts serving one set of weights produce the same vectors.

Ground truth is accepted Story membership: a case is an Article that shares an accepted Story with at least one other Article that has a
stored vector, and its relevant set is those others. Each candidate re-embeds the corpus (every Article with a stored vector) with the text
clustering embeds, into `bench_vectors` on the clone, and the nearest-neighbour search runs in pgvector. `bench_vectors` is scratch: the
command creates it, Alembic does not know it, and the reference database is refused before anything is created.

The case file leaves room for spec 02's hand-written query cases (`kind: "query"`); `run` skips kinds it does not know and counts them.
"""

import json
import math
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx
from sqlalchemy import Engine, create_engine, text

from tessera.db.engine import database_url
from tessera.db.guards import REFERENCE_DATABASE, Refused, refuse_reference_database
from tessera.embeddings import (
    EMBEDDING_MAX_CHARS,
    INPUT_STYLES,
    EmbeddingProvider,
    MockEmbeddingProvider,
    OpenAIEmbeddingProvider,
    WrongDimensions,
    embedding_text,
    to_vector_literal,
)
from tessera.lib.story_membership import accepted_membership_sql

CASES_VERSION = 1
CURRENT = "current"  # the stored vectors, kept in `bench_vectors` under this name so one metric path scores them
CURRENT_LABEL = "current model (formed these Stories, so biased upward)"
BATCH = 4  # Workers AI counts padded batch context against a 60,000-token limit; 4 x 8,192 stays under it
MAX_CHARS = EMBEDDING_MAX_CHARS  # the cut `embedding_text` makes, reported as such
DEFAULT_MAX_TOKENS = 7_000_000  # under Workers AI's free daily allocation at 1,075 neurons per million tokens
RECALL_K, MRR_K = 5, 10
PARITY_FLOOR = 0.99
NAME = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class Candidate:
    name: str
    api_base: str
    model: str
    input_style: str
    api_key_env: str

    @property
    def is_mock(self) -> bool:
        return self.api_base == "mock"


def load_candidates(path: str) -> list[Candidate]:
    """A JSON list of `{name, api_base, model, input_style, api_key_env}`. `api_key_env` names an environment variable; a key is never read from the file."""
    with open(path, encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, list) or not raw:
        raise Refused(f"{path}: expected a non-empty JSON list of candidates")
    out: list[Candidate] = []
    for entry in raw:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not NAME.match(name):
            raise Refused(f"{path}: every candidate needs a name of letters, digits, '.', '_' or '-'; got {name!r}")
        if name == CURRENT or any(c.name == name for c in out):
            raise Refused(f"{path}: candidate name {name!r} is reserved or repeated")
        api_base = str(entry.get("api_base", "")).strip()
        if api_base == "mock":
            out.append(Candidate(name, "mock", "mock", "plain", ""))
            continue
        fields = {k: str(entry.get(k, "")).strip() for k in ("model", "input_style", "api_key_env")}
        missing = [k for k, v in {"api_base": api_base, **fields}.items() if not v]
        if missing:
            raise Refused(f"{path}: candidate {name!r} is missing {', '.join(missing)}")
        if fields["input_style"] not in INPUT_STYLES:
            raise Refused(f"{path}: candidate {name!r} input_style must be one of {', '.join(INPUT_STYLES)}; got {fields['input_style']!r}")
        out.append(Candidate(name, api_base, fields["model"], fields["input_style"], fields["api_key_env"]))
    return out


def build_provider(candidate: Candidate, environ: Mapping[str, str], client: httpx.Client | None = None) -> EmbeddingProvider:
    """The Mock only when the file says `"api_base": "mock"` (ADR-0033); a missing key is a refusal, never a fallback."""
    if candidate.is_mock:
        return MockEmbeddingProvider()
    key = environ.get(candidate.api_key_env, "").strip()
    if not key:
        raise Refused(f"candidate {candidate.name!r}: the environment variable {candidate.api_key_env} is not set")
    return OpenAIEmbeddingProvider(key, candidate.model, candidate.api_base, candidate.input_style, client=client, exact_dimensions=True)


def ensure_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS bench_vectors (candidate text NOT NULL, article_id uuid NOT NULL, "
            "embedding vector(1024) NOT NULL, PRIMARY KEY (candidate, article_id))"
        ))
        # the table has no FK: drop vectors of Articles pruned or unembedded since the last run, so they never rank or count
        conn.execute(text(
            "DELETE FROM bench_vectors b WHERE NOT EXISTS (SELECT 1 FROM articles a WHERE a.id = b.article_id AND a.embedding IS NOT NULL)"
        ))


# --- cases ---------------------------------------------------------------------------------------------------------------

def build_cases(engine: Engine) -> dict:
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))  # `cases` only reads, so it cannot write even if the reference guard were overridden
        rows = conn.execute(text(
            f'SELECT "storyId", id FROM articles a WHERE {accepted_membership_sql("a")} AND embedding IS NOT NULL ORDER BY "storyId", id'
        )).all()
    by_story: dict[str, list[str]] = {}
    for story, article in rows:
        by_story.setdefault(str(story), []).append(str(article))
    cases = [
        {"id": f"article:{article}", "kind": "article", "article_id": article, "relevant": [other for other in members if other != article]}
        for members in by_story.values() if len(members) >= 2
        for article in members
    ]
    return {"version": CASES_VERSION, "cases": cases}


def read_cases(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict) or doc.get("version") != CASES_VERSION or not isinstance(doc.get("cases"), list):
        raise Refused(f"{path}: not a version {CASES_VERSION} case file")
    return doc


# --- the run -------------------------------------------------------------------------------------------------------------

def pending_texts(engine: Engine, candidate: str) -> list[tuple[str, str]]:
    """The corpus Articles this candidate has no vector for, as clustering embeds them (`embedding_text`, cut to MAX_CHARS)."""
    with engine.connect() as conn:
        rows = conn.execute(text(
            'SELECT a.id, a.title, a."analysisText" FROM articles a WHERE a.embedding IS NOT NULL AND NOT EXISTS '
            '(SELECT 1 FROM bench_vectors b WHERE b.candidate = :c AND b.article_id = a.id) ORDER BY a."publishedAt" DESC, a.id'
        ), {"c": candidate}).all()
    return [(str(r.id), embedding_text(r.title, r.analysisText)) for r in rows]


def estimate_tokens(chars: int) -> int:
    return math.ceil(chars / 4)


def embed_corpus(engine: Engine, candidate: Candidate, provider: EmbeddingProvider, pending: list[tuple[str, str]]) -> str:
    """Returns the last error text of a failed request, or "". A failed batch is retried one Article at a time, so one bad Article
    fails alone; what still fails stores nothing, and a resumed run retries it. A vector of the wrong width raises `WrongDimensions`
    and stops the run: nothing of that model can be compared."""
    last_error = ""

    def embed(batch: list[tuple[str, str]]) -> bool:
        nonlocal last_error
        try:
            vectors = provider.embed_batch([t for _, t in batch], "passage")
        except WrongDimensions:
            raise
        except (RuntimeError, httpx.HTTPError) as error:
            key = getattr(provider, "api_key", "")  # a host may echo the key in an error body, and this text goes into the report
            last_error = f"{type(error).__name__}: {str(error).replace(key, '***') if key else str(error)}"[:200]
            return False
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO bench_vectors (candidate, article_id, embedding) VALUES (:c, CAST(:a AS uuid), CAST(:v AS vector)) ON CONFLICT DO NOTHING"),
                [{"c": candidate.name, "a": article, "v": to_vector_literal(vector)} for (article, _), vector in zip(batch, vectors)],
            )
        return True

    for start in range(0, len(pending), BATCH):
        batch = pending[start:start + BATCH]
        if not embed(batch) and len(batch) > 1:
            for item in batch:
                embed([item])
    return last_error


def load_stored_vectors(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM bench_vectors WHERE candidate = :c"), {"c": CURRENT})
        conn.execute(
            text("INSERT INTO bench_vectors (candidate, article_id, embedding) SELECT CAST(:c AS text), id, embedding FROM articles WHERE embedding IS NOT NULL"),
            {"c": CURRENT},
        )


def evaluate(engine: Engine, candidate: str, cases: list[tuple[str, set[str]]]) -> dict:
    """recall@5 is |relevant in the top 5| / |relevant|, so a Story of more than six Articles cannot score 1.0. MRR@10 is 1 / the rank of
    the first relevant Article in the top 10, else 0. A case whose own Article has no vector for this candidate scores 0 on both."""
    recalls, reciprocal = [], []
    with engine.connect() as conn:
        held = {str(r[0]) for r in conn.execute(text("SELECT article_id FROM bench_vectors WHERE candidate = :c"), {"c": candidate})}
        for article, relevant in cases:
            if article not in held:
                recalls.append(0.0)
                reciprocal.append(0.0)
                continue
            ranked = [str(r[0]) for r in conn.execute(text(
                "SELECT b.article_id FROM bench_vectors b WHERE b.candidate = :c AND b.article_id <> CAST(:a AS uuid) "
                "ORDER BY b.embedding <=> (SELECT embedding FROM bench_vectors WHERE candidate = :c AND article_id = CAST(:a AS uuid)), b.article_id "
                "LIMIT :k"
            ), {"c": candidate, "a": article, "k": MRR_K})]
            recalls.append(len(relevant.intersection(ranked[:RECALL_K])) / len(relevant))
            reciprocal.append(next((1 / (i + 1) for i, found in enumerate(ranked) if found in relevant), 0.0))
    mean = lambda values: round(sum(values) / len(values), 6) if values else None  # noqa: E731
    return {"recallAt5": mean(recalls), "mrrAt10": mean(reciprocal)}


def corpus_stats(engine: Engine) -> tuple[set[str], int]:
    with engine.connect() as conn:
        ids = {str(r.id) for r in conn.execute(text("SELECT id FROM articles WHERE embedding IS NOT NULL"))}
        truncated = conn.execute(text(
            'SELECT count(*) FROM articles WHERE embedding IS NOT NULL AND length(title) + 1 + length(coalesce("analysisText", \'\')) > :m'
        ), {"m": MAX_CHARS}).scalar_one()
    return ids, truncated


def run_bench(engine: Engine, cases_doc: dict, candidates: list[Candidate], max_tokens: int,
              environ: Mapping[str, str] | None = None, client: httpx.Client | None = None) -> dict:
    environ = os.environ if environ is None else environ
    corpus, truncated = corpus_stats(engine)
    skipped: dict[str, int] = {}
    cases: list[tuple[str, set[str]]] = []
    stale = 0
    for case in cases_doc["cases"]:
        kind = case.get("kind") if isinstance(case, dict) else None
        if kind != "article":
            skipped[str(kind)] = skipped.get(str(kind), 0) + 1
            continue
        relevant = set(case.get("relevant") or []) & corpus
        if case.get("article_id") not in corpus or not relevant:
            stale += 1  # a case file from another clone: its Articles are not here
            continue
        cases.append((case["article_id"], relevant))

    providers = {c.name: build_provider(c, environ, client) for c in candidates}
    ensure_table(engine)
    work = {c.name: pending_texts(engine, c.name) for c in candidates}
    estimate = estimate_tokens(sum(len(t) for c in candidates if not c.is_mock for _, t in work[c.name]))
    if estimate > max_tokens:
        raise Refused(f"estimated {estimate:,} tokens (characters / 4) to embed, over --max-tokens {max_tokens:,}; nothing was sent")

    results = [{"name": CURRENT, "label": CURRENT_LABEL, "model": None, "inputStyle": None, "embedded": len(corpus), "failed": 0, "lastError": ""}]
    load_stored_vectors(engine)
    results[0].update(evaluate(engine, CURRENT, cases))
    for candidate in candidates:
        last_error = embed_corpus(engine, candidate, providers[candidate.name], work[candidate.name])
        with engine.connect() as conn:
            embedded = conn.execute(text(
                "SELECT count(*) FROM bench_vectors b JOIN articles a ON a.id = b.article_id WHERE b.candidate = :c AND a.embedding IS NOT NULL"
            ), {"c": candidate.name}).scalar_one()
        results.append({
            "name": candidate.name, "label": candidate.name, "model": candidate.model, "inputStyle": candidate.input_style,
            "embedded": embedded, "failed": len(corpus) - embedded, "lastError": last_error, **evaluate(engine, candidate.name, cases),
        })
    return {
        "version": 1,
        "corpus": {"articles": len(corpus), "maxChars": MAX_CHARS, "truncatedArticles": truncated},
        "cases": {"evaluated": len(cases), "skippedUnknownKinds": skipped, "skippedNotInThisCorpus": stale},
        "tokenEstimate": {"estimated": estimate, "maxTokens": max_tokens, "basis": "characters / 4 over the Articles still to embed, hosted candidates only"},
        "metrics": {"recallAt5": "|relevant in top 5| / |relevant|", "mrrAt10": "1 / rank of the first relevant Article in the top 10, else 0"},
        "candidates": results,
    }


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def render_report(report: dict) -> str:
    corpus, cases = report["corpus"], report["cases"]
    skipped = ", ".join(f"{n} {kind}" for kind, n in cases["skippedUnknownKinds"].items()) or "none"
    lines = [
        "# Embedding bench",
        "",
        f"Corpus: {corpus['articles']} Articles with a stored vector. Cases evaluated: {cases['evaluated']} "
        f"(skipped, unknown kind: {skipped}; skipped, not in this corpus: {cases['skippedNotInThisCorpus']}).",
        f"Each text is `title\\nanalysisText` cut to {corpus['maxChars']} characters; {corpus['truncatedArticles']} Articles were cut.",
        f"Token estimate for this run: {report['tokenEstimate']['estimated']:,} of a {report['tokenEstimate']['maxTokens']:,} cap.",
        "",
        f"recall@5 = {report['metrics']['recallAt5']}. MRR@10 = {report['metrics']['mrrAt10']}.",
        "",
        "| Candidate | Model | Input style | recall@5 | MRR@10 | Embedded | Failed |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in report["candidates"]:
        lines.append(f"| {c['label']} | {c['model'] or ''} | {c['inputStyle'] or ''} | {_num(c['recallAt5'])} | {_num(c['mrrAt10'])} | {c['embedded']} | {c['failed']} |")
    for c in report["candidates"]:
        if c["lastError"]:
            lines += ["", f"{c['name']}: last failed batch: {c['lastError']}"]
    return "\n".join(lines) + "\n"


# --- parity --------------------------------------------------------------------------------------------------------------

def parity(engine: Engine, a: str, b: str) -> dict:
    """Per-Article cosine between two candidates' vectors, rounded to six places (pgvector's float32 sums leave a 1.0 at 0.9999999)."""
    ensure_table(engine)  # a clone that never ran `run` gets the "no vectors" refusal, not a missing-table traceback
    cosine = ("SELECT x.article_id, round((1 - (x.embedding <=> y.embedding))::numeric, 6)::float8 AS cosine FROM bench_vectors x "
              "JOIN bench_vectors y ON y.article_id = x.article_id WHERE x.candidate = :a AND y.candidate = :b")
    with engine.connect() as conn:
        held = {name: conn.execute(text("SELECT count(*) FROM bench_vectors WHERE candidate = :c"), {"c": name}).scalar_one() for name in (a, b)}
        for name, n in held.items():
            if not n:
                raise Refused(f"no vectors for candidate {name!r} in bench_vectors; run `embedding-bench run` with it first")
        n, low, p1, mean = conn.execute(text(
            f"SELECT count(*), min(cosine), percentile_cont(0.01) WITHIN GROUP (ORDER BY cosine), avg(cosine) FROM ({cosine}) t"
        ), {"a": a, "b": b}).one()
        below = [(str(r.article_id), r.cosine) for r in conn.execute(
            text(f"SELECT * FROM ({cosine}) t WHERE cosine < :floor ORDER BY cosine, article_id"), {"a": a, "b": b, "floor": PARITY_FLOOR})]
    return {
        "a": a, "b": b, "compared": n, "onlyInA": held[a] - n, "onlyInB": held[b] - n, "floor": PARITY_FLOOR,
        "min": low, "p1": None if p1 is None else round(p1, 6), "mean": None if mean is None else round(mean, 6),
        "pass": bool(n) and low >= PARITY_FLOOR,  # no shared Articles is a failure, not a pass
        "below": [{"articleId": i, "cosine": c} for i, c in below],
    }


def render_parity(result: dict) -> str:
    lines = [
        f"# Parity: {result['a']} vs {result['b']}",
        "",
        f"**{'PASS' if result['pass'] else 'FAIL'}**: minimum cosine {_num(result['min'])} against a floor of {result['floor']}.",
        f"Compared {result['compared']} Articles ({result['onlyInA']} only in {result['a']}, {result['onlyInB']} only in {result['b']}). "
        f"1st percentile {_num(result['p1'])}, mean {_num(result['mean'])}.",
    ]
    below = result["below"]
    if below:
        lines += ["", f"Articles below {result['floor']} ({len(below)}):", ""]
        lines += [f"- {row['articleId']}  {row['cosine']:.6f}" for row in below]
    return "\n".join(lines) + "\n"


# --- the command ---------------------------------------------------------------------------------------------------------

def _write(out: str, name: str, payload: dict, markdown: str) -> None:
    directory = Path(out)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (directory / f"{name}.md").write_text(markdown, encoding="utf-8")


def run_command(args) -> int:
    """Needs only DATABASE_URL; refuses the reference database before it opens a connection."""
    try:
        url = database_url()
        refuse_reference_database(url)
        if url.database == REFERENCE_DATABASE:  # the bench writes bench_vectors: no override, not even TESSERA_ALLOW_REFERENCE
            raise Refused(f"refusing to touch the database named '{REFERENCE_DATABASE}': run the bench on a restored clone")
        engine = create_engine(url)
        try:
            if args.bench_command == "cases":
                doc = build_cases(engine)
                Path(args.out).parent.mkdir(parents=True, exist_ok=True)
                Path(args.out).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
                print(f"wrote {len(doc['cases'])} cases to {args.out}")
                return 0
            if args.bench_command == "run":
                report = run_bench(engine, read_cases(args.cases), load_candidates(args.candidates), args.max_tokens)
                _write(args.out, "report", report, render_report(report))
                for c in report["candidates"]:
                    print(f"{c['name']}: recall@5 {_num(c['recallAt5'])}, MRR@10 {_num(c['mrrAt10'])}, failed {c['failed']}")
                print(f"wrote {args.out}/report.md and report.json")
                return 0
            result = parity(engine, args.a, args.b)
            _write(args.out, "parity", result, render_parity(result))
            print(f"parity {args.a} vs {args.b}: min {_num(result['min'])}, {'pass' if result['pass'] else 'FAIL'}; wrote {args.out}/parity.md and parity.json")
            return 0 if result["pass"] else 1
        finally:
            engine.dispose()
    except (Refused, RuntimeError, OSError, json.JSONDecodeError) as problem:
        print(f"refused: {problem}" if isinstance(problem, Refused) else f"failed: {problem}", file=sys.stderr)
        return 1
