# Resume Backstage OpenLDAP sign-in on the existing VPS

Prepared 6 December 2026 from the live troubleshooting session. This is a
standalone continuation, starting with the Keycloak startup commands from the
last message. It replaces guide-hopping for this particular deployment.

**Resume here:** the `keycloak` PostgreSQL role and database have been created,
the password has been set, and no errors were reported. Keycloak startup has
not yet been confirmed. Start at section 1; do not recreate the database or
regenerate its password. If Keycloak was already started, use section 3's checks
and continue from the first incomplete checkpoint.

## Confirmed deployment and scope

- Backstage **1.56.0**, new frontend (`frontend-defaults`, `plugin-catalog/alpha`)
  and new backend; existing features are catalog, nav, home, demo and delivery.
- Existing wrapper: `/usr/local/sbin/acme-compose`; source:
  `/srv/acmesecure/repo`; protected runtime file:
  `/etc/acmesecure/runtime.env`; PostgreSQL 17 service: `postgres`.
- Existing Backstage HTTPS origin is correct. Its real hostname is deliberately
  absent from this document; commands discover it from your configuration.
- VPS RAM: about **3.8 GiB total / 2.1 GiB available** before Keycloak; about
  **24 GiB disk available**. Port **8180** was unused.
- OpenLDAP, not AD/Samba: LDAPS; `inetOrgPerson`; login attribute `uid`;
  actual user DNs use `cn=...,ou=users,dc=ntp,dc=local`. Anonymous UID search
  works. End-user bind and profile lookup work. Certificates are self-signed.
- Kiwi is working: login, CSRF, sessions, dashboard, static assets and blocked
  registration/reset routes have passed. Its dead reset link is cosmetic.
  This procedure only reads its LDAP URL and public trust certificate.

The result is:

```text
https://BACKSTAGE_HOST/                 Backstage UI and API
https://BACKSTAGE_HOST/sso/             Keycloak through existing Caddy
https://BACKSTAGE_HOST/sso/realms/acmesecure
                                       OIDC issuer
Keycloak -> verified LDAPS -> OpenLDAP
```

