# Preview stack

Run commands from the repository root with Docker Compose. The project is named
`tessera-preview`; its Postgres volume is separate from development. Only the local
override publishes a port: web on `127.0.0.1:3100`. The base stack expects the
Preview front door to be supplied separately.

## Local rehearsal

Export the development `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY`
from `web/.env.local`, and `CLERK_JWT_KEY` and `CLERK_ISSUER` from `server/.env`,
into the invoking shell. Both files must use the same development Clerk instance.
Keep these values out of command history, tracked files and logs. Never source
`~/.config/tessera/stack.env`. The local override explicitly selects Mock embedding,
synthesis and market providers and disables heartbeat calls.

```bash
export APP_ENV_FILE="$PWD/infra/preview/app.env.example"
export POSTGRES_PASSWORD=preview_local_only
export UPLOADS_HOST_DIR=/tmp/tessera-preview-uploads
mkdir -p "$UPLOADS_HOST_DIR"
sudo chown 10001:10001 "$UPLOADS_HOST_DIR"

preview() {
  docker compose -f infra/preview/compose.yaml -f infra/preview/compose.local.yaml "$@"
}
preview config --quiet
preview up -d --build
preview ps
infra/preview/smoke.sh http://127.0.0.1:3100 \
  --compose infra/preview/compose.yaml --compose infra/preview/compose.local.yaml
```

The upload directory must belong to UID/GID 10001 before startup. If sudo is
unavailable, Docker can initialize this new, isolated directory:

```bash
docker run --rm --user 0 -v "$UPLOADS_HOST_DIR:/uploads" \
  --entrypoint chown tessera-server:preview-local 10001:10001 /uploads
```

Build first with `preview build` when using that alternative. The web image bakes
the public Clerk key and `http://api:8000` rewrite into its build; changing either
requires a rebuild. Wait for `api` and `web` to be healthy before smoke. The smoke
checks health, the public page, the signed-out dashboard redirect, API token
refusal, and (with `--compose`) the database revision against Alembic heads.
It needs Bash and curl; the optional revision check also needs Docker Compose.

The names-only examples validate without credentials:

```bash
APP_ENV_FILE="$PWD/infra/preview/app.env.example" \
  docker compose --env-file infra/preview/compose.env.example \
  -f infra/preview/compose.yaml config --quiet
shellcheck infra/preview/smoke.sh
python3 infra/preview/test_smoke.py
```

## Rehearse a restored database

Use the Alembic-stamped snapshot from the approved snapshot ticket, including its
fingerprint sidecar. Older snapshots cannot be upgraded without adoption. This
sequence replaces only the disposable Preview database; stop its consumers first.

```bash
preview stop
preview up -d postgres
export PG_CONTAINER="$(preview ps -q postgres)"
docker exec "$PG_CONTAINER" dropdb -U tessera tessera_preview
PG_CONTAINER="$PG_CONTAINER" scripts/restore-verify.sh restore \
  /absolute/path/to/snapshot-directory --name tessera_preview --verify
preview up -d
infra/preview/smoke.sh http://127.0.0.1:3100 \
  --compose infra/preview/compose.yaml --compose infra/preview/compose.local.yaml
```

Keep `PREVIEW_DATABASE` unset for these commands, or replace `tessera_preview` in
both database commands with its value. Never use the database name `tessera` or the
development Postgres container. Restore verification compares the snapshot's
fingerprint before the migration container upgrades it. The restored run must
return at least one Story from `GET /api/v1/stories` with a valid Clerk session
token; a signed-out request returns 401. Sign in through the local web to check
this read without exposing a token in command history. Upload files are separate: restore their backup into
`UPLOADS_HOST_DIR` and restore UID/GID 10001 ownership to rehearse Brief covers.

## Release and roll back

Set the repository variable `PREVIEW_CLERK_PUBLISHABLE_KEY` to the Preview Clerk
publishable key before the first release. A missing key fails the build job.
Push a new `v*` tag to build and publish both arm64 images to GHCR:

```bash
git tag v0.1.0
git push origin v0.1.0
```

The release workflow publishes `ghcr.io/kohilsharma/tessera-server:v0.1.0` and
`ghcr.io/kohilsharma/tessera-web:v0.1.0`, then points both `:preview` tags at them.
CI uses `GITHUB_TOKEN` and holds no cloud credentials. The instance pulls the
`:preview` tag; publishing images alone does not restart it.

Roll back by promoting an existing release without rebuilding:

```bash
gh workflow run release.yml -f release=<previous tag>
```

Replace `<previous tag>` with the prior `v*` tag. The workflow checks both release
manifests before changing either `:preview` tag. Releases and rollbacks share one
concurrency group. GitHub keeps one pending run per group, so a third run cancels
the waiting one; rerun a cancelled release. The two registry tag updates are separate writes. If the
second update fails, rerun the workflow for the intended release. Rollback also
restores the baked Clerk key, and migrations must remain compatible with the
previous release.

## Instance configuration

Copy `compose.env.example` to `/etc/tessera/compose.env` and `app.env.example` to
`/etc/tessera/app.env`, privately fill the settings, and restrict both to mode 0600.
The examples contain names only. Set `POSTGRES_PASSWORD` to a URL-safe password
(the same value is interpolated into `DATABASE_URL`), choose the release images,
and configure the real provider and Clerk settings. Empty provider keys must not
be used as a substitute for a configured hosted provider. `APP_ENV_FILE` defaults
to `/etc/tessera/app.env`; `PREVIEW_DATABASE` defaults to `tessera_preview`.

```bash
docker compose --env-file /etc/tessera/compose.env \
  -f infra/preview/compose.yaml up -d
```

Leave optional Compose values unset or empty to use defaults. `DATABASE_URL`,
`REDIS_URL`, `UPLOADS_DIR`, `RETENTION_WINDOW_DAYS=2` and the disabled reference
override are set by Compose. The upload bind mount defaults to
`/var/lib/tessera/uploads`. The API runs one uvicorn worker and trusts forwarded
addresses only from the tunnel container's pinned address, `172.30.0.10` on
`172.30.0.0/24`. The subnet must be free on the host. The `tunnel` profile starts
`cloudflared` with the routing in `cloudflared/config.yml` (`^/api/v1/` to the API,
everything else to web); it needs `TUNNEL_ID` in `compose.env` and the credential at
`/etc/tessera/tunnel-credentials.json`. Local runs leave the profile off. The base file
exposes no host ports.

For the optional schema check, smoke uses the caller's Compose environment too.
Export `COMPOSE_ENV_FILES=/etc/tessera/compose.env` before calling smoke with the
base Compose file on the instance.

## Scheduler and stopping

Beat is absent by default. Enable it only for the approved always-on cutover, or
briefly against an empty rehearsal database to test the lease:

```bash
preview --profile beat up -d beat
preview --profile beat run --rm --no-deps beat
```

The second command must exit nonzero with a Beat owner-lease refusal. Stop the
first with `preview --profile beat stop beat`. Never enable Beat on a restored
corpus just to smoke it: an ingestion tick prunes aged firehose Articles and can
fetch connectors. `preview ps` must show no Beat before the profile is enabled.

Use `preview stop` or `preview down` to stop the rehearsal. Workers have a
15-minute grace period to finish a pass. Do not shorten it or kill a busy worker:
an interrupted run can leave an unresolved `job_deliveries` receipt that needs
operator reconciliation (see `server/README.md`, delivery receipts). Redis has no
persistence; losing queued messages also requires receipt reconciliation. Keep
the Postgres volume and upload directory until the rehearsal data is no longer
needed. No restore, prune or migration command may target the founder's database.
