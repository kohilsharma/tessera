# Preview AWS infrastructure

This creates the Preview instance, its role and security group, a private backup bucket,
and a monthly account cost alert. `availability_zone` (`ap-south-2a`, Hyderabad) sets the
region; the current bucket predates the move and stays in ap-south-1. It uses the existing default VPC and a
default subnet. There are no inbound ports, key pair, DNS records or secret parameters.
Shell access uses SSM Session Manager. The Preview tunnel connects outbound.

## Prerequisites

- OpenTofu 1.8 or newer. The AWS provider is pinned to 6.75.0, the latest upstream
  6.x release checked for this change.
- For the founder's AWS apply in #211: authenticated AWS credentials with permission
  to manage these resources, a default VPC and subnet, and access to the approved AMI.
  Use `aws login` (AWS CLI 2.32 or newer) for short-lived credentials. Do not enable IAM
  Identity Center for this: account access through it needs an AWS Organization, and
  joining one moves a free-plan account to the paid plan permanently.
- The founder creates the encrypted SSM parameters below. The first boot needs all
  settings required by the portable bootstrap, registry pull and backup scripts.
  Parameters remain outside OpenTofu; no secret values enter its state.
- The published arm64 Preview images and their embedded `infra/preview/` operations
  files must exist before the instance's first pull can succeed.

Keep `terraform.tfstate`, its backups and the populated `terraform.tfvars` local and
in the founder's encrypted backup. `scripts/recovery.sh backup` includes
`terraform.tfstate`, `terraform.tfstate.backup` and `terraform.tfvars`, but not the
timestamped backups that commands such as `tofu state rm` write. State includes AWS
identifiers, the budget and alert recipient. Never commit them. Commit
`.terraform.lock.hcl` when providers change.

## Private settings and apply

Copy `terraform.tfvars.example` to `terraform.tfvars`. Set `monthly_budget_usd` to the
approved positive monthly cost limit and `alert_email` to the recipient. These fields
have no tracked example values. Optional `root_volume_gb` defaults to 30 GiB for the
full-corpus restore, its dump and restic cache. `enable_budget` defaults to true; set
it false only in the local emulator. The alert covers account-wide actual monthly
cost at 100 percent of the limit, before credits. It does not stop resources or cap spending.

From this directory, the founder runs these commands in #211:

```sh
tofu init
tofu plan
tofu apply
```

Read the plan before accepting it. The outputs give the instance ID, backup bucket
and the instance's region, which can differ from the bucket's. Use the bucket name in the private `host/RESTIC_REPOSITORY` parameter;
create it first with a targeted bucket apply if the initial parameter setup needs
the generated name: `tofu apply -target=aws_s3_bucket.backups`. Then finish the full
apply after the founder has populated the parameters. The bucket remains private
even before its public-access block and encryption configuration are applied; S3
encrypts new uploads by default, and no object is uploaded by this configuration.

Cloud-init installs the AWS CLI (the `aws-cli` snap; Ubuntu 24.04 has no `awscli` package), Python and portable bootstrap dependencies. User data
embeds `render-env.sh`, `../preview/host/bootstrap.sh` and `../preview/host/pull.sh`
with `file()` at plan time. A precondition rejects raw user data above 16,384 bytes.
On first boot, user data retries the parameter render for at least five minutes, because a new
role can take minutes to work, then restarts the SSM agent. User data runs once: if the render
still fails, open a session, fix the cause, and finish the setup with
`sudo systemctl restart tessera-env && sudo /opt/tessera/bin/bootstrap.sh`.
The enabled `tessera-env.service` renders parameters before the initial bootstrap
and before pull or backup services on later boots. A failed render blocks those
services. The renderer writes root-only files through temporary files. It refuses
an env value containing a single quote or ending in an odd number of backslashes,
because those values cannot be shared safely by bash and Compose in this format.
Errors name the parameter without its value.

An instance replacement destroys its root volume and local data. Changes to embedded
scripts replace the instance. A stopped instance or a newer Ubuntu AMI does not; to rebuild
on the newest AMI, run `tofu apply -replace=aws_instance.preview`.
If a start fails with `InsufficientInstanceCapacity`, wait, or set `availability_zone` in
`terraform.tfvars` to another zone and apply. That replaces the instance too. The new instance
is created before the old one is destroyed, so a full zone leaves the old one in place.
For a zone in another region, enable that region on the account if it is opt-in (Hyderabad
is) and copy the parameters there first. An existing backup
bucket stays in its region, so `host/RESTIC_REPOSITORY` does not change. The role's policy moves
before the new instance exists, so if that region is full, set the old zone again and apply;
until then the old instance cannot read its parameters.
Take and verify backups before applying a replacement, then restore the Preview clone.
The backup bucket has no versioning resource, so it stays unversioned, and is not force-deleted.

## Parameter names

The founder writes encrypted parameters under `/tessera/preview/`, using these names
only. The env examples in `../preview/` define their meaning. The `app/`, `compose/`
and `host/` suffixes become variable names in `/etc/tessera/app.env`, `compose.env`
and `host.env`. Env values are single-quoted so dollars and multiline keys survive.
The `file/` suffixes become files in `/etc/tessera/`.