Backstage's LDAP catalog provider is not a password login provider. This guide
uses OIDC for sign-in and one real catalog User for the pilot. Bulk catalog/group
synchronization is a separate later change.
[Backstage LDAP](https://backstage.io/docs/integrations/ldap/org/),
[Backstage OIDC](https://backstage.io/docs/auth/oidc/).

Keycloak shares the PostgreSQL **server**, with its own database/role. It adds
one container capped at **1 GiB**, with a **512 MiB Java heap** and small DB pool.
This is a measured pilot budget; Keycloak recommends 2 GiB for smaller production
installations. Do not treat successful startup as a load/capacity test.
[Keycloak memory guidance](https://www.keycloak.org/server/containers#_specifying_different_memory_settings).

All VPS commands run in **Bash over SSH**, with sudo where shown. Stop on an
unexpected error. Do not use `down -v`, rerun the original server/DB secret
initialization, print full resolved Compose configuration, or paste credentials
into Git/chat. Passwords below are prompted or written directly to protected
files. Keep your SSH/sudo session available through cutover.

## 1. Make these files available on the VPS

The new guide has companion files in `docs/deployment/examples/ldap/`:

| File | Purpose |
| --- | --- |
| `start-keycloak-shared.sh` | The previous message's startup procedure, made resumable; one Keycloak, shared PostgreSQL, `/sso`, private listener, prompted secrets |
| `configure-keycloak-pilot.py` | Python standard-library Admin REST helper for anonymous OpenLDAP discovery, read-only mappers, one approved pilot, OIDC client and protected secret export |
| `compose.oidc-shared.yaml` | Backstage-only image override, final auth config, protected env, internal DNS route to Caddy |
| `backup-with-keycloak.sh` | Coordinated Backstage/Keycloak backup using the existing encrypted off-host repository |
| `corporateSignIn.tsx.example` | Existing new-frontend Company account sign-in module |
| `app-config.oidc.yaml` | Existing OIDC runtime config; disables Guest and matches a catalog User by verified email |

Commit/transfer this guide and its companions using your usual repository
workflow before continuing. A guide written on your workstation does not update
the VPS checkout automatically. No secrets belong in these source files.

If using the accompanying `backstage-openldap-resume.tar.gz` bundle instead of
Git, copy that single file from your workstation using your existing SSH target:

```bash
# Workstation: replace YOUR_VPS with the existing SSH hostname/IP/alias.
scp /tmp/backstage-openldap-resume.tar.gz debian@YOUR_VPS:/tmp/
```

To regenerate the bundle later, run this from the workstation checkout root:

```bash
tar -czf /tmp/backstage-openldap-resume.tar.gz \
  docs/deployment/backstage-openldap-resume.md \
  docs/deployment/examples/ldap/start-keycloak-shared.sh \
  docs/deployment/examples/ldap/configure-keycloak-pilot.py \
  docs/deployment/examples/ldap/compose.oidc-shared.yaml \
  docs/deployment/examples/ldap/backup-with-keycloak.sh \
  docs/deployment/examples/ldap/corporateSignIn.tsx.example \
  docs/deployment/examples/ldap/app-config.oidc.yaml \
  scripts/test_keycloak_pilot_helper.py
```

Then, on the VPS as the checkout owner, inspect and extract its repository-relative
paths. The archive contains this guide, its companions and the offline helper
test; it contains no credentials or Kiwi configuration.

```bash
tar -tzf /tmp/backstage-openldap-resume.tar.gz
tar -xzf /tmp/backstage-openldap-resume.tar.gz -C /srv/acmesecure/repo
```

```bash
cd /srv/acmesecure/repo
ls docs/deployment/examples/ldap/{start-keycloak-shared.sh,configure-keycloak-pilot.py,compose.oidc-shared.yaml,backup-with-keycloak.sh,corporateSignIn.tsx.example,app-config.oidc.yaml}
sudo docker compose version
sudo /usr/local/sbin/acme-compose ps
```

Compose **2.30 or newer** is required for the `env_file: format: raw` entries.
Raw mode preserves literal `$`, quotes and backslashes in passwords; do not add
shell quoting around values in those raw env files.
[Compose env files](https://docs.docker.com/reference/compose-file/services/#env_file).

## 2. Save a persistent rollback/resume record

Run once **before changing Caddy or Backstage**. Repeating it retains the first
record and backups. The record contains paths/versions, not passwords; its copies
of old configuration remain root-only.

```bash
sudo install -d -m 0700 /etc/acme-identity
sudo python3 - <<'PY'
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess

record = Path("/etc/acme-identity/rollout.json")
if record.exists():
    print("Existing rollback/resume record retained")
else:
    values = dict(line.split("=", 1) for line in Path("/etc/acmesecure/runtime.env").read_text().splitlines()
                  if line and not line.startswith("#") and "=" in line)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    revision = subprocess.check_output(["git", "-C", "/srv/acmesecure/repo", "rev-parse", "--short", "HEAD"], text=True).strip()
    data = {
        "stamp": stamp, "origin": values["BACKSTAGE_ORIGIN"].rstrip("/"),
        "old_release_dir": values["RELEASE_DIR"], "old_release_id": values["RELEASE_ID"],
        "release_id": "oidc-" + stamp + "-" + revision,
    }
    container = subprocess.check_output(["/usr/local/sbin/acme-compose", "ps", "-q", "backstage"], text=True).strip()
    deployed = json.loads(subprocess.check_output(["docker", "inspect", container], text=True))[0]
    data["old_backstage_image"] = deployed["Config"]["Image"]
    data["old_backstage_image_id"] = deployed["Image"]
    data["release_dir"] = "/srv/acmesecure/releases/" + data["release_id"]
    data["image"] = "acmesecure-vps/backstage:" + data["release_id"]
    for source, key in (("/usr/local/sbin/acme-compose", "old_wrapper"),
                        ("/etc/acmesecure/runtime.env", "old_runtime"),
                        ("/usr/local/sbin/acme-backup", "old_backup"),
                        ("/etc/caddy/Caddyfile", "old_caddy")):
        target = "/etc/acme-identity/" + Path(source).name + ".before-oidc-" + stamp
        data[key + "_mode"] = stat.S_IMODE(os.stat(source).st_mode)
        shutil.copy2(source, target)
        os.chmod(target, 0o600)
        data[key] = target
    fd = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(data, handle, indent=2)
    print("Saved rollback/resume record")
PY
```

**Run this context block now and after reconnecting later.** It restores the same
candidate release variables rather than generating a different tag mid-procedure.
The values are shell-quoted by Python; database passwords are not loaded.

```bash
cd /srv/acmesecure/repo
eval "$(sudo python3 - <<'PY'
import json
import shlex
from urllib.parse import urlsplit
s = json.load(open("/etc/acme-identity/rollout.json"))
values = {"BACKSTAGE_ORIGIN": s["origin"], "BACKSTAGE_HOST": urlsplit(s["origin"]).hostname,
          "OIDC_STAMP": s["stamp"], "OIDC_RELEASE_ID": s["release_id"],
          "OIDC_RELEASE_DIR": s["release_dir"], "BACKSTAGE_OIDC_IMAGE": s["image"],
          "OLD_RELEASE_DIR": s["old_release_dir"]}
for name, value in values.items():
    print("export " + name + "=" + shlex.quote(value))
PY
)"
```

## 3. Start or resume Keycloak — the last message's procedure

The database creation steps are already complete. You can verify them without
changing anything:

```bash
sudo /usr/local/sbin/acme-compose exec -T postgres \
  psql -X -U backstage -d postgres \
  -c "SELECT datname, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname = 'keycloak';"
```

Expect database and owner `keycloak`.

Now run the companion startup script. It contains the previous message's
commands in one version-controlled file:

```bash
bash docs/deployment/examples/ldap/start-keycloak-shared.sh
```

On first execution, supply the **existing database-role password**, then choose
and confirm a **new bootstrap-admin password**. Store both in your password
manager. On resume, an existing valid protected env file is retained.

The script makes these exact changes:

- `/etc/acme-identity/runtime.env`, root-only `0600`, raw values for
  `KC_DB_PASSWORD`, `KC_BOOTSTRAP_ADMIN_PASSWORD`, and
  `KC_HOSTNAME=YOUR_EXISTING_BACKSTAGE_ORIGIN/sso`;
- `/etc/acme-identity/truststores/ldap-ca.pem`, copied from
  `/srv/kiwi/ldap-ca.pem`, mounted read-only into Keycloak's default truststore
  directory; Java's LDAP certificate validation is independent of Kiwi/Python;
- `/srv/acme-identity/compose.yaml`: Keycloak **26.8.2**, production `start`,
  local single-node cache, PostgreSQL URL `jdbc:postgresql://postgres:5432/keycloak`,
  separate DB user, pool 1–5, `/sso`, forwarded proxy headers, 512 MiB heap,
  1 GiB container limit, and **only** `127.0.0.1:8180 -> 8080`;
- `/usr/local/sbin/identity-compose`, independent project `acme-identity`, joined
  to existing `acmesecure-vps_default`; it adds no database container or host DB port.

This is deliberately different from the older `compose.keycloak.yaml`, which
starts a second PostgreSQL container. Do not deploy both identity recipes.
[Keycloak release](https://www.keycloak.org/2026/11/keycloak-2682-released),
[containers](https://www.keycloak.org/server/containers),
[truststores](https://www.keycloak.org/server/keycloak-truststore).

Watch startup:

```bash
sudo /usr/local/sbin/identity-compose logs -f --tail=50 keycloak
```

When Keycloak reports **started**, Ctrl+C ends log following and leaves the
container running. Then:

```bash
set -o pipefail
curl --noproxy '*' --fail --silent --show-error \
  http://127.0.0.1:8180/sso/realms/master/.well-known/openid-configuration \
  | jq '{issuer, token_endpoint}'
sudo /usr/local/sbin/identity-compose ps
sudo docker stats --no-stream
```

Expect an issuer ending **`/sso/realms/master`**, with the existing HTTPS
Backstage origin, and Keycloak below its 1 GiB limit. Initial startup includes
schema initialization and image augmentation; retry discovery after startup
completes. If it exits/restarts, inspect logs and the container's OOM flag:

```bash
sudo docker inspect --format '{{.State.Status}} OOMKilled={{.State.OOMKilled}}' \
  "$(sudo /usr/local/sbin/identity-compose ps -a -q keycloak)"
```

A database password failure means correct `KC_DB_PASSWORD` in the protected
raw env file using `sudo nano /etc/acme-identity/runtime.env`, then recreate
Keycloak. Editing the env file does not change the PostgreSQL role's password:

```bash
sudo /usr/local/sbin/identity-compose up -d --force-recreate keycloak
```

**Checkpoint:** local master discovery works; Keycloak stays running without OOM.
No Backstage authentication cutover has happened yet.

## 4. Route `/sso` through the existing Caddy hostname

Find the existing operator/VPN allowlist and the Docker subnet:

```bash
sudo sed -n '1,200p' /etc/caddy/Caddyfile
sudo docker network inspect acmesecure-vps_default \
  --format '{{range .IPAM.Config}}{{println .Subnet}}{{end}}'
sudo nano /etc/caddy/Caddyfile
```

Preserve global options, Kiwi, customer-portal, and other site blocks. Change
only the **existing Backstage hostname block** into two mutually exclusive
handlers. The following uses examples: replace the hostname, client allowlist
and Docker subnet with your actual values.

```caddyfile
catalog.example.com {
    @sso path /sso /sso/*
    handle @sso {
        # Copy the actual operator/VPN ranges from demo_access.
        # Add the actual Backstage Docker subnet and host loopback for backchannel calls.
        @blocked_sso not remote_ip 198.51.100.25/32 172.18.0.0/16 127.0.0.1/8 ::1/128
        respond @blocked_sso "Access restricted" 403
        reverse_proxy 127.0.0.1:8180
    }

    handle {
        import demo_access
        @health path /.backstage/health/*
        respond @health 404
        reverse_proxy 127.0.0.1:7007
    }
    log
}
```

Move the existing `import demo_access` **into the fallback handler**, as above.
Leaving it at site level would also block the backend's `/sso` requests before
the SSO-specific allowlist is considered. Its original client policy remains on
Backstage and the other site blocks. Do not use `handle_path`: Keycloak expects
the `/sso` prefix to reach it unchanged. Retain any other existing Backstage
response/header settings deliberately in the appropriate handler.

The OIDC Compose layer later resolves the public hostname to `host-gateway`
inside Backstage. The same HTTPS hostname, certificate and issuer remain in use;
only the backend's network route changes. Allowing its Docker subnet at `/sso`
does not allow it past the normal Backstage IP gate.
[Keycloak reverse proxy/path configuration](https://www.keycloak.org/server/reverseproxy).

```bash
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
curl --noproxy '*' --fail --silent --show-error \
  --resolve "$BACKSTAGE_HOST:443:127.0.0.1" \
  "$BACKSTAGE_ORIGIN/sso/realms/master/.well-known/openid-configuration" \
  | jq '{issuer, token_endpoint}'
```

Do not reload on a validation error. Expect the same issuer as section 3.
A 403 here means the SSO-specific allowlist has not permitted host loopback.
Browser access will still need NetOps to permit the actual browser/VPN source.

**Checkpoint:** local HTTPS discovery passes through Caddy with certificate
verification, and existing Backstage/Kiwi routes still point to their applications.

## 5. Configure the OpenLDAP pilot and confidential OIDC client over SSH

Install and run the included standard-library Python helper. It uses the
loopback Admin REST endpoint with the configured HTTPS forwarded origin; no
additional Java CLI process is needed on this small VPS. Environment proxies
are disabled for these loopback admin requests. Tokens stay in memory,
and secrets are written directly to protected files.

```bash
sudo install -m 0750 docs/deployment/examples/ldap/configure-keycloak-pilot.py \
  /srv/acme-identity/configure-keycloak-pilot.py
sudo python3 /srv/acme-identity/configure-keycloak-pilot.py configure
```

Enter `bootstrap-admin` (or your already-created permanent master administrator),
its password, and the **real approved pilot UID** that worked in Kiwi. The
helper reads the actual LDAPS URL from the running Kiwi container; it does not
copy Kiwi passwords or change Kiwi configuration.

The helper creates/updates the following in realm **`acmesecure`**:

| Setting | Value |
| --- | --- |
| LDAP vendor / mode | Other / `READ_ONLY` |
| Connection | Existing Kiwi LDAPS URL; certificate verification enabled |
| Search authentication | Anonymous, matching the proven directory behavior |
| Users DN / scope | `ou=users,dc=ntp,dc=local` / subtree |
| Username / RDN / UUID | `uid` / `cn` / `entryUUID` |
| User classes | `inetOrgPerson` |
| Eligibility | Exact static filter for the approved pilot UID |
| Registration sync | Disabled |
| Mappings | `uid` → username; `givenName` → firstName; `sn` → lastName; `mail` → email; all read-only, read from LDAP |
| Local registration/password recovery | Disabled; no SMTP/activation setup |
| OIDC client | `backstage`, confidential, authorization-code flow |
| Disabled grants | Direct password grants, implicit flow and service accounts |
| Callback | Existing Backstage origin + `/api/auth/oidc/handler/frame`, exact match |
| Scopes | Existing default profile/email scopes must be present |

There is **no DN template** and no AD UPN domain. Keycloak searches by UID and
binds using the returned DN. For CN-based DNs it can auto-create a full-name
mapper; the helper replaces that with explicit `givenName`/`sn` mappings so a
concatenated CN is not incorrectly split into names.

The helper performs a pilot-only LDAP sync, verifies the result belongs to the
LDAP provider and is enabled, then shows its directory email. Confirm that the
email is authoritative, unique and not writable by the ordinary directory user.
Only then type the exact email at the prompt. This is the explicit pilot
identity verification; it does not send an email.

If that email policy cannot be established, stop before deploying the email
resolver. Use a reviewed immutable-subject resolver instead; do not mark an
arbitrary editable email verified just to make sign-in work. The default OIDC
profile mapping needs verified email for the email-based catalog resolver.
[LDAP federation](https://www.keycloak.org/docs/latest/server_admin/index.html#_ldap),
[Backstage OIDC mapping source](https://github.com/backstage/backstage/blob/v1.56.0/plugins/auth-backend-module-oidc-provider/src/authenticator.ts).

After successful confirmation, the helper writes:

- `/etc/acmesecure/oidc.env`, mode `0600`: stable `AUTH_SESSION_SECRET`, exact
  discovery URL, client ID and client secret. It retains the session secret on
  reruns and refuses to replace another issuer/client's existing file.
- `/srv/acme-identity/pilot-user.yaml`: the non-secret catalog User entity with
  the confirmed directory email, namespace `corporate`, and lower-case UID name.

It does **not** grant application or Keycloak administrator privileges to the
pilot. Imported LDAP passwords are validated against LDAP, not copied locally.
Rerunning reconciles this named pilot configuration; do not change the pilot UID
casually because imported users/sessions from earlier runs need offboarding.

```bash
curl --noproxy '*' --fail --silent --show-error \
  --resolve "$BACKSTAGE_HOST:443:127.0.0.1" \
  "$BACKSTAGE_ORIGIN/sso/realms/acmesecure/.well-known/openid-configuration" \
  | jq '{issuer, authorization_endpoint, token_endpoint, userinfo_endpoint}'
sudo stat -c '%a %U %n' /etc/acmesecure/oidc.env
```

Expect realm `acmesecure` in all endpoints and root-owned mode `600` on the secret
file. Do not `cat` that file into a transcript.

### If LDAP sync fails

Inspect the local Keycloak logs. Its Java trust validation is separate from the
Python `VERIFY_X509_STRICT` monkeypatch currently present in Kiwi. Do not copy
that global monkeypatch or disable Java/Node certificate validation.

```bash
sudo /usr/local/sbin/identity-compose logs --tail=100 keycloak
LDAP_URL="$(sudo /usr/local/sbin/kiwi-compose exec -T web printenv LDAP_URL)"
read -r -p 'Approved pilot uid: ' PILOT_UID
LDAPTLS_REQCERT=demand LDAPTLS_CACERT=/srv/kiwi/ldap-ca.pem \
  ldapsearch -LLL -x -H "$LDAP_URL" -b 'ou=users,dc=ntp,dc=local' \
  "(&(objectClass=inetOrgPerson)(uid=$PILOT_UID))" dn uid givenName sn mail entryUUID
```

Use the simple UID alphabet enforced by the helper; do not insert arbitrary
LDAP filter syntax at this prompt. Verify one entry and a readable `entryUUID`.
For trust failures obtain the correct full CA chain or a corrected server
certificate from NetOps, verify the fingerprint and SAN, replace the mounted
trust bundle and recreate Keycloak. `LDAPTLS_REQCERT=never` only proved the
previous CLI connection worked; it is not a final trust configuration. An
`entryUUID`/search ACL failure requires NetOps to expose the needed attributes or
provide a dedicated read-only reader and corresponding deliberate config change.

**Checkpoint:** helper reports success; the realm/client exist; pilot identity
and its authoritative email are confirmed; secrets are stored privately.

## 6. Install the final Backstage runtime layer and test the backchannel

```bash
sudo install -m 0644 docs/deployment/examples/ldap/app-config.oidc.yaml \
  /etc/acmesecure/app-config.oidc.yaml
sudo install -m 0600 docs/deployment/examples/ldap/compose.oidc-shared.yaml \
  /etc/acmesecure/compose.oidc.yaml
```

The final auth config uses `production`, the protected session/client secrets,
`guest: null`, the exact callback, and
`emailMatchingUserEntityProfileEmail`. There is no sign-in-without-catalog-user
escape hatch and no Guest fallback. Leave both Backstage base URLs at the
existing origin, with no `/sso` suffix. Only the **issuer** uses `/sso`.

Test the planned container route without recreating Backstage yet:

```bash
sudo docker run --rm --memory=256m --memory-swap=256m \
  --network acmesecure-vps_default \
  --add-host "$BACKSTAGE_HOST:host-gateway" \
  node:24-trixie-slim node -e '
fetch(process.argv[1]).then(async response => {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const metadata = await response.json();
  console.log({issuer: metadata.issuer, token_endpoint: metadata.token_endpoint});
}).catch(error => {console.error(error.message); process.exit(1);});
' "$BACKSTAGE_ORIGIN/sso/realms/acmesecure/.well-known/openid-configuration"
```

A 403 is the SSO-specific Caddy source allowlist; a connection error is routing
or listener/firewall; a certificate error is Node trust. None is fixed by
turning off TLS verification. After cutover, repeat the probe in the actual
Backstage container, as section 10 shows.

### Only if the existing Backstage HTTPS certificate uses a private CA

Caddy's normal public certificate should already be trusted. If your deployment
instead has an internal/private issuer, get its verified CA chain from NetOps;
this is the **HTTPS identity endpoint CA**, not automatically the LDAP CA.

```bash
sudo install -d -m 0755 /etc/acmesecure/pki
sudo install -m 0644 /PATH/TO/VERIFIED-IDP-HTTPS-CA.pem /etc/acmesecure/pki/idp-ca.pem
sudo nano /etc/acmesecure/compose.oidc.yaml
```

Append under the existing `services.backstage.volumes` list:

```yaml
      - /etc/acmesecure/pki:/etc/ssl/corporate:ro
```

Append to `/etc/acmesecure/oidc.env` with `sudo nano`:

```dotenv
NODE_EXTRA_CA_CERTS=/etc/ssl/corporate/idp-ca.pem
```

Repeat the temporary probe with these additional `docker run` options before
its image name:

```text
--mount type=bind,src=/etc/acmesecure/pki,dst=/etc/ssl/corporate,readonly
--env NODE_EXTRA_CA_CERTS=/etc/ssl/corporate/idp-ca.pem
```

The helper preserves that optional setting on reruns. Recreate Backstage after
changing its trust bundle/env; Node reads the bundle at process startup.
[Node extra CA certificates](https://nodejs.org/api/cli.html#node_extra_ca_certsfile).

**Checkpoint:** the exact HTTPS issuer is reachable and trusted from Docker's
Backstage network using the host-gateway route.

## 7. Prepare Backstage source and the real catalog User

The source changes below apply to the confirmed vanilla 1.56.0 layout. They do
not change the running app until the new image is built and selected.

```bash
cd /srv/acmesecure/repo
git status --short
```

Use a working branch if desired (`git switch -c backstage-openldap-pilot`, once).
Keep any unrelated work. Do not reset the repository or checkout another
revision over local changes. Copy the new frontend module and pilot entity:

```bash
cp docs/deployment/examples/ldap/corporateSignIn.tsx.example \
  backstage/packages/app/src/modules/corporateSignIn.tsx
sudo install -m 0644 /srv/acme-identity/pilot-user.yaml catalog/corporate-users.yaml
```

The following guarded edit replaces the Guest backend, adds the new frontend
feature while preserving the existing features, and includes the pilot entity
in the catalog location. It can be repeated for this same known source layout.

```bash
python3 - <<'PY'
from pathlib import Path
backend = Path("backstage/packages/backend/src/index.ts")
text = backend.read_text()
old = "backend.add(import('@backstage/plugin-auth-backend-module-guest-provider'));"
new = "backend.add(import('@backstage/plugin-auth-backend-module-oidc-provider'));"
if old in text:
    text = text.replace(old, new)
elif new not in text:
    raise SystemExit("Unexpected auth backend source; review index.ts manually")
text = text.replace("// See https://backstage.io/docs/auth/guest/provider\n", "")
backend.write_text(text)
app = Path("backstage/packages/app/src/App.tsx")
text = app.read_text()
import_line = "import { corporateSignIn } from './modules/corporateSignIn';\n"
if import_line not in text:
    text = import_line + text
old = "features: [catalogPlugin, navModule, homeModule, demoPlugin, deliveryPlugin],"
new = "features: [catalogPlugin, navModule, homeModule, demoPlugin, deliveryPlugin, corporateSignIn],"
if old in text:
    text = text.replace(old, new)
elif new not in text:
    raise SystemExit("Unexpected frontend features; add corporateSignIn manually without dropping existing features")
app.write_text(text)
location = Path("catalog/all.yaml")
text = location.read_text()
entry = "    - ./corporate-users.yaml\n"
if entry not in text:
    anchor = "    - ./platform.yaml\n"
    if anchor not in text:
        raise SystemExit("Unexpected catalog location; add ./corporate-users.yaml to spec.targets manually")
    location.write_text(text.replace(anchor, anchor + entry, 1))
PY
```

Review `catalog/corporate-users.yaml`. Its email must exactly match the approved
Keycloak pilot email and must not duplicate **any** User profile email across
catalog namespaces. Its identity will be `user:corporate/UID_IN_LOWERCASE`.
Keep this catalog source writable only by trusted maintainers; authentication
mapping is not an authorization policy. The PoC still has its original
allow-all permission policy; LDAP sign-in does not introduce role enforcement.
[Backstage identity resolver](https://backstage.io/docs/auth/identity-resolver/).

If the real email is sensitive for your repository audience, maintain the User
file through your private deployment source rather than publishing it broadly.
It must still be included in the deployed catalog. No passwords/tokens belong
in the User entity.

## 8. Back up, then build within the 4 GB VPS budget

### Install the coordinated backup extension and take a backup

This retains the existing Restic settings, schedule, lock and retention. The
new script pauses both Backstage and Keycloak during `pg_dumpall`, restarts them,
and includes identity configs/wrapper and the shared SQL dump in encrypted
backup. `pg_dumpall` includes the new Keycloak database and role automatically.
Kiwi's backup procedure is unchanged.

```bash
sudo install -m 0750 docs/deployment/examples/ldap/backup-with-keycloak.sh \
  /usr/local/sbin/acme-backup
sudo /usr/local/sbin/acme-backup
sudo systemctl stop acmesecure-backup.timer
```

Do not proceed if backup fails. `acme-backup` can be run again after resolving a
lock or off-host repository error. The timer is paused during the build window
and must be started again in section 10 or after aborting the build.

### Create temporary build swap if necessary

The earlier guide's 4 GiB Node heap exceeds this VPS's total RAM. Use a bounded
3 GiB build container with a 2 GiB Node heap, and at least 2 GiB of host swap.
Backstage and Keycloak will be stopped during compilation. Swap reduces OOM
risk but is not a guarantee that every build fits; use a larger same-architecture
Linux build machine if this still fails. Do not run repeated unbounded builds
alongside the live applications.

```bash
free -h
sudo swapon --show
df -h / /var/lib/docker
```

If total swap is already at least 2 GiB, skip the next block. Otherwise, with
the reported 24 GiB disk headroom, create a dedicated **4 GiB** temporary swap
file. This block supports the normal ext4/XFS Debian layout and refuses to
replace an existing file or assume Btrfs swap behavior:

```bash
sudo bash <<'SH'
set -euo pipefail
swap_kib=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
if (( swap_kib < 2097152 )); then
  swap_path=/var/swap/backstage-build.swap
  install -d -m 0700 /var/swap
  case "$(findmnt -n -o FSTYPE -T /var/swap)" in
    ext4|xfs) ;;
    *) echo 'Use filesystem-supported swap provisioning or an external builder'; exit 1 ;;
  esac
  if [[ -e "$swap_path" ]]; then
    echo 'Existing build swap file: inspect swapon --show and activate it manually if appropriate'
    exit 1
  fi
  umask 077
  fallocate -l 4G "$swap_path"
  chmod 0600 "$swap_path"
  mkswap "$swap_path"
  swapon "$swap_path"
fi
SH
```

This adds no `/etc/fstab` entry and does not replace existing swap. If stopping
halfway, the file can remain; do not recreate it over an active swap file.

### Start the maintenance window and install/build the OIDC code

Only Backstage and its new identity container are stopped; keep PostgreSQL,
Kiwi and the other services running.

```bash
sudo /usr/local/sbin/acme-compose stop backstage
sudo /usr/local/sbin/identity-compose stop keycloak
```

Define the build helper again after reconnecting:

```bash
cd /srv/acmesecure/repo
sudo docker build -t acmesecure-vps/build:node24 \
  -f deploy/vps/Dockerfile.build deploy/vps
build_shell() {
  sudo docker run --rm --init --memory=3g --memory-swap=5g --cpus=2 \
    --user "$(id -u):$(id -g)" \
    --env HOME=/tmp --env NODE_OPTIONS=--max-old-space-size=2048 \
    --mount type=bind,src=/srv/acmesecure/repo,dst=/workspace \
    --workdir /workspace acmesecure-vps/build:node24 bash -euc "$1"
}
build_shell '
  cd backstage
  node .yarn/releases/yarn-4.13.0.cjs workspace backend add --exact @backstage/plugin-auth-backend-module-oidc-provider@0.4.22
  node .yarn/releases/yarn-4.13.0.cjs workspace app add --exact @backstage/core-app-api@1.20.6
  node .yarn/releases/yarn-4.13.0.cjs install --immutable
  node .yarn/releases/yarn-4.13.0.cjs tsc
  node .yarn/releases/yarn-4.13.0.cjs build:backend
'
```

The package pins match the confirmed Backstage 1.56.0 release. This rebuilds its
frontend/backend in Linux on the VPS architecture; do not copy macOS native
modules into the serving image. There is no need to rebuild unchanged service
images or all TechDocs for this auth-only change.
[Backstage release manifest](https://backstage.io/docs/releases/v1.56.0-changelog/),
[container build](https://backstage.io/docs/deployment/docker/).

Validate config schemas with dummy secrets (no IdP call is made):

```bash
build_shell '
  cd backstage
  AUTH_SESSION_SECRET=validation-only \
  AUTH_OIDC_METADATA_URL=https://catalog.example.com/sso/realms/acmesecure/.well-known/openid-configuration \
  AUTH_OIDC_CLIENT_ID=backstage AUTH_OIDC_CLIENT_SECRET=validation-only \
  BACKSTAGE_ORIGIN=https://catalog.example.com POSTGRES_PASSWORD=validation-only \
  node .yarn/releases/yarn-4.13.0.cjs backstage-cli config:check \
    --config app-config.yaml \
    --config ../deploy/vps/app-config.vps.yaml \
    --config ../docs/deployment/examples/ldap/app-config.oidc.yaml
'
git diff --check
git diff --stat
```

If install, type-check, bundle or config validation fails, **stop**. To return to
the existing deployment while investigating, start Keycloak, wait for its local
discovery to respond, then start the old Backstage container and backup timer:

```bash
sudo /usr/local/sbin/identity-compose start keycloak
# Once section 3 discovery succeeds:
sudo /usr/local/sbin/acme-compose start backstage
sudo systemctl start acmesecure-backup.timer
```

The active wrapper/runtime have not changed yet, so source edits alone do not
replace the old serving image.

### Stage the new catalog/config and build only the Backstage image

Reload section 2's context block if needed. Reuse existing TechDocs; if they are
missing in the checkout, restore the current published copy first:

```bash
if [ ! -f backstage/.techdocs/default/component/customer-portal/techdocs_metadata.json ]; then
  test -d "$OLD_RELEASE_DIR/public/techdocs"
  install -d backstage/.techdocs
  cp -a "$OLD_RELEASE_DIR/public/techdocs/." backstage/.techdocs/
fi
umask 022
python3 deploy/vps/prepare-public-files.py "$OIDC_RELEASE_DIR" "$BACKSTAGE_ORIGIN"
git rev-parse HEAD > "$OIDC_RELEASE_DIR/source-commit.txt"
git diff --binary > "$OIDC_RELEASE_DIR/source-working-tree.patch"
mkdir -p "$OIDC_RELEASE_DIR/source-record"
cp backstage/yarn.lock backstage/package.json "$OIDC_RELEASE_DIR/source-record/"
cp backstage/packages/backend/src/index.ts "$OIDC_RELEASE_DIR/source-record/backend-index.ts"
cp backstage/packages/backend/package.json "$OIDC_RELEASE_DIR/source-record/backend-package.json"
cp backstage/packages/app/src/App.tsx "$OIDC_RELEASE_DIR/source-record/App.tsx"
cp backstage/packages/app/src/modules/corporateSignIn.tsx "$OIDC_RELEASE_DIR/source-record/"
cp backstage/packages/app/package.json "$OIDC_RELEASE_DIR/source-record/app-package.json"
```

If the release directory already exists after an interrupted run, inspect it;
verify its staged catalog/config and source record match the code you are
building, then resume below. The staging script intentionally refuses to
overwrite a release. Prefer committing the reviewed auth/catalog changes through
your normal workflow and retain the exact built image as well.

Prepare a candidate runtime file without exposing or changing the existing
PostgreSQL password. The original `RELEASE_ID` stays in place for **all other
service images**. Backstage alone uses a new `BACKSTAGE_OIDC_IMAGE` tag, while
`RELEASE_DIR` selects the newly staged public files.

```bash
sudo python3 - <<'PY'
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
state = json.load(open("/etc/acme-identity/rollout.json"))
source = Path("/etc/acmesecure/runtime.env").read_text().splitlines()
updates = {"RELEASE_DIR": state["release_dir"], "BACKSTAGE_OIDC_IMAGE": state["image"],
           "BACKSTAGE_HOST": urlsplit(state["origin"]).hostname}
lines = [line for line in source if line.split("=", 1)[0] not in updates]
lines.extend(key + "=" + value for key, value in updates.items())
path = Path("/etc/acmesecure/candidate-oidc.env")
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.fchmod(fd, 0o600)
with os.fdopen(fd, "w") as handle:
    handle.write("\n".join(lines) + "\n")
PY
sudo docker compose --project-name acmesecure-vps \
  --env-file /etc/acmesecure/candidate-oidc.env \
  -f compose.yaml -f deploy/vps/compose.vps.yaml \
  -f /etc/acmesecure/compose.oidc.yaml config --quiet
sudo docker compose --project-name acmesecure-vps \
  --env-file /etc/acmesecure/candidate-oidc.env \
  -f compose.yaml -f deploy/vps/compose.vps.yaml \
  -f /etc/acmesecure/compose.oidc.yaml build backstage
sudo docker image inspect "$BACKSTAGE_OIDC_IMAGE" --format '{{.Id}}'
```

Do not replace `RELEASE_ID` globally or run a whole-project candidate rollout
when only the Backstage image has been built. The dedicated image override is
what keeps unchanged services on their existing images.

**Checkpoint:** source/lockfile changes reviewed, schemas/type-check/bundle pass,
staged pilot User exists, and the uniquely tagged Backstage image is built.

## 9. Cut over Backstage only

Start Keycloak first, and wait until its local and HTTPS `acmesecure` discovery
checks succeed again. The new backend may need discovery during initialization.

```bash
sudo /usr/local/sbin/identity-compose start keycloak
# Wait for section 3/5 discovery to succeed before the next block.
```

Make the main wrapper always include the final OIDC layer, then select the
candidate runtime. This is the first point the active Backstage deployment
configuration changes:

```bash
sudo tee /usr/local/sbin/acme-compose >/dev/null <<'SH'
#!/bin/sh
set -eu
exec docker compose --project-directory /srv/acmesecure/repo \
  --project-name acmesecure-vps \
  --env-file /etc/acmesecure/runtime.env \
  -f /srv/acmesecure/repo/compose.yaml \
  -f /srv/acmesecure/repo/deploy/vps/compose.vps.yaml \
  -f /etc/acmesecure/compose.oidc.yaml "$@"
SH
sudo chmod 0755 /usr/local/sbin/acme-compose
sudo install -m 0600 /etc/acmesecure/candidate-oidc.env /etc/acmesecure/runtime.env
sudo /usr/local/sbin/acme-compose config --quiet
sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never backstage
sudo /usr/local/sbin/acme-compose logs --tail=100 backstage
```

The `--no-deps` and service name prevent unrelated service recreation. Existing
PostgreSQL and Jira services must already be healthy/running. Do not replace
this with a full-stack `up` until you have validated the retained non-Backstage
image tags and any other pending source/Compose changes.

## 10. Verify the actual deployment

### VPS/container checks

```bash
sudo /usr/local/sbin/acme-compose ps
sudo /usr/local/sbin/identity-compose ps
curl --noproxy '*' --fail --show-error \
  http://127.0.0.1:7007/.backstage/health/v1/readiness
sudo /usr/local/sbin/acme-compose exec -T backstage node -e '
fetch(process.env.AUTH_OIDC_METADATA_URL).then(async response => {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const metadata = await response.json();
  console.log({issuer: metadata.issuer, token_endpoint: metadata.token_endpoint});
}).catch(error => {console.error(error.message); process.exit(1);});
'
sudo /usr/local/sbin/acme-compose exec -T backstage node -e '
for (const key of ["AUTH_SESSION_SECRET", "AUTH_OIDC_METADATA_URL", "AUTH_OIDC_CLIENT_ID", "AUTH_OIDC_CLIENT_SECRET"]) {
  if (!process.env[key]) throw new Error(`Missing ${key}`);
}
console.log("OIDC environment present; no secret values printed");
'
sudo docker stats --no-stream
free -h
```

Expect readiness success, exact issuer
`YOUR_BACKSTAGE_ORIGIN/sso/realms/acmesecure`, and no repeated restarts/OOM.
The local readiness route remains blocked at public Caddy by the existing health
rule; test it only on the private listener as above.

An optional provider-start probe verifies discovery and redirect configuration
without printing cookies, tokens, state, nonce or authorization query parameters:

```bash
sudo python3 - <<'PY'
import json
import secrets
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
origin = json.load(open("/etc/acme-identity/rollout.json"))["origin"]
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None
query = urlencode({"env": "production", "origin": origin, "scope": "openid profile email",
                   "flow": "popup", "nonce": secrets.token_urlsafe(32)})
request = Request("http://127.0.0.1:7007/api/auth/oidc/start?" + query,
                  headers={"Host": urlsplit(origin).netloc})
try:
    response = build_opener(NoRedirect).open(request, timeout=30)
except HTTPError as response:
    if response.code not in (302, 303):
        raise SystemExit("Provider start HTTP " + str(response.code) + "; inspect backend logs")
    destination = urlsplit(response.headers.get("Location", ""))
    print("Provider start HTTP:", response.code)
    print("Redirect destination:", destination.scheme + "://" + destination.netloc + destination.path)
else:
    raise SystemExit("Expected an OIDC redirect; got HTTP " + str(response.status))
PY
```

Expect an HTTPS redirect to this origin's
`/sso/realms/acmesecure/protocol/openid-connect/auth`. This is not a substitute
for completing the real browser authorization-code exchange.

### Browser acceptance from an allowlisted network

Open a **fresh private browser window** to the existing Backstage HTTPS origin:

1. See **Company account**, with no Guest option. Start sign-in.
2. Confirm the IdP URL is the same hostname under `/sso/realms/acmesecure`.
3. Enter the approved user's **UID and LDAP password**; no DN or administrator
   password belongs in this form. Check a wrong password fails too.
4. Return to Backstage without a redirect loop. In user settings, verify
   `user:corporate/LOWERCASE_UID`, not `user:default/guest`.
5. Check catalog, TechDocs, search, `/demo`, `/delivery`, and representative
   static assets. Verify the real pilot entity has no duplicate-email resolver error.
6. Confirm an unapproved directory UID fails the pilot filter. Verify user
   profile/email edits cannot replace authoritative LDAP fields.
7. Confirm Kiwi still signs in and its login/static URLs still serve correctly.

If the browser still says **Access restricted**, the appropriate Caddy/NetOps
source allowlist is still blocking that request. `/sso` and the Backstage root
have distinct matchers in this setup, so check both. Do not remove the gate or
switch to Guest to make that browser test appear successful. Server-side checks
can pass while browser access remains unverified.

### Resume backups and retain the artifact

```bash
sudo systemctl start acmesecure-backup.timer
sudo systemctl list-timers acmesecure-backup.timer
sudo /usr/local/sbin/acme-backup
sudo bash -euc 'set -a; source /etc/acmesecure/backup.env; set +a; restic snapshots --tag acmesecure-vps'
```

Retain the exact new Backstage image in your private registry or an encrypted
image archive; source and lockfiles alone do not retain the built artifact.
For a local temporary archive (copy it into your established encrypted/off-host
artifact retention before pruning old images):

```bash
sudo install -d -m 0700 /var/backups/acmesecure/images
sudo bash -euo pipefail -c 'umask 077; docker image save "$1" | gzip > "$2"' -- \
  "$BACKSTAGE_OIDC_IMAGE" "/var/backups/acmesecure/images/$OIDC_RELEASE_ID.tar.gz"
```

A local archive alone is not disaster recovery. The configuration/SQL backup
script does not automatically include this image directory. Add the selected
archive to the same encrypted Restic repository, without starting a second
concurrent backup job:

```bash
sudo bash -euc '
  set -a; source /etc/acmesecure/backup.env; set +a
  exec 9>/run/lock/acmesecure-backup.lock
  flock -n 9
  restic backup --tag acmesecure-oidc-image "$1"
  restic forget --tag acmesecure-oidc-image --group-by host,tags --keep-last 2 --prune
' -- "/var/backups/acmesecure/images/$OIDC_RELEASE_ID.tar.gz"
```

The image-tag retention groups across archive paths, keeping the two latest
image snapshots for this host/tag. Keep the original pre-OIDC rollback image
from the first deployment's artifact retention too. Restic retention does not
remove local archive files; remove obsolete local archives deliberately only
after the required current/rollback artifacts are retained off-host.

Temporary build swap can remain until you confirm safe steady-state memory. If
you choose to remove it, inspect actual usage first and stop on any `swapoff`
error; do not delete an active swap file:

```bash
sudo swapon --show
free -h
# Only when sufficient RAM is available and this is the dedicated build file:
sudo swapoff /var/swap/backstage-build.swap
# Only after swapoff succeeds and it is absent from swapon --show:
sudo rm /var/swap/backstage-build.swap
```

If swap is still needed after the build, keep it active and plan memory/capacity
before a reboot; this procedure did not make it persistent in `/etc/fstab`.

**Checkpoint:** server checks and full browser sign-in pass, Guest is disabled,
Kiwi is unchanged, backups run, and an exact rollback image is retained.

## 11. Replace the temporary bootstrap administrator

The LDAP pilot should not be made a Keycloak administrator. Create a separate,
permanent master-realm control-plane administrator through the helper:

```bash
sudo python3 /srv/acme-identity/configure-keycloak-pilot.py admin-user
```

Authenticate as the current master administrator; choose a new non-bootstrap
administrator username, contact email and password. The helper assigns the
master realm's administration role and verifies the new account can authenticate
and access the Admin API. Store its password in your password manager.

Now perform a **separate login** as that new administrator, either at
`YOUR_BACKSTAGE_ORIGIN/sso/admin/` from the approved network, or by running the
helper's next action (which authenticates again and verifies Admin API access):

```bash
sudo python3 /srv/acme-identity/configure-keycloak-pilot.py retire-bootstrap
```

Enter the **new permanent administrator's username/password**, not
`bootstrap-admin`. This action refuses to run as `bootstrap-admin`, deletes only
that temporary user, and removes bootstrap credentials from the protected env
and installed Compose file. Recreate Keycloak to discard the old container's
environment; this briefly interrupts new SSO operations:

```bash
sudo /usr/local/sbin/identity-compose config --quiet
sudo /usr/local/sbin/identity-compose up -d --force-recreate keycloak
# After discovery passes again:
sudo /usr/local/sbin/acme-backup
```

For normal starts use `identity-compose`; do not rerun the initial installer
script after retiring bootstrap because it reinstalls the initial Compose
recipe. Future helper runs accept the permanent administrator credentials.
[Keycloak bootstrap administration](https://www.keycloak.org/server/bootstrap-admin-recovery).

## 12. Rollback or stop safely

Before cutover, a failed build only requires restarting the old Backstage and
Keycloak containers and the backup timer, as section 8 shows. After cutover,
restore the saved **runtime and wrapper together**, then select the retained old
Backstage image through the old Compose config. This rollback returns the former
IP-restricted **Guest demonstration**; it is not an automatic LDAP-outage fallback
or an appropriate public workforce-auth policy.

```bash
sudo /usr/local/sbin/acme-compose stop backstage
sudo python3 - <<'PY'
import json
import os
import shutil
s = json.load(open("/etc/acme-identity/rollout.json"))
for key, target, mode in (("old_wrapper", "/usr/local/sbin/acme-compose", 0o755),
                          ("old_runtime", "/etc/acmesecure/runtime.env", 0o600)):
    shutil.copy2(s[key], target)
    os.chmod(target, mode)
PY
sudo /usr/local/sbin/acme-compose config --quiet
sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never backstage
curl --noproxy '*' --fail --show-error \
  http://127.0.0.1:7007/.backstage/health/v1/readiness
sudo systemctl start acmesecure-backup.timer
```

To also restore Caddy's original Backstage routing (including its original IP
policy), restore its saved file and validate before reload. Keep the current
file as a root-only copy first so you can recover any unrelated changes made
since the snapshot:

```bash
sudo cp -p /etc/caddy/Caddyfile /etc/acme-identity/Caddyfile.after-oidc
sudo python3 - <<'PY'
import json
import os
import shutil
s = json.load(open("/etc/acme-identity/rollout.json"))
shutil.copy2(s["old_caddy"], "/etc/caddy/Caddyfile")
os.chmod("/etc/caddy/Caddyfile", s.get("old_caddy_mode", 0o644))
PY
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
sudo /usr/local/sbin/identity-compose stop keycloak
```

If unrelated Caddy site changes happened after the snapshot, merge only the old
Backstage block rather than replacing those newer changes. Do not restore a
whole SQL dump over the live shared PostgreSQL server as a quick auth rollback.
This procedure keeps the same Backstage version; if an unexpected incompatible
migration is reported, stop and rehearse a controlled restore separately.

Keep the coordinated backup extension while the identity database/configs still
exist; it handles a stopped Keycloak without starting it. Do not delete the
Keycloak DB, role, secret files, old images or rollback record during diagnosis.

## 13. Ongoing operation and extending beyond the pilot

- Preserve `AUTH_SESSION_SECRET` and the OIDC client secret across restarts.
  Rotate deliberately through the IdP, protected env and container recreation.
- Future Backstage releases must use the OIDC layer and build/update
  `BACKSTAGE_OIDC_IMAGE`. A plain root-Compose build does not update the selected
  auth image. Keep the source module/frontend feature/catalog User in version
  control and adjust package pins only with a reviewed Backstage release.
- Keep Keycloak's DB schema/version compatible with PostgreSQL and retain its
  exact reviewed image/digest. Back up before identity upgrades; a downgrade is
  not necessarily compatible with a newer Keycloak schema.
- Current admission is one LDAP UID. To broaden it, replace the LDAP provider's
  custom filter with NetOps' approved OpenLDAP eligibility rule, provision
  matching real catalog Users, then test. Do not copy AD `memberOf` or
  `userAccountControl` rules into a directory without those attributes.
- There is no automatic catalog group sync or group-based permission policy in
  this pilot. Bulk LDAP ingestion and authorization are separate planned work;
  they may need a dedicated reader and Node LDAP CA trust.
- Offboarding requires directory disable/eligibility removal, disabling the
  imported Keycloak user, and revoking Keycloak/Backstage sessions and tokens
  under the chosen lifetimes. A filter edit is not instant session revocation.
- Directory/IdP outages reject new sign-ins. Repair them through SSH/NetOps;
  do not automatically enable Guest or local workforce passwords as recovery.
- Monitor container restarts, memory/OOM, disk, certificate expiry/rotation,
  backup success and time to complete a real sign-in. A 1 GiB pilot Keycloak
  beside these services on 4 GB is not a production sizing guarantee.
- Restore tests should use an isolated host/network with alternate ports and
  hostnames. Restore SQL (including roles and Keycloak DB), protected configs,
  retained images and Caddy trust/routes together. Confirm login and denial
  there before considering the backup complete. Kiwi restoration remains its
  separate established procedure.

## Troubleshooting map

| Symptom | Check first |
| --- | --- |
| Keycloak exits/restarts | Logs, OOM flag, 1 GiB cap/heap, DB password, shared network and DB ownership |
| `format: raw` rejected | Compose version; use current Compose plugin (2.30+) |
| LDAPS chain/SAN error | Correct verified CA/server chain, matching LDAPS DNS name, Java truststore mount; Kiwi's global Python workaround does not apply |
| Zero pilot sync/users | Users base, UID filter, anonymous read ACL, `inetOrgPerson`, readable `entryUUID` |
| Pilot collision | Existing local Keycloak username/federation link; do not merge privileges blindly |
| Missing profile names | Explicit `givenName`/`sn` mappers, not a CN-splitting full-name mapper |
| `Access restricted` / 403 | Caddy's appropriate source allowlist; browser versus Docker backchannel routes |
| Wrong issuer or doubled/missing `/sso` | KC_HOSTNAME ends `/sso`, KC_HTTP_RELATIVE_PATH `/sso`, Caddy preserves prefix |
| Backend cannot fetch discovery | `BACKSTAGE_HOST`/host-gateway, SSO allowlist, Node HTTPS trust, exact public issuer |
| `invalid_redirect_uri` | Exact client callback equals Backstage origin + `/api/auth/oidc/handler/frame` |
| `invalid_client` | Confidential client, matching protected secret, client authentication method |
| Sign-in identity resolution fails | Keycloak `email_verified`, correct authoritative mail, deployed catalog User, unique email across namespaces, catalog processing completed |
| Guest still visible/usable | New compiled frontend, OIDC backend registration replacing Guest, final config layer and fresh private browser window |
| Build OOM | Paused Backstage/Keycloak, swap, bounded helper, headroom; move build off-host rather than repeating unbounded builds |
| Backup cannot start | Existing shared backup lock, service state, repository credentials, paused timer and coordinated backup script |

The companion scripts have local syntax/logic checks, not live VPS acceptance.
This guide records the confirmed starting point and the remaining work; it does
not claim Keycloak federation or Backstage browser sign-in has already succeeded.
