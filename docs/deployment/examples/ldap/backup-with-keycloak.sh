#!/usr/bin/env bash
# Install as /usr/local/sbin/acme-backup after following backstage-openldap-resume.md.
set -euo pipefail
umask 077
set -a
source /etc/acmesecure/backup.env
set +a
: "${RESTIC_REPOSITORY:?Configure an off-host repository}"
: "${RESTIC_PASSWORD_FILE:?Configure the repository password file}"
exec 9>/run/lock/acmesecure-backup.lock
flock -n 9
COMPOSE=/usr/local/sbin/acme-compose
IDENTITY=/usr/local/sbin/identity-compose
"$COMPOSE" ps --status running --services | grep -qx backstage
backstage_stopped=no
identity_stopped=no
wait_identity() {
  local attempt
  for attempt in {1..60}; do
    if curl --noproxy '*' --fail --silent --output /dev/null \
      --connect-timeout 2 --max-time 3 \
      http://127.0.0.1:8180/sso/realms/master/.well-known/openid-configuration; then
      return 0
    fi
    sleep 2
  done
  return 1
}
resume_services() {
  local result=$?
  trap - EXIT
  if [[ "$identity_stopped" == yes ]]; then
    "$IDENTITY" start keycloak && wait_identity || result=1
  fi
  if [[ "$backstage_stopped" == yes ]]; then
    "$COMPOSE" start backstage || result=1
  fi
  exit "$result"
}
trap resume_services EXIT
backstage_stopped=yes
"$COMPOSE" stop backstage
if "$IDENTITY" ps --status running --services | grep -qx keycloak; then
  identity_stopped=yes
  "$IDENTITY" stop keycloak
fi
"$COMPOSE" exec -T postgres pg_dumpall -U backstage > /var/backups/acmesecure/latest.sql.tmp
test -s /var/backups/acmesecure/latest.sql.tmp
mv /var/backups/acmesecure/latest.sql.tmp /var/backups/acmesecure/latest.sql
if [[ "$identity_stopped" == yes ]]; then
  "$IDENTITY" start keycloak
  wait_identity
  identity_stopped=no
fi
"$COMPOSE" start backstage
backstage_stopped=no
restic backup --tag acmesecure-vps \
  /var/backups/acmesecure/latest.sql \
  /etc/acmesecure /etc/acme-identity /etc/caddy \
  /usr/local/sbin/acme-compose /usr/local/sbin/identity-compose \
  /usr/local/sbin/acme-backup /srv/acme-identity /srv/acmesecure/releases
restic forget --tag acmesecure-vps --keep-daily 7 --keep-weekly 4 --prune
restic check
