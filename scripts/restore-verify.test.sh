#!/usr/bin/env bash
# Regression checks use a new disposable database and scratch files, never the reference.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
SCRIPT="$REPO/scripts/restore-verify.sh"

if [[ ${1:-} == --query-failure ]]; then
  source "$SCRIPT" help >/dev/null
  db=$2 out=$3 failure=$4
  sql() {
    case "$failure:$2" in
      table:*'FROM public."publishers" t;'*|catalog:*'ORDER BY pg_total_relation_size'*|column:*'SELECT attname'*)
        echo "error: injected $failure query failure" >&2; return 1 ;;
    esac
    { echo "$SESSION_PRELUDE"; echo "$2"; } | psqlx "$1"
  }
  cmd_fingerprint "$db" -o "$out"
  exit
fi

source "$SCRIPT" help >/dev/null
init_container
scratch=$(mktemp -d "${TMPDIR:-/tmp/opencode}/restore-verify-test.XXXXXX")
export TESSERA_SNAPSHOT_ROOT="$scratch/snapshots" PG_CONTAINER
SNAP_ROOT=$TESSERA_SNAPSHOT_ROOT
db="tessera_test_$(date -u +%Y%m%d_%H%M%S)_$$"
need_isolated "$db"
created=0
cleanup() {
  if [ "$created" -eq 1 ]; then sql postgres "DROP DATABASE \"$db\";"; fi
}
trap cleanup EXIT
expect_fail() {
  local log=$1; shift
  if "$@" > "$log" 2>&1; then die "expected failure: $*"; fi
}

for out in ../backend/uploads/restore-verify-test ../backend/..; do
  expect_fail "$scratch/path-$(basename "$out").log" bash -c 'cd "$1/backend"; "$2" snapshot --out "$3"' _ "$REPO" "$SCRIPT" "$out"
  grep -Eq 'keep them outside the repo|already exists' "$scratch/path-$(basename "$out").log"
done
echo "PASS snapshot paths: relative uploads and repository root refused"

sql postgres "CREATE DATABASE \"$db\";"
created=1
sql "$db" "CREATE EXTENSION vector;
  CREATE TABLE publishers (id uuid PRIMARY KEY, name text NOT NULL, note text, tags text[], detail jsonb,
                           embedding vector(1024), search tsvector GENERATED ALWAYS AS (to_tsvector('simple', name)) STORED);
  CREATE TABLE child (id integer PRIMARY KEY, publisher_id uuid REFERENCES publishers(id) ON DELETE CASCADE);
  INSERT INTO publishers VALUES ('00000000-0000-0000-0000-000000000001', 'original', NULL, ARRAY['a'], '{\"a\":1}', array_fill(0.1::real, ARRAY[1024])::vector);
  INSERT INTO child VALUES (1, '00000000-0000-0000-0000-000000000001');" >/dev/null
"$SCRIPT" fingerprint "$db" -o "$scratch/before" > "$scratch/before.log" 2>&1
"$SCRIPT" schema "$db" > "$scratch/schema.txt"
cmp "$scratch/before/schema.txt" "$scratch/schema.txt"
"$SCRIPT" schema "$db" --exclude-table publishers > "$scratch/schema-excluded.txt"
if grep -Eq '^(table publishers |column publishers\.|index publishers |constraint publishers )' "$scratch/schema-excluded.txt"; then
  die "schema command did not exclude publishers"
fi
expect_fail "$scratch/schema-bad-exclusion.log" "$SCRIPT" schema "$db" --exclude-table "bad'name"
echo "PASS schema subcommand: fingerprint equality, table exclusion and invalid name refusal"

for failure in table catalog column; do
  expect_fail "$scratch/failure-$failure.log" bash "$REPO/scripts/restore-verify.test.sh" --query-failure "$db" "$scratch/failure-$failure" "$failure"
  [ ! -f "$scratch/failure-$failure/tables.tsv" ] || die "$failure query failure published a partial fingerprint"
done
echo "PASS query failures: table, table catalog and column catalog fail without publishing hashes"

sql "$db" "UPDATE publishers SET note=chr(2);" >/dev/null
"$SCRIPT" fingerprint "$db" -o "$scratch/null-marker" > "$scratch/null-marker.log" 2>&1
expect_fail "$scratch/null-compare.log" "$SCRIPT" compare "$scratch/before" "$scratch/null-marker"
grep -q 'differing columns: note' "$scratch/null-compare.log"
sql "$db" "UPDATE publishers SET note=NULL; ALTER TABLE child DISABLE TRIGGER ALL;" >/dev/null
"$SCRIPT" fingerprint "$db" -o "$scratch/disabled-fk" > "$scratch/disabled-fk.log" 2>&1
expect_fail "$scratch/fk-compare.log" "$SCRIPT" compare "$scratch/before" "$scratch/disabled-fk"
grep -q 'constraint trigger' "$scratch/fk-compare.log"
expect_fail "$scratch/fk-checks.log" "$SCRIPT" checks "$db"
grep -q 'FAIL foreign key triggers' "$scratch/fk-checks.log"
sql "$db" "ALTER TABLE child ENABLE TRIGGER ALL;" >/dev/null
echo "PASS NULL marker and disabled foreign key enforcement detected"

for assignment in "tags=ARRAY['b']" "detail='{\"a\":2}'" "embedding=array_fill(0.2::real, ARRAY[1024])::vector" "name='different'"; do
  sql "$db" "UPDATE publishers SET name='original', tags=ARRAY['a'], detail='{\"a\":1}', embedding=array_fill(0.1::real, ARRAY[1024])::vector;" >/dev/null
  sql "$db" "UPDATE publishers SET $assignment;" >/dev/null
  "${SCRIPT}" fingerprint "$db" -o "$scratch/changed" > "$scratch/changed.log" 2>&1
  expect_fail "$scratch/changed-compare.log" "$SCRIPT" compare "$scratch/before" "$scratch/changed"
  grep -q "differing columns:.*${assignment%%=*}" "$scratch/changed-compare.log"
done
grep -q 'search' "$scratch/changed-compare.log"
echo "PASS arrays, JSONB, vector values and generated columns detected"

mkdir "$scratch/uploads"
printf 'upload fixture\n' > "$scratch/uploads/cover.txt"
export UPLOADS_SRC="$scratch/uploads"
"$SCRIPT" snapshot --db "$db" --out "$scratch/snapshot" > "$scratch/snapshot.log" 2>&1
"$SCRIPT" selftest "$scratch/snapshot" > "$scratch/selftest.log" 2>&1
grep -q 'SELFTEST PASSED' "$scratch/selftest.log"
"$SCRIPT" checks "$db" > "$scratch/checks.log" 2>&1
sql "$db" "DELETE FROM publishers; SELECT count(*) FROM child;" | grep -qx 0
echo "PASS snapshot, restore equality, single-value tamper, uploads and foreign key cascade"
echo "Regression artifacts: $scratch"
