"""The Celery app (ADR-0041): one broker, one queue per pipeline, one guarded UTC Beat.

The API only publishes (`send_task` by name through `tessera.jobs.JobQueue`, so it never imports a task body); each worker
registers its pipeline's tasks through `tessera.jobs.register_tasks`. Task names and payloads are versioned explicitly and are not
BullMQ's: nothing here reads a BullMQ job.
"""

from celery import Celery, bootsteps
from celery.schedules import crontab

INGESTION_QUEUE = "ingestion"
# Its own queue and its own worker process, as in the reference: an hourly pass is not held behind a fleet of feeds.
CLUSTERING_QUEUE = "clustering"
# And the graph's, for the reason clustering has one: a pass over the whole annotation set should not queue behind a fleet of feeds.
GRAPH_QUEUE = "graph"


def make_celery_app(redis_url: str) -> Celery:
    app = Celery("tessera", broker=redis_url)
    app.conf.update(
        task_default_queue=INGESTION_QUEUE,
        task_ignore_result=True,  # run history is the ingestion_runs row in Postgres (ADR-0024), never a result backend
        task_serializer="json",
        accept_content=["json"],
        # An enqueue that cannot reach Redis fails the Admin's request in seconds instead of holding it open, like the reference.
        broker_connection_timeout=2,
        broker_transport_options={"socket_connect_timeout": 2, "socket_timeout": 5},
        broker_connection_retry_on_startup=True,
        worker_prefetch_multiplier=1,  # concurrency 1 on each queue: a run is never prefetched behind another
        worker_hijack_root_logger=False,
        timezone="UTC",
        enable_utc=True,
        task_acks_late=False,
        task_reject_on_worker_lost=False,
        task_publish_retry=False,
        beat_scheduler="tessera.jobs:BeatScheduler",
        beat_max_loop_interval=5,
        beat_schedule={
            "heartbeat-quarter-hour": {"task": "heartbeat.ping.v1", "schedule": crontab(minute="*/15"), "options": {"queue": INGESTION_QUEUE}},
            "ingestion-quarter-hour": {"task": "ingestion.tick.v1", "schedule": crontab(minute="*/15"), "options": {"queue": INGESTION_QUEUE}},
            "clustering-hourly": {"task": "clustering.tick.v1", "schedule": crontab(minute=5), "options": {"queue": CLUSTERING_QUEUE}},
            "graph-hourly": {"task": "graph.tick.v1", "schedule": crontab(minute=20), "options": {"queue": GRAPH_QUEUE}},
        },
    )
    app.steps["worker"].add(CheckWorkerStartup)
    return app


class CheckWorkerStartup(bootsteps.Step):
    def __init__(self, worker: object, **kwargs: object) -> None:
        from tessera.jobs import broker_redis, refuse_bullmq_schedules

        with broker_redis(worker.app.conf.broker_url) as redis:  # type: ignore[attr-defined]
            refuse_bullmq_schedules(redis)
        super().__init__(worker, **kwargs)
