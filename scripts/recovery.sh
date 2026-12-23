#!/usr/bin/env bash
# Encrypted recovery for S01-25. Local config and passwords stay outside the checkout.
set -euo pipefail
umask 077
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
VERIFY="$REPO/scripts/restore-verify.sh"
CONFIG=${TESSERA_RECOVERY_CONFIG:-$HOME/.config/tessera/recovery/config.sh}
TAG=tessera-recovery

die() { echo "error: $*" >&2; exit 1; }
no_overlap() {
  local a b
  a=$(realpath -m "$1") b=$(realpath -m "$2")
  case "$a/" in "$b/"*) die "recovery paths overlap: $a and $b" ;; esac
  case "$b/" in "$a/"*) die "recovery paths overlap: $a and $b" ;; esac
}
outside_repo() { no_overlap "$1" "$REPO"; }
usage() {
  cat <<'EOF'
recovery.sh init local|remote
recovery.sh backup
recovery.sh check local|remote
recovery.sh restore local|remote SNAPSHOT NEW_DIRECTORY NEW_DATABASE

Config: ~/.config/tessera/recovery/config.sh (or TESSERA_RECOVERY_CONFIG).
Required: BACKUP_DB, UPLOADS_SRC, LOCAL_REPOSITORY, REMOTE_REPOSITORY,
RESTIC_PASSWORD_FILE. REMOTE_CONFIRMED=yes records the founder's upload approval.
Optional: RECOVERY_ROOT (default ~/tessera-recovery), PG_CONTAINER, PG_USER,
RCLONE_CONFIG (default ~/.config/rclone/rclone.conf), STACK_ENV (the live stack's env,
default ~/.config/tessera/stack.env; backed up when present).
Runbook: docs/verification/stage-01/recovery.md (private working record).
EOF
}
command=${1:-help}; shift || true
case "$command" in help|-h|--help) usage; exit ;; init|backup|check|restore) ;; *) usage >&2; exit 2 ;; esac
[[ -f "$CONFIG" ]] || die "create the recovery config first: $CONFIG"
outside_repo "$CONFIG"
# This is a trusted, founder-owned shell file, like other local runtime configuration.
source "$CONFIG"
: "${BACKUP_DB:?set BACKUP_DB}" "${UPLOADS_SRC:?set UPLOADS_SRC}" \
  "${LOCAL_REPOSITORY:?set LOCAL_REPOSITORY}" "${REMOTE_REPOSITORY:?set REMOTE_REPOSITORY}" \
  "${RESTIC_PASSWORD_FILE:?set RESTIC_PASSWORD_FILE}"
