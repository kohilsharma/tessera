#!/usr/bin/env bash
# Public CLI checks with two temporary restic repositories and an isolated database.
set -euo pipefail
umask 077
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/tessera-recovery-test.XXXXXX")
# A fixture checkout: the scripts run from it, so the test never reads the real env files or records.
FIX="$scratch/repo"
mkdir -p "$FIX"
cp -a "$REPO/scripts" "$FIX/scripts"
git -C "$FIX" init -q && git -C "$FIX" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m fixture
# backend/.env is left absent so the optional-env branch runs; frontend/.env covers the present branch.
RECORDS=(AGENTS.md CLAUDE.md PRODUCT.md docs/agents docs/repo-state.md docs/repo-state docs/verification project-docs .scratch server/.env web/.env.local frontend/.env infra/aws/terraform.tfstate infra/aws/terraform.tfstate.backup infra/aws/terraform.tfvars)
for record in "${RECORDS[@]}"; do
  case "$record" in
    docs/agents|docs/repo-state|docs/verification|project-docs|.scratch) mkdir -p "$FIX/$record"; printf 'fixture %s\n' "$record" > "$FIX/$record/note" ;;
    *) mkdir -p "$(dirname "$FIX/$record")"; printf 'fixture %s\n' "$record" > "$FIX/$record" ;;
  esac
done
SCRIPT="$FIX/scripts/recovery.sh"
VERIFY="$FIX/scripts/restore-verify.sh"
export TESSERA_RECOVERY_CONFIG="$scratch/config.sh"
# The live stack env is outside the checkout; a fixture keeps the real one out of the test backup.
export STACK_ENV="$scratch/stack.env"
printf 'fixture stack env\n' > "$STACK_ENV"
mkdir "$scratch/uploads"
printf 'upload fixture\n' > "$scratch/uploads/cover.txt"
printf 'test-only password\n' > "$scratch/password"
db="tessera_recovery_test_$$"
restored="tessera_recovery_restored_$$"
write_config() {
  cat > "$TESSERA_RECOVERY_CONFIG" <<EOF
BACKUP_DB=$db
UPLOADS_SRC="$scratch/uploads"
LOCAL_REPOSITORY="$scratch/local"
REMOTE_REPOSITORY="$1"
RESTIC_PASSWORD_FILE="$scratch/password"
RECOVERY_ROOT="$scratch/staging"
REMOTE_CONFIRMED=$2
EOF
}
expect_fail() {
  local log=$1 message=$2; shift 2
  if "$@" > "$scratch/$log.log" 2>&1; then echo "FAIL expected refusal: $log"; exit 1; fi
  grep -q "$message" "$scratch/$log.log"
}
write_config "$scratch/uploads/repository" no
expect_fail remote-overlap 'overlap' "$SCRIPT" init remote
[[ ! -e "$scratch/uploads/repository" ]]
echo 'PASS remote repository cannot overlap source uploads'
write_config "$scratch/remote" no
sed -i "s|^RECOVERY_ROOT=.*|RECOVERY_ROOT=\"$scratch/uploads/staging\"|" "$TESSERA_RECOVERY_CONFIG"
expect_fail recursive-staging 'overlap' "$SCRIPT" backup
write_config "$scratch/remote" no
cp "$scratch/password" "$scratch/uploads/password"
sed -i "s|^RESTIC_PASSWORD_FILE=.*|RESTIC_PASSWORD_FILE=\"$scratch/uploads/password\"|" "$TESSERA_RECOVERY_CONFIG"
expect_fail password-upload 'overlap' "$SCRIPT" backup
rm "$scratch/uploads/password"
echo 'PASS staging recursion and password inclusion through uploads refused'

write_config 'rclone:unapproved:repository' no
expect_fail unapproved 'founder must confirm' "$SCRIPT" init remote
echo 'PASS unconfirmed off-host repository is refused before initialization'
write_config "$scratch/remote" no
chmod 644 "$scratch/password"
expect_fail permissions 'mode 600' "$SCRIPT" init local
chmod 600 "$scratch/password"
sed -i 's/^BACKUP_DB=.*/BACKUP_DB=postgres/' "$TESSERA_RECOVERY_CONFIG"
expect_fail not-tessera 'must be tessera' "$SCRIPT" backup
write_config "$scratch/remote" no
expect_fail directory 'already exists' "$SCRIPT" restore local latest "$scratch/uploads" "$restored"
expect_fail database 'cannot restore over the source' "$SCRIPT" restore local latest "$scratch/drill" "$db"
echo 'PASS unsafe password permissions, non-tessera backup and restore destinations refused'

