#!/usr/bin/env bash
# Installed as /usr/local/sbin/sync-kiwi-directory; invoked manually or by systemd.
set -euo pipefail
umask 077
exec 9>/run/lock/kiwi-directory-sync.lock
flock -n 9 || { printf 'Another Kiwi directory job is running\n' >&2; exit 75; }
install -d -m 0700 /var/lib/kiwi-directory-sync
export LDAP_DIRECTORY_CONFIG_JSON
LDAP_DIRECTORY_CONFIG_JSON=$(cat /etc/poc/ldap-directory.json)
export LDAP_DIRECTORY_PREVIOUS_COUNTS
LDAP_DIRECTORY_PREVIOUS_COUNTS=$(python3 -c '
import json
from pathlib import Path
p=Path("/var/lib/kiwi-directory-sync/last-success.json")
print(json.dumps(json.loads(p.read_text())["counts"] if p.exists() else {}))
')
run_inventory() {
  /usr/local/sbin/kiwi-compose exec -T \
    -e LDAP_DIRECTORY_CONFIG_JSON -e LDAP_DIRECTORY_PREVIOUS_COUNTS \
    -e "LDAP_DIRECTORY_MODE=$1" web /Kiwi/manage.py shell --no-imports \
    -c 'import sys; exec(compile(sys.stdin.read(), "directory-inventory", "exec"), {"__name__":"__main__"})' \
    < /srv/acme-identity/directory-sync/directory_inventory.py
}
if [[ "${1:-}" == --audit ]]; then
  run_inventory audit
  exit
fi
if [[ "${1:-}" != --apply ]]; then
  printf 'Use --audit or --apply\n' >&2
  exit 2
fi
run_inventory audit > /var/lib/kiwi-directory-sync/audit.candidate.json
# ldap_sync_users preserves existing flags; it changes the configured profile fields.
/usr/local/sbin/kiwi-compose exec -T web /Kiwi/manage.py shell --no-imports -c '
import logging
from django.core.management import call_command
logging.getLogger("django_python3_ldap.ldap").setLevel(logging.WARNING)
call_command("ldap_sync_users", verbosity=0)
'
run_inventory groups > /var/lib/kiwi-directory-sync/result.candidate.json
mv /var/lib/kiwi-directory-sync/result.candidate.json /var/lib/kiwi-directory-sync/last-success.json
printf 'Kiwi directory users/groups synchronized successfully\n'
