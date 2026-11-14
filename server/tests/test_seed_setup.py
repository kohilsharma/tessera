"""The documented clean setup reaches the seed CLI, API, three workers and Beat without a Node backend.

Clerk is fake, all services use Testcontainers, and Beat's clock is held between scheduled minutes so this rehearsal
cannot fetch live feeds. Next and real Clerk sign-in are outside this integration check.
"""

import os
import signal
import subprocess
import sys
import time

import httpx
from redis import Redis
from sqlalchemy import create_engine, text

from tessera.auth.clerk import InMemoryClerk
from tessera.auth.testing import make_key_pair, sign_session
from tessera.celery_app import make_celery_app
from tessera.cli import main


def test_clean_setup_cli_and_python_services(migrated_database, redis_url, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # Settings must not read the developer's real server/.env.
    url = migrated_database.render_as_string(hide_password=False)
    for name, value in {"DATABASE_URL": url, "REDIS_URL": redis_url, "UPLOADS_DIR": str(tmp_path / "uploads"),
                        "CLERK_SECRET_KEY": "sk_test_fake", "CLERK_JWT_KEY": "", "TEST_SESSION_PUBLIC_KEY": "",
                        "EMBEDDING_PROVIDER": "mock", "SYNTHESIS_PROVIDER": "mock", "MARKET_PROVIDER": "mock"}.items():
        monkeypatch.setenv(name, value)
    clerk = InMemoryClerk()
    monkeypatch.setattr("tessera.cli.build_identity", lambda *_args: (None, clerk))
    assert main(["seed"]) == 0
    assert main(["seed"]) == 0
    with create_engine(migrated_database).connect() as conn:
        student = conn.execute(text("SELECT \"clerkUserId\" FROM users WHERE role = 'student'")).scalar_one()
        assert conn.execute(text('SELECT count(*) FROM entity_resolution_runs')).scalar_one() == 1

    private, public = make_key_pair()
    env = {**os.environ, "CLERK_SECRET_KEY": "", "TEST_SESSION_PUBLIC_KEY": public,
           "CLERK_AUTHORIZED_PARTIES": "http://localhost:3000"}
    processes = []
    handles = []

    def start(name, command):
        handle = (tmp_path / f"{name}.log").open("w")
        handles.append(handle)
        process = subprocess.Popen(command, env=env, cwd=tmp_path, stdout=handle, stderr=handle, start_new_session=True)
        processes.append((name, process))
        return process

    def until(check):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            for name, process in processes:
                assert process.poll() is None, (tmp_path / f"{name}.log").read_text()
            try:
                if check():
                    return
            except (httpx.HTTPError, ConnectionError):
                pass
            time.sleep(0.2)
        raise AssertionError({name: (tmp_path / f"{name}.log").read_text() for name, _ in processes})

    # Let the OS allocate an unused API port.
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    try:
        start("api", [sys.executable, "-m", "uvicorn", "tessera.app:create_app", "--factory", "--port", str(port)])
        base = f"http://127.0.0.1:{port}/api/v1"
        until(lambda: httpx.get(base + "/health").status_code == 200)
        headers = {"Authorization": f"Bearer {sign_session(private, student)}"}
        assert httpx.get(base + "/stories", headers=headers).json()["total"] == 12
        graph = httpx.get(base + "/graph", headers=headers)
        assert graph.status_code == 200 and graph.json()["nodes"] and graph.json()["edges"]
        for command in ("worker", "clustering-worker", "graph-worker"):
            start(command, [sys.executable, "-m", "tessera.cli", command])
        celery = make_celery_app(redis_url)
        until(lambda: len(celery.control.ping(timeout=0.5)) == 3)
        # Hold Beat at :01; the real scheduler starts and owns its lease but no feed becomes due.
        beat = '''from datetime import UTC, datetime
import tessera.cli as cli
from tessera.celery_app import make_celery_app
def frozen(url):
    app = make_celery_app(url)
    app.now = lambda: datetime(2026, 11, 14, 12, 1, tzinfo=UTC)
    return app
import tessera.celery_app
tessera.celery_app.make_celery_app = frozen
raise SystemExit(cli.main(["beat"]))
'''
        start("beat", [sys.executable, "-c", beat])
        with Redis.from_url(redis_url) as redis:
            from tessera.jobs import BEAT_KEY
            until(lambda: redis.get(BEAT_KEY))
        assert len(clerk.accounts) == 3
    finally:
        for _, process in reversed(processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
        for handle in handles:
            handle.close()
