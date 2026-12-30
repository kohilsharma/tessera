"""`uv run tessera <command>`."""

import argparse
import json
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from tessera.app import build_identity
from tessera.auth.accounts import import_users, reconcile_identities
from tessera.auth.clerk import ClerkError, Throttle
from tessera.auth.provision import provision_admin
from tessera.clustering.thread_acceptance import PARTS, run_command as run_thread_acceptance
from tessera.clustering.thread_fill import run_command as run_fill_threads
from tessera.db.engine import database_url, to_sqlalchemy_url
from tessera.db.guards import Refused, refuse_reference_database
from tessera.error_tracking import track_worker_errors
from tessera.embeddings.reembed import DEFAULT_BATCH, run_command as run_re_embed
from tessera.embeddings.bench import DEFAULT_MAX_TOKENS, run_command as run_embedding_bench
from tessera.embeddings.calibrate import run_command as run_embedding_calibrate
from tessera.generation.acceptance import DEFAULT_MAX_CALLS, run_command as run_generation_acceptance
from tessera.generation.verify_hashes import compare_selection, verify_hashes
from tessera.settings import Settings


def verify_evidence(ts_selection: str | None) -> int:
    """Needs only DATABASE_URL. Refuses the reference database; every query runs in a READ ONLY transaction."""
    try:
        url = database_url()
        refuse_reference_database(url)
    except (Refused, RuntimeError) as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    engine = create_engine(url)
    with Session(engine) as session:
        report = verify_hashes(session)
        print(f"evidence sets: {report.sets} checked, {report.sets_matched} matched, {report.sets_not_recomputable} not recomputable (null snapshot)")
        print(f"frozen rows: {report.rows} checked, {report.rows_matched} content hashes and excerpts matched, "
              f"{report.rows_text_changed} text mode moved since the freeze, {report.rows_not_recomputable} not recomputable (no text, or null snapshot)")
        problems = list(report.problems)
        if ts_selection:
            with open(ts_selection, encoding="utf-8") as handle:
                checked, differences = compare_selection(session, json.load(handle))
            print(f"selection: {checked} Stories compared with the TS output, {len(differences)} differ")
            problems += differences
    for line in problems:
        print(f"MISMATCH {line}")
    return 1 if problems else 0


def run_worker() -> int:
    """The Celery worker for the ingestion queue, concurrency 1 (ADR-0015: it runs natively, beside Compose's Postgres and Redis).
    Needs DATABASE_URL and REDIS_URL; refuses the reference database."""
    from tessera.celery_app import INGESTION_QUEUE, make_celery_app
    from tessera.ingestion.tasks import build_worker_context, register_tasks

    try:
        settings = Settings()  # type: ignore[call-arg]
        celery = make_celery_app(settings.redis_url)
        context = build_worker_context(settings.database_url, settings.redis_url, celery, settings.retention_window_days,
                                       settings.heartbeat_url)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    register_tasks(celery, context)
    track_worker_errors(settings)
    celery.worker_main(["worker", "-Q", INGESTION_QUEUE, "-c", "1", "-l", "info", "-n", "ingestion@%h"])
    return 0


def run_clustering_worker() -> int:
    """The Celery worker for the clustering queue, concurrency 1, in its own process so an hourly pass is not held behind the
    ingestion fleet (the reference's separate queue). Needs DATABASE_URL and REDIS_URL; refuses the reference database."""
    from tessera.celery_app import CLUSTERING_QUEUE, make_celery_app
    from tessera.clustering.tasks import build_worker_context, register_tasks

    try:
        settings = Settings()  # type: ignore[call-arg]
        celery = make_celery_app(settings.redis_url)
        context = build_worker_context(settings, celery)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    register_tasks(celery, context)
    track_worker_errors(settings)
    celery.worker_main(["worker", "-Q", CLUSTERING_QUEUE, "-c", "1", "-l", "info", "-n", "clustering@%h"])
    return 0


