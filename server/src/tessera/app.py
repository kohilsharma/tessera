"""App factory. Port of `createApp()` in `backend/src/app.ts`; all routes live under `/api/v1`.

Routes return `tessera.lib.encoding.JSONResponse` explicitly: FastAPI's own encoder would turn a
datetime into a microsecond string before ours runs. Routes raise `ApiError`, never
`HTTPException`, for a 4xx; an `HTTPException` 404 is read as "no such route".
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis import Redis as SyncRedis
from redis.asyncio import Redis
from sqlalchemy import create_engine

from tessera.auth.clerk import ClerkApiGateway, ClerkGateway, InMemoryClerk, Throttle
from tessera.auth.verifier import JwtKeyVerifier, SessionVerifier
from tessera.celery_app import make_celery_app
from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.embeddings import create_embedding_provider
from tessera.error_tracking import init_error_tracking
from tessera.jobs import CLUSTERING, GRAPH, INGESTION, JobQueue
from tessera.lib.cache import Cache
from tessera.lib.errors import install_error_handlers
from tessera.lib.logging import configure_logging
from tessera.lib.rate_limit import RedisStore
from tessera.lib.routing import ExpressRoute
from tessera.middleware.rate_limit import RateLimitMiddleware, auth_limit, generation_limit
from tessera.middleware.request_context import RequestContextMiddleware
from tessera.routes import admin_users, articles, auth, briefs, clustering, dashboard, flashcards, generation, graph, health, ingestion, market, prompts, publishers, search, stories, watchlist
from tessera.settings import Settings
from tessera.storage import LocalDiskFileStorageProvider


def build_identity(settings: Settings, throttle: Throttle | None = None) -> tuple[SessionVerifier | None, ClerkGateway | None]:
    """Test sessions use a local public key and an in-memory Clerk; otherwise Clerk's JWT key and API."""
    if settings.test_session_public_key.strip():
        return JwtKeyVerifier(settings.test_session_public_key, settings.authorized_parties, settings.clerk_issuer), InMemoryClerk()
    verifier = JwtKeyVerifier(settings.clerk_jwt_key, settings.authorized_parties, settings.clerk_issuer) if settings.clerk_jwt_key.strip() else None
    clerk = ClerkApiGateway(settings.clerk_secret_key, throttle) if settings.clerk_secret_key.strip() else None
    return verifier, clerk


def create_app(
    settings: Settings | None = None, *, verifier: SessionVerifier | None = None, clerk: ClerkGateway | None = None
) -> FastAPI:
    """`verifier` and `clerk` override what the settings build, for tests."""
    settings = settings or Settings()  # type: ignore[call-arg]  # fields come from the environment
    configure_logging(settings.log_level)
    init_error_tracking(settings)
    built_verifier, built_clerk = build_identity(settings)
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    engine = create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    redis = Redis.from_url(settings.redis_url)
    # The cache client is sync (routes run in the threadpool) and gives up fast, like the reference's 500ms connect.
    cache_redis = SyncRedis.from_url(settings.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
    # The dedupe lock needs a client that does not give up in 0.5s: a lost read there would start a second run.
    lock_redis = SyncRedis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=5)  # the broker's own limits
    embedder = create_embedding_provider(settings)  # misconfiguration fails at startup, as the reference's module load does

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()
        await redis.aclose()
        cache_redis.close()
        lock_redis.close()

    # No /docs or /openapi.json: the reference serves neither, and those paths answer 404 there.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.router.route_class = ExpressRoute
    app.state.engine = engine
    app.state.settings = settings
    app.state.embedder = embedder
    app.state.synthesis = None  # built on first use by `routes.generation.synthesis_for`; tests may set it
    app.state.cache = Cache(cache_redis)
    celery = make_celery_app(settings.redis_url)
    app.state.ingestion_queue = JobQueue(INGESTION, celery, lock_redis, engine)  # the Admin trigger's only path to a run
    app.state.clustering_queue = JobQueue(CLUSTERING, celery, lock_redis, engine)
    app.state.graph_queue = JobQueue(GRAPH, celery, lock_redis, engine)
    app.state.storage = LocalDiskFileStorageProvider(settings.uploads_dir)
    app.state.verifier = verifier or built_verifier  # None: every token is refused
    app.state.clerk = clerk or built_clerk
    install_error_handlers(app)
    limits = [
        auth_limit(settings.auth_rate_limit_window_ms, settings.auth_rate_limit_max),
        generation_limit(settings.generation_rate_limit_window_ms, settings.generation_rate_limit_max),
    ]
    app.add_middleware(RateLimitMiddleware, store=RedisStore(redis), limits=limits)
    app.add_middleware(RequestContextMiddleware)  # added last, so outermost
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(admin_users.router)
    app.include_router(stories.router)
    app.include_router(articles.router)
    app.include_router(publishers.router)
    app.include_router(generation.router)
    app.include_router(prompts.router)
    app.include_router(search.router)
    app.include_router(graph.router)
    app.include_router(market.router)
    app.include_router(watchlist.router)
    app.include_router(briefs.router)
    app.include_router(dashboard.router)
    app.include_router(clustering.router)
    app.include_router(ingestion.router)
    app.include_router(flashcards.router)
    return app
