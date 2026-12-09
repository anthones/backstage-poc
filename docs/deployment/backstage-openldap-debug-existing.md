# Backstage OIDC debugging for the existing fixed-path deployment

Prepared 9 December 2026. This accompanies the deployment from commit
`a5e7e99` (`HEAD~1` when requested), before `fcdd5ca` introduced exported paths
and a different certificate/network recipe. It does not require the new
operator profile or rerunning deployment. Commands run in Bash over SSH.

Use the installed wrappers `/usr/local/sbin/acme-compose` and
`/usr/local/sbin/identity-compose`, services `backstage` and `keycloak`, and
the existing files under `/etc/acmesecure` and `/srv/acme-identity`.
The source checkout seen in the session is `/home/debian/proj/backstage-poc`;
these diagnostic commands do not relocate it or replace wrapper paths.

The observed failure is `getaddrinfo ENOTFOUND some.server`. This proves a
hostname lookup failed during discovery, before LDAP authentication. It does
not establish whether the cause is a wrong discovery URL, a missing host
mapping or a redirect to another hostname. The VPS has not been inspected
from this workstation; the following commands collect that evidence.

## 1. Inspect the running URL and reproduce the failure

This prints no client/session secrets. Discovery uses `redirect: "manual"` so
a redirect cannot conceal which endpoint was actually reached.

```bash
sudo /usr/local/sbin/acme-compose exec -T backstage node -e '
const dns = require("node:dns").promises;
const fs = require("node:fs");
(async () => {
  const url = new URL(process.env.AUTH_OIDC_METADATA_URL);
  console.log("Running discovery URL:", url.origin + url.pathname);
  console.log("Backstage origin:", new URL(process.env.BACKSTAGE_ORIGIN).origin);
  const hosts = fs.readFileSync("/etc/hosts", "utf8").split("\n")
    .filter(line => line.split("#")[0].trim().split(/\s+/).slice(1).includes(url.hostname));
  console.log("Matching /etc/hosts entries:", hosts);
  console.log("Resolved addresses:", await dns.lookup(url.hostname, { all: true }));
  const response = await fetch(url, {
    redirect: "manual", signal: AbortSignal.timeout(10000),
  });
  console.log("Discovery HTTP:", response.status);
  const location = response.headers.get("location");
  if (location) {
    const target = new URL(location, url);
    console.log("Redirect:", target.origin + target.pathname);
  }
  if (!response.ok) throw new Error("Discovery did not return HTTP 200");
  const metadata = await response.json();
  console.log({issuer: metadata.issuer, token_endpoint: metadata.token_endpoint});
})().catch(error => {
  console.error(error.message, error.cause?.message ?? "");
  process.exitCode = 1;
});
'
```

In the **old** recipe, the discovery URL should be the existing public HTTPS
origin followed by `/sso/realms/acmesecure/.well-known/openid-configuration`.
It should not yet use `poc-sso`; that alias is introduced by the new recipe.
The browser uses the same public origin, but the backend performs discovery.

## 2. Compare intended configuration with the actual container

First inspect the protected files selectively; do not print complete env files.
URLs are printed without credentials/query parameters.

```bash
sudo python3 - <<'PY'
from pathlib import Path
from urllib.parse import urlsplit
def read(path):
    return dict(line.split("=", 1) for line in Path(path).read_text().splitlines()
                if line and not line.startswith("#") and "=" in line)
runtime = read("/etc/acmesecure/runtime.env")
oidc = read("/etc/acmesecure/oidc.env")
for label, value in (
    ("Saved Backstage origin", runtime.get("BACKSTAGE_ORIGIN", "")),
    ("Saved discovery URL", oidc.get("AUTH_OIDC_METADATA_URL", "")),
):
    url = urlsplit(value)
    host = url.hostname or "<missing>"
    print(label + ":", url.scheme + "://" + host +
          (":" + str(url.port) if url.port else "") + url.path)
print("Saved BACKSTAGE_HOST:", runtime.get("BACKSTAGE_HOST", "<missing>"))
PY

sudo /usr/local/sbin/acme-compose config --format json | python3 -c '
import json, sys
service = json.load(sys.stdin)["services"]["backstage"]
print("Compose intends extra_hosts:", service.get("extra_hosts", {}))
print("Compose intends networks:", service.get("networks", {}))
'

sudo docker inspect --format '{{.Name}} extra_hosts={{json .HostConfig.ExtraHosts}}{{range $network, $settings := .NetworkSettings.Networks}}{{printf "\n  network=%s aliases=%v" $network $settings.Aliases}}{{end}}' \
  "$(sudo /usr/local/sbin/acme-compose ps -q backstage)"

sudo /usr/local/sbin/identity-compose ps
sudo docker inspect --format '{{.Name}}{{range $network, $settings := .NetworkSettings.Networks}}{{printf "\n  network=%s aliases=%v" $network $settings.Aliases}}{{end}}' \
  "$(sudo /usr/local/sbin/identity-compose ps -q keycloak)"
```

