#!/usr/bin/env bash
# S01-07 acceptance (live/imported.spec.ts): FastAPI and Next on an ALREADY adopted, migrated and imported
# clone (LIVE_DATABASE), with the real dev Clerk keys from server/.env. Refuses sk_live_ keys (dev_keys).
# LIVE_IMPORTED="student@x:student,investor@x:investor,admin@x:admin"; LIVE_OLD_PASSWORD defaults to the seed password.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
: "${LIVE_DATABASE:?name the imported clone}" "${LIVE_IMPORTED:?email:role,email:role}"
PG_URL="${PARITY_PG_URL:-postgres://tessera:tessera@localhost:5433}"
REDIS_URL="${PARITY_REDIS_URL:-redis://localhost:6380}"
LOGS="$HERE/../output/logs"; mkdir -p "$LOGS"

for port in 3000 8000; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then echo "port $port is in use" >&2; exit 1; fi
done
export CLERK_SECRET_KEY="$(cd "$REPO/server" && uv run python -m parity.dev_keys)"
PIDS=()
trap 'for pid in "${PIDS[@]:-}"; do [ -n "$pid" ] && kill -- "-$pid" 2>/dev/null || true; done' EXIT
export DATABASE_URL="$PG_URL/$LIVE_DATABASE" REDIS_URL="$REDIS_URL/3" CLERK_AUTHORIZED_PARTIES=http://localhost:3000
export CLERK_ISSUER="${CLERK_ISSUER:-https://model-reptile-7620.clerk.accounts.dev}"

(cd "$REPO/server" && exec setsid uv run uvicorn tessera.app:create_app --factory --port 8000 >"$LOGS/import-fastapi.log" 2>&1) & PIDS+=("$!")
(cd "$REPO/web" && API_ORIGIN=http://localhost:8000 npm run build >"$LOGS/import-next-build.log" 2>&1)
(cd "$REPO/web" && exec setsid env API_ORIGIN=http://localhost:8000 npx next start --port 3000 >"$LOGS/import-next.log" 2>&1) & PIDS+=("$!")
for url in http://localhost:8000/api/v1/health http://localhost:3000/api/v1/health; do
  for _ in $(seq 1 90); do curl -fsS -o /dev/null "$url" 2>/dev/null && break; sleep 1; done
done

cd "$REPO/web"
PG_CONTAINER="${PG_CONTAINER:-ai-news-platform-postgres-1}" LIVE_DATABASE="$LIVE_DATABASE" \
  npx playwright test --config parity/live/playwright.config.ts imported.spec.ts "$@"
