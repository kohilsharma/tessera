"""App factory. Port of `createApp()` in `backend/src/app.ts`; all routes live under `/api/v1`.

Routes return `tessera.lib.encoding.JSONResponse` explicitly: FastAPI's own encoder would turn a
datetime into a microsecond string before ours runs. Routes raise `ApiError`, never
`HTTPException`, for a 4xx; an `HTTPException` 404 is read as "no such route".
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import create_engine

from tessera.db.engine import to_sqlalchemy_url
from tessera.db.guards import refuse_reference_database
from tessera.lib.errors import install_error_handlers
from tessera.lib.logging import configure_logging
from tessera.lib.rate_limit import RedisStore
from tessera.lib.routing import ExpressRoute
from tessera.middleware.rate_limit import RateLimitMiddleware, auth_limit, generation_limit
from tessera.middleware.request_context import RequestContextMiddleware
from tessera.routes import health
from tessera.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()  # type: ignore[call-arg]  # fields come from the environment
    configure_logging(settings.log_level)
    url = to_sqlalchemy_url(settings.database_url)
    refuse_reference_database(url)
    engine = create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})
    redis = Redis.from_url(settings.redis_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()
        await redis.aclose()

    # No /docs or /openapi.json: the reference serves neither, and those paths answer 404 there.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.router.route_class = ExpressRoute
    app.state.engine = engine
    install_error_handlers(app)
    limits = [
        auth_limit(settings.auth_rate_limit_window_ms, settings.auth_rate_limit_max),
        generation_limit(settings.generation_rate_limit_window_ms, settings.generation_rate_limit_max),
    ]
    app.add_middleware(RateLimitMiddleware, store=RedisStore(redis), limits=limits)
    app.add_middleware(RequestContextMiddleware)  # added last, so outermost
    app.include_router(health.router)
    return app
