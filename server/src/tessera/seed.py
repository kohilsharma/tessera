"""Curated demo seed (#143). Fixtures are a checked conversion of backend/src/seedData, not a restore."""

import base64
import json
import uuid
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

from redis import Redis
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from tessera.auth.accounts import FIXTURE_EMAILS, import_users, require_clerk
from tessera.auth.clerk import ClerkGateway
from tessera.db.guards import REFERENCE_DATABASE, Refused, refuse_reference_database
from tessera.db.models import Article, IngestionConnector, IntelligenceBrief, Publisher, Story, User
from tessera.embeddings import MockEmbeddingProvider, embedding_model_id, embedding_text, to_vector_literal
from tessera.generation.comparable import invalidate_comparable_stories_cache
from tessera.generation.evidence import truncate_ms
from tessera.graph.resolution import run_entity_resolution
from tessera.ingestion.run_connector import stage_annotations
from tessera.lib.cache import Cache
from tessera.lib.encoding import utf16_len
from tessera.lib.publisher_leaning import leaning_for
from tessera.market.tickers import apply_curated_tickers
from tessera.settings import Settings
from tessera.storage import LocalDiskFileStorageProvider

DATA = json.loads(files("tessera").joinpath("seed_data.json").read_text())
# Public demo credential, bcrypt cost 10 for "tessera-demo". Existing credentials are never reset.
DEMO_DIGEST = "$2b$10$UvCQSc53i2yxcm3a2BPyzOoHzW7G6gaaZNG09CgX2tg.ZAzl0LRSC"
BRIEF_TITLE = "AI Accelerator Supply Chain Watch"


def embed_into(session: Session, pending: list[Article]) -> None:
    if not pending:
        return
    embedder = MockEmbeddingProvider()
    vectors = embedder.embed_batch([embedding_text(a.title, a.analysisText) for a in pending], "passage")
    for article, vector in zip(pending, vectors, strict=True):
        session.execute(text('UPDATE articles SET embedding = CAST(:v AS vector), "embeddingModel" = :m WHERE id = :id'),
                        {"id": article.id, "v": to_vector_literal(vector), "m": embedding_model_id(embedder)})