```text
/tessera/preview/app/CLERK_SECRET_KEY
/tessera/preview/app/CLERK_JWT_KEY
/tessera/preview/app/CLERK_ISSUER
/tessera/preview/app/CLERK_AUTHORIZED_PARTIES
/tessera/preview/app/EMBEDDING_PROVIDER
/tessera/preview/app/EMBEDDING_API_KEY
/tessera/preview/app/EMBEDDING_API_BASE
/tessera/preview/app/EMBEDDING_MODEL
/tessera/preview/app/EMBEDDING_INPUT_STYLE
/tessera/preview/app/CLUSTERING_SIMILARITY_THRESHOLD
/tessera/preview/app/CLUSTERING_EMBED_BATCH_SIZE
/tessera/preview/app/EVIDENCE_NEAR_DUPLICATE_SIMILARITY
/tessera/preview/app/SEARCH_SEMANTIC_MAX_DISTANCE
/tessera/preview/app/SYNTHESIS_PROVIDER
/tessera/preview/app/SYNTHESIS_API_KEY
/tessera/preview/app/SYNTHESIS_API_BASE
/tessera/preview/app/SYNTHESIS_ALLOWED_ORIGIN
/tessera/preview/app/SYNTHESIS_MODEL
/tessera/preview/app/SYNTHESIS_THINKING
/tessera/preview/app/SYNTHESIS_EXTRA_BODY
/tessera/preview/app/MARKET_PROVIDER
/tessera/preview/app/MARKET_API_KEY
/tessera/preview/app/MARKET_API_BASE
/tessera/preview/app/MARKET_QUOTE_CACHE_TTL_SECONDS
/tessera/preview/app/MARKET_SERIES_CACHE_TTL_SECONDS
/tessera/preview/app/HEARTBEAT_URL
/tessera/preview/app/SENTRY_DSN
/tessera/preview/compose/APP_ENV_FILE
/tessera/preview/compose/COMPOSE_PROFILES
/tessera/preview/compose/POSTGRES_PASSWORD
/tessera/preview/compose/PREVIEW_DATABASE
/tessera/preview/compose/UPLOADS_HOST_DIR
/tessera/preview/compose/SERVER_IMAGE
/tessera/preview/compose/WEB_IMAGE
/tessera/preview/compose/TUNNEL_ID
/tessera/preview/compose/TUNNEL_CREDENTIALS_FILE
/tessera/preview/host/GHCR_USER
/tessera/preview/host/GHCR_TOKEN
/tessera/preview/host/PREVIEW_URL
/tessera/preview/host/RESTIC_REPOSITORY
/tessera/preview/host/RESTIC_REPOSITORY_OFFSITE
/tessera/preview/host/RESTIC_PASSWORD_FILE
/tessera/preview/host/RCLONE_CONFIG
/tessera/preview/file/tunnel-credentials.json
/tessera/preview/file/restic-password
/tessera/preview/file/rclone.conf
```

Set `host/RESTIC_PASSWORD_FILE` to `/etc/tessera/restic-password` and
`host/RCLONE_CONFIG` to `/etc/tessera/rclone.conf`, so backup commands read the
files rendered here. Use a separate off-provider repository for the Preview.

The first boot stops unless all three `file/` parameters exist. Before the tunnel is
created, store `{}` as `file/tunnel-credentials.json`. After overwriting it, run
`sudo systemctl restart tessera-env` on the instance while no pull or backup runs (a restart
stops both). Do not run `render-env.sh` by hand: only the unit sets the region. If the stack already runs, also run
`sudo /opt/tessera/bin/tc up -d --no-deps --force-recreate cloudflared`, because a running
tunnel keeps the old file and `TUNNEL_ID`.

The role can read only this parameter subtree. Its explicit deny prevents
`AmazonSSMManagedInstanceCore` from granting reads elsewhere. KMS decryption is
limited to keys in this account and region through SSM. Backup permissions cover
only this bucket and its objects. The renderer reads the region its unit sets and uses
the instance role; no AWS key is placed in user data or an env file.

## Checks without AWS

From the repository root:

```sh
tofu fmt -check -recursive infra/aws
python3 infra/aws/test_render_env.py
shellcheck infra/aws/render-env.sh
cd infra/aws
tofu init -backend=false
tofu validate
```

The self-check also covers the first-boot retry. It needs Docker Compose and `alpine:3`. It stubs AWS and uses
temporary paths, then checks values through Compose, a container and Bash. ShellCheck
can also run with the `koalaman/shellcheck:stable` image if it is not installed locally.

For the emulator rehearsal, start LocalStack with
`docker run -d -p 127.0.0.1:4566:4566 localstack/localstack`. If the image requires
an auth token, stop at `validate` and record that blocker. Use a temporary copy of
this directory outside the repo, preserving its relative `../preview/host/` script
paths, with a provider override that points EC2, IAM, S3 and STS at that address,
uses dummy credentials, S3 path-style requests, and skips credential, metadata and
account validation. Never use real credentials for this rehearsal. Set
`enable_budget=false`, then run `tofu apply -auto-approve` and
`tofu destroy -auto-approve` in that copy. LocalStack must supply or have fixtures
for the default VPC, default subnet and matching Ubuntu AMI data reads. These checks
cannot verify Ubuntu boot, SSM delivery, real IAM enforcement or a registry pull.

The #210 rehearsal downloaded LocalStack 2026.12.0 (image digest
`sha256:f059040ff2411b452c1970e7f2ec4cb6e790e3db1b983031f8776018d770042e`).
It exited with code 55 because `LOCALSTACK_AUTH_TOKEN` was missing. No apply or
destroy ran; the allowed verification endpoint for this rehearsal is `validate`.

## Destroy

The founder runs `tofu plan -destroy` and `tofu destroy` from this directory with
the same local state and credentials. Destroy terminates the instance and removes
its root volume. Keep a verified off-provider backup before destroying the host.
The nonempty backup bucket refuses deletion; retain it, or remove its contents only
after confirming another verified backup exists, then repeat destroy. OpenTofu
does not remove the founder's SSM parameters, Cloudflare tunnel or DNS record.
