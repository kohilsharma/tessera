#!/usr/bin/env bash
# Snapshot, restore and fingerprint the Tessera reference database (stage 01, S01-01).
#
# Everything runs through `docker exec` on the Compose Postgres container, so the host
# needs no psql or pg_dump. Run `scripts/restore-verify.sh help` for usage. The long form
# lives in docs/verification/stage-01/restore.md (gitignored, founder's checkout).
#
# Rules this script keeps:
#   - The reference database `tessera` is only ever read. Restores, clones and drops
#     refuse that name and any name outside ^tessera_[a-z0-9_]+$.
#   - A fingerprint hashes every row with an order-independent sum, so memory stays
#     bounded however large a table is, and a restore into a different physical order
#     still compares equal.
#
# shortcut: hashes are the sum of the first 64 bits of md5 per row/column. Two different
# single-value changes cancelling each other exactly is a 2^-64 event; use sha256-based
# 128-bit halves if this ever guards something adversarial.
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
PG_USER=${PG_USER:-tessera}
SNAP_ROOT=${TESSERA_SNAPSHOT_ROOT:-$HOME/tessera-snapshots}
REFERENCE_DB=tessera
JOBS=${FINGERPRINT_JOBS:-4}
[[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || { echo "error: FINGERPRINT_JOBS must be a positive integer" >&2; exit 1; }
UPLOADS_SRC=${UPLOADS_SRC:-$REPO/backend/uploads}
ISOLATED_RE='^tessera_[a-z0-9_]{1,50}$'

die() { echo "error: $*" >&2; exit 1; }
note() { echo "[$(date -u +%H:%M:%S)] $*" >&2; }

init_container() {
  if [ -z "${PG_CONTAINER:-}" ]; then
    PG_CONTAINER=$(docker compose -f "$REPO/docker-compose.yml" ps -q postgres 2>/dev/null || true)
  fi
  [ -n "$PG_CONTAINER" ] || die "Compose postgres is not running (docker compose up -d), or set PG_CONTAINER"
}

# psql against database $1; the rest are psql args. Unaligned, tab separated, quiet.
# Session settings pin every text rendering a hash depends on.
SESSION_PRELUDE="SET TimeZone='UTC'; SET extra_float_digits=3; SET DateStyle='ISO, MDY'; SET IntervalStyle='postgres'; SET bytea_output='hex'; SET lc_messages='C';"
psqlx() {
  local db=$1; shift
  docker exec -i -e "PGOPTIONS=-c statement_timeout=0" "$PG_CONTAINER" \
    psql -U "$PG_USER" -d "$db" -X -q -v ON_ERROR_STOP=1 -At -F $'\t' "$@"
}
sql() { # sql DB "statement": run one statement with the session prelude
  local db=$1; shift
  { echo "$SESSION_PRELUDE"; echo "$1"; } | psqlx "$db"
}

need_isolated() {
  [ "$1" != "$REFERENCE_DB" ] || die "refusing to touch the reference database '$REFERENCE_DB'"
  [[ "$1" =~ $ISOLATED_RE ]] || die "database name '$1' must match $ISOLATED_RE"
}

# This tool marks every database it creates by writing restores/<name>/meta.tsv, and drop
# refuses a name without one, so a hand-made tessera_* database cannot be dropped by mistake.
restore_dir() { echo "$SNAP_ROOT/restores/$1"; }
need_made_here() {
  need_isolated "$1"
  [ -f "$(restore_dir "$1")/meta.tsv" ] || die "$1 was not created by this tool (no $(restore_dir "$1")/meta.tsv); drop it by hand if you are sure"
}

# --- fingerprint -------------------------------------------------------------

elapsed() { awk -v a="$EPOCHREALTIME" -v b="$1" 'BEGIN { printf "%.1f", a - b }'; }

# 64 bits of md5 as an exact numeric: summing these is order independent and streams.
hash_of() { echo "(('x'||substr(md5($1),1,16))::bit(64)::bigint)::numeric"; }

# fp_schema DB OUT_FILE EXCLUDE_ARRAY_LITERAL
fp_schema() {
  local db=$1 out=$2 excl=$3
  {
    echo "$SESSION_PRELUDE"
    cat <<SQL
\set excl '$excl'
SELECT line FROM (
  SELECT 'extension '||extname||' '||extversion AS line FROM pg_extension
  UNION ALL
  SELECT 'table '||c.relname||' kind='||c.relkind::text||coalesce(' options='||c.reloptions::text,'')
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'column '||c.relname||'.'||a.attname||' '||format_type(a.atttypid,a.atttypmod)
         ||CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
         ||CASE WHEN a.attidentity<>'' THEN ' identity='||a.attidentity::text ELSE '' END
         ||CASE WHEN a.attgenerated<>'' THEN ' generated as '||pg_get_expr(d.adbin,d.adrelid)
                WHEN d.adbin IS NOT NULL THEN ' default '||pg_get_expr(d.adbin,d.adrelid) ELSE '' END
    FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
   WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped
     AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  -- pg_dump/pg_restore re-parse CHECK text, so the same enum check reads back as
  -- ANY ((ARRAY['a'::varchar])::text[]) on the original and ANY (ARRAY[('a'::varchar)::text])
  -- on a restore. Fold both to the first form so the fingerprint compares meaning.
  SELECT 'constraint '||c.relname||' '||k.conname||' '||
         regexp_replace(regexp_replace(pg_get_constraintdef(k.oid),
           '\(((''[^'']*''::character varying))\)::text', '\1', 'g'),
           'ANY \(ARRAY\[([^\]]*)\]\)', 'ANY ((ARRAY[\1])::text[])', 'g')
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'index '||t.relname||' '||ic.relname||' valid='||i.indisvalid||' '||pg_get_indexdef(i.indexrelid)
    FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_class t ON t.oid=i.indrelid
    JOIN pg_namespace n ON n.oid=t.relnamespace
   WHERE n.nspname='public' AND t.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'sequence '||sequencename||' '||data_type::text||' inc='||increment_by||' min='||min_value||' max='||max_value||' cycle='||cycle
    FROM pg_sequences WHERE schemaname='public'
     AND sequencename <> ALL(ARRAY(SELECT x||'_id_seq' FROM unnest(:'excl'::text[]) x))
  UNION ALL
  SELECT 'trigger '||c.relname||' enabled='||t.tgenabled::text||' '||pg_get_triggerdef(t.oid)
    FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE NOT t.tgisinternal AND n.nspname='public' AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  -- Internal trigger names contain OIDs that change on restore; identify them by constraint and event.
  SELECT 'constraint trigger '||kc.relname||'.'||k.conname||' on '||c.relname||' type='||t.tgtype
         ||' function='||p.proname||' enabled='||t.tgenabled::text
    FROM pg_trigger t JOIN pg_constraint k ON k.oid=t.tgconstraint
    JOIN pg_class kc ON kc.oid=k.conrelid JOIN pg_class c ON c.oid=t.tgrelid
    JOIN pg_namespace n ON n.oid=kc.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid
   WHERE t.tgisinternal AND n.nspname='public' AND kc.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'view '||viewname||' '||regexp_replace(definition,'\s+',' ','g') FROM pg_views WHERE schemaname='public'
  UNION ALL
  SELECT 'function '||regexp_replace(pg_get_functiondef(p.oid),'\s+',' ','g')
    FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname='public' AND p.prokind IN ('f','p')
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')
  UNION ALL
  SELECT 'enum '||t.typname||' '||string_agg(e.enumlabel,',' ORDER BY e.enumsortorder)
    FROM pg_type t JOIN pg_enum e ON e.enumtypid=t.oid JOIN pg_namespace n ON n.oid=t.typnamespace
   WHERE n.nspname='public' GROUP BY t.typname
) s ORDER BY line COLLATE "C";
SQL
  } | psqlx "$db" > "$out"
}

# fp_table DB TABLE OUTDIR: one line of table hashes, one line per column hash.
fp_table() {
  local db=$1 t=$2 out=$3 c expr row="" sel="" i=0 started
  local -a cols f
  started=$EPOCHREALTIME
  local names
  names=$(sql "$db" "SELECT attname FROM pg_attribute WHERE attrelid='public.\"$t\"'::regclass AND attnum>0 AND NOT attisdropped ORDER BY attname COLLATE \"C\";") || exit 1
  mapfile -t cols <<<"$names"
  [ -n "$names" ] || die "no columns for $t"
  for c in "${cols[@]}"; do
    expr="coalesce(to_json(t.\"$c\"::text)::text, 'null')"
    row+="${row:+, }t.\"$c\"::text"
    sel+=", coalesce(sum($(hash_of "$expr")),0)"
  done
  local res
  res=$(sql "$db" "SELECT count(*), coalesce(sum($(hash_of "json_build_array($row)::text")),0)$sel FROM public.\"$t\" t;") || exit 1
  IFS=$'\t' read -r -a f <<<"$res"
  printf '%s\t%s\t%s\n' "$t" "${f[0]}" "${f[1]}" > "$out/tables/$t.tsv"
  : > "$out/columns/$t.tsv"
  for c in "${cols[@]}"; do
    i=$((i + 1))
    printf '%s\t%s\t%s\n' "$t" "$c" "${f[$((i + 1))]}" >> "$out/columns/$t.tsv"
  done
  printf '%s\t%s\n' "$t" "$(elapsed "$started")" > "$out/timings/$t.tsv"
}

# Evidence snapshot digests (per EvidenceSet) and vector statistics; both are compared.
fp_extras() {
  local db=$1 out=$2 excl=$3
  if sql "$db" "SELECT to_regclass('public.evidence_sets') IS NOT NULL AND to_regclass('public.evidence_set_articles') IS NOT NULL;" | grep -q t; then
    sql "$db" "SELECT es.id, md5(to_jsonb(es)::text), count(a.\"evidenceSetId\"), coalesce(md5(string_agg(to_jsonb(a)::text, E'\\n' ORDER BY a.\"evidenceId\")),'-')
               FROM evidence_sets es LEFT JOIN evidence_set_articles a ON a.\"evidenceSetId\"=es.id GROUP BY es.id ORDER BY es.id;" > "$out/evidence.tsv"
  else
    : > "$out/evidence.tsv"
  fi
  : > "$out/vectors.tsv"
  local rows r t c
  rows=$(sql "$db" "SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_type ty ON ty.oid=a.atttypid WHERE n.nspname='public' AND c.relkind='r' AND ty.typname='vector' AND a.attnum>0 AND NOT a.attisdropped
                    ORDER BY 1,2;")
  while IFS=$'\t' read -r t c; do
    [ -n "$t" ] || continue
    sql "$db" "SELECT '$t.$c', count(*), count(\"$c\"), count(*)-count(\"$c\"),
                      coalesce(string_agg(DISTINCT vector_dims(\"$c\")::text, ','),'-')
               FROM public.\"$t\";" >> "$out/vectors.tsv"
  done <<<"$rows"
  sql "$db" "SELECT sequencename, coalesce(last_value::text,'-') FROM pg_sequences WHERE schemaname='public'
             AND sequencename <> ALL(ARRAY(SELECT x||'_id_seq' FROM unnest('$excl'::text[]) x)) ORDER BY 1;" > "$out/sequences.tsv"
}

cmd_fingerprint() {
  local db="" out="" excl_list=()
  while [ $# -gt 0 ]; do
    case $1 in
      -o|--out) out=${2:?-o needs a directory}; shift 2 ;;
      --exclude-table) excl_list+=("${2:?--exclude-table needs a name}"); shift 2 ;;
      -*) die "unknown option $1" ;;
      *) db=$1; shift ;;
    esac
  done
  [ -n "$db" ] || die "usage: fingerprint DB [-o DIR] [--exclude-table T]..."
  [ -n "$out" ] || out="$SNAP_ROOT/fingerprints/${db}_$(date -u +%Y%m%dT%H%M%SZ)"
  init_container
  local excl="{$(IFS=,; echo "${excl_list[*]:-}")}"
  # Only replace a directory an earlier fingerprint made; never wipe an arbitrary path.
  if [ -e "$out" ]; then
    [ -f "$out/meta.tsv" ] && [ -f "$out/tables.tsv" ] || die "$out exists and is not a fingerprint directory; refusing to remove it"
    rm -rf "$out"
  fi
  mkdir -p "$out"/{tables,columns,timings}
  local started=$EPOCHREALTIME t failed=0 names pid
  local -a tables pids=()
  note "fingerprint $db -> $out"
  fp_schema "$db" "$out/schema.txt" "$excl"
  names=$(sql "$db" "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname <> ALL('$excl'::text[]) ORDER BY pg_total_relation_size(c.oid) DESC, 1;") || die "could not list tables"
  [ -n "$names" ] || die "no tables to fingerprint"
  mapfile -t tables <<<"$names"
  for t in "${tables[@]}"; do
    if [ "${#pids[@]}" -ge "$JOBS" ]; then
      wait "${pids[0]}" || failed=1
      pids=("${pids[@]:1}")
    fi
    ( fp_table "$db" "$t" "$out" ) &
    pids+=("$!")
  done
  for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
  [ "$failed" -eq 0 ] || die "fingerprint failed for at least one table"
  for t in "${tables[@]}"; do
    [ -s "$out/tables/$t.tsv" ] && [ -s "$out/columns/$t.tsv" ] || die "incomplete fingerprint for $t"
  done
  cat "$out"/tables/*.tsv | LC_ALL=C sort > "$out/tables.tsv"
  cat "$out"/columns/*.tsv | LC_ALL=C sort > "$out/columns.tsv"
  cat "$out"/timings/*.tsv | LC_ALL=C sort > "$out/timings.tsv"
  rm -rf "$out"/tables "$out"/columns "$out"/timings
  fp_extras "$db" "$out" "$excl"
  printf 'database\t%s\nexcluded\t%s\nelapsed_seconds\t%s\n' "$db" "$excl" "$(elapsed "$started")" > "$out/meta.tsv"
  printf 'schema_sha256\t%s\n' "$(sha256sum < "$out/schema.txt" | cut -d' ' -f1)" >> "$out/meta.tsv"
  note "fingerprint done in $(awk -F'\t' '$1=="elapsed_seconds"{print $2}' "$out/meta.tsv")s: $(wc -l < "$out/tables.tsv") tables, $(awk -F'\t' '{s+=$2} END{print s}' "$out/tables.tsv") rows"
  echo "$out"
}

# schema DB [--exclude-table T]...: the fingerprint's schema.txt alone, on stdout (S01-02 adoption check).
cmd_schema() {
  local db="" excl_list=() tmp
  while [ $# -gt 0 ]; do
    case $1 in
      --exclude-table)
        [[ "${2:?--exclude-table needs a name}" =~ ^[A-Za-z0-9_]+$ ]] || die "bad table name '$2'"
        excl_list+=("$2"); shift 2 ;;
      -*) die "unknown option $1" ;;
      *) db=$1; shift ;;
    esac
  done
  [ -n "$db" ] || die "usage: schema DB [--exclude-table T]..."
  init_container
  tmp=$(mktemp)
  fp_schema "$db" "$tmp" "{$(IFS=,; echo "${excl_list[*]:-}")}" || { rm -f "$tmp"; die "could not read the schema of $db"; }
  cat "$tmp"; rm -f "$tmp"
}

# --- compare -----------------------------------------------------------------

cmd_compare() {
  [ $# -eq 2 ] || die "usage: compare FINGERPRINT_DIR_A FINGERPRINT_DIR_B"
  local a=$1 b=$2 differ=0
  [ -f "$a/tables.tsv" ] && [ -f "$b/tables.tsv" ] || die "both arguments must be fingerprint directories"
  echo "== schema ($(basename "$a") vs $(basename "$b"))"
  if diff -u --label "A:$a" --label "B:$b" "$a/schema.txt" "$b/schema.txt"; then echo "identical ($(wc -l < "$a/schema.txt") catalog lines)"; else differ=1; fi
  echo "== tables"
  local report
  report=$(awk -F'\t' -v OFS='\t' '
    FILENAME==ARGV[1] { ar[$1]=$2; ah[$1]=$3; next }
    { br[$1]=$2; bh[$1]=$3 }
    END {
      for (t in ar) all[t]=1; for (t in br) all[t]=1
      for (t in all) {
        if (!(t in br)) print t, "only in A (" ar[t] " rows)"
        else if (!(t in ar)) print t, "only in B (" br[t] " rows)"
        else if (ar[t] != br[t]) print t, "row count " ar[t] " -> " br[t]
        else if (ah[t] != bh[t]) print t, "same row count (" ar[t] "), content differs"
      }
    }' "$a/tables.tsv" "$b/tables.tsv" | LC_ALL=C sort)
  if [ -n "$report" ]; then
    differ=1
    while IFS=$'\t' read -r t what; do
      echo "  $t: $what"
      local cols
      cols=$(awk -F'\t' -v t="$t" 'FILENAME==ARGV[1]{ if($1==t) a[$2]=$3; next } $1==t { if(!($2 in a)) print $2 " (only in B)"; else if(a[$2]!=$3) print $2; delete a[$2] } END{ for(c in a) print c " (only in A)" }' "$a/columns.tsv" "$b/columns.tsv" | LC_ALL=C sort | paste -sd, -)
      [ -z "$cols" ] || echo "      differing columns: $cols"
    done <<<"$report"
  else
    echo "identical ($(wc -l < "$a/tables.tsv") tables, $(awk -F'\t' '{s+=$2} END{print s}' "$a/tables.tsv") rows)"
  fi
  local f
  for f in evidence vectors sequences; do
    echo "== $f"
    if diff -u --label "A:$f" --label "B:$f" "$a/$f.tsv" "$b/$f.tsv"; then echo "identical ($(wc -l < "$a/$f.tsv") lines)"; else differ=1; fi
  done
  if [ "$differ" -eq 0 ]; then echo "RESULT: fingerprints are equal"; else echo "RESULT: fingerprints DIFFER"; return 1; fi
}

# --- checks ------------------------------------------------------------------

# Integrity checks on one database. Prints PASS/FAIL lines, exits 1 on any FAIL.
cmd_checks() {
  [ $# -ge 1 ] || die "usage: checks DB"
  local db=$1 bad=0 n line
  init_container
  n=$(sql "$db" "SELECT count(*) FROM pg_constraint k JOIN pg_namespace ns ON ns.oid=k.connamespace WHERE ns.nspname='public' AND NOT k.convalidated;")
  [ "$n" = 0 ] && echo "PASS constraints: all validated" || { echo "FAIL constraints: $n not validated"; bad=1; }
  n=$(sql "$db" "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid JOIN pg_namespace ns ON ns.oid=c.relnamespace WHERE ns.nspname='public' AND NOT i.indisvalid;")
  [ "$n" = 0 ] && echo "PASS indexes: all valid" || { echo "FAIL indexes: $n invalid"; bad=1; }
  n=$(sql "$db" "SELECT count(*) FROM pg_trigger t JOIN pg_constraint k ON k.oid=t.tgconstraint
                 JOIN pg_namespace ns ON ns.oid=k.connamespace
                 WHERE ns.nspname='public' AND k.contype='f' AND t.tgenabled NOT IN ('O','A');")
  [ "$n" = 0 ] && echo "PASS foreign key triggers: all enabled for ordinary writes" || { echo "FAIL foreign key triggers: $n disabled for ordinary writes"; bad=1; }
  # UUID integrity: uuid columns are type-enforced, so a malformed id cannot exist; the
  # fingerprint proves the ids are the same ones, and the orphan scan below proves they join.
  n=$(sql "$db" "SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND data_type='uuid';")
  echo "INFO uuid: $n uuid-typed columns (well-formed by type; this is not a pass/fail test)"
  local rows t c
  # Foreign-key orphans, one query per constraint, built from the catalog.
  rows=$(sql "$db" "SELECT k.conname, c.relname,
      'SELECT count(*) FROM public.\"'||c.relname||'\" c WHERE ('||string_agg('c.\"'||ca.attname||'\" IS NOT NULL', ' AND ' ORDER BY u.ord)||') AND NOT EXISTS (SELECT 1 FROM public.\"'||p.relname||'\" p WHERE '||string_agg('p.\"'||pa.attname||'\" = c.\"'||ca.attname||'\"', ' AND ' ORDER BY u.ord)||')'
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_class p ON p.oid=k.confrelid
    JOIN pg_namespace ns ON ns.oid=c.relnamespace
    CROSS JOIN LATERAL unnest(k.conkey, k.confkey) WITH ORDINALITY AS u(ck, fk, ord)
    JOIN pg_attribute ca ON ca.attrelid=c.oid AND ca.attnum=u.ck
    JOIN pg_attribute pa ON pa.attrelid=p.oid AND pa.attnum=u.fk
    WHERE k.contype='f' AND ns.nspname='public' GROUP BY k.conname, c.relname, p.relname ORDER BY 2,1;")
  local fks=0 orphans=0 name tbl q
  while IFS=$'\t' read -r name tbl q; do
    [ -n "$name" ] || continue
    fks=$((fks + 1))
    n=$(sql "$db" "$q")
    if [ "$n" != 0 ]; then echo "FAIL orphans: $tbl.$name has $n orphan rows"; orphans=$((orphans + 1)); bad=1; fi
  done <<<"$rows"
  [ "$orphans" -eq 0 ] && echo "PASS foreign keys: $fks constraints, 0 orphan rows"
  # Vectors: dimension of every non-null value must match the column's declared width.
  rows=$(sql "$db" "SELECT c.relname, a.attname, a.atttypmod FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace ns ON ns.oid=c.relnamespace
                    JOIN pg_type ty ON ty.oid=a.atttypid WHERE ns.nspname='public' AND c.relkind='r' AND ty.typname='vector' AND a.attnum>0 AND NOT a.attisdropped ORDER BY 1,2;")
  local dim
  while IFS=$'\t' read -r t c dim; do
    [ -n "$t" ] || continue
    line=$(sql "$db" "SELECT count(*), count(\"$c\"), count(*) FILTER (WHERE \"$c\" IS NOT NULL AND vector_dims(\"$c\") <> $dim) FROM public.\"$t\";")
    IFS=$'\t' read -r total nonnull wrong <<<"$line"
    if [ "$wrong" = 0 ]; then echo "PASS vector $t.$c: vector($dim), $nonnull of $total rows set, $((total - nonnull)) null"
    else echo "FAIL vector $t.$c: $wrong rows with a dimension other than $dim"; bad=1; fi
  done <<<"$rows"
  # EvidenceSets: the stored articleCount must equal the frozen rows, and no row may be orphaned.
  if [ "$(sql "$db" "SELECT to_regclass('public.evidence_sets') IS NOT NULL;")" = t ]; then
    line=$(sql "$db" "SELECT count(*), count(*) FILTER (WHERE es.\"articleCount\" <> x.n), count(*) FILTER (WHERE es.\"contentHash\" !~ '^[0-9a-f]{64}\$')
                      FROM evidence_sets es LEFT JOIN LATERAL (SELECT count(*) n FROM evidence_set_articles a WHERE a.\"evidenceSetId\"=es.id) x ON true;")
    local sets cmis hlen
    IFS=$'\t' read -r sets cmis hlen <<<"$line"
    if [ "$cmis" = 0 ] && [ "$hlen" = 0 ]; then echo "PASS evidence sets: $sets sets, articleCount matches frozen rows, contentHash is 64 hex"
    else echo "FAIL evidence sets: $cmis count mismatches, $hlen malformed hashes of $sets"; bad=1; fi
  fi
  [ "$bad" -eq 0 ] || { echo "RESULT: checks FAILED"; return 1; }
  echo "RESULT: checks passed"
}

# --- files -------------------------------------------------------------------

manifest_of() { (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum); }

cmd_check_files() {
  [ $# -eq 2 ] || die "usage: check-files DIR MANIFEST"
  [ -d "$1" ] || die "no such directory: $1"
  if diff <(manifest_of "$1") "$2" >/dev/null; then echo "PASS files: $(wc -l < "$2") files match $2"
  else echo "FAIL files: $1 differs from $2"; diff <(manifest_of "$1") "$2" | head -20; return 1; fi
}

# --- snapshot / restore ------------------------------------------------------

cmd_snapshot() {
  local db=$REFERENCE_DB out="" allow_active=0
  while [ $# -gt 0 ]; do
    case $1 in
      --db) db=${2:?--db needs a name}; shift 2 ;;
      --out) out=${2:?--out needs a directory}; shift 2 ;;
      --allow-active) allow_active=1; shift ;;
      *) die "unknown option $1" ;;
    esac
  done
  [ -n "$out" ] || out="$SNAP_ROOT/$(date -u +%Y%m%dT%H%M%SZ)"
  out=$(realpath -m "$out")
  [ ! -e "$out" ] || die "$out already exists"
  case "$out" in "$REPO"|"$REPO"/*) die "snapshots hold user data and password hashes: keep them outside the repo" ;; esac
  init_container
  local active
  active=$(sql "$db" "SELECT count(*) FROM pg_stat_activity WHERE datname='$db' AND pid<>pg_backend_pid() AND backend_type='client backend';")
  if [ "$active" != 0 ] && [ "$allow_active" -eq 0 ]; then
    die "$active other session(s) are connected to $db: stop the API and worker first (or --allow-active)"
  fi
  mkdir -p "$out"; chmod 700 "$out"
  {
    echo "created_utc	$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "database	$db"
    echo "git_head	$(git -C "$REPO" rev-parse HEAD)"
    echo "postgres	$(sql "$db" "SELECT version();")"
    echo "extensions	$(sql "$db" "SELECT string_agg(extname||' '||extversion, ', ' ORDER BY extname) FROM pg_extension;")"
  } > "$out/meta.tsv"
  note "fingerprint before dump"
  cmd_fingerprint "$db" -o "$out/fingerprint-before" >/dev/null
  note "pg_dump -Fc $db"
  docker exec "$PG_CONTAINER" pg_dump -U "$PG_USER" -d "$db" -Fc --no-owner --no-privileges > "$out/db.dump"
  [ -d "$UPLOADS_SRC" ] || die "uploads directory $UPLOADS_SRC not found (set UPLOADS_SRC)"
  note "copy uploads"
  manifest_of "$UPLOADS_SRC" > "$out/uploads.sha256"
  cp -a "$UPLOADS_SRC" "$out/uploads"
  cmd_check_files "$out/uploads" "$out/uploads.sha256" >&2
  note "fingerprint after dump"
  cmd_fingerprint "$db" -o "$out/fingerprint-after" >/dev/null
  if ! cmd_compare "$out/fingerprint-before" "$out/fingerprint-after" > "$out/before-after.txt"; then
    cat "$out/before-after.txt" >&2; die "the database changed during the snapshot; the dump is not trustworthy"
  fi
  mv "$out/fingerprint-after" "$out/fingerprint"; rm -rf "$out/fingerprint-before"
  printf 'dump_bytes\t%s\ndump_sha256\t%s\n' "$(stat -c %s "$out/db.dump")" "$(sha256sum "$out/db.dump" | cut -d' ' -f1)" >> "$out/meta.tsv"
  note "snapshot ready: $out ($(du -sh "$out" | cut -f1))"
  echo "$out"
}

# restore SNAPSHOT [--name NAME] [--verify]: new isolated database plus uploads directory.
cmd_restore() {
  [ $# -ge 1 ] || die "usage: restore SNAPSHOT_DIR [--name NAME] [--verify]"
  local snap=$1 name="" verify=0; shift
  while [ $# -gt 0 ]; do
    case $1 in
      --name) name=${2:?--name needs a value}; shift 2 ;;
      --verify) verify=1; shift ;;
      *) die "unknown option $1" ;;
    esac
  done
  [ -f "$snap/db.dump" ] || die "$snap is not a snapshot (no db.dump)"
  [ -n "$name" ] || name="tessera_restore_$(date -u +%Y%m%d_%H%M%S)"
  need_isolated "$name"
  init_container
  [ -z "$(sql postgres "SELECT 1 FROM pg_database WHERE datname='$name';")" ] || die "database $name already exists"
  local started=$EPOCHREALTIME
  note "create database $name and pg_restore"
  sql postgres "CREATE DATABASE \"$name\";"
  if ! docker exec -i "$PG_CONTAINER" pg_restore -U "$PG_USER" -d "$name" --no-owner --no-privileges --exit-on-error < "$snap/db.dump"; then
    sql postgres "DROP DATABASE \"$name\";" || true
    die "pg_restore failed; $name dropped"
  fi
  local dir; dir=$(restore_dir "$name")
  [ ! -e "$dir" ] || { sql postgres "DROP DATABASE \"$name\";" || true; die "$dir already exists; restored database $name dropped"; }
  mkdir -p "$dir"
  cp -a "$snap/uploads" "$dir/uploads"
  cp "$snap/uploads.sha256" "$dir/uploads.sha256"
  printf 'restored_from\t%s\nrestore_seconds\t%s\n' "$snap" "$(elapsed "$started")" > "$dir/meta.tsv"
  note "restored $name in $(awk -F'\t' '$1=="restore_seconds"{print $2}' "$dir/meta.tsv")s; uploads in $dir/uploads"
  if [ "$verify" -eq 1 ]; then
    local fp="$dir/fingerprint"
    cmd_fingerprint "$name" -o "$fp" >/dev/null
    cmd_compare "$snap/fingerprint" "$fp"
    cmd_checks "$name"
    cmd_check_files "$dir/uploads" "$snap/uploads.sha256"
  fi
  echo "$name"
}

cmd_template() { # template SNAPSHOT [NAME]: restore, verify, leave idle for CREATE DATABASE ... TEMPLATE
  [ $# -ge 1 ] || die "usage: template SNAPSHOT_DIR [NAME]"
  local snap=$1 name=${2:-tessera_ref_$(date -u +%Y%m%d_%H%M%S)}
  [[ "$name" == tessera_ref_* ]] || die "template names start with tessera_ref_"
  cmd_restore "$snap" --name "$name" --verify >&2
  echo "template database: $name   (clone with: scripts/restore-verify.sh clone $name tessera_<case>)"
}

cmd_clone() { # clone TEMPLATE NEW
  [ $# -eq 2 ] || die "usage: clone TEMPLATE_DB NEW_DB"
  need_isolated "$1"; need_isolated "$2"
  [ ! -e "$(restore_dir "$2")" ] || die "$(restore_dir "$2") already exists"
  init_container
  sql postgres "CREATE DATABASE \"$2\" TEMPLATE \"$1\";" || die "clone failed (is something connected to $1?)"
  mkdir -p "$(restore_dir "$2")"
  printf 'cloned_from\t%s\n' "$1" > "$(restore_dir "$2")/meta.tsv"
  [ ! -d "$(restore_dir "$1")/uploads" ] || cp -a "$(restore_dir "$1")/uploads" "$(restore_dir "$2")/uploads"
  echo "$2"
}

cmd_drop() { # drop NAME
  [ $# -eq 1 ] || die "usage: drop DB"
  need_made_here "$1"
  init_container
  sql postgres "DROP DATABASE IF EXISTS \"$1\";"
  rm -rf "$(restore_dir "$1")"
  note "dropped $1"
}

# Tamper with one value of a clone: the proof that a fingerprint comparison notices.
cmd_tamper() {
  [ $# -eq 1 ] || die "usage: tamper DB"
  need_isolated "$1"
  init_container
  sql "$1" "UPDATE publishers SET name = name || 'x' WHERE id = (SELECT id FROM publishers ORDER BY id LIMIT 1) RETURNING id, name;"
}

# selftest SNAPSHOT: restore, prove equal, change one value, prove it is reported, drop.
cmd_selftest() {
  [ $# -eq 1 ] || die "usage: selftest SNAPSHOT_DIR"
  local snap=$1
  # Global, not local: the EXIT trap runs after this function has returned or died.
  SELFTEST_DB="tessera_selftest_$(date -u +%Y%m%d_%H%M%S)"
  local name=$SELFTEST_DB
  # Leave nothing behind on failure; a successful run drops explicitly below.
  trap '(cmd_drop "$SELFTEST_DB") 2>/dev/null || true' EXIT
  cmd_restore "$snap" --name "$name" --verify
  echo "--- tamper: one value in $name"
  cmd_tamper "$name"
  local fp
  fp=$(cmd_fingerprint "$name" -o "$SNAP_ROOT/restores/$name/fingerprint-tampered")
  if cmd_compare "$snap/fingerprint" "$fp"; then
    cmd_drop "$name"; die "SELFTEST FAILED: a changed value went unnoticed"
  fi
  trap - EXIT
  echo "SELFTEST PASSED: equal after restore, difference reported after one change"
  cmd_drop "$name"
}

usage() {
  cat <<'EOF'
restore-verify.sh COMMAND

  snapshot [--db DB] [--out DIR]   pg_dump -Fc + uploads copy + sha256 manifest + fingerprint,
                                   outside the repo (default ~/tessera-snapshots/<UTC>/).
                                   Refuses while other sessions are connected. Fingerprints
                                   before and after the dump and fails if they differ.
  restore SNAP [--name N] [--verify]
                                   new isolated database tessera_* and uploads dir; --verify
                                   fingerprints it, compares to the snapshot and runs checks.
  template SNAP [NAME]             restore + verify as tessera_ref_<timestamp> for clones.
  clone TEMPLATE NEW               CREATE DATABASE NEW TEMPLATE TEMPLATE (+ uploads copy).
  drop DB                          drop an isolated database and its restore directory.
  fingerprint DB [-o DIR] [--exclude-table T]...
                                   schema catalog lines + per-table row count and content hash
                                   + per-column hashes + evidence/vector/sequence digests.
  schema DB [--exclude-table T]... the schema catalog lines alone, on stdout (no row hashing).
  compare DIR_A DIR_B              readable diff of two fingerprints; exit 1 if they differ.
  checks DB                        constraint/index validity, FK orphans, UUID shape, vector
                                   dimensions, EvidenceSet counts.
  check-files DIR MANIFEST         sha256sum comparison of an uploads directory.
  tamper DB                        change one value in an isolated database (used by selftest).
  selftest SNAP                    restore, prove equal, change one value, prove it is reported.

Environment: TESSERA_SNAPSHOT_ROOT (default ~/tessera-snapshots), PG_CONTAINER,
FINGERPRINT_JOBS (parallel tables, default 4), UPLOADS_SRC.
EOF
}

main() {
  local cmd=${1:-help}; shift || true
  case $cmd in
    snapshot) cmd_snapshot "$@" ;;
    restore) cmd_restore "$@" ;;
    template) cmd_template "$@" ;;
    clone) cmd_clone "$@" ;;
    drop) cmd_drop "$@" ;;
    fingerprint) cmd_fingerprint "$@" ;;
    schema) cmd_schema "$@" ;;
    compare) cmd_compare "$@" ;;
    checks) cmd_checks "$@" ;;
    check-files) cmd_check_files "$@" ;;
    tamper) cmd_tamper "$@" ;;
    selftest) cmd_selftest "$@" ;;
    help|-h|--help) usage ;;
    *) usage >&2; exit 2 ;;
  esac
}
main "$@"
