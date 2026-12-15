"""`tessera re-embed` (PV-05, ADR-0040): move every stored Article vector onto the configured embedding model, in place.

An Article's vector is overwritten together with its `embeddingModel` in one UPDATE, never set to NULL first: a NULL vector makes the
clustering pass void a pending proposal (`void_proposals_awaiting_re_embedding`), which would change Story membership. Each batch
commits on its own, so a stopped run resumes by skipping what is already on the target model. Story centroids are recomputed last, once,
from the accepted members. Thresholds stay as they are; recalibrating them for a new model is its own step (PV-22).
"""

import argparse
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from tessera.clustering.run import recompute_story_centroids
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import REFERENCE_DATABASE, Refused, refuse_reference_database
from tessera.embeddings import EmbeddingProvider, MockEmbeddingProvider, create_embedding_provider, embedding_model_id, embedding_text, to_vector_literal
from tessera.settings import Settings

DEFAULT_BATCH = 32
_OFF_TARGET = 'FROM "articles" WHERE "embedding" IS NOT NULL AND "embeddingModel" IS DISTINCT FROM :model'


def counts_by_model(engine: Engine) -> dict[str, int]:
    """Stored Article vectors per recording model; `unrecorded` is a vector whose model column is NULL (written outside the app)."""
    with engine.connect() as conn:
        rows = conn.execute(text('SELECT COALESCE("embeddingModel", \'unrecorded\') AS model, count(*) AS n FROM "articles" '
                                 'WHERE "embedding" IS NOT NULL GROUP BY 1 ORDER BY 1')).all()
    return {row.model: row.n for row in rows}


def _off_target_ids(engine: Engine, model: str) -> list:
    with engine.connect() as conn:
        return list(conn.execute(text(f'SELECT "id" {_OFF_TARGET} ORDER BY "id"'), {"model": model}).scalars())


def reembed_articles(engine: Engine, embedder: EmbeddingProvider, batch_size: int = DEFAULT_BATCH) -> int:
    """Returns how many Articles moved. A provider error propagates after the batches before it have committed."""
    model, done = embedding_model_id(embedder), 0
    ids = _off_target_ids(engine, model)
    for start in range(0, len(ids), batch_size):
        with engine.connect() as conn:
            rows = conn.execute(text(f'SELECT "id", "title", "analysisText" {_OFF_TARGET} AND "id" = ANY(CAST(:ids AS uuid[]))'),
                                {"ids": ids[start:start + batch_size], "model": model}).all()
        if not rows:
            continue
        vectors = embedder.embed_batch([embedding_text(row.title, row.analysisText) for row in rows], "passage")
        with engine.begin() as conn:
            for row, vector in zip(rows, vectors, strict=True):
                # Skip a vector cleared by enrichment or re-embedded by clustering meanwhile: its text changed; leave it to clustering.
                done += conn.execute(
                    text('UPDATE "articles" SET "embedding" = CAST(:vector AS vector), "embeddingModel" = :model '
                         'WHERE "id" = :id AND "embedding" IS NOT NULL AND "embeddingModel" IS DISTINCT FROM :model'),
                    {"vector": to_vector_literal(vector), "model": model, "id": row.id},
                ).rowcount
    return done


def _print_counts(engine: Engine, label: str) -> None:
    print(label)
    for model, n in counts_by_model(engine).items():
        print(f"  {model}: {n}")


def run_command(args: argparse.Namespace, settings: Settings | None = None) -> int:
    try:
        settings = settings or Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
        if url.database == REFERENCE_DATABASE:  # overwrites every vector: no override, not even TESSERA_ALLOW_REFERENCE
            raise Refused(f"refusing to touch the database named '{REFERENCE_DATABASE}': re-embed a restored clone")
        if args.batch < 1:
            raise Refused("--batch must be at least 1.")
        embedder = create_embedding_provider(settings)
        if isinstance(embedder, MockEmbeddingProvider) and not args.allow_mock:
            raise Refused("The embedding provider resolves to the Mock; set EMBEDDING_PROVIDER and EMBEDDING_MODEL (--allow-mock is for tests).")
    except (Refused, ValueError) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    model = embedding_model_id(embedder)
    engine = create_engine(url)
    try:
        _print_counts(engine, "Article vectors by model:")
        pending = len(_off_target_ids(engine, model))
        if not args.apply:
            print(f"{pending} would be re-embedded to {model} (rerun with --apply)")
            return 0
        try:
            moved = reembed_articles(engine, embedder, args.batch)
            recompute_story_centroids(engine)
        except Exception as error:  # noqa: BLE001  committed batches stay; say so, then a rerun resumes
            print(f"stopped: {error}. Batches already committed stay; rerun to resume.", file=sys.stderr)
            return 1
        print(f"re-embedded {moved} to {model}; Story centroids recomputed")
        _print_counts(engine, "Article vectors by model now:")
    finally:
        engine.dispose()
    return 0
