"""Clones and servers for a parity run.

A = Express on port 4000 against clone A, Redis logical database 1.
B = FastAPI on port 8000 against clone B, Redis logical database 2.
Both clones come from the same template (`scripts/restore-verify.sh clone`), both run with Mock
providers, and no Node worker runs. The reference database `tessera` is never named here.
"""

import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import jwt
import psycopg
import redis
from alembic import command

from parity.cases import file_parts
from parity.compare import Response
from tessera.auth.testing import TEST_PARTY, make_key_pair, sign_session
from tessera.db.adopt import adopt
from tessera.db.engine import alembic_config, to_sqlalchemy_url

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
EXPRESS_JWT_SECRET = "parity-run-secret"
# One test key pair per run: FastAPI trusts the public half (and no Clerk key), tokens are signed here.
TEST_PRIVATE_KEY, TEST_PUBLIC_KEY = make_key_pair()
SESSION_KINDS = {"student": "role = 'student' AND active", "investor": "role = 'investor' AND active",
                 "admin": "role = 'admin' AND active", "inactive": "NOT active"}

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
    sessions: dict[str, str] = field(default_factory=dict)  # kind -> Authorization header value
    user_ids: dict[str, str] = field(default_factory=dict)  # kind -> local user id (the same on both clones)
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=30, follow_redirects=False))

    @property
    def database_url(self) -> str:
        return f"{PG_URL_BASE}/{self.database}"

    @property
    def uploads_dir(self) -> Path:
        """The clone's own copy of the restored uploads (`restore-verify.sh clone` copies it beside the database)."""
        return SNAPSHOT_ROOT / "restores" / self.database / "uploads"

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        if not _port_free(self.port):
            raise RuntimeError(f"port {self.port} is in use; stop that server or set PARITY_{self.kind.upper()}_PORT")
        redis.from_url(self.redis_url).flushdb()
        env = {**os.environ, **MOCK_ENV, "DATABASE_URL": self.database_url, "REDIS_URL": self.redis_url, "PORT": str(self.port),
               "UPLOADS_DIR": str(self.uploads_dir)}
        env.pop("NODE_ENV", None)  # the reference uses its in-memory limiter under test; parity wants Redis
        if self.kind == "express":
            env["JWT_SECRET"] = EXPRESS_JWT_SECRET
            command, cwd = ["npx", "tsx", "src/index.ts"], REPO / "backend"
        else:
            self._bring_to_head()
            env.update({"TEST_SESSION_PUBLIC_KEY": TEST_PUBLIC_KEY, "CLERK_AUTHORIZED_PARTIES": TEST_PARTY,
                        "CLERK_SECRET_KEY": "", "CLERK_JWT_KEY": ""})  # blank beats server/.env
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

    def _bring_to_head(self) -> None:
        """The clone comes from a TypeORM-built template: adopt it once, then run the Alembic revisions."""
        url = to_sqlalchemy_url(self.database_url)
        with psycopg.connect(self.database_url, autocommit=True) as conn:
            adopted = conn.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()[0]
        if not adopted:
            adopt(url)
        command.upgrade(alembic_config(url), "head")

    def open_sessions(self) -> None:
        """One Student, Investor and Admin (and an inactive user when the data has one), chosen the same way on both clones."""
        with psycopg.connect(self.database_url, autocommit=True) as conn:
            for kind, where in SESSION_KINDS.items():
                row = conn.execute(f'SELECT id, role FROM users WHERE {where} ORDER BY "createdAt", id LIMIT 1').fetchone()
                if row is None:
                    continue  # the restored data may have no inactive user
                user_id, role = str(row[0]), row[1]
                self.user_ids[kind] = user_id
                if self.kind == "express":
                    token = jwt.encode({"sub": user_id, "role": role}, EXPRESS_JWT_SECRET, algorithm="HS256")
                else:
                    subject = f"parity_{kind}"
                    conn.execute('UPDATE users SET "clerkUserId" = %s WHERE id = %s', (subject, user_id))
                    token = sign_session(TEST_PRIVATE_KEY, subject, ttl=6 * 3600)
                self.sessions[kind] = f"Bearer {token}"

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
             request_headers: dict[str, str] | None = None, raw_body: str | None = None,
             session: str = "none", files: list[dict] | None = None, form: dict[str, str] | None = None) -> Response:
        path = re.sub(r"\{user:(\w+)\}", lambda m: self.user_ids[m[1]], path)  # a case names a user by session kind
        if session != "none":
            if session not in self.sessions:
                raise RuntimeError(f"stack {self.label} has no {session!r} session (the restored data has no such user)")
            request_headers = {**(request_headers or {}), "Authorization": self.sessions[session]}
        payload = {}
        if raw_body is not None:
            payload = {"content": raw_body.encode()}
        elif files or form:
            payload = {"files": file_parts(files or []) or None, "data": form or None}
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
            self.a.open_sessions()
            self.b.open_sessions()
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
