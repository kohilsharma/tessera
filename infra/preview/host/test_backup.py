"""Exercise the backup CLI failure boundary without a running stack."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

host = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for name in ("etc", "opt/bin", "state", "bin"):
        (root / name).mkdir(parents=True)
    (root / "etc/host.env").write_text(
        "RESTIC_REPOSITORY='unused-primary'\n"
        "RESTIC_REPOSITORY_OFFSITE='unused-offsite'\n"
        f"RESTIC_PASSWORD_FILE='{root}/password'\n"
        "PRIVATE_SENTINEL='must-not-be-traced'\n"
    )
    (root / "password").write_text("test-only-password")
    (root / "password").chmod(0o600)
    tc = root / "opt/bin/tc"
    tc.write_text("""#!/usr/bin/env bash
case "$*" in
  'config --format json') printf '{"services":{"postgres":{"environment":{"POSTGRES_DB":"tessera_preview"}},"api":{"volumes":[{"target":"/data/uploads","source":"/unused"}]}}}';;
  'ps --status running --services') printf 'postgres\\nredis\\napi\\nweb\\ngraph-worker\\nbeat\\n';;
  'ps -aq postgres') echo stopped-postgres;;
  'stop api web graph-worker beat') echo stopped > "$TESSERA_STATE/stopped";;
  'start api web graph-worker beat') echo restarted > "$TESSERA_STATE/restarted";;
  'start api web'|'start graph-worker beat') ;;
  *) echo "unexpected tc: $*" >&2; exit 99;;
esac
""")
    tc.chmod(0o755)
    docker = root / "bin/docker"
    docker.write_text("#!/usr/bin/env bash\nexit 42\n")
    docker.chmod(0o755)
    env = {
        **os.environ,
        "TESSERA_ETC": str(root / "etc"),
        "TESSERA_OPT": str(root / "opt"),
        "TESSERA_STATE": str(root / "state"),
        "PATH": str(root / "bin") + os.pathsep + os.environ["PATH"],
    }
    result = subprocess.run(["bash", "-x", str(host / "backup.sh")], env=env,
                            capture_output=True, text=True)
    assert result.returncode == 42, result.stderr
    assert (root / "state/stopped").exists(), result.stderr
    assert (root / "state/restarted").exists(), result.stderr
    assert "must-not-be-traced" not in result.stdout + result.stderr
    assert not list((root / "state").glob(".backup.*"))
    # With a good snapshot: a nightly backup restarts everything before the upload; a release holds the jobs back for its own `up`.
    ops = root / "opt/ops"
    (ops / "host").mkdir(parents=True)
    (ops / "scripts").mkdir()
    shutil.copy2(host / "backup.sh", ops / "host/backup.sh")
    log = root / "calls"
    tc.write_text(tc.read_text().replace("""#!/usr/bin/env bash
""", f"""#!/usr/bin/env bash
case $1 in stop|start) echo "$*" >> '{log}';; esac
"""))
    snapshot = ops / "scripts/restore-verify.sh"
    snapshot.write_text(f"""#!/usr/bin/env bash
echo snapshot >> '{log}'; mkdir -p "${{@: -1}}"
""")
    restic = root / "bin/restic"
    restic.write_text(f"""#!/usr/bin/env bash
[[ $1 != backup ]] || echo upload >> '{log}'; exit "${{RESTIC_EXIT:-0}}"
""")
    for script in (snapshot, restic):
        script.chmod(0o755)
    stop = "stop api web graph-worker beat"
    for extra, code, calls in (
        ({}, 0, [stop, "snapshot", "start api web graph-worker beat", "upload"]),
        ({"TESSERA_BACKUP_LOCK_HELD": "1"}, 0, [stop, "snapshot", "start api web", "upload"]),
        ({"TESSERA_BACKUP_LOCK_HELD": "1", "RESTIC_EXIT": "44"}, 44, [stop, "snapshot", "start api web", "upload", "start graph-worker beat"]),
    ):
        log.unlink(missing_ok=True)
        result = subprocess.run([str(ops / "host/backup.sh")], env={**env, **extra}, capture_output=True, text=True)
        assert (result.returncode, log.read_text().splitlines()) == (code, calls), (extra, log.read_text(), result.stderr)
print("PASS: failed snapshot restarts only previously running services; no secret trace or staging")
print("PASS: a release's backup holds back the workers and Beat, and starts them if the upload fails")

# A corrupt restored upload tree must not strand an unmarked drill database.
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    for name in ("etc", "opt/bin", "state", "bin"):
        (root / name).mkdir(parents=True)
    (root / "etc/host.env").write_text(f"RESTIC_REPOSITORY='test'\nRESTIC_PASSWORD_FILE='{root}/password'\n")
    (root / "password").write_text("test-only-password")
    (root / "password").chmod(0o600)
    tc = root / "opt/bin/tc"
    tc.write_text("#!/usr/bin/env bash\necho test-postgres\n")
    tc.chmod(0o755)
    restic = root / "bin/restic"
    restic.write_text("""#!/usr/bin/env bash
while [[ $1 != --target ]]; do shift; done
mkdir -p "$2/snapshot"
touch "$2/snapshot/db.dump"
""")
    restic.chmod(0o755)
    docker = root / "bin/docker"
    docker.write_text("""#!/usr/bin/env python3
import os, sys
from pathlib import Path
query = sys.stdin.read()
if 'CREATE DATABASE' in query:
    Path(os.environ['TESSERA_STATE'], 'created').touch()
elif 'DROP DATABASE' in query:
    if os.environ.get('FAIL_DROP'):
        sys.exit(43)
    Path(os.environ['TESSERA_STATE'], 'dropped').touch()
""")
    docker.chmod(0o755)
    env = {**os.environ, "TESSERA_ETC": str(root / "etc"),
           "TESSERA_OPT": str(root / "opt"), "TESSERA_STATE": str(root / "state"),
           "PATH": str(root / "bin") + os.pathsep + os.environ["PATH"]}
    result = subprocess.run([str(host / "restore-drill.sh")], env=env,
                            capture_output=True, text=True)
    assert result.returncode != 0 and "FAIL:" in result.stderr
    assert (root / "state/created").exists(), result.stderr
    assert (root / "state/dropped").exists(), result.stderr
    assert not list((root / "state").glob(".drill.*"))
    result = subprocess.run([str(host / "restore-drill.sh")], env={**env, "FAIL_DROP": "1"},
                            capture_output=True, text=True)
    assert result.returncode != 0 and "FAIL:" in result.stderr
    assert list((root / "state").glob(".drill.*/tool/restores/*/meta.tsv")), result.stderr
    assert "cleanup retained at" in result.stderr
print("PASS: corrupt uploads drop the drill; failed drop retains guarded retry state")