def run_graph_worker() -> int:
    """The Celery worker for the graph queue, concurrency 1, in its own process so a pass over the whole annotation set is not held
    behind the ingestion fleet. Needs DATABASE_URL and REDIS_URL; refuses the reference database."""
    from tessera.celery_app import GRAPH_QUEUE, make_celery_app
    from tessera.graph.tasks import build_worker_context, register_tasks

    try:
        settings = Settings()  # type: ignore[call-arg]
        celery = make_celery_app(settings.redis_url)
        context = build_worker_context(settings, celery)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    register_tasks(celery, context)
    track_worker_errors(settings)
    celery.worker_main(["worker", "-Q", GRAPH_QUEUE, "-c", "1", "-l", "info", "-n", "graph@%h"])
    return 0


def run_tick() -> int:
    """Publishes one ingestion tick (fan-out to the enabled connectors, then the GDELT retention prune) for a running worker to
    execute. Beat publishes one on the quarter hour (S01-23); this starts one by hand. Needs REDIS_URL; refuses the reference database."""
    from redis import Redis

    from tessera.celery_app import make_celery_app
    from tessera.jobs import INGESTION, JobQueue

    try:
        settings = Settings()  # type: ignore[call-arg]
        refuse_reference_database(to_sqlalchemy_url(settings.database_url))
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    # A tick takes no lock and writes no receipt, so the engine (lazy: it never connects here) is only the constructor's requirement.
    engine = create_engine(to_sqlalchemy_url(settings.database_url))
    task_id = JobQueue(INGESTION, make_celery_app(settings.redis_url), Redis.from_url(settings.redis_url), engine).enqueue_tick()
    print(f"published ingestion.tick.v1 {task_id}")
    return 0


def run_prune() -> int:
    """Runs the GDELT retention prune once, or exits 1 while a graph pass runs. Opens Postgres only; REDIS_URL is read but Redis is
    never connected."""
    from tessera.ingestion.retention import prune_expired_gdelt_articles

    try:
        settings = Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    engine = create_engine(url)
    try:
        pruned = prune_expired_gdelt_articles(engine, settings.retention_window_days)
    finally:
        engine.dispose()
    if pruned is None:
        print("nothing pruned: a graph pass is running, so run this again when it ends", file=sys.stderr)
        return 1
    print(f"pruned {pruned} Articles stored more than {settings.retention_window_days} days ago")
    return 0


