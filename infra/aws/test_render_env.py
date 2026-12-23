"""Exercise the SSM renderer through its CLI and the real env-file readers, then the first-boot retry."""

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

script = Path(__file__).with_name("render-env.sh")


def run(args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs).stdout


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "bin").mkdir()
    aws = root / "bin/aws"
    aws.write_text('#!/bin/sh\ncat "$SAMPLE"\n')
    aws.chmod(0o755)
    sample = root / "sample.json"
    env = {**os.environ, "PATH": f"{root}/bin:{os.environ['PATH']}",
           "TESSERA_ETC": str(root / "etc"), "SAMPLE": str(sample)}
    value = "line one $DOLLAR ${LITERAL} $(touch /unused) `false` \\\nline two\n"
    files = {"tunnel-credentials.json": '{"test":"fixture"}\n',
             "restic-password": "test-only-password\n", "rclone.conf": "[fixture]\ntype = local\n"}
    parameters = [{"Name": f"/tessera/preview/{group}/VALUE", "Value": value}
                  for group in ("app", "compose", "host")]
    parameters += [{"Name": f"/tessera/preview/file/{name}", "Value": content}
                   for name, content in files.items()]
    sample.write_text(json.dumps({"Parameters": parameters}))
    rendered = subprocess.run(["bash", "-x", str(script)], env=env,
                              check=True, capture_output=True, text=True)
    assert value not in rendered.stdout + rendered.stderr
    etc = root / "etc"
    for name in ("app.env", "compose.env", "host.env", *files):
        assert stat.S_IMODE((etc / name).stat().st_mode) == 0o600, name
    assert stat.S_IMODE(etc.stat().st_mode) == 0o700
    for name, content in files.items():
        assert (etc / name).read_text() == content
    compose = root / "compose.yaml"
    compose.write_text("""services:
  check:
    image: alpine:3
    env_file: ./etc/app.env
    environment:
      COMPOSE_VALUE: ${VALUE}
""")
    command = ["docker", "compose", "-p", "tessera-render-test", "--env-file",
               str(etc / "compose.env"), "-f", str(compose)]
    config = json.loads(run([*command, "config", "--format", "json"]))
    # Compose escapes dollars when serializing config for reuse as Compose input.
    assert config["services"]["check"]["environment"]["COMPOSE_VALUE"] == value.replace("$", "$$")
    for key in ("VALUE", "COMPOSE_VALUE"):
        actual = run([*command, "run", "--rm", "--no-deps", "-T", "check", "printenv", key])
        assert actual == value + "\n", repr(actual)
    actual = run(["bash", "-c", 'set -a; . "$1"; printf "%s" "$VALUE"',
                  "bash", str(etc / "host.env")])
    assert actual == value, repr(actual)
    run([*command, "down"])
    print("PASS: six mode-600 files; Compose interpolation, container env_file and Bash preserve values")

    before = {path.name: path.read_bytes() for path in etc.iterdir()}
    for name, bad_value in (("app/VALUE", "private'quote"),
                            ("app/VALUE", "private-backslash\\"),
                            ("host/../escape", "private-invalid-name")):
        parameters[0] = {"Name": f"/tessera/preview/{name}", "Value": bad_value}
        sample.write_text(json.dumps({"Parameters": parameters}))
        result = subprocess.run(["bash", "-x", str(script)], env=env, capture_output=True, text=True)
        assert result.returncode != 0
        assert f"/tessera/preview/{name}" in result.stderr
        assert bad_value not in result.stdout + result.stderr
        assert before == {path.name: path.read_bytes() for path in etc.iterdir()}
    print("PASS: unsafe quotes, backslashes and paths fail without values or partial replacement")

# Run the first-boot tail of the user data with stand-ins for the host commands.
template = Path(__file__).with_name("user-data.sh.tftpl").read_text()
tail = template.split("systemctl enable tessera-env.service\n")[1].replace("/opt/tessera/bin/bootstrap.sh", "echo bootstrap")
for failures, expected in ((3, ["restart amazon-ssm-agent", "bootstrap"]), (99, ["restart amazon-ssm-agent"])):
    boot = f"""set -euo pipefail
tries=0
systemctl() {{ [[ "$*" == "start tessera-env.service" ]] || exit 9; (( ++tries > {failures} )); }}
sleep() {{ :; }}
snap() {{ echo "$@"; }}
{tail}"""
    result = subprocess.run(["bash", "-c", boot], capture_output=True, text=True)
    assert (result.stdout.splitlines(), result.returncode == 0) == (expected, failures == 3), result
print("PASS: first boot waits for a new role, and a lasting failure still restarts the SSM agent")
