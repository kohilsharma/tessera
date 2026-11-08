#!/usr/bin/env bash
# S01-06 acceptance against the Clerk development instance (live/identity.spec.ts), plus the
# provision-admin checks. One clone (the new app's), FastAPI with the real dev keys from server/.env,
# Next on 3000. Creates and deletes throwaway users in the dev instance only: refuses sk_live_ keys.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
RV="$REPO/scripts/restore-verify.sh"
PG_CONTAINER="${PG_CONTAINER:-ai-news-platform-postgres-1}"
PG_URL="${PARITY_PG_URL:-postgres://tessera:tessera@localhost:5433}"
REDIS_URL="${PARITY_REDIS_URL:-redis://localhost:6380}"
LOGS="$HERE/../output/logs"; mkdir -p "$LOGS"

for port in 3000 8000; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then echo "port $port is in use" >&2; exit 1; fi
done
SECRET="$(cd "$REPO/server" && uv run python -m parity.dev_keys)"
export CLERK_SECRET_KEY="$SECRET"

TEMPLATE="${PARITY_TEMPLATE:-$(docker exec "$PG_CONTAINER" psql -U tessera -d postgres -Atc \
  "select datname from pg_database where datname like 'tessera_ref_%' order by datname desc limit 1")}"
CLONE="tessera_live_$$"
PIDS=()
CID=""
cleanup() {
  for pid in "${PIDS[@]:-}"; do [ -n "$pid" ] && kill -- "-$pid" 2>/dev/null || true; done
  if [ -n "$CID" ]; then
    curl -fsS -X DELETE "https://api.clerk.com/v1/users/$CID" -H "Authorization: Bearer $SECRET" >/dev/null || true
  fi
  "$RV" drop "$CLONE" >/dev/null 2>&1 || true
}
trap cleanup EXIT
"$RV" clone "$TEMPLATE" "$CLONE" >"$LOGS/live-clone.log"

cd "$REPO/server"
export DATABASE_URL="$PG_URL/$CLONE" REDIS_URL="$REDIS_URL/3"
uv run tessera-db adopt >"$LOGS/live-adopt.log" 2>&1
uv run alembic upgrade head >"$LOGS/live-alembic.log" 2>&1
export CLERK_AUTHORIZED_PARTIES=http://localhost:3000
# The issuer is the Frontend API URL; read it from the dev instance's JWKS URL noted in the narrative.
export CLERK_ISSUER="${CLERK_ISSUER:-https://model-reptile-7620.clerk.accounts.dev}"

echo "== provision-admin: refuses a production key without the flag"
if CLERK_SECRET_KEY=sk_live_not_a_real_key uv run tessera provision-admin --clerk-user-id user_x; then echo "FAIL: ran with sk_live_"; exit 1; fi

echo "== provision-admin on the dev instance"
CID=$(curl -fsS -X POST https://api.clerk.com/v1/users -H "Authorization: Bearer $SECRET" -H 'Content-Type: application/json' \
  -d "{\"email_address\":[\"s0106-admin-$$+clerk_test@example.com\"],\"skip_password_requirement\":true}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
uv run tessera provision-admin --clerk-user-id "$CID"
ROLE=$(docker exec "$PG_CONTAINER" psql -U tessera -d "$CLONE" -Atc "select role from users where \"clerkUserId\" = '$CID'")
[ "$ROLE" = "admin" ] || { echo "FAIL: role $ROLE"; exit 1; }
EXT=$(curl -fsS "https://api.clerk.com/v1/users/$CID" -H "Authorization: Bearer $SECRET" | python3 -c 'import sys,json;print(json.load(sys.stdin)["external_id"])')
LOCAL=$(docker exec "$PG_CONTAINER" psql -U tessera -d "$CLONE" -Atc "select id from users where \"clerkUserId\" = '$CID'")
[ "$EXT" = "$LOCAL" ] || { echo "FAIL: external_id $EXT != $LOCAL"; exit 1; }
echo "ok: admin $LOCAL, external_id set"
curl -fsS -X DELETE "https://api.clerk.com/v1/users/$CID" -H "Authorization: Bearer $SECRET" >/dev/null
CID=""

(cd "$REPO/server" && exec setsid uv run uvicorn tessera.app:create_app --factory --port 8000 >"$LOGS/live-fastapi.log" 2>&1) & PIDS+=("$!")
(cd "$REPO/web" && API_ORIGIN=http://localhost:8000 npm run build >"$LOGS/live-next-build.log" 2>&1)
(cd "$REPO/web" && exec setsid env API_ORIGIN=http://localhost:8000 npx next start --port 3000 >"$LOGS/live-next.log" 2>&1) & PIDS+=("$!")
for url in http://localhost:8000/api/v1/health http://localhost:3000/api/v1/health; do
  for _ in $(seq 1 90); do curl -fsS -o /dev/null "$url" 2>/dev/null && break; sleep 1; done
done

cd "$REPO/web"
LIVE_DATABASE="$CLONE" PG_CONTAINER="$PG_CONTAINER" npx playwright test --config parity/live/playwright.config.ts "$@"
