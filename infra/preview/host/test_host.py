"""Check the host CLIs without installing packages or touching the host stack."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile


host = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    env = {
        **os.environ,
        "TESSERA_ETC": str(root / "etc"),
        "TESSERA_OPT": str(root / "opt"),
        "TESSERA_STATE": str(root / "state"),
        "SYSTEMD_DIR": str(root / "units"),
    }
    subprocess.run([str(host / "bootstrap.sh"), "--write-units-only"], env=env, check=True)
    shutil.copy2(host / "pull.sh", root / "opt/bin/pull.sh")
    backup_service = (root / "units/tessera-backup.service").read_text().splitlines()
    for setting in ("Type=oneshot", "TimeoutStartSec=45min", "UMask=0077"):
        assert setting in backup_service
    for name in ("TESSERA_ETC", "TESSERA_OPT", "TESSERA_STATE"):
        assert f'Environment="{name}={env[name]}"' in backup_service
    assert f'ExecStart=/bin/bash "{root}/opt/ops/host/backup.sh"' in backup_service
    backup_timer = (root / "units/tessera-backup.timer").read_text().splitlines()
    assert "OnCalendar=*-*-* 21:30:00 UTC" in backup_timer
    assert "Persistent=true" in backup_timer
    assert "WantedBy=timers.target" in backup_timer
    subprocess.run(
        ["systemd-analyze", "verify", str(root / "units/tessera-pull.service"),
         str(root / "units/tessera-pull.timer"), str(root / "units/tessera-backup.service"),
         str(root / "units/tessera-backup.timer")],
        env=env, check=True,
    )
    # A bad/missing host configuration must fail before Docker or digest state changes.
    result = subprocess.run([str(host / "pull.sh")], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert not (root / "state/last-digests").exists()
    etc = root / "etc"
    etc.mkdir()
    token = "test-only-token-must-not-appear"
    (etc / "host.env").write_text(
        f"GHCR_USER='test'\nGHCR_TOKEN='{token}'\nPREVIEW_URL='http://127.0.0.1:9'\n"
    )
    # Docker is the external adapter. Refuse extraction to check that no old release is lost.
    fake_bin = root / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text("""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if args[0] == 'login':
    assert sys.stdin.read() == 'test-only-token-must-not-appear'
elif args[:2] == ['compose', '--env-file']:
    print(json.dumps({'services': {'server': {'image': 'server'}, 'web': {'image': 'web'}}}))
elif args[:2] == ['image', 'inspect']:
    print(args[-1] + '@sha256:test')
elif args[0] == 'create':
    print('extraction-container')
elif args[0] == 'cp':
    sys.exit(42)
elif args[0] not in ('pull', 'rm'):
    raise AssertionError(args)
""")
    docker.chmod(0o755)
    env["PATH"] = str(fake_bin) + os.pathsep + env["PATH"]
    old = root / "opt/.ops.old"
    old.mkdir()
    (root / "opt/ops").symlink_to(old)
    receipt = root / "state/last-digests"
    receipt.parent.mkdir()
    receipt.write_text("old-server\nold-web\n")
    result = subprocess.run(["bash", "-x", str(host / "pull.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 42, result.stderr
    assert token not in result.stdout + result.stderr
    assert (root / "opt/ops").resolve() == old
    assert receipt.read_text() == "old-server\nold-web\n"
    assert sorted((root / "opt").glob(".ops.*")) == [old]
    assert not list((root / "state").glob(".docker.*"))
    receipt.write_text("server@sha256:test\nweb@sha256:test\n")
    result = subprocess.run([str(host / "pull.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == "unchanged", result.stderr
    # An image that cannot be had fails the release before the backup stops anything.
    receipt.write_text("old-server\nold-web\n")
    docker.write_text(docker.read_text().replace("    sys.exit(42)\n", """    import pathlib
    for name in ('compose.yaml', 'smoke.sh', 'host/pull.sh', 'host/backup.sh', 'host/restore-drill.sh', 'cloudflared/config.yml', 'scripts/restore-verify.sh', 'scripts/schema-fingerprint.sql'):
        path = pathlib.Path(args[-1], name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/usr/bin/env bash\\ntouch "$TESSERA_STATE/stopped-the-app"\\n')
        path.chmod(0o755)
elif args[0] == 'volume':
    print('tessera-preview_postgres')
"""))
    tc = root / "opt/bin/tc"
    tc.write_text("#!/usr/bin/env bash\n[[ $1 != pull ]] || exit 43\n")
    tc.chmod(0o755)
    result = subprocess.run([str(host / "pull.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 43, result.stderr
    assert not (root / "state/stopped-the-app").exists()
    assert receipt.read_text() == "old-server\nold-web\n"
print("PASS: units, missing config, extraction failure, secret trace refusal, unchanged release, missing image")
