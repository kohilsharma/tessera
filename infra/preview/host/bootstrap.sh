#!/usr/bin/env bash
set -euo pipefail

TESSERA_ETC=${TESSERA_ETC:-/etc/tessera}
TESSERA_OPT=${TESSERA_OPT:-/opt/tessera}
TESSERA_STATE=${TESSERA_STATE:-/var/lib/tessera}
REGISTRY=${REGISTRY:-ghcr.io}
SYSTEMD_DIR=${SYSTEMD_DIR:-/etc/systemd/system}

fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
write_only=false
if [[ $# == 1 && $1 == --write-units-only ]]; then
  write_only=true
elif (( $# )); then
  fail 'usage: bootstrap.sh [--write-units-only]'
fi

if ! "$write_only"; then
  (( EUID == 0 )) || fail 'bootstrap.sh must run as root'
  for file in compose.env app.env host.env tunnel-credentials.json; do
    [[ -f "$TESSERA_ETC/$file" ]] || fail "missing $TESSERA_ETC/$file"
  done
  [[ -f "$(dirname -- "${BASH_SOURCE[0]}")/pull.sh" ]] || fail 'pull.sh must be beside bootstrap.sh'

  # shellcheck source=/dev/null
  . /etc/os-release
  [[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || fail 'bootstrap.sh requires Ubuntu 24.04'
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y ca-certificates curl restic rclone jq
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker.service

  if [[ -z $(swapon --show --noheadings) ]]; then
    if [[ ! -e /swapfile ]]; then
      install -m 0600 /dev/null /swapfile
      fallocate -l 2G /swapfile
      mkswap /swapfile
    fi
    chmod 0600 /swapfile
    swapon /swapfile
    if ! awk '$1 == "/swapfile" { found=1 } END { exit !found }' /etc/fstab; then
      printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
    fi
  fi

  install -d -m 0700 -o root -g root "$TESSERA_ETC" "$TESSERA_STATE"
  for file in compose.env app.env host.env tunnel-credentials.json; do
    chown root:root "$TESSERA_ETC/$file"
    chmod 0600 "$TESSERA_ETC/$file"
  done
  install -d -m 0755 -o 10001 -g 10001 "$TESSERA_STATE/uploads"
fi

install -d -m 0755 "$TESSERA_OPT/bin" "$SYSTEMD_DIR"
# Keep ${...} literal so tc expands its runtime overrides.
# shellcheck disable=SC2016
{
  printf '#!/usr/bin/env bash\nset -euo pipefail\n'
  printf 'TESSERA_ETC=${TESSERA_ETC:-%q}\n' "$TESSERA_ETC"
  printf 'TESSERA_OPT=${TESSERA_OPT:-%q}\n' "$TESSERA_OPT"
  printf 'TESSERA_STATE=${TESSERA_STATE:-%q}\n' "$TESSERA_STATE"
  cat <<'EOF'
export APP_ENV_FILE=${APP_ENV_FILE:-$TESSERA_ETC/app.env}
export UPLOADS_HOST_DIR=${UPLOADS_HOST_DIR:-$TESSERA_STATE/uploads}
export TUNNEL_CREDENTIALS_FILE=${TUNNEL_CREDENTIALS_FILE:-$TESSERA_ETC/tunnel-credentials.json}
exec docker compose -p tessera-preview -f "$TESSERA_OPT/ops/compose.yaml" --env-file "$TESSERA_ETC/compose.env" "$@"
EOF
} > "$TESSERA_OPT/bin/tc"
chmod 0755 "$TESSERA_OPT/bin/tc"

# systemd quotes differ from shell quotes, and percent signs introduce specifiers.
unit_quote() {
  local value=$1
  value=${value//\\/\\\\}
  value=${value//\"/\\\"}
  value=${value//%/%%}
  printf '"%s"' "$value"
}
{
  cat <<'EOF'
[Unit]
Description=Pull the Tessera Preview release
Wants=network-online.target
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=oneshot
TimeoutStartSec=90min
UMask=0077
EOF
  for setting in "TESSERA_ETC=$TESSERA_ETC" "TESSERA_OPT=$TESSERA_OPT" "TESSERA_STATE=$TESSERA_STATE" "REGISTRY=$REGISTRY"; do
    printf 'Environment=%s\n' "$(unit_quote "$setting")"
  done
  pull_path=${TESSERA_OPT//\$/\$\$}/bin/pull.sh
  printf 'ExecStart=/bin/bash %s\n' "$(unit_quote "$pull_path")"
} > "$SYSTEMD_DIR/tessera-pull.service"
cat > "$SYSTEMD_DIR/tessera-pull.timer" <<'EOF'
[Unit]
Description=Check the Tessera Preview release every five minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF
{
  cat <<'EOF'
[Unit]
Description=Back up the Tessera Preview
Wants=network-online.target
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=oneshot
TimeoutStartSec=45min
UMask=0077
EOF
  for setting in "TESSERA_ETC=$TESSERA_ETC" "TESSERA_OPT=$TESSERA_OPT" "TESSERA_STATE=$TESSERA_STATE"; do
    printf 'Environment=%s\n' "$(unit_quote "$setting")"
  done
  backup_path=${TESSERA_OPT//\$/\$\$}/ops/host/backup.sh
  printf 'ExecStart=/bin/bash %s\n' "$(unit_quote "$backup_path")"
} > "$SYSTEMD_DIR/tessera-backup.service"
cat > "$SYSTEMD_DIR/tessera-backup.timer" <<'EOF'
[Unit]
Description=Back up the Tessera Preview daily

[Timer]
OnCalendar=*-*-* 21:30:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF
chmod 0644 "$SYSTEMD_DIR/tessera-pull.service" "$SYSTEMD_DIR/tessera-pull.timer" \
  "$SYSTEMD_DIR/tessera-backup.service" "$SYSTEMD_DIR/tessera-backup.timer"

if ! "$write_only"; then
  install -m 0755 "$(dirname -- "${BASH_SOURCE[0]}")/pull.sh" "$TESSERA_OPT/bin/pull.sh.next"
  mv -f "$TESSERA_OPT/bin/pull.sh.next" "$TESSERA_OPT/bin/pull.sh"
  systemctl daemon-reload
  systemctl enable --now tessera-pull.timer
  # The timer and bootstrap share the same service, so their pulls cannot overlap.
  # Schedule backups even if the first pull fails; the shared lock keeps them apart.
  systemctl enable --now tessera-backup.timer
  systemctl start tessera-pull.service
fi