def seed_all(engine: Engine, clerk: ClerkGateway | None, settings: Settings, *, allow_non_fixture_users: bool = False) -> None:
    """Converge only seed-owned content; imported fixture identities keep their local UUID and existing password.

    Only Mock embeddings are used, even if the application has hosted keys. Import failures stop before the corpus write;
    a rerun resumes through import_users's external-id reconciliation.
    """
    refuse_reference_database(engine.url)
    if engine.url.database == REFERENCE_DATABASE:
        raise Refused("The seed never writes to the reference database, including during cutover.")
    clerk = require_clerk(clerk, settings.clerk_secret_key.strip(), allow_live_keys=False)
    if not settings.clerk_secret_key.strip().startswith("sk_test_"):
        raise Refused("The seed requires a Clerk development key (sk_test_).")
    storage = LocalDiskFileStorageProvider(settings.uploads_dir)
    reference_uploads = Path(__file__).resolve().parents[3] / "backend/uploads"
    if storage.root.resolve().is_relative_to(reference_uploads.resolve()):
        raise Refused("The seed never writes to backend/uploads; use a separate UPLOADS_DIR.")

    with Session(engine) as session:
        if not allow_non_fixture_users and session.scalar(select(User.id).where(User.email.not_in(FIXTURE_EMAILS)).limit(1)):
            raise Refused("The database holds non-fixture users. Pass --allow-non-fixture-users to seed it deliberately.")
        for email, role in FIXTURE_EMAILS.items():
            if session.scalar(select(User.id).where(User.email == email)) is None:
                session.add(User(email=email, role=role, passwordHash=DEMO_DIGEST, createdAt=truncate_ms(datetime.now(UTC))))
        session.commit()
        fixture_ids = set(session.scalars(select(User.id).where(User.email.in_(FIXTURE_EMAILS))))
    report = import_users(engine, clerk, secret_key=settings.clerk_secret_key.strip(), dry_run=False, include_fixtures=True,
                          include_inactive=False, allow_live_keys=False, only_user_ids=fixture_ids)
    with Session(engine) as session:
        if report.stopped or session.scalar(select(User.id).where(User.id.in_(fixture_ids), User.active.is_(True), User.clerkUserId.is_(None)).limit(1)):
            detail = "; ".join(f"{o.email}: {o.action} {o.detail}" for o in report.outcomes)
            raise Refused(f"Fixture identity import is incomplete; resolve it and rerun the seed. {detail}")

    graph_changed = False
    with Session(engine) as session:
        publishers = {}
        for fixture in DATA["publishers"]:
            publisher = session.scalar(select(Publisher).where(Publisher.domain == fixture["domain"]))
            if publisher is None:
                publisher = Publisher(**fixture, createdAt=truncate_ms(datetime.now(UTC)))
                session.add(publisher)
                session.flush()
            elif publisher.termsClass != fixture["termsClass"]:
                publisher.termsClass = fixture["termsClass"]
            publishers[publisher.domain] = publisher
        for publisher in session.scalars(select(Publisher)):
            published = leaning_for(publisher.domain)
            publisher.leaning = published["leaning"] if published else None
            publisher.leaningSource = published["leaningSource"] if published else None

        for fixture in DATA["stories"]:
            story = session.scalar(select(Story).where(Story.slug == fixture["slug"]))
            new_story = story is None
            if new_story:
                times = [datetime.fromisoformat(a["publishedAt"]) for a in fixture["articles"]]
                now = truncate_ms(datetime.now(UTC))
                story = Story(slug=fixture["slug"], title=fixture["title"], summary=fixture["summary"], category=fixture["category"],
                              firstSeenAt=min(times), lastSeenAt=max(times), createdAt=now, lastUpdatedAt=now)
                session.add(story)
                session.flush()
            pending = []
            for seed_article in fixture["articles"]:
                article = session.scalar(select(Article).where(Article.url == seed_article["url"]))
                if new_story:
                    article = Article(storyId=story.id, storyAssignmentStatus="auto_accepted", storyAssignmentScore=1,
                                      publisherId=publishers[seed_article["publisherDomain"]].id, title=seed_article["title"],
                                      url=seed_article["url"], analysisText=seed_article["analysisText"], analysisTextMode="manual_fixture",
                                      publishedAt=datetime.fromisoformat(seed_article["publishedAt"]), createdAt=truncate_ms(datetime.now(UTC)))
                    session.add(article)
                    session.flush()
                    pending.append(article)
                elif article is None:
                    raise Refused(f"Existing fixture Story is missing Article {seed_article['url']}; resolve by hand.")
                elif article.analysisText != seed_article["analysisText"]:
                    article.analysisText = seed_article["analysisText"]
                    session.flush()
                    pending.append(article)
                graph_changed |= bool(stage_annotations(session, article.id, DATA["annotations"][article.url]))
            embed_into(session, pending)
            graph_changed |= bool(pending)

        pending = []
        for fixture in DATA["graphArticles"]:
            article = session.scalar(select(Article).where(Article.url == fixture["url"]))
            values = {"publisherId": publishers[fixture["publisherDomain"]].id, "title": fixture["title"],
                      "analysisText": fixture["analysisText"], "analysisTextMode": "manual_fixture",
                      "publishedAt": datetime.fromisoformat(fixture["publishedAt"])}
            changed = article is None or any(getattr(article, key) != value for key, value in values.items())
            if article is None:
                article = Article(**values, url=fixture["url"], createdAt=truncate_ms(datetime.now(UTC)))
                session.add(article)
            elif changed:
                for key, value in values.items():
                    setattr(article, key, value)
            session.flush()
            missing = session.execute(text('SELECT embedding IS NULL FROM articles WHERE id = :id'), {"id": article.id}).scalar_one()
            if changed or missing:
                pending.append(article)
            annotations = []
            for annotation in fixture["annotations"]:
                offset = fixture["analysisText"].index(annotation["surfaceName"])
                annotations.append({**annotation, "charOffset": utf16_len(fixture["analysisText"][:offset]),
                                    "locationDetail": None})
            graph_changed |= bool(stage_annotations(session, article.id, annotations))
        embed_into(session, pending)
        graph_changed |= bool(pending)

        session.execute(delete(IngestionConnector).where(IngestionConnector.name == "Meridian Wire RSS"))
        for fixture in DATA["connectors"]:
            held = session.scalar(select(IngestionConnector).where(IngestionConnector.name == fixture["name"]))
            if held is None:
                session.add(IngestionConnector(**fixture, createdAt=truncate_ms(datetime.now(UTC))))
            else:
                held.endpoint, held.feedProvidesFullText = fixture["endpoint"], fixture["feedProvidesFullText"]

        owner = session.scalar(select(User).where(User.email == "student+clerk_test@example.com"))
        brief = session.scalar(select(IntelligenceBrief).where(IntelligenceBrief.title == BRIEF_TITLE, IntelligenceBrief.ownerId == owner.id))
        if brief is None:
            story = session.scalar(select(Story).where(Story.slug == "advanced-packaging-capacity-race"))
            now = truncate_ms(datetime.now(UTC))
            brief = IntelligenceBrief(title=BRIEF_TITLE, note="Tracking packaging capacity announcements across the AI-accelerator supply chain.",
                                      category="technology", articleCapacityLimit=20, ownerId=owner.id, storyId=story.id,
                                      createdAt=now, updatedAt=now)
            session.add(brief)
            session.flush()
        if not brief.coverImageKey:
            key = f"{brief.id}-{uuid.uuid4()}.png"
            storage.save(key, base64.b64decode(DATA["coverImagePng"]), "image/png")
            brief.coverImageKey, brief.updatedAt = key, truncate_ms(datetime.now(UTC))
        session.commit()

    # Graph decisions remain in the normal resolution seam; an unchanged rerun must not churn its edges or history.
    with engine.connect() as conn:
        last_status = conn.execute(text('SELECT status FROM entity_resolution_runs ORDER BY "startedAt" DESC, id DESC LIMIT 1')).scalar()
    if graph_changed or last_status != "succeeded":
        resolution = run_entity_resolution(engine, settings)
        if resolution["status"] != "succeeded":
            raise RuntimeError(f"Graph resolution failed: {resolution['errorSummary'] or 'unknown error'}")
    # The reference applies these on every run; a pass that is skipped above would otherwise never pick up a changed list.
    with engine.begin() as conn:
        apply_curated_tickers(conn)
    if settings.redis_url:
        with Redis.from_url(settings.redis_url) as redis:
            invalidate_comparable_stories_cache(Cache(redis))