def run_beat() -> int:
    from tessera.celery_app import make_celery_app
    from tessera.jobs import broker_redis, refuse_bullmq_schedules

    try:
        settings = Settings()  # type: ignore[call-arg]
        refuse_reference_database(to_sqlalchemy_url(settings.database_url))
        with broker_redis(settings.redis_url) as redis:
            refuse_bullmq_schedules(redis)
        make_celery_app(settings.redis_url).Beat(loglevel="INFO").run()
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tessera")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("provision-admin", help="create or promote the local Admin for a Clerk user")
    admin.add_argument("--clerk-user-id", required=True)
    admin.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    imp = commands.add_parser("import-users", help="create Clerk users for local accounts (bcrypt digest, reserved email)")
    imp.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    imp.add_argument("--include-fixtures", action="store_true", help="also import the course fixture accounts (development instance only)")
    imp.add_argument("--include-inactive", action="store_true", help="also import inactive users (they stay refused locally)")
    imp.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    rec = commands.add_parser("reconcile-identities", help="report drift between local users and Clerk")
    rec.add_argument("--apply", action="store_true", help="fix the safe cases: clear a dangling clerkUserId, retry a pending Clerk deletion")
    rec.add_argument("--allow-live-keys", action="store_true", help="allow a production (sk_live_) Clerk key")
    ver = commands.add_parser("verify-evidence", help="read-only: recompute stored EvidenceSet and content hashes on a clone")
    ver.add_argument("--ts-selection", help="JSON from the reference selectEvidence (select_evidence_dump.ts at 43ce581) for the same database; compare Python selection to it")
    bench = commands.add_parser("embedding-bench", help="measure embedding candidates on a clone, and cross-host vector parity (ADR-0045)")
    bench_commands = bench.add_subparsers(dest="bench_command", required=True)
    bench_commands.add_parser("cases", help="write the case file from accepted Story membership").add_argument("--out", required=True, help="case file to write")
    bench_run = bench_commands.add_parser("run", help="embed the corpus per candidate into bench_vectors and write report.md and report.json")
    bench_run.add_argument("--cases", required=True)
    bench_run.add_argument("--candidates", required=True, help="JSON list of {name, api_base, model, input_style, api_key_env}")
    bench_run.add_argument("--out", required=True, help="directory for report.md and report.json")
    bench_run.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="refuse to start above this estimate (characters / 4)")
    bench_parity = bench_commands.add_parser("parity", help="compare two candidates' vectors per Article; fails below cosine 0.99")
    bench_parity.add_argument("--a", required=True)
    bench_parity.add_argument("--b", required=True)
    bench_parity.add_argument("--out", required=True, help="directory for parity.md and parity.json")
    cal = commands.add_parser("embedding-calibrate", help="read-only: map the four similarity knobs onto a re-embedded clone by quantile matching (ADR-0045)")
    cal.add_argument("--old", required=True, help="clone with the vectors as stored (database URL)")
    cal.add_argument("--new", required=True, help="clone of the same snapshot after `tessera re-embed --apply` (database URL)")
    cal.add_argument("--out", required=True, help="directory for report.md")
    acc = commands.add_parser("generation-acceptance", help="measure a synthesis candidate through run_generation on a clone (ADR-0045)")
    acc_commands = acc.add_subparsers(dest="acceptance_command", required=True)
    acc_cases = acc_commands.add_parser("cases", help="write the N most recently updated Stories with two accepted members, both Lenses each")
    acc_cases.add_argument("--count", type=int, required=True)
    acc_cases.add_argument("--out", required=True, help="case file to write")
    acc_run = acc_commands.add_parser("run", help="run every case with the configured provider; write report.md and report.json")
    acc_run.add_argument("--cases", required=True)
    acc_run.add_argument("--out", required=True, help="directory for report.md and report.json")
    acc_run.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help="never send more provider calls than this")
    acc_stored = acc_commands.add_parser("stored", help="the same totals from GenerationRuns already on the clone, with no call")
    acc_stored.add_argument("--provider", required=True, help="the provider origin recorded on the runs")
    acc_stored.add_argument("--model", required=True)
    acc_stored.add_argument("--out", required=True, help="directory for report.md and report.json")
    thr = commands.add_parser("thread-acceptance", help="measure on a clone whether the model finds the earlier Story a new one continues (ADR-0047)")
    thr.add_argument("--marks", required=True, help="the list marked by hand: tests/fixtures/thread_marks.json")
    thr.add_argument("--out", required=True, help="directory for report.md and report.json")
    thr.add_argument("--max-calls", type=int, required=True, help="never send more provider calls than this; 0 asks nothing and says how many a run needs at most")
    thr.add_argument("--part", choices=[*PARTS, "all"], default="all", help="work on the prompt with `tuning` alone; the bar counts for `bar`")
    fil = commands.add_parser("fill-threads", help="give existing Stories their short headline, Grave mark and Thread, oldest first; run again to go on (costs money)")
    fil.add_argument("--max-calls", type=int, required=True, help="never send more provider calls than this; 0 asks nothing and says how many a run needs at most")
    reembed = commands.add_parser("re-embed", help="move every stored Article vector to the configured embedding model, then recompute Story centroids (ADR-0040)")
    reembed.add_argument("--apply", action="store_true", help="write; without it, print the counts and stop")
    reembed.add_argument("--batch", type=int, default=DEFAULT_BATCH, help="Articles per provider request and per commit")
    reembed.add_argument("--allow-mock", action="store_true", help="allow the Mock provider (tests only)")
    commands.add_parser("worker", help="run the Celery worker for the ingestion queue (concurrency 1)")
    commands.add_parser("clustering-worker", help="run the Celery worker for the clustering queue (concurrency 1, its own process)")
    commands.add_parser("graph-worker", help="run the Celery worker for the graph queue (concurrency 1, its own process)")
    commands.add_parser("tick", help="publish one ingestion tick: fan out to the enabled connectors, then prune the GDELT firehose")
    commands.add_parser("prune", help="run the GDELT retention prune once without a Redis connection or worker")
    commands.add_parser("beat", help="own the three UTC schedules; refuses another Beat or leftover BullMQ schedules")
    seed = commands.add_parser("seed", help="converge demo fixtures and import their accounts into Clerk development (Mock embeddings)")
    seed.add_argument("--allow-non-fixture-users", action="store_true", help="allow seeding a database that also holds non-fixture users")
    args = parser.parse_args(argv)

    if args.command == "worker":
        return run_worker()
    if args.command == "clustering-worker":
        return run_clustering_worker()
    if args.command == "graph-worker":
        return run_graph_worker()
    if args.command == "tick":
        return run_tick()
    if args.command == "prune":
        return run_prune()
    if args.command == "beat":
        return run_beat()
    if args.command == "verify-evidence":
        return verify_evidence(args.ts_selection)
    if args.command == "re-embed":
        return run_re_embed(args)
    if args.command == "generation-acceptance":
        return run_generation_acceptance(args)
    if args.command == "thread-acceptance":
        return run_thread_acceptance(args)
    if args.command == "fill-threads":
        return run_fill_threads(args)
    if args.command == "embedding-calibrate":
        return run_embedding_calibrate(args)
    if args.command == "embedding-bench":
        return run_embedding_bench(args)
    try:
        settings = Settings()  # type: ignore[call-arg]
        url = to_sqlalchemy_url(settings.database_url)
        refuse_reference_database(url)
        _, clerk = build_identity(settings, Throttle().wait)
        engine = create_engine(url)
        key = settings.clerk_secret_key
        if args.command == "seed":
            from tessera.seed import seed_all

            try:
                seed_all(engine, clerk, settings, allow_non_fixture_users=args.allow_non_fixture_users)
            finally:
                engine.dispose()
            print("Demo seeded. Fixture logins: student+clerk_test@example.com, investor+clerk_test@example.com, admin+clerk_test@example.com.")
            print("New fixture accounts use password tessera-demo; existing passwords are unchanged. Embeddings: Mock.")
            return 0
        if args.command == "import-users":
            report = import_users(
                engine, clerk, secret_key=key, dry_run=args.dry_run, include_fixtures=args.include_fixtures,
                include_inactive=args.include_inactive, allow_live_keys=args.allow_live_keys,
            )
            for o in report.outcomes:
                print(f"{o.action:20} {o.email}  {o.user_id}  {o.detail}".rstrip())
            print(f"{len(report.outcomes)} considered" + (" (dry run)" if args.dry_run else ""))
            return 1 if report.stopped else 0
        if args.command == "reconcile-identities":
            drift = reconcile_identities(engine, clerk, secret_key=key, apply=args.apply, allow_live_keys=args.allow_live_keys)
            for d in drift:
                print(f"{'fixed' if d.fixed else 'drift':6} {d.kind:24} {d.subject}  {d.detail}")
            left = [d for d in drift if not d.fixed]
            print(f"{len(drift)} drift, {len(left)} left" + ("" if args.apply else " (report only; --apply fixes the safe cases)"))
            return 1 if left else 0
        result = provision_admin(
            engine, clerk, args.clerk_user_id, secret_key=key, allow_live_keys=args.allow_live_keys
        )
    except Refused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    except ClerkError as exc:
        print(f"Clerk failed: {exc}", file=sys.stderr)
        return 1
    print(f"{'created' if result.created else 'promoted'} admin {result.email} ({result.user_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
