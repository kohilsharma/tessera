"""Clones and servers for a parity run.

A = Express on port 4000 against clone A, Redis logical database 1.
B = FastAPI on port 8000 against clone B, Redis logical database 2.
Both clones come from the same template (`scripts/restore-verify.sh clone`), both run with Mock
providers, and no Node worker runs. The reference database `tessera` is never named here.
"""

import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import redis

from parity.compare import Response

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "server"
SCRIPT = REPO / "scripts" / "restore-verify.sh"
SNAPSHOT_ROOT = Path(os.environ.get("TESSERA_SNAPSHOT_ROOT", Path.home() / "tessera-snapshots"))

PG_CONTAINER = os.environ.get("PG_CONTAINER", "ai-news-platform-postgres-1")
PG_URL_BASE = os.environ.get("PARITY_PG_URL", "postgres://tessera:tessera@localhost:5433")
REDIS_BASE = os.environ.get("PARITY_REDIS_URL", "redis://localhost:6380")
EXPRESS_PORT = int(os.environ.get("PARITY_EXPRESS_PORT", "4000"))
FASTAPI_PORT = int(os.environ.get("PARITY_FASTAPI_PORT", "8000"))
EXPRESS_REDIS_DB, FASTAPI_REDIS_DB = 1, 2

# Mock providers on both sides: no key, no live call.
MOCK_ENV = {
    "EMBEDDING_PROVIDER": "mock",
    "SYNTHESIS_PROVIDER": "mock",
    "MARKET_PROVIDER": "mock",
    "GEMINI_API_KEY": "",
    "EMBEDDING_API_KEY": "",
    "SYNTHESIS_API_KEY": "",
    "MARKET_API_KEY": "",
}


def restore_verify(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PG_CONTAINER": PG_CONTAINER, "TESSERA_SNAPSHOT_ROOT": str(SNAPSHOT_ROOT)}
    done = subprocess.run([str(SCRIPT), *args], capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise RuntimeError(f"restore-verify.sh {' '.join(args)} failed:\n{done.stdout}\n{done.stderr}")
    return done


def find_template() -> str:
    if os.environ.get("PARITY_TEMPLATE"):
        return os.environ["PARITY_TEMPLATE"]
    done = subprocess.run(
        ["docker", "exec", PG_CONTAINER, "psql", "-U", "tessera", "-d", "postgres", "-Atc",
         "select datname from pg_database where datname like 'tessera_ref_%' order by datname desc"],
        capture_output=True, text=True,
    )
    names = done.stdout.split()
    if not names:
        raise RuntimeError("no template database: run `scripts/restore-verify.sh template SNAP` and set PARITY_TEMPLATE")
    return names[0]


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@dataclass
class Stack:
    label: str  # "A" or "B"
    kind: str  # "express" or "fastapi"
    port: int
    database: str
    redis_url: str
    process: subprocess.Popen | None = None
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=30, follow_redirects=False))

    @property
    def database_url(self) -> str:
        return f"{PG_URL_BASE}/{self.database}"

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        if not _port_free(self.port):
            raise RuntimeError(f"port {self.port} is in use; stop that server or set PARITY_{self.kind.upper()}_PORT")
        redis.from_url(self.redis_url).flushdb()
        env = {**os.environ, **MOCK_ENV, "DATABASE_URL": self.database_url, "REDIS_URL": self.redis_url, "PORT": str(self.port)}
        env.pop("NODE_ENV", None)  # the reference uses its in-memory limiter under test; parity wants Redis
        if self.kind == "express":
            env["UPLOADS_DIR"] = str(SNAPSHOT_ROOT / "restores" / self.database / "uploads")
            env["JWT_SECRET"] = "parity-run-secret"
            command, cwd = ["npx", "tsx", "src/index.ts"], REPO / "backend"
        else:
            command = [sys.executable, "-m", "uvicorn", "tessera.app:create_app", "--factory", "--port", str(self.port)]
            cwd = SERVER
        self.process = subprocess.Popen(
            command, cwd=cwd, env=env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"{self.kind} exited with {self.process.returncode} before it was ready")
            try:
                if self.client.get(f"{self.base}/api/v1/health").status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.5)
        raise RuntimeError(f"{self.kind} was not healthy within 90 s")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
        self.client.close()

    def reset_redis(self) -> None:
        redis.from_url(self.redis_url).flushdb()

    def send(self, method: str, path: str, query: dict, body, request_id: str,
             request_headers: dict[str, str] | None = None, raw_body: str | None = None) -> Response:
        payload = {}
        if raw_body is not None:
            payload = {"content": raw_body.encode()}
        elif body is not None:
            payload = {"json": body}
        res = self.client.request(
            method, self.base + path, params=query or None, **payload,
            headers={**(request_headers or {}), "X-Request-Id": request_id}
        )
        headers: dict[str, str] = {}
        for name, value in res.headers.multi_items():
            headers[name.lower()] = f"{headers[name.lower()]}, {value}" if name.lower() in headers else value
        return Response(res.status_code, headers, res.content)


@dataclass
class Pair:
    a: Stack
    b: Stack

    def start(self) -> "Pair":
        try:
            self.a.start()
            self.b.start()
        except Exception:
            self.stop()
            raise
        return self

    def stop(self) -> None:
        self.b.stop()
        self.a.stop()


def make_pair(template: str, tag: str) -> Pair:
    """Two fresh clones of `template` and the two servers over them (not started)."""
    stamp = time.strftime("%m%d%H%M%S")
    name_a, name_b = f"tessera_parity_a_{tag}_{stamp}", f"tessera_parity_b_{tag}_{stamp}"
    restore_verify("clone", template, name_a)
    try:
        restore_verify("clone", template, name_b)
    except Exception:
        restore_verify("drop", name_a)
        raise
    return Pair(
        Stack("A", "express", EXPRESS_PORT, name_a, f"{REDIS_BASE}/{EXPRESS_REDIS_DB}"),
        Stack("B", "fastapi", FASTAPI_PORT, name_b, f"{REDIS_BASE}/{FASTAPI_REDIS_DB}"),
    )


def drop_pair(pair: Pair) -> None:
    for stack in (pair.a, pair.b):
        try:
            restore_verify("drop", stack.database)
        except RuntimeError as exc:
            print(f"warning: could not drop {stack.database}: {exc}", file=sys.stderr)


def fingerprint_matches_template(pair: Pair, template: str, out_dir: Path) -> list[str]:
    """Run S01-01's fingerprint tool on both clones; return the compare output of any that differ from the template."""
    problems = []
    template_fp = SNAPSHOT_ROOT / "restores" / template / "fingerprint"
    for stack in (pair.a, pair.b):
        target = out_dir / f"fingerprint-{stack.label}"
        restore_verify("fingerprint", stack.database, "-o", str(target))
        done = subprocess.run(
            [str(SCRIPT), "compare", str(template_fp), str(target)], capture_output=True, text=True,
            env={**os.environ, "PG_CONTAINER": PG_CONTAINER},
        )
        if done.returncode != 0:
            problems.append(f"clone {stack.label} ({stack.database}) differs from the template:\n{done.stdout}")
    return problems