The Compose command pipes its resolved configuration directly into a filter;
only host mappings and network settings are printed. Do not rerun it without
that filter when collecting output for chat.

For the old recipe, expect the **actual metadata hostname** mapped to
`host-gateway` in Compose and a concrete host-gateway IP inside `/etc/hosts`.
`BACKSTAGE_HOST` must be only that hostname, with no scheme, path or port.

Interpret the results in this order:

1. If the saved/running discovery hostname differs from the intended public
   Backstage hostname, investigate that value before changing DNS.
2. If they match but the host mapping is missing, verify the final OIDC Compose
   layer and its `extra_hosts` entry. This is the old route through Caddy.
3. If Compose intends the correct URL/mapping but the container differs, the
   serving container has not received the change, or a different file overrides
   it. Compare before recreating anything.

## 3. Verify Keycloak independently of public DNS/TLS

```bash
set -o pipefail
curl --noproxy '*' --fail --silent --show-error --max-time 10 \
  http://127.0.0.1:8180/sso/realms/acmesecure/.well-known/openid-configuration \
  | python3 -c 'import json,sys; m=json.load(sys.stdin); print({k:m.get(k) for k in ("issuer","authorization_endpoint","token_endpoint","jwks_uri")})'
```

The issuer must remain the public HTTPS origin plus `/sso/realms/acmesecure`.
Connection failure points to Keycloak/listener health. A realm 404 means the
application realm/path needs checking. Neither is an LDAP password failure.
If required, inspect startup logs privately:

```bash
sudo /usr/local/sbin/identity-compose logs --tail=80 keycloak
```

Review/redact any log output before sharing it. A working discovery document
does not prove LDAP bind, client-secret matching or catalog identity resolution.

## 4. Conditional repair for the old public-host route

Run this only after the preceding output establishes that the intended public
hostname is correct and its host mapping is absent/wrong. It does not repair
the legacy certificate chain. Keep the original values for local rollback:

```bash
sudo cp -p -n /etc/acmesecure/runtime.env /etc/acmesecure/runtime.env.before-oidc-dns
sudo cp -p -n /etc/acmesecure/compose.oidc.yaml /etc/acmesecure/compose.oidc.yaml.before-oidc-dns
sudo cp -p -n /etc/acmesecure/oidc.env /etc/acmesecure/oidc.env.before-oidc-dns
sudo nano /etc/acmesecure/runtime.env
sudo nano /etc/acmesecure/compose.oidc.yaml
```

In `/etc/acmesecure/runtime.env`, set `BACKSTAGE_HOST` to the hostname from the
correct `BACKSTAGE_ORIGIN`, without `https://` or a port. In the **existing**
`services.backstage` block of `/etc/acmesecure/compose.oidc.yaml`, retain/add:

```yaml
    extra_hosts:
      - '${BACKSTAGE_HOST:?Set BACKSTAGE_HOST}:host-gateway'
```

Keep its image, env files, command, mounts and other settings. If the discovery
URL itself was wrong, edit **only** `AUTH_OIDC_METADATA_URL` in
`/etc/acmesecure/oidc.env` to the correct public discovery URL:

```bash
sudo nano /etc/acmesecure/oidc.env
sudo /usr/local/sbin/acme-compose config --quiet
```

After validation succeeds, recreate only Backstage, then repeat section 1:

```bash
sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never --force-recreate backstage
```

No application rebuild is required for these environment/host-mapping changes.
A plain `restart` does not apply changed environment or host mappings.
If DNS succeeds and the next error is certificate validation, that is progress
to the next layer; it is not a reason to set `NODE_TLS_REJECT_UNAUTHORIZED=0`.
A 403 is the existing `/sso` Caddy allowlist, not a DNS failure.

## 5. Next checkpoint: UNABLE_TO_GET_ISSUER_CERT_LOCALLY

The subsequent browser report shows HTTP 500 from OIDC start with
`unable to get local issuer certificate` / `UNABLE_TO_GET_ISSUER_CERT_LOCALLY`.
The failing connection has moved past hostname resolution to HTTPS certificate
validation in the backend. This does not yet establish LDAP bind success or
the exact defect in the certificate chain. A browser certificate exception
does not configure Node's trust store.

