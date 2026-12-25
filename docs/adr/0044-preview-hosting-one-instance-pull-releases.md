# 44. Preview hosting: one small instance, containers, pulled releases

Date: 2026-12-10
Status: Accepted
Amends: ADR-0041 (hosting target and backup destination, for now) and ADR-0015 (the hosted
instance runs in containers; development stays native). Brings spec 07's deployment forward for
the Preview only; where they differ, this record overrides spec 07.
Amended 2026-12-11 (PV-13, #206, PR #243): the Front is a locally-managed Cloudflare Tunnel.
Amended 2026-12-24 (PV-19, #212, PR #260): the instance runs in ap-south-2 (Hyderabad). No ap-south-1 zone had
t4g.small capacity that day; the price is the same. The backup bucket stays in ap-south-1.
Amended 2026-12-24 (PV-27, #220): the always-on cutover happened; the Preview's database is the record.

## Context

Spec 07 deploys last, on one OVH Singapore VPS with OVH Object Storage backups, and the
2026-11-14 amendment to ADR-0041 defers OVH until the product is finished. Tessera now needs a
hosted instance earlier: to rehearse the release, backup and recovery path that every later stage
reuses, and to show the current product to invited people. Hosting starts on AWS. Leaving it
must stay a restore and a DNS change, not a rewrite.

## Decision

**The Preview** is an invite-only hosted instance of the current product. Sign-up is closed
(Clerk invitations only). Preview invitations are not alpha invitations: spec 07's invitation
gate and ADR-0041's "complete the agreed release journeys before invitations" still govern the
alpha.

**Host.** One EC2 t4g.small (arm64, 2 GiB) in ap-south-2, with CPU credits in standard mode so a
burst throttles instead of billing. Measured on the live stack over a full hour that included the
clustering and graph passes: peak working set about 1.1 GiB, average 0.14 core against a
sustained baseline of 0.4 core. Swap and the firehose bound below cover the rest.

**Shape.** Docker Compose on the instance: cloudflared, web, API, the three workers and one Beat (one
server image, several commands), Postgres with pgvector, and Redis. ADR-0015's native layout stays
the development layout.

**Releases are pulled.** CI builds arm64 images on GitHub-hosted arm64 runners and pushes them to
GHCR. A timer on the instance pulls the release tag and restarts what changed. CI holds no cloud
credentials and the instance opens no inbound SSH port: operator shell access, such as the
cutover restore, goes through SSM Session Manager on the instance role. Rollback deploys the
previous tag, so Alembic migrations stay backward compatible for one release. OpenTofu under
`infra/aws/` creates the AWS pieces.

**Front.** Cloudflare (free plan) for DNS, TLS and a locally-managed Cloudflare Tunnel. A
`cloudflared` container dials out, so the instance admits no inbound traffic. Its routing lives in
the repo and names no hostname: paths matching `^/api/v1/` go to the API, everything else to the
web container. The tunnel credential is a secret on the instance, and the DNS record points at the
tunnel. The API trusts forwarding headers only from the tunnel container's fixed address, so the
rate limiter keeps one bucket per reader. Why: the instance then ran only while the founder worked, and
a stopped and started instance gets a new public IPv4; a tunnel needs no Elastic IP, no
DNS-editing token on the instance, no origin certificate, no Cloudflare address list in the
security group and no Caddy. Leaving Cloudflare means adding a reverse proxy back.

**Backups.** restic, encrypted, to S3 and to a second store outside AWS, because closing the
account closes the bucket. This replaces, for now, the "later OVH S3-compatible destination" in
ADR-0041's amendment.

**Firehose bound.** The Retention Window becomes a setting, seven days by default. The Preview runs
two days, so the database fits the instance's disk and page cache.

**Which database is the record.** Until the Preview runs always-on, the development database is
primary and the Preview's database is disposable. Going always-on is one cutover: restore the
latest backup on the instance, stop the development Beat, and work on clones afterwards. Two
primaries never ingest at once.

_2026-12-24 (#220):_ the cutover happened. The Preview runs all the time with the only Beat, and its database
is the record. The development Beat is stopped and disabled, and the development `tessera` database is a copy that
no longer ingests. Nothing copies it over the Preview again: a refresh now goes from a Preview backup to development.

**Serving rights stay open.** Invite-only limits who sees what Tessera serves; it grants no right
to serve it. Terms Class serving (ADR-0032) is unchanged, and spec 07's requirement to settle
serving rights still stands before the alpha and before any public access.

**Identity.** The Preview uses a Clerk production instance on its own domain. Production user ids
differ from development ones, so ADR-0043's import and reconciliation apply.

## Considered options

- **OVH Singapore now (ADR-0041's target).** Deferred, not rejected. Nothing in the Compose file,
  images or pull timer is AWS-specific.
- **A 4 GiB instance.** Several times the cost; the measured working set fits 2 GiB with a bounded
  firehose.
- **Push deploys (CI to the cloud provider's identity, registry and run-command services).** Ties
  CI to one provider's identity. Pulling from GHCR works the same on any later host.
- **Caddy behind Cloudflare's proxy (this record's first Front).** Ports 80 and 443 open to
  Cloudflare's address ranges, with an origin certificate. Dropped on 2026-12-11: each start's new
  public IPv4 needs an Elastic IP (charged while stopped) or a DNS-editing token on the instance,
  and the address list, certificate and Caddy container are three more things to keep current.
- **Zero-downtime deploys (Kamal).** A few seconds of restart per release is acceptable for an
  invite-only Preview. (2026-12-25: a release also stops the app for its backup's snapshot, about 4
  minutes, and longer while the CPU is throttled. Still accepted.)

## Consequences

- Leaving AWS means restoring the restic backup on another Linux host and pointing DNS at it. Only
  `infra/aws/` and the S3 repository are AWS-specific.
- The instance holds a long-lived read-only registry token, kept outside the repo.
