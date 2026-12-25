#!/usr/bin/env bash
set -euo pipefail
set +x  # Registry credentials must never enter a trace, even with bash -x.
umask 077

export TESSERA_ETC=${TESSERA_ETC:-/etc/tessera}
export TESSERA_OPT=${TESSERA_OPT:-/opt/tessera}
export TESSERA_STATE=${TESSERA_STATE:-/var/lib/tessera}
export REGISTRY=${REGISTRY:-ghcr.io}
set -a
# shellcheck source=/dev/null
. "$TESSERA_ETC/host.env"
set +a
: "${GHCR_USER:?Set GHCR_USER}" "${GHCR_TOKEN:?Set GHCR_TOKEN}" "${PREVIEW_URL:?Set PREVIEW_URL}"

mkdir -p "$TESSERA_STATE" "$TESSERA_OPT/bin"
exec 9>"$TESSERA_STATE/pull.lock"
flock -n 9 || { echo 'A release pull is already running'; exit 0; }
# Serialize daily backups and drills with the whole release, including ops replacement.
exec 8>"$TESSERA_STATE/backup.lock"
flock -x 8
export TESSERA_BACKUP_LOCK_HELD=1

export APP_ENV_FILE=${APP_ENV_FILE:-$TESSERA_ETC/app.env}
export UPLOADS_HOST_DIR=${UPLOADS_HOST_DIR:-$TESSERA_STATE/uploads}
export TUNNEL_CREDENTIALS_FILE=${TUNNEL_CREDENTIALS_FILE:-$TESSERA_ETC/tunnel-credentials.json}
export COMPOSE_PROJECT_NAME=tessera-preview
export COMPOSE_ENV_FILES="$TESSERA_ETC/compose.env"
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d "$TESSERA_STATE/.docker.XXXXXX")
container=''
staging=''
cleanup() {
  [[ -z "$container" ]] || docker rm -f "$container" >/dev/null || true
  [[ -z "$staging" ]] || rm -rf -- "$staging"
  rm -rf -- "$DOCKER_CONFIG"
  rm -f -- "$TESSERA_OPT/ops.next"
}
trap cleanup EXIT
printf '%s' "$GHCR_TOKEN" | docker login "$REGISTRY" --username "$GHCR_USER" --password-stdin
unset GHCR_TOKEN

# Resolve Compose interpolation before the first release has supplied its ops directory.
images=$(docker compose --env-file "$COMPOSE_ENV_FILES" -f - config --format json <<'YAML'
services:
  server:
    image: ${SERVER_IMAGE:-${REGISTRY}/kohilsharma/tessera-server:preview}
  web:
    image: ${WEB_IMAGE:-${REGISTRY}/kohilsharma/tessera-web:preview}
YAML
)
SERVER_IMAGE=$(jq -er '.services.server.image' <<<"$images")
WEB_IMAGE=$(jq -er '.services.web.image' <<<"$images")
docker pull "$SERVER_IMAGE"
docker pull "$WEB_IMAGE"
server_digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$SERVER_IMAGE")
web_digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$WEB_IMAGE")
digests=$(printf '%s\n%s' "$server_digest" "$web_digest")
if [[ -f "$TESSERA_STATE/last-digests" && "$(cat "$TESSERA_STATE/last-digests")" == "$digests" ]]; then
  echo 'unchanged'
  exit 0
fi
# Pin this attempt even if a later poll or tag promotion changes the channel.
export SERVER_IMAGE=$server_digest WEB_IMAGE=$web_digest

staging=$(mktemp -d "$TESSERA_OPT/.ops.XXXXXX")
container=$(docker create "$SERVER_IMAGE")
docker cp "$container:/opt/tessera/ops/." "$staging/"
docker rm "$container" >/dev/null
container=
for required in compose.yaml smoke.sh host/pull.sh host/backup.sh host/restore-drill.sh cloudflared/config.yml scripts/restore-verify.sh scripts/schema-fingerprint.sql; do
  [[ -s "$staging/$required" ]] || { echo "Missing release file: $required" >&2; exit 1; }
done
previous_server=$(sed -n '1p' "$TESSERA_STATE/last-digests" 2>/dev/null || true)
# An atomic symlink replacement keeps the previous ops tree intact on extraction failure.
[[ ! -e "$TESSERA_OPT/ops" || -L "$TESSERA_OPT/ops" ]] || { echo 'ops must be a release symlink' >&2; exit 1; }
ln -sfn "$staging" "$TESSERA_OPT/ops.next"
mv -Tf "$TESSERA_OPT/ops.next" "$TESSERA_OPT/ops"
staging=

# Before anything stops: an image that cannot be had must not leave the old release down.
"$TESSERA_OPT/bin/tc" pull --quiet --policy missing
volumes=$(docker volume ls --format '{{.Name}}')
if grep -qx 'tessera-preview_postgres' <<<"$volumes"; then
  "$TESSERA_OPT/ops/host/backup.sh"
fi
"$TESSERA_OPT/bin/tc" up -d --remove-orphans --wait --wait-timeout 300
# The tunnel bind-mount otherwise retains the old inode after the ops symlink swap.
services=$("$TESSERA_OPT/bin/tc" config --services)
if [[ "$server_digest" != "$previous_server" ]] && grep -qx cloudflared <<<"$services"; then
  "$TESSERA_OPT/bin/tc" up -d --no-deps --force-recreate cloudflared
fi
for attempt in {1..12}; do
  if "$TESSERA_OPT/ops/smoke.sh" "$PREVIEW_URL" --compose "$TESSERA_OPT/ops/compose.yaml"; then
    break
  fi
  (( attempt < 12 )) || exit 1
  sleep 5
done
install -m 755 "$TESSERA_OPT/ops/host/pull.sh" "$TESSERA_OPT/bin/pull.sh.next"
mv -f "$TESSERA_OPT/bin/pull.sh.next" "$TESSERA_OPT/bin/pull.sh"
printf '%s\n' "$digests" > "$TESSERA_STATE/last-digests.next"
mv -f "$TESSERA_STATE/last-digests.next" "$TESSERA_STATE/last-digests"
# Remove every older release tree, including one left by an earlier failed release.
current=$(readlink "$TESSERA_OPT/ops")
for tree in "$TESSERA_OPT"/.ops.*; do
  [[ "$tree" == "$current" || ! -d "$tree" ]] || rm -rf -- "$tree"
done
echo 'Release smoke passed; digests recorded'
