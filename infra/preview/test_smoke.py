"""Exercise the smoke CLI against HTTP responses, including its first-failure contract."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread


responses = {
    "/api/v1/health": (200, '{"status": "ok"}', None),
    "/": (200, "public", None),
    "/dashboard": (307, "", "/login"),
    "/api/v1/auth/me": (401, "", None),
}
seen = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append(self.path)
        status, body, location = responses.get(self.path, (404, "", None))
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"
script = Path(__file__).with_name("smoke.sh")


def run(*args, env=None):
    seen.clear()
    return subprocess.run([str(script), base, *args], capture_output=True, text=True, env=env)


try:
    result = run()
    assert result.returncode == 0, result.stderr
    assert seen == list(responses), seen
    for route, bad in [
        ("/api/v1/health", (500, '{"status":"ok"}', None)),
        ("/api/v1/health", (200, '{"status":"error"}', None)),
        ("/", (503, "", None)),
        ("/dashboard", (200, "", None)),
        ("/dashboard", (307, "", "/elsewhere")),
        ("/api/v1/auth/me", (200, "", None)),
    ]:
        original = responses[route]
        responses[route] = bad
        result = run()
        assert result.returncode != 0 and len(result.stderr.splitlines()) == 1, result
        assert seen[-1] == route, seen
        responses[route] = original
    responses["/dashboard"] = (308, "", base + "/login")
    assert run().returncode == 0
    responses["/dashboard"] = (307, "", "http://web:3000/login")
    assert run().returncode == 0
    responses["/dashboard"] = (307, "", "http://web:3000/login/elsewhere")
    assert run().returncode != 0
    responses["/dashboard"] = (307, "", "/login")
    assert run("--compose").returncode != 0
    with tempfile.TemporaryDirectory() as directory:
        docker = Path(directory) / "docker"
        docker.write_text('#!/usr/bin/env bash\nif [[ "${*: -1}" == current ]]; then echo "${SMOKE_CURRENT:-0006 (head)}"; else echo "0006 (head)"; fi\n')
        docker.chmod(0o755)
        env = {**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"]}
        assert run("--compose", "one.yaml", "--compose", "two.yaml", env=env).returncode == 0
        env["SMOKE_CURRENT"] = "0004"
        result = run("--compose", "one.yaml", env=env)
        assert result.returncode != 0 and "revision differs" in result.stderr, result
        # A rollback: what migrations/env.py prints on a newer database (test_baseline.py holds it to this sentence).
        for head, passes in (("0006", True), ("0005", False)):
            env["SMOKE_CURRENT"] = f"the database is at 0007, newer than this release's {head}: left as it is"
            assert (run("--compose", "one.yaml", env=env).returncode == 0) is passes
    print("PASS: smoke CLI success, first failures, redirects, arguments and revision mismatch")
finally:
    server.shutdown()
    server.server_close()
