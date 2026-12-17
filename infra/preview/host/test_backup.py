"""Exercise the backup CLI failure boundary without a running stack."""

import os
from pathlib import Path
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
    tc = root / "opt/bin/tc"
    tc.write_text("""#!/usr/bin/env bash
case "$*" in
  'config --format json') printf '{"services":{"postgres":{"environment":{"POSTGRES_DB":"tessera_preview"}},"api":{"volumes":[{"target":"/data/uploads","source":"/unused"}]}}}';;
  'ps --status running --services') printf 'postgres\\nredis\\napi\\nweb\\n';;
  'ps -aq postgres') echo stopped-postgres;;
  'stop api web') echo stopped > "$TESSERA_STATE/stopped";;
  'start api web') echo restarted > "$TESSERA_STATE/restarted";;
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
print("PASS: failed snapshot restarts only previously running services; no secret trace or staging")
