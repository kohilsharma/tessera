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
sequence replaces only the local rehearsal database; stop its consumers first.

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

**Going back to v0.1.9 or older needs one command first**, on the instance, while the
newer release still runs. Those releases stop at a database revision they don't know
(`Can't locate revision identified by '0006'`), and then the API never starts:

```bash
sudo /opt/tessera/bin/tc exec postgres sh -c \
  'psql -U tessera -d "$POSTGRES_DB" -c "UPDATE alembic_version SET version_num = '"'0005'"'"'
```

It changes no data, and the next release migrates forward again. Every release after
v0.1.9 leaves a newer database as it is, so going back to one of those needs nothing.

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

## Bootstrap a host

Start with Ubuntu 24.04 and root access. Before bootstrap, create `/etc/tessera`
as root with mode 0700 and privately write these root-owned files, each mode 0600:

- `compose.env`, based on `compose.env.example`: set `COMPOSE_PROFILES=tunnel`,
  `POSTGRES_PASSWORD`, `PREVIEW_DATABASE`, `TUNNEL_ID`, `SERVER_IMAGE` and `WEB_IMAGE`.
  Leave Beat off until the latest Preview backup is restored and the old host's Beat is
  stopped. Then set `tunnel,beat` and run `tc up -d`.
- `app.env`, based on `app.env.example`: application and provider settings.
- `host.env`, based on `host/host.env.example`: `GHCR_USER`, a classic `GHCR_TOKEN`
  with only `read:packages`, and `PREVIEW_URL` (the Preview host's HTTPS URL).
  Values must be single-quoted shell assignments. Escape a literal single quote
  as `'\''`. The script sources this file; systemd does not parse it.
- `tunnel-credentials.json`, the locally-managed tunnel credential. The
  cloudflared container runs as root to read this root-only mount.

The provider-specific provisioning step will render these files. This bootstrap
does not fetch secrets. Copy only `host/bootstrap.sh` and `host/pull.sh` together
to the host, then run:

```bash
sudo bash ./bootstrap.sh
sudo systemctl status tessera-pull.timer
sudo journalctl -u tessera-pull.service
sudo /opt/tessera/bin/tc ps
```

Bootstrap installs Docker Engine and Compose from Docker's apt repository,
restic, rclone and jq, adds 2 GiB of swap when no swap is active, and initializes
the upload directory for UID 10001. It writes its units, enables the five-minute
pull timer, starts one pull, then enables the daily backup timer. Running bootstrap
again preserves data and env values.
Do not execute it on the development machine.

The first pull extracts Compose, the tunnel config and host tools from the server
image into `/opt/tessera/ops`, so no checkout is needed. Later pulls do nothing
when both recorded image digests match. A changed release first downloads any
missing image, so a bad one stops nothing, then runs the backup hook
when present and a database volume exists, starts Compose, waits for health, then
runs smoke including the schema check. A server release also refreshes the
tunnel's mount. Only a successful smoke records digests and installs the newer
pull script. Failed extraction preserves the prior ops tree; a failed deployment
exits nonzero for retry and operator inspection, without automatic rollback.
The backup and restore-drill commands share a lock with the whole release.

Use the installed wrapper for host Compose commands:

```bash
sudo /opt/tessera/bin/tc ps
sudo /opt/tessera/bin/tc stop
sudo systemctl start tessera-pull.service
```

Stop `tessera-pull.timer` before deliberate maintenance or a manual version pin.
The timer cannot overlap its own service; manual pulls also share a file lock.
The service allows 90 minutes for pulls, backups, graceful worker shutdown and
smoke. A failed release leaves the previous digest receipt for the next retry.
Channel tags are promoted separately; see the release section for partial
promotion recovery.

`TESSERA_ETC`, `TESSERA_OPT` and `TESSERA_STATE` override the three host paths;
`REGISTRY` defaults to `ghcr.io`. Set both image references in `compose.env` for
a local registry. Bootstrap bakes these overrides into the wrapper and service.
The wrapper derives app, upload and tunnel credential paths. Never point a
rehearsal at the development database or an existing Preview volume.

The image also carries `scripts/restore-verify.sh` and its fingerprint SQL under
`/opt/tessera/ops/scripts/`. With no checkout, restore commands must set
`PG_CONTAINER` from `tc ps -q postgres` and `UPLOADS_SRC` to the host uploads
directory. Snapshot metadata records `git_head` as `unavailable` when no checkout
exists.

Check unit generation without root, apt or systemctl changes:

```bash
python3 infra/preview/host/test_host.py
python3 infra/preview/host/test_backup.py
shellcheck infra/preview/host/*.sh
```

## Scheduler and stopping

The Preview is always on and runs the only Beat (since 2026-12-24, #220): its
`compose.env` has `COMPOSE_PROFILES=tunnel,beat`. A copy of its
data never gets a Beat while this one runs. Beat is absent by default everywhere
else. Enable it locally only briefly, against an empty rehearsal database, to test the lease:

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
operator reconciliation (see `server/README.md`, delivery receipts). Redis keeps
its queue and one-run lock keys in the `redis` volume; losing it also requires
receipt reconciliation, and clearing a receipt also means clearing its key.
Empty that volume before restoring another corpus, or old jobs run on it.
Keep the Postgres volume and upload directory until the rehearsal data is no longer
needed. No restore, prune or migration command may target the founder's database.

## Backups and restore drill

Set `RESTIC_REPOSITORY` (the Preview S3 bucket),
`RESTIC_REPOSITORY_OFFSITE` (a new repository path outside AWS), and
`RESTIC_PASSWORD_FILE` in `/etc/tessera/host.env`. The off-provider path must never
be the development backup repository. Write the shared password to that root-only
file, mode 0600; its second copy lives in the founder's password manager. Keep any
rclone configuration root-only too. Initialize both repositories once, before the
first release: a deploy that fails after creating the database is retried behind a
backup, which needs them. Export these settings privately first:

```bash
restic init
restic -r "$RESTIC_REPOSITORY_OFFSITE" init --from-repo "$RESTIC_REPOSITORY" \
  --from-password-file "$RESTIC_PASSWORD_FILE" --copy-chunker-params
```

S3 credentials on the instance come from its role; restic needs no AWS key there.
A local rehearsal uses MinIO access keys in
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`,
`RESTIC_REPOSITORY=s3:http://127.0.0.1:9000/preview-backup`, and a new local directory
for `RESTIC_REPOSITORY_OFFSITE`. Use the isolated local Preview stack and restored
snapshot described above, never the development database or backup repository.

```bash
sudo systemctl start tessera-backup.service
sudo journalctl -u tessera-backup.service
sudo systemctl list-timers tessera-backup.timer
sudo /opt/tessera/ops/host/restore-drill.sh
sudo /opt/tessera/ops/host/restore-drill.sh '<off-provider repository>'
```

The timer runs at 21:30 UTC daily and catches up after downtime. A changed release
also backs up before restarting containers. Backup stops the running API, web,
workers and Beat with Compose's graceful shutdown, snapshots the Preview database
and uploads, and restarts those same services even if the snapshot fails. Beat
stays off if it was off. Any backup failure (snapshot, upload, copy, prune or check) exits nonzero and blocks the release.
The app resumes before restic uploads the snapshot. In a release only the API and
web do: the workers and Beat wait for the new version, so no job starts just
before its containers are replaced.

Backups carry the `preview` tag. Each run copies them to the second repository,
keeps seven daily and four weekly snapshots per host/tag, prunes, and checks both
repositories. Plaintext staging under `/var/lib/tessera` is removed on success or
failure. Provision free disk for the dump, upload copy and restic cache.

The drill accepts an optional repository (S3 by default), restores its latest
`preview` snapshot to a private temporary directory, then uses
`restore-verify.sh restore --verify` with a new `tessera_drill_<UTC stamp>` database.
It compares schema, row/content, EvidenceSet, vector and sequence fingerprints and
checks the uploads manifest. The drill drops its database, removes its files and
prints PASS; failures print FAIL and exit nonzero. A failed drop retains its
cleanup directory and ownership marker; use its `TESSERA_SNAPSHOT_ROOT` with the
shared tool to retry `drop` before removing that directory. A hard kill or host power loss cannot run cleanup traps.