# Different staging paths must still share one retention group.
restic --quiet --repo "$scratch/retention" --password-file "$scratch/password" init
for day in 01 02 03; do
  mkdir "$scratch/day-$day"
  printf '%s' "$day" > "$scratch/day-$day/record"
  (cd "$scratch/day-$day" && restic --quiet --repo "$scratch/retention" --password-file "$scratch/password" backup --tag tessera-recovery --time "2020-01-$day 00:00:00" .)
done
restic --quiet --repo "$scratch/retention" --password-file "$scratch/password" forget --tag tessera-recovery --group-by host,tags --keep-daily 1 --keep-weekly 1 --prune
restic --repo "$scratch/retention" --password-file "$scratch/password" snapshots --json > "$scratch/retained.json"
python3 -c 'import json,sys; assert len(json.load(open(sys.argv[1]))) == 1' "$scratch/retained.json"
echo 'PASS retention groups snapshots across changing staging directories'

PG_CONTAINER=${PG_CONTAINER:-$(docker compose -f "$REPO/docker-compose.yml" ps -q postgres)}
export PG_CONTAINER
sql() { docker exec -i "$PG_CONTAINER" psql -U tessera -d "$1" -X -q -v ON_ERROR_STOP=1 -Atc "$2"; }
created=0
cleanup() {
  if [[ "$created" == 1 ]]; then sql postgres "DROP DATABASE \"$db\";"; fi
  TESSERA_SNAPSHOT_ROOT="$scratch/drill/database-restore" "$VERIFY" drop "$restored" >/dev/null 2>&1 || true
}
# Keep the scratch tree (logs) only when a check failed.
trap 'status=$?; cleanup; [[ $status == 0 ]] && rm -rf "$scratch"' EXIT
sql postgres "CREATE DATABASE \"$db\";"
created=1
sql "$db" "CREATE EXTENSION vector;
CREATE TABLE publishers (id uuid PRIMARY KEY, name text, detail jsonb, tags text[], embedding vector(1024));
INSERT INTO publishers VALUES ('00000000-0000-0000-0000-000000000001', 'original', '{\"a\":1}', ARRAY['a'], array_fill(0.1::real,ARRAY[1024])::vector);"
"$SCRIPT" init local > "$scratch/init-local.log" 2>&1
"$SCRIPT" init remote > "$scratch/init-remote.log" 2>&1
"$SCRIPT" backup > "$scratch/backup.log" 2>&1
"$SCRIPT" check local > "$scratch/check-local.log" 2>&1
"$SCRIPT" check remote > "$scratch/check-remote.log" 2>&1
"$SCRIPT" restore remote latest "$scratch/drill" "$restored" > "$scratch/restore.log" 2>&1
grep -q 'RESULT: fingerprints are equal' "$scratch/restore.log"
grep -q 'Absent optional file: backend/.env' "$scratch/backup.log"
cmp "$STACK_ENV" "$scratch/drill/files/access/stack.env"
cmp "$scratch/uploads/cover.txt" "$scratch/drill/files/snapshot/uploads/cover.txt"
for record in "${RECORDS[@]}"; do
  diff -r "$FIX/$record" "$scratch/drill/files/working/$record" > /dev/null
done
[[ ! -e "$scratch/drill/files/access/password" && ! -e "$scratch/drill/files/access/restic-password" ]]
! grep -rqF "$(cat "$scratch/password")" "$scratch/drill/files"
[[ -z $(find "$scratch/staging" -mindepth 1 -maxdepth 1 -type d -name 'backup.*' -print) ]]
echo 'PASS both repositories checked; remote restore matches database, uploads and working records'

# A failed copy must not report success or delete plaintext needed for retry.
write_config "$scratch/missing-remote" no
expect_fail failed-copy 'repository does not exist' "$SCRIPT" backup
[[ -n $(find "$scratch/staging" -mindepth 1 -maxdepth 1 -type d -name 'backup.*' -print) ]]
echo 'PASS failed remote delivery retains staging and reports failure'

printf 'changed' >> "$scratch/drill/files/working/PRODUCT.md"
expect_fail file-tamper 'FAIL files' "$VERIFY" check-files "$scratch/drill/files" "$scratch/drill/files.sha256"
sql "$restored" "UPDATE publishers SET name='changed';"
"$VERIFY" fingerprint "$restored" -o "$scratch/tampered" > "$scratch/tampered.log" 2>&1
expect_fail database-tamper 'fingerprints DIFFER' "$VERIFY" compare "$scratch/drill/files/snapshot/fingerprint" "$scratch/tampered"
echo 'PASS file and database tampering detected'
echo "PASS recovery.test.sh"
