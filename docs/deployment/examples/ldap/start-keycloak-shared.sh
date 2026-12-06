#!/usr/bin/env bash
set -euo pipefail
sudo docker network inspect acmesecure-vps_default --format '{{.Name}}'
sudo install -d -m 0700 /etc/acme-identity
sudo install -d -m 0755 /srv/acme-identity /etc/acme-identity/truststores
sudo install -m 0644 /srv/kiwi/ldap-ca.pem /etc/acme-identity/truststores/ldap-ca.pem

sudo python3 - <<'PY'
import os
import subprocess
from getpass import getpass

origin = subprocess.check_output([
    "/usr/local/sbin/acme-compose", "exec", "-T", "backstage",
    "printenv", "BACKSTAGE_ORIGIN",
], text=True).strip().rstrip("/")
if not origin.startswith("https://"):
    raise SystemExit("Expected an HTTPS BACKSTAGE_ORIGIN")
from pathlib import Path
path = Path("/etc/acme-identity/runtime.env")
if path.exists():
    existing = dict(line.split("=", 1) for line in path.read_text().splitlines()
                    if line and not line.startswith("#") and "=" in line)
    if existing.get("KC_HOSTNAME") != origin + "/sso" or not existing.get("KC_DB_PASSWORD"):
        raise SystemExit("Existing runtime.env differs or lacks the DB password; review it manually")
    path.chmod(0o600)
    print("Existing protected Keycloak configuration retained")
else:
    db_password = getpass("Existing keycloak database-role password: ")
    admin_password = getpass("Choose a new bootstrap-admin password: ")
    if not db_password or not admin_password:
        raise SystemExit("Passwords must not be empty")
    if admin_password != getpass("Repeat the bootstrap-admin password: "):
        raise SystemExit("Administrator passwords do not match")
    values = {
        "KC_DB_PASSWORD": db_password,
        "KC_BOOTSTRAP_ADMIN_PASSWORD": admin_password,
        "KC_HOSTNAME": origin + "/sso",
    }
    if any("\n" in value or "\r" in value for value in values.values()):
        raise SystemExit("Environment values must be single-line")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        for key, value in values.items():
            handle.write(key + "=" + value + "\n")
    print("Protected Keycloak configuration saved")
PY

sudo tee /srv/acme-identity/compose.yaml >/dev/null <<'YAML'
services:
  keycloak:
    image: quay.io/keycloak/keycloak:26.8.2
    command: [start, --cache=local]
    env_file:
      - path: /etc/acme-identity/runtime.env
        format: raw
    environment:
      KC_DB: postgres
      KC_DB_URL: jdbc:postgresql://postgres:5432/keycloak
      KC_DB_USERNAME: keycloak
      KC_DB_POOL_INITIAL_SIZE: '1'
      KC_DB_POOL_MIN_SIZE: '1'
      KC_DB_POOL_MAX_SIZE: '5'
      KC_BOOTSTRAP_ADMIN_USERNAME: bootstrap-admin
      KC_HTTP_ENABLED: 'true'
      KC_HTTP_RELATIVE_PATH: /sso
      KC_PROXY_HEADERS: xforwarded
      JAVA_OPTS_KC_HEAP: '-Xms128m -Xmx512m'
    ports:
      - 127.0.0.1:8180:8080
    volumes:
      - /etc/acme-identity/truststores:/opt/keycloak/conf/truststores:ro
    networks: [backstage]
    mem_limit: 1g
    init: true
    restart: unless-stopped
networks:
  backstage:
    external: true
    name: acmesecure-vps_default
YAML

sudo tee /usr/local/sbin/identity-compose >/dev/null <<'SH'
#!/bin/sh
set -eu
exec docker compose --project-name acme-identity \
  --project-directory /srv/acme-identity \
  -f /srv/acme-identity/compose.yaml "$@"
SH
sudo chmod 0755 /usr/local/sbin/identity-compose

sudo /usr/local/sbin/identity-compose config --quiet
sudo /usr/local/sbin/identity-compose pull
sudo /usr/local/sbin/identity-compose up -d
