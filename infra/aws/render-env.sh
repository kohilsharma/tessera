#!/usr/bin/env bash
set -euo pipefail
set +x  # Decrypted parameters must never enter a trace, even with bash -x.
umask 077

TESSERA_ETC=${TESSERA_ETC:-/etc/tessera}
install -d -m 0700 "$TESSERA_ETC"
staging=$(mktemp -d "$TESSERA_ETC/.env.XXXXXX")
trap 'rm -rf -- "$staging"' EXIT
aws ssm get-parameters-by-path --region "${AWS_REGION:-ap-south-1}" \
  --path /tessera/preview/ --with-decryption --recursive --output json > "$staging/parameters.json"
python3 - "$staging" <<'PY'
import json
from pathlib import Path
import re
import sys

staging = Path(sys.argv[1])
outputs = {name: "" for name in ("app.env", "compose.env", "host.env")}
files = {"tunnel-credentials.json", "restic-password", "rclone.conf"}
seen = set()
for parameter in json.loads((staging / "parameters.json").read_text())["Parameters"]:
    name, value = parameter["Name"], parameter["Value"]
    match = re.fullmatch(r"/tessera/preview/(app|compose|host|file)/([^/]+)", name)
    if not match or name in seen or "\0" in value:
        sys.exit(f"Invalid parameter: {name}")
    seen.add(name)
    group, key = match.groups()
    if group == "file" and key in files:
        outputs[key] = value
    elif group != "file" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        if "'" in value:
            sys.exit(f"Single quote in parameter: {name}")
        # Compose treats an odd trailing backslash as an escaped closing quote.
        if (len(value) - len(value.rstrip("\\"))) % 2:
            sys.exit(f"Trailing backslash in parameter: {name}")
        outputs[f"{group}.env"] += f"{key}='{value}'\n"
    else:
        sys.exit(f"Invalid parameter: {name}")
if files - outputs.keys() or any(not outputs[f"{group}.env"] for group in ("app", "compose", "host")):
    sys.exit("Missing Preview parameter group or file")
for name, value in outputs.items():
    (staging / name).write_text(value)
PY
for file in app.env compose.env host.env tunnel-credentials.json restic-password rclone.conf; do
  chmod 0600 "$staging/$file"
  mv -f -- "$staging/$file" "$TESSERA_ETC/$file"
done
