"""The Celery app (ADR-0041, ADR-0005's successor): one broker, one queue per pipeline, no Beat yet (S01-23 schedules).

The API only publishes (`send_task` by name, so it never imports a task body); the worker registers the tasks in
`tessera.ingestion.tasks`. Task names and payloads are versioned explicitly and are not BullMQ's: nothing here reads a BullMQ job.
"""

from celery import Celery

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
        task_publish_retry_policy={"max_retries": 1, "interval_start": 0, "interval_step": 0.2, "interval_max": 0.5},
        broker_connection_retry_on_startup=True,
        worker_prefetch_multiplier=1,  # concurrency 1 on each queue: a run is never prefetched behind another
        worker_hijack_root_logger=False,
    )
    return app
