#!/usr/bin/env bash
set -euo pipefail

fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
[[ $# -ge 1 ]] || fail 'usage: smoke.sh BASE_URL [--compose FILE...]'
base=${1%/}
[[ "$base" == http://* || "$base" == https://* ]] || fail 'BASE_URL must use http or https'
shift
compose=()
while (( $# )); do
  [[ "$1" == --compose && $# -ge 2 && -n "$2" ]] || fail 'expected --compose FILE'
  compose+=(-f "$2")
  shift 2
done

request() {
  local response tail
  response=$(curl --disable --silent --show-error --connect-timeout 5 --max-time 30 \
    --write-out $'\n%{http_code}\n%{redirect_url}.' "$base$1" 2>/dev/null) || fail "GET $1 failed"
  response=${response%.}  # the trailing dot keeps $(...) from stripping the empty redirect line
  location=${response##*$'\n'}
  tail=${response%$'\n'*}
  status=${tail##*$'\n'}
  body=${tail%$'\n'*}
}

request /api/v1/health
[[ "$status" == 200 ]] || fail 'health did not return 200'
[[ "$body" =~ \"status\"[[:space:]]*:[[:space:]]*\"ok\" ]] || fail 'health status is not ok'
printf 'PASS: health 200, status ok\n'

request /
[[ "$status" == 200 ]] || fail 'public page did not return 200'
printf 'PASS: public page 200\n'

request /dashboard
[[ "$status" == 307 || "$status" == 308 ]] || fail 'dashboard did not return 307 or 308'
# Path only: behind the tunnel Next may build the Location from an internal origin.
[[ "$location" =~ ^(https?://[^/]+)?/login$ ]] || fail 'dashboard did not redirect to /login'
printf 'PASS: signed-out dashboard redirects to /login\n'

request /api/v1/auth/me
[[ "$status" == 401 ]] || fail 'auth/me did not return 401'
printf 'PASS: auth/me refuses a missing token\n'

if (( ${#compose[@]} )); then
  current=$(docker compose "${compose[@]}" run --rm --no-deps -T migrate alembic current 2>/dev/null) || fail 'alembic current failed'
  heads=$(docker compose "${compose[@]}" run --rm --no-deps -T migrate alembic heads 2>/dev/null) || fail 'alembic heads failed'
  # After a rollback the database stays at the newer release's revision, and migrations/env.py says this instead (ADR-0044).
  newer="the database is at *, newer than this release's ${heads%% *}: left as it is"
  # shellcheck disable=SC2053  # $newer is a pattern
  [[ -n "$current" && ( "$current" == "$heads" || "$current" == $newer ) ]] || fail 'database revision differs from Alembic heads'
  printf 'PASS: database revision equals Alembic heads, or is a newer release'"'"'s\n'
fi
