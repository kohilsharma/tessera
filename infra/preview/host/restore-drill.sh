#!/usr/bin/env bash
set -euo pipefail
set +x  # host.env may contain repository credentials.
umask 077

export TESSERA_ETC=${TESSERA_ETC:-/etc/tessera}
export TESSERA_OPT=${TESSERA_OPT:-/opt/tessera}
export TESSERA_STATE=${TESSERA_STATE:-/var/lib/tessera}
set -a
# shellcheck source=/dev/null
. "$TESSERA_ETC/host.env"
set +a
unset GHCR_TOKEN  # Only pull.sh needs the registry token.
(( $# <= 1 )) || { echo 'usage: restore-drill.sh [REPOSITORY]' >&2; exit 1; }
repository=${1:-${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY or pass a repository}}
: "${RESTIC_PASSWORD_FILE:?Set RESTIC_PASSWORD_FILE}"
[[ -f "$RESTIC_PASSWORD_FILE" && -s "$RESTIC_PASSWORD_FILE" && ! -L "$RESTIC_PASSWORD_FILE" ]] || { echo 'Restic password file must be a nonempty regular file' >&2; exit 1; }
[[ $(stat -c %a "$RESTIC_PASSWORD_FILE") == 600 ]] || { echo 'Restic password file must have mode 600' >&2; exit 1; }
mkdir -p "$TESSERA_STATE"
exec 8>"$TESSERA_STATE/backup.lock"
flock -x 8
export PG_CONTAINER
PG_CONTAINER=$("$TESSERA_OPT/bin/tc" ps -aq postgres)
: "${PG_CONTAINER:?Preview Postgres container not found}"
staging=$(mktemp -d "$TESSERA_STATE/.drill.XXXXXX")
export TESSERA_SNAPSHOT_ROOT="$staging/tool"
restore_verify="$(dirname -- "${BASH_SOURCE[0]}")/../scripts/restore-verify.sh"
[[ -x "$restore_verify" ]] || restore_verify="$(dirname -- "${BASH_SOURCE[0]}")/../../../scripts/restore-verify.sh"
name="tessera_drill_$(date -u +%Y%m%d_%H%M%S)"
cleanup() {
  local status=$?
  if [[ -f "$TESSERA_SNAPSHOT_ROOT/restores/$name/meta.tsv" ]]; then
    if ! "$restore_verify" drop "$name"; then
      echo "FAIL: Preview restore drill $name; cleanup retained at $staging" >&2
      exit 1
    fi
  fi
  if (( status == 0 )); then
    echo "PASS: Preview restore drill $name"
  else
    echo "FAIL: Preview restore drill $name" >&2
  fi
  rm -rf -- "$staging"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
restic -r "$repository" restore latest --tag preview --target "$staging/restored"
"$restore_verify" restore "$staging/restored/snapshot" --name "$name" --verify
