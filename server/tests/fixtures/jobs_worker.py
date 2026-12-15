"""A real isolated worker process for S01-23 crash tests; no .env or live provider."""

import sys
from pathlib import Path

from tessera.celery_app import make_celery_app
from tessera.settings import Settings

database, redis_url, family = sys.argv[1:]
settings = Settings(database_url=database, redis_url=redis_url, embedding_provider="mock", synthesis_provider="mock", _env_file=None)
app = make_celery_app(redis_url)
if family == "ingestion":
    from tessera.ingestion.tasks import build_worker_context, register_tasks
    context = build_worker_context(database, redis_url, app, settings.retention_window_days, settings.heartbeat_url)
    context.deps.fetch_text = lambda _url: (Path(__file__).parent / "ingestion/rss/npr-world.xml").read_text()
elif family == "clustering":
    from tessera.clustering.tasks import build_worker_context, register_tasks
    context = build_worker_context(settings, app)
else:
    from tessera.graph.tasks import build_worker_context, register_tasks
    context = build_worker_context(settings, app)
register_tasks(app, context)
app.worker_main(["worker", "-Q", family, "-c", "1", "--pool=prefork", "-l", "WARNING", "--without-gossip", "--without-mingle", "--without-heartbeat"])
