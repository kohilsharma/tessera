#!/usr/bin/env bash
# Visual parity: the reference (Vite 5173 -> Express 4000) against the Next app
# (Next 3000 -> FastAPI 8000), each on its own clone of one restored template.
#
#   web/parity/run.sh                      # makes two clones, runs, drops them
#   PARITY_CLONE_A=tessera_x PARITY_CLONE_B=tessera_y web/parity/run.sh   # reuse clones, keep them
#
# Needs: docker compose up -d (Postgres 5433, Redis 6380); a template from
# scripts/restore-verify.sh (PARITY_TEMPLATE, default the newest tessera_ref_*);
# `npm install` in backend/, frontend/, web/ and `uv sync` in server/; a Chromium for
# Playwright (`npx playwright install chromium`, or PARITY_CHROME=/path/to/chrome).
# Ports 3000, 4000, 5173 and 8000 must be free: the run refuses rather than talk to your
# own dev servers. It never names the reference database `tessera`.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
RV="$REPO/scripts/restore-verify.sh"
PG_CONTAINER="${PG_CONTAINER:-ai-news-platform-postgres-1}"
PG_URL="${PARITY_PG_URL:-postgres://tessera:tessera@localhost:5433}"
REDIS_URL="${PARITY_REDIS_URL:-redis://localhost:6380}"
LOGS="$HERE/output/logs"
mkdir -p "$LOGS"

# Listening sockets, not a connect: under WSL a connect to a closed local port can hang instead of being refused.
for port in 3000 4000 5173 8000; do
  if ss -Hltn "sport = :$port" | grep -q .; then
    echo "port $port is in use; stop that server first" >&2
    exit 1
  fi
done

CLERK_SECRET_KEY="$(cd "$REPO/server" && uv run python -m parity.dev_keys)"
export CLERK_SECRET_KEY

# Preflight: everything below that can fail late fails here in seconds, before minutes of cloning.
docker exec "$PG_CONTAINER" psql -U tessera -d postgres -Atc "select 1" >/dev/null 2>&1 \
  || { echo "Postgres container $PG_CONTAINER is not answering; docker compose up -d" >&2; exit 1; }
redis_hostport="${REDIS_URL#redis://}"; redis_hostport="${redis_hostport%%/*}"
redis_host="${redis_hostport%%:*}"; [ "$redis_host" = localhost ] && redis_host=127.0.0.1  # /dev/tcp to "localhost" can hang here
timeout 3 bash -c "exec 3<>/dev/tcp/$redis_host/${redis_hostport##*:}" 2>/dev/null \
  || { echo "Redis at $redis_hostport is not answering; docker compose up -d" >&2; exit 1; }
# Launch the browser the run will use, rather than guess its path: Playwright's bundled build may be missing.
(cd "$HERE/.." && node -e '
  const { chromium } = require("@playwright/test");
  const executablePath = process.env.PARITY_CHROME || undefined;
  chromium.launch({ executablePath }).then((b) => b.close()).catch((e) => {
    console.error("no browser for Playwright: npx playwright install chromium, or PARITY_CHROME=/usr/bin/google-chrome\n" + e.message.split("\n")[0]);
    process.exit(1);
  });') || exit 1
# A checkout switched mid-run serves the wrong code to one side; the end of the run checks this did not happen.
START_HEAD="$(git -C "$REPO" rev-parse HEAD)"; START_BRANCH="$(git -C "$REPO" rev-parse --abbrev-ref HEAD)"

TEMPLATE="${PARITY_TEMPLATE:-$(docker exec "$PG_CONTAINER" psql -U tessera -d postgres -Atc \
  "select datname from pg_database where datname like 'tessera_ref_%' order by datname desc limit 1")}"
[ -n "$TEMPLATE" ] || { echo "no template database; run scripts/restore-verify.sh template SNAP" >&2; exit 1; }

MADE=()
PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do [ -n "$pid" ] && kill -- "-$pid" 2>/dev/null || true; done
  for db in "${MADE[@]:-}"; do [ -n "$db" ] && "$RV" drop "$db" >/dev/null 2>&1 || true; done
}
trap cleanup EXIT