For the non-correctable legacy CA, use the existing Keycloak service's Docker
DNS name, `keycloak`, for private OIDC traffic. The newer general guide uses
the explicit alias `poc-sso`; no new alias is needed here if the existing
service name resolves on the shared network. Keep this HTTP hop on the same
VPS's private Docker network. Public browser URLs and the issuer remain HTTPS.
[Keycloak private backchannel support](https://www.keycloak.org/server/hostname#_utilizing_an_internal_url_for_communication_among_clients).

First test the internal route **before changing anything**:

```bash
sudo /usr/local/sbin/acme-compose exec -T backstage node -e '
(async () => {
  const response = await fetch("http://keycloak:8080/sso/realms/acmesecure/.well-known/openid-configuration", {
    redirect: "manual", signal: AbortSignal.timeout(10000),
  });
  console.log("Private discovery HTTP:", response.status);
  if (!response.ok) throw new Error("Private discovery did not return HTTP 200");
  const m = await response.json();
  console.log({issuer:m.issuer, authorization_endpoint:m.authorization_endpoint,
    token_endpoint:m.token_endpoint, userinfo_endpoint:m.userinfo_endpoint, jwks_uri:m.jwks_uri});
})().catch(error => { console.error(error.message, error.cause?.message ?? ""); process.exitCode = 1; });
'
```

If this fails, stop and collect its output. `ENOTFOUND keycloak` means the
shared network/service alias needs inspection. Connection refusal means the
listener/startup needs inspection. HTTP 403 may mean the realm requires HTTPS
for private requests too; inspect the realm policy deliberately rather than
setting it to `none`. Do not point the active backend at an unverified route.

After private discovery returns HTTP 200, keep a local copy of the existing
identity Compose file and edit just the indicated environment setting:

```bash
sudo cp -p -n /srv/acme-identity/compose.yaml /srv/acme-identity/compose.yaml.before-private-oidc
sudo nano /srv/acme-identity/compose.yaml
```

Under the existing `services.keycloak.environment`, add:

```yaml
      KC_HOSTNAME_BACKCHANNEL_DYNAMIC: 'true'
```

Preserve `KC_HOSTNAME` as the full public HTTPS URL ending `/sso`, existing DB
credentials, the loopback-only listener and all other settings. Do not copy a
replacement Compose file or rerun the startup/federation helpers.

```bash
sudo /usr/local/sbin/identity-compose config --quiet
# Only after validation succeeds:
sudo /usr/local/sbin/identity-compose up -d --no-deps --no-build --pull never --force-recreate keycloak
```

Allow Keycloak to finish startup, then verify the endpoint split from Backstage
before changing its active discovery configuration:

```bash
sudo /usr/local/sbin/acme-compose exec -T backstage node -e '
(async () => {
  const response = await fetch("http://keycloak:8080/sso/realms/acmesecure/.well-known/openid-configuration", {
    redirect: "manual", signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error(`Private discovery HTTP ${response.status}`);
  const m = await response.json();
  const issuer = process.env.BACKSTAGE_ORIGIN.replace(/\/$/, "") + "/sso/realms/acmesecure";
  if (m.issuer !== issuer) throw new Error("Issuer differs from the expected public HTTPS URL");
  if (new URL(m.authorization_endpoint).origin !== new URL(issuer).origin) {
    throw new Error("Browser authorization endpoint must stay on the public origin");
  }
  for (const key of ["token_endpoint", "userinfo_endpoint", "jwks_uri"]) {
    if (new URL(m[key]).origin !== "http://keycloak:8080") throw new Error(`Unexpected ${key}: private route not active`);
  }
  console.log("Public HTTPS issuer/login and private token/user-info/JWKS: PASS");
})().catch(error => { console.error(error.message, error.cause?.message ?? ""); process.exitCode = 1; });
'
```

Only after `PASS`, edit `/etc/acmesecure/oidc.env` and replace **only** the
`AUTH_OIDC_METADATA_URL` line with:

```text
AUTH_OIDC_METADATA_URL=http://keycloak:8080/sso/realms/acmesecure/.well-known/openid-configuration
```

```bash
sudo cp -p -n /etc/acmesecure/oidc.env /etc/acmesecure/oidc.env.before-private-oidc
sudo nano /etc/acmesecure/oidc.env
sudo /usr/local/sbin/acme-compose config --quiet
# Only after validation succeeds:
sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never --force-recreate backstage
```

Repeat section 1 against the now-running environment, then retry browser login.
No Backstage image rebuild is needed. Client/session secrets, callback, Caddy,
LDAP federation and Kiwi remain as deployed. New certificate errors after
the browser reaches Keycloak's username/password form must be attributed to
their actual connection; Keycloak's separate LDAPS trust has not been changed.
Do not set `NODE_TLS_REJECT_UNAUTHORIZED=0` to bypass HTTPS globally.

For rollback, restore the two `.before-private-oidc` files to their original
paths, validate both wrappers and recreate only their respective services.
These local copies reverse this configuration change; they do not invoke any
backup service or alter the identity database.

## 6. Material changes introduced after a5e7e99

These are real behavior changes in `fcdd5ca`, not just renamed shell variables.
They are **not deployed automatically** by updating this repository.

| Change | Difference from the old deployment / action |
| --- | --- |
| Private OIDC backchannel | Keycloak gets `KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true` and Docker alias `poc-sso`; Backstage discovery becomes `http://poc-sso:8080/sso/realms/acmesecure/.well-known/openid-configuration`. Public issuer, browser login and callback stay HTTPS. This requires a shared Docker network, private endpoint checks and container recreation. It avoids the broken public CA for backend OIDC calls. It is a separate migration, not a prerequisite for collecting DNS evidence. |
| Legacy LDAPS workaround | A new stunnel container authenticates the exact LDAP **server leaf** with `verifyPeer=yes`, `verifyChain=no`, then exposes plain LDAP only on selected private Docker networks and loopback. Keycloak uses `ldap://poc-ldap:1389`. Copying the CA alone into Java is no longer assumed sufficient. The pin must be independently confirmed; ordinary TLS crypto checks remain. |
| Public HTTPS workaround | Public probes use a mandatory server public-key pin with curl's scoped `--insecure`; browsers can use an isolated Chrome SPKI exception. This does not fix DNS or bypass the Caddy IP gate. |
| Caddy routing | After private OIDC is verified, backend discovery/token calls no longer traverse Caddy. The existing site-level IP gate can remain; the earlier Docker-subnet `/sso` exception is unnecessary. Preserve existing certificate directives and other sites. Do not change the gate as a DNS fix. |
| Application administrators | The old Backstage backend uses **allow-all**. The new `ldapAdminPolicy.ts.example` grants supported permissioned writes to `group:corporate/ldap-admins` and reads to others. Installing it requires replacing the allow-all module in `backstage/packages/backend/src/index.ts`, enabling permissions, adding the `pocAccess.adminGroup` setting, publishing trusted catalog memberships and rebuilding. Merely creating a Group confers no restriction under the old policy. Unpermissioned custom APIs still need controls. |
| Directory administrator discovery | New read-only helpers resolve explicit personal UIDs or direct `member`, `uniqueMember`, `memberUid` membership, with common/extra search bases for people outside `ou=users`. A special root bind DN without a personal UID is not an app login. Membership is a reviewed snapshot, not continuous grant/revocation sync. |
| Kiwi admin and TLS changes | A helper can provision/promote eligible active LDAP profiles to staff/superuser with an unusable local password; it refuses inactive profiles and commits grants together. The settings template adds scoped relay mode, replacing the old global TLS monkeypatch when deliberately selected. Neither change is needed for this Backstage DNS investigation; leave working Kiwi alone. |
| Backups | AWS/Restic, backup timers, SQL backup steps and artifact-backup prerequisites are deferred after the PoC. Skip those sections of the older guide. Do not create a nonexistent backup script merely to satisfy its rollback-record loop, and do not alter any unrelated existing jobs. Local config rollback copies remain useful. |
| Build/release handling | The new recipe uses a 2 GiB Node heap with a 3 GiB build-container limit, plus separately configured swap allowance. Its generated overlay preserves the actual running command/base wrapper and selects only Backstage's new image/public files. It does not replace the main `RELEASE_ID`. Do not mix its rollout record with the old one. |
| Helper compatibility | The new startup helper requires the exported profile. The updated federation helper defaults to the new LDAP relay and writes private OIDC discovery. Its bootstrap-retirement action reads the new generated JSON Compose format; the old installed file is YAML. Keep using the matching installed helper until intentionally migrating; do not overwrite it and rerun it during DNS repair. |

The full new recipe is in [the configurable resume guide](backstage-openldap-resume.md).
Keep its workflow separate from this fixed-path diagnosis. No new frontend,
Keycloak version upgrade, database recreation or Kiwi change is required just
to correct the observed `ENOTFOUND`.

## What to send back

Send the outputs from sections 1–3, excluding raw env files, tokens, client
secrets and unreviewed logs. They distinguish the configured host, the intended
mapping, the actual container mapping/network, and Keycloak availability. The
cause and successful browser sign-in remain unconfirmed until those VPS checks
and the real authorization-code exchange pass.