RECOVERY_ROOT=${RECOVERY_ROOT:-$HOME/tessera-recovery}
RCLONE_CONFIG=${RCLONE_CONFIG:-$HOME/.config/rclone/rclone.conf}
STACK_ENV=${STACK_ENV:-$HOME/.config/tessera/stack.env}
outside_repo "$RESTIC_PASSWORD_FILE"
outside_repo "$RECOVERY_ROOT"
[[ -f "$RESTIC_PASSWORD_FILE" && -s "$RESTIC_PASSWORD_FILE" && ! -L "$RESTIC_PASSWORD_FILE" ]] || die "password file must be a nonempty regular file"
[[ $(stat -c %a "$RESTIC_PASSWORD_FILE") == 600 ]] || die "password file must have mode 600"
[[ "$LOCAL_REPOSITORY" == /* ]] || die "LOCAL_REPOSITORY must be an absolute local path"
outside_repo "$LOCAL_REPOSITORY"
LOCAL_REPOSITORY=$(realpath -m "$LOCAL_REPOSITORY")
RECOVERY_ROOT=$(realpath -m "$RECOVERY_ROOT")
no_overlap "$LOCAL_REPOSITORY" "$RECOVERY_ROOT"
no_overlap "$LOCAL_REPOSITORY" "$UPLOADS_SRC"
no_overlap "$RECOVERY_ROOT" "$UPLOADS_SRC"
for protected in "$LOCAL_REPOSITORY" "$RECOVERY_ROOT" "$UPLOADS_SRC"; do
  no_overlap "$RESTIC_PASSWORD_FILE" "$protected"
done
[[ "$REMOTE_REPOSITORY" != "$LOCAL_REPOSITORY" ]] || die "repositories must be different"
case "$REMOTE_REPOSITORY" in
  rclone:*:*|s3:https://*) ;;
  /*)
    outside_repo "$REMOTE_REPOSITORY"
    REMOTE_REPOSITORY=$(realpath -m "$REMOTE_REPOSITORY")
    [[ "$REMOTE_REPOSITORY" != "$LOCAL_REPOSITORY" ]] || die "repositories must be different"
    for protected in "$LOCAL_REPOSITORY" "$RECOVERY_ROOT" "$(realpath -m "$UPLOADS_SRC")"; do
      no_overlap "$REMOTE_REPOSITORY" "$protected"
    done
    no_overlap "$RESTIC_PASSWORD_FILE" "$REMOTE_REPOSITORY"
    ;;
  *) die "remote must be a restic rclone or HTTPS S3 URL (or a second local path)" ;;
esac
# Drive trash is outside restic retention and cannot be emptied with drive.file scope.
export RCLONE_DRIVE_USE_TRASH=false
export UPLOADS_SRC RESTIC_PASSWORD_FILE RCLONE_CONFIG
[[ -z ${PG_CONTAINER:-} ]] || export PG_CONTAINER
[[ -z ${PG_USER:-} ]] || export PG_USER

select_repository() {
  case "$1" in
    local) SELECTED_REPOSITORY=$LOCAL_REPOSITORY ;;
    remote)
      case "$REMOTE_REPOSITORY" in
        /*) ;;
        *) [[ ${REMOTE_CONFIRMED:-no} == yes ]] || die "founder must confirm the remote before access; set REMOTE_CONFIRMED=yes" ;;
      esac
      SELECTED_REPOSITORY=$REMOTE_REPOSITORY ;;
    *) die "repository must be local or remote" ;;
  esac
}
restic_at() { restic --repo "$1" --password-file "$RESTIC_PASSWORD_FILE" "${@:2}"; }
copy_record() {
  local source=$1 destination=$2
  [[ -e "$source" ]] || die "required backup source is missing: $source"
  # A link could silently omit its target or include the password through a different path.
  [[ -z $(find "$source" -type l -print -quit) ]] || die "backup source contains a symlink: $source"
  case $(realpath -m "$RESTIC_PASSWORD_FILE") in "$(realpath -m "$source")"|"$(realpath -m "$source")"/*) die "password must not be included in the backup" ;; esac
  mkdir -p "$(dirname "$destination")"
  cp -a "$source" "$destination"
  # The manifest is taken from the staged copy, so prove the copy equals the source first.
  diff -r "$source" "$destination" > /dev/null || die "staged copy differs from its source (changed while copying?): $source"
}

case "$command" in
  init)
    [[ $# == 1 ]] || die "usage: init local|remote"
    select_repository "$1"
    restic_at "$SELECTED_REPOSITORY" init
    ;;
  check)
    [[ $# == 1 ]] || die "usage: check local|remote"
    select_repository "$1"
    restic_at "$SELECTED_REPOSITORY" check --read-data
    ;;
  backup)
    [[ $# == 0 ]] || die "usage: backup"
    # Backup only reads: the snapshot tool never writes the database, so the adopted `tessera` is allowed.
    [[ "$BACKUP_DB" =~ ^tessera(_[a-z0-9_]{1,50})?$ ]] || die "BACKUP_DB must be tessera or tessera_*"
    select_repository remote
    mkdir -p "$RECOVERY_ROOT"
    exec 9>"$RECOVERY_ROOT/backup.lock"
    flock -n 9 || die "a recovery backup is already running"
    stage=$(mktemp -d "$RECOVERY_ROOT/backup.XXXXXX")
    echo "Recovery staging: $stage (retained on failure)"
    mkdir -p "$stage/files/working" "$stage/files/access"
    records=(AGENTS.md CLAUDE.md PRODUCT.md docs/agents docs/repo-state.md docs/repo-state docs/verification project-docs .scratch server/.env web/.env.local)
    for record in "${records[@]}"; do copy_record "$REPO/$record" "$stage/files/working/$record"; done
    for record in .env .env.local backend/.env frontend/.env frontend/.env.local infra/aws/terraform.tfstate infra/aws/terraform.tfstate.backup infra/aws/terraform.tfvars; do
      if [[ -e "$REPO/$record" ]]; then copy_record "$REPO/$record" "$stage/files/working/$record"; else echo "Absent optional file: $record"; fi
    done
    copy_record "$CONFIG" "$stage/files/access/config.sh"
    if [[ -f "$STACK_ENV" ]]; then copy_record "$STACK_ENV" "$stage/files/access/stack.env"; else echo "Absent optional env file: $STACK_ENV"; fi
    case "$REMOTE_REPOSITORY" in rclone:*) copy_record "$RCLONE_CONFIG" "$stage/files/access/rclone.conf" ;; esac
    [[ -d "$UPLOADS_SRC" && -z $(find "$UPLOADS_SRC" -type l -print -quit) ]] || die "uploads must be a directory without symlinks"
    "$VERIFY" snapshot --db "$BACKUP_DB" --out "$stage/files/snapshot"
    "$VERIFY" manifest "$stage/files" > "$stage/files.sha256"
    (cd "$stage" && restic_at "$LOCAL_REPOSITORY" backup --tag "$TAG" --group-by host,tags .)
    restic_at "$REMOTE_REPOSITORY" copy --from-repo "$LOCAL_REPOSITORY" --from-password-file "$RESTIC_PASSWORD_FILE" --tag "$TAG"
    # Retention groups ignore the random staging path and leave unrelated snapshots alone.
    for repository in "$LOCAL_REPOSITORY" "$REMOTE_REPOSITORY"; do
      restic_at "$repository" forget --tag "$TAG" --group-by host,tags --keep-daily 7 --keep-weekly 4 --prune
      restic_at "$repository" check
    done
    rm -rf "$stage"
    echo "PASS backup: both repositories; retention 7 daily / 4 weekly"
    ;;
  restore)
    [[ $# == 4 ]] || die "usage: restore local|remote SNAPSHOT NEW_DIRECTORY NEW_DATABASE"
    select_repository "$1"
    snapshot=$2 destination=$(realpath -m "$3") database=$4
    [[ "$database" =~ ^tessera_[a-z0-9_]{1,50}$ ]] || die "restore database must be an isolated tessera_* name"
    [[ "$database" != "$BACKUP_DB" ]] || die "cannot restore over the source database"
    outside_repo "$destination"
    [[ ! -e "$destination" ]] || die "restore directory already exists"
    no_overlap "$destination" "$LOCAL_REPOSITORY"
    no_overlap "$destination" "$UPLOADS_SRC"
    case "$REMOTE_REPOSITORY" in /*) no_overlap "$destination" "$REMOTE_REPOSITORY" ;; esac
    mkdir -p "$destination"
    restic_at "$SELECTED_REPOSITORY" restore "$snapshot" --tag "$TAG" --target "$destination" --verify
    "$VERIFY" check-files "$destination/files" "$destination/files.sha256"
    TESSERA_SNAPSHOT_ROOT="$destination/database-restore" "$VERIFY" restore "$destination/files/snapshot" --name "$database" --verify
    echo "PASS recovery: $database; working records in $destination/files/working"
    ;;
esac