CLONE_A="${PARITY_CLONE_A:-}"
CLONE_B="${PARITY_CLONE_B:-}"
if [ -z "$CLONE_A" ]; then
  CLONE_A="tessera_visual_a_$$"; "$RV" clone "$TEMPLATE" "$CLONE_A" >"$LOGS/clone-a.log"; MADE+=("$CLONE_A")
fi
if [ -z "$CLONE_B" ]; then
  CLONE_B="tessera_visual_b_$$"; "$RV" clone "$TEMPLATE" "$CLONE_B" >"$LOGS/clone-b.log"; MADE+=("$CLONE_B")
fi
echo "template $TEMPLATE; reference on $CLONE_A, new app on $CLONE_B"

MOCKS=(EMBEDDING_PROVIDER=mock SYNTHESIS_PROVIDER=mock MARKET_PROVIDER=mock GEMINI_API_KEY= EMBEDDING_API_KEY= SYNTHESIS_API_KEY= MARKET_API_KEY=)

# The new app's clone is built by TypeORM's ledger: adopt it once, then the Alembic revisions (S01-06 adds the
# clerkUserId column the sign-in lookup needs).
bring_to_head() { # database
  local has
  has=$(docker exec "$PG_CONTAINER" psql -U tessera -d "$1" -Atc "select to_regclass('public.alembic_version') is not null")
  if [ "$has" = "f" ]; then (cd "$REPO/server" && DATABASE_URL="$PG_URL/$1" uv run tessera-db adopt >"$LOGS/adopt.log" 2>&1); fi
  (cd "$REPO/server" && DATABASE_URL="$PG_URL/$1" uv run alembic upgrade head >"$LOGS/alembic.log" 2>&1)
}
bring_to_head "$CLONE_B"

start() { # name dir -- command...
  local name="$1" dir="$2"; shift 3
  (cd "$dir" && exec setsid "$@" >"$LOGS/$name.log" 2>&1) &
  PIDS+=("$!")
}
wait_for() { # url
  for _ in $(seq 1 120); do curl -fsS -o /dev/null "$1" 2>/dev/null && return 0; sleep 1; done
  echo "not ready: $1 (see $LOGS)" >&2; return 1
}

# Next bakes rewrite destinations into the build, so the build needs the same origin as the server.
(cd "$HERE/.." && API_ORIGIN=http://localhost:8000 npm run build >"$LOGS/next-build.log" 2>&1) || { tail -n 30 "$LOGS/next-build.log" >&2; exit 1; }

start express "$REPO/backend" -- env "${MOCKS[@]}" DATABASE_URL="$PG_URL/$CLONE_A" REDIS_URL="$REDIS_URL/1" \
  PORT=4000 JWT_SECRET=parity-run-secret UPLOADS_DIR="$HOME/tessera-snapshots/restores/$CLONE_A/uploads" npx tsx src/index.ts
start fastapi "$REPO/server" -- env "${MOCKS[@]}" DATABASE_URL="$PG_URL/$CLONE_B" REDIS_URL="$REDIS_URL/2" \
  CLERK_AUTHORIZED_PARTIES=http://localhost:3000 UPLOADS_DIR="$HOME/tessera-snapshots/restores/$CLONE_B/uploads" uv run uvicorn tessera.app:create_app --factory --port 8000
start vite "$REPO/frontend" -- npx vite --port 5173 --strictPort
start next "$HERE/.." -- env API_ORIGIN=http://localhost:8000 npx next start --port 3000

wait_for http://localhost:4000/api/v1/health
wait_for http://localhost:8000/api/v1/health
wait_for http://localhost:5173/api/v1/health
wait_for http://localhost:3000/api/v1/health

cd "$HERE/.."
# Signed-in routes: the spec reads these to pick the same Student on both clones.
export PARITY_CLONE_A="$CLONE_A" PARITY_CLONE_B="$CLONE_B" PG_CONTAINER
rm -f parity/output/*.png parity/output/*.json
status=0
npx playwright test --config parity/playwright.config.ts "$@" || status=$?
if [ "$(git -C "$REPO" rev-parse HEAD)" != "$START_HEAD" ] || [ "$(git -C "$REPO" rev-parse --abbrev-ref HEAD)" != "$START_BRANCH" ]; then
  echo "the checkout changed during the run ($START_BRANCH at $START_HEAD); these results are void, run again" >&2
  exit 1
fi
exit "$status"
