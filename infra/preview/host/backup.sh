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
: "${RESTIC_REPOSITORY:?Set RESTIC_REPOSITORY}" \
  "${RESTIC_REPOSITORY_OFFSITE:?Set RESTIC_REPOSITORY_OFFSITE}" \
  "${RESTIC_PASSWORD_FILE:?Set RESTIC_PASSWORD_FILE}"
[[ -f "$RESTIC_PASSWORD_FILE" && -s "$RESTIC_PASSWORD_FILE" && ! -L "$RESTIC_PASSWORD_FILE" ]] || { echo 'Restic password file must be a nonempty regular file' >&2; exit 1; }
[[ $(stat -c %a "$RESTIC_PASSWORD_FILE") == 600 ]] || { echo 'Restic password file must have mode 600' >&2; exit 1; }
[[ "$RESTIC_REPOSITORY" != "$RESTIC_REPOSITORY_OFFSITE" ]] || { echo 'Backup repositories must differ' >&2; exit 1; }
mkdir -p "$TESSERA_STATE"
# A release holds this lock through deployment and passes it to its backup child.
if [[ ${TESSERA_BACKUP_LOCK_HELD:-0} != 1 ]]; then
  exec 8>"$TESSERA_STATE/backup.lock"
  flock -x 8
fi

tc="$TESSERA_OPT/bin/tc"
config=$("$tc" config --format json)
PREVIEW_DATABASE=$(jq -er '.services.postgres.environment.POSTGRES_DB' <<<"$config")
[[ "$PREVIEW_DATABASE" =~ ^tessera_[a-z0-9_]{1,50}$ ]] || { echo 'Refusing non-isolated Preview database' >&2; exit 1; }
export PG_CONTAINER UPLOADS_SRC
PG_CONTAINER=$("$tc" ps -aq postgres)
: "${PG_CONTAINER:?Preview Postgres container not found}"
UPLOADS_SRC=$(jq -er '.services.api.volumes[] | select(.target == "/data/uploads") | .source' <<<"$config")
export TESSERA_SNAPSHOT_ROOT="$TESSERA_STATE/snapshots"
restore_verify="$(dirname -- "${BASH_SOURCE[0]}")/../scripts/restore-verify.sh"
[[ -x "$restore_verify" ]] || restore_verify="$(dirname -- "${BASH_SOURCE[0]}")/../../../scripts/restore-verify.sh"
running=$("$tc" ps --status running --services)
services=()
while IFS= read -r service; do
  case "$service" in
    api|web|ingestion-worker|clustering-worker|graph-worker|beat) services+=("$service");;
  esac
done <<<"$running"
staging=$(mktemp -d "$TESSERA_STATE/.backup.XXXXXX")
cleanup() {
  local status=$?
  if (( ${#services[@]} )); then
    "$tc" start "${services[@]}" || status=1
  fi
  rm -rf -- "$staging"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if (( ${#services[@]} )); then
  "$tc" stop "${services[@]}"
fi
"$restore_verify" snapshot --db "$PREVIEW_DATABASE" --out "$staging/snapshot"
# pull.sh holds the lock and runs `up` next, which would cut off a job begun in between: leave the workers and Beat for it to start.
resume=("${services[@]}")
held=()
if [[ ${TESSERA_BACKUP_LOCK_HELD:-0} == 1 ]]; then
  resume=()
  for service in "${services[@]}"; do
    case "$service" in
      api|web) resume+=("$service");;
      *) held+=("$service");;
    esac
  done
fi
if (( ${#resume[@]} )); then
  "$tc" start "${resume[@]}"
fi
services=("${held[@]}")

(cd "$staging" && restic backup --tag preview snapshot)
restic -r "$RESTIC_REPOSITORY_OFFSITE" copy --from-repo "$RESTIC_REPOSITORY" \
  --from-password-file "$RESTIC_PASSWORD_FILE" --tag preview
for repository in "$RESTIC_REPOSITORY" "$RESTIC_REPOSITORY_OFFSITE"; do
  # Temporary snapshot paths differ each run; retain one history per host/tag.
  restic -r "$repository" forget --tag preview --group-by host,tags --keep-daily 7 --keep-weekly 4 --prune
  restic -r "$repository" check
done
services=()  # the backup is good, so cleanup must not start what the release will
echo 'PASS: Preview backup stored and checked in both repositories'
