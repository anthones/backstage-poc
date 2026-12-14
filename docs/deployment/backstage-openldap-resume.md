# Resume Backstage OpenLDAP sign-in — configurable PoC

After pilot acceptance, continue with [full-directory synchronization](ldap-full-directory-sync.md).
The pilot configuration helper intentionally restricts users and should not be
rerun after the full-directory migration.

The [administrator checklist](ldap-admin-checklist.md) covers grants and
revocation for both the working pilot and the full-directory deployment.

Updated 13 December 2026. This replaces the earlier resume recipe's assumptions.
The PostgreSQL identity role/database were created without errors. Keycloak
startup/federation and Backstage OIDC cutover are not yet confirmed. Kiwi login,
sessions, custom form, blocked reset/registration and static assets have passed.

**Backups are deferred until after the PoC.** No AWS account, Restic repository,
backup script, backup timer, database dump or off-host archive is required by any
step below. Local copies of the old Compose wrapper are only for reversing a
configuration change; they are not a backup/disaster-recovery solution. Existing
backup jobs, if any, are outside this procedure and are not altered.

## 1. Export your actual paths and service names once

All commands are Bash over SSH on the VPS unless marked workstation. Companion
files are in `docs/deployment/examples/ldap/`. Put the updated files on the VPS
through Git or the transfer bundle (see the final section). The scripts use exported **non-secret**
`POC_*` values rather than assuming your installation paths and Compose names.

From your actual checkout, copy the profile template to your operator home:

```bash
# Set this first path to the real checkout, once.
export POC_REPO_DIR='/YOUR/ACTUAL/CHECKOUT'
cp "$POC_REPO_DIR/docs/deployment/examples/ldap/poc.env.sh.example" "$HOME/backstage-poc.env.sh"
nano "$HOME/backstage-poc.env.sh"
source "$HOME/backstage-poc.env.sh"
source "$POC_TOOLS_DIR/poc-common.sh"
```

Edit the saved profile before sourcing it: its first `POC_REPO_DIR` assignment
must be your real checkout too. Re-run the last two `source` commands after each
SSH reconnect. After editing dependent values, source the whole profile again.
`poc_sudo` forwards exported `POC_*` configuration across sudo; ordinary sudo
usually discards it. Do not put passwords/tokens in that profile or export them
with this prefix. Scripts prompt and retain protected secret files separately.

Important values to fill:

| Profile variables | Meaning |
| --- | --- |
| `POC_REPO_DIR`, `POC_BACKSTAGE_SOURCE`, `POC_TOOLS_DIR` | Actual source and companion directories |
| `POC_BACKSTAGE_COMPOSE`, `POC_BACKSTAGE_SERVICE` | Existing executable Compose wrapper and backend service |
| `POC_PG_SERVICE`, `POC_PG_ADMIN`, `POC_DOCKER_NETWORK` | Existing PostgreSQL service, SQL administrator and Docker network |
| `POC_BACKSTAGE_ORIGIN`, `POC_BACKSTAGE_PORT` | Actual existing HTTPS origin and loopback backend port |
| `POC_IDENTITY_DIR`, `POC_IDENTITY_CONFIG_DIR`, `POC_STATE_DIR` | Where to put the new identity files and local rollout record |
| `POC_IDENTITY_COMPOSE`, `POC_IDENTITY_PROJECT`, `POC_KEYCLOAK_SERVICE` | New identity wrapper, project and service names |
| `POC_KEYCLOAK_PATH`, `POC_KEYCLOAK_PORT`, `POC_KEYCLOAK_REALM`, `POC_OIDC_CLIENT_ID` | Public path, private listener, realm and client |
| `POC_IDENTITY_DB`, `POC_IDENTITY_DB_USER` | Already-created identity database/role; do not recreate them |
| `POC_CADDY_FILE`, `POC_CADDY_SERVICE`, `POC_CADDY_ACCESS_SNIPPET` | Actual proxy file/service and existing IP gate snippet |
| `POC_OIDC_ENV`, `POC_BACKSTAGE_CONFIG`, `POC_BACKSTAGE_CONFIG_TARGET`, `POC_OIDC_COMPOSE` | Host secret/config files and the new config's path inside Node |
| `POC_RELEASE_ROOT`, `POC_PUBLIC_STAGER`, `POC_PUBLISHED_TARGET` | Release staging and existing published-data mount destination |
| `POC_KIWI_COMPOSE`, `POC_KIWI_SERVICE`, `POC_KIWI_NETWORK`, `POC_KIWI_MANAGE` | Actual Kiwi wrapper/service/network and manage.py path inside its image |
| `POC_KIWI_DIR`, `POC_KIWI_SETTINGS`, `POC_KIWI_ENV`, `POC_KIWI_ENV_COMPOSE` | Actual Kiwi files |
| `POC_LDAP_URL`, `POC_LDAP_USER_BASE`, `POC_LDAP_ADMIN_BASE` | Upstream LDAPS URL, common user search base and optional other admin base |
| `POC_LDAP_PIN_CERT` | Trusted current LDAP **server leaf** used for pinning |
| `POC_HTTPS_CA_CERT`, `POC_HTTPS_PIN_CERT` | Prefer the verified HTTPS root CA; a leaf pin is used only if the CA variable is empty |
| `POC_PILOT_UID`, `POC_APP_ADMIN_UIDS`, `POC_LDAP_ADMIN_UIDS` | Approved ordinary UID and space-separated personal application/directory administrator UIDs |
| `POC_LDAP_ADMIN_GROUP_DN`, `POC_LDAP_ADMIN_GROUP_ATTRIBUTE` | Optional real directory-admin group and `member`, `uniqueMember` or `memberUid` |

Other profile entries cover container image tags, aliases, relay ports and build
limits. Defaults are examples. Inspect names without printing secrets:

```bash
poc_backstage ps
poc_kiwi ps
poc_sudo docker network ls
poc_sudo docker inspect --format '{{json .NetworkSettings.Networks}}' \
  "$(poc_kiwi ps -q "$POC_KIWI_SERVICE")"
poc_sudo docker compose version
```

Compose 2.30+ is needed for raw env files. An existing wrapper must accept normal
Compose flags/commands; the generated OIDC wrapper adds one final `-f` layer to
a saved copy of it. If you already activated the old resume guide's OIDC wrapper,
set `POC_ORIGINAL_BACKSTAGE_COMPOSE` to its saved **pre-OIDC** wrapper first. The
renderer refuses to snapshot a wrapper that already names the same OIDC layer.

## 2. Separate LDAP transport and HTTPS trust

The legacy directory CA is not being replaced or reissued. Its exact validation
constraint remains unconfirmed. The earlier report also attributed HTTPS to that
CA, but the **13 December live check corrected that assumption for the local
Caddy listener**: its leaf is issued by `Caddy Local Authority - ECC Intermediate`.
Strict curl verification with Caddy's own root returned **HTTP 200**.

The old `/etc/acme-identity/https-server.pem` held a different `CA:TRUE`
certificate (`CN=local`), so its public key could not match the served leaf.
Use the verified Caddy root for this HTTPS endpoint. A self-signed root does
not itself require disabled chain/hostname verification. Other TLS endpoints,
including LDAP, keep their separate trust configuration.

It uses three explicit boundaries:

1. **LDAPS:** a small stunnel relay pins the actual LDAP server leaf certificate
   (`verifyPeer=yes`, `verifyChain=no`). Malformed CA-chain/extension validation
   is waived, but a different unpinned peer certificate is rejected. The exact
   peer pin supplies identity instead of CA/hostname validation. The relay
   accepts plain LDAP only inside the two selected Docker networks, plus a
   loopback-only diagnostic port. Its onward connection remains TLS 1.2+.
2. **OIDC backchannel:** Backstage talks HTTP to Keycloak on the same host's
   private Docker network. Keycloak's native dynamic-backchannel support keeps
   issuer/browser authorization URLs HTTPS while token/user-info/JWKS URLs use
   that internal route. No global Node/Java TLS-validation disable is used.
3. **Browser HTTPS and VPS HTTPS probes:** preserve the existing certificate.
   When `POC_HTTPS_CA_CERT` is set, `poc_https` uses strict curl `--cacert`
   verification, including hostname and expiry checks. A failed CA check stops
   the request; it does not fall back to pin mode. Caddy's automatically renewed
   leaf certificates do not need repeated pin updates. Browsers need the same
   Caddy root trusted in their own approved trust store; the VPS curl test does
   not configure browser trust. The isolated browser SPKI method in section 9
   remains an alternative only for endpoints whose CA cannot be validated.
   If `POC_HTTPS_CA_CERT` is deliberately empty, the helper retains the scoped
   `--insecure` plus mandatory leaf-key pin mode for those other endpoints.

This intentionally trusts the same-host Docker network for internal OIDC tokens
and client secrets. Do not extend those plaintext routes over a LAN or the
Internet. JWT signature/issuer validation remains enabled. Chain/extension
compliance for the legacy LDAP chain is not being claimed; its pins must be
updated deliberately if peers rotate. HTTPS CA mode validates the chain normally.
Inspect certificate expiry separately.
[stunnel peer pinning](https://www.stunnel.org/auth.html#certificate-pinning),
[curl pinning independent of insecure mode](https://curl.se/docs/manpage.html#--pinnedpubkey),
[Keycloak private backchannels](https://www.keycloak.org/server/hostname#_utilizing_an_internal_url_for_communication_among_clients).

### Verify the Caddy HTTPS root (confirmed on this VPS)

The default Debian system-service path below was verified on 13 December. Set
`POC_HTTPS_CA_CERT` to that path in your existing operator profile; retain all
other actual paths and values. Do not overwrite your profile with the template.

```bash
export POC_HTTPS_CA_CERT='/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt'
poc_sudo openssl x509 -in "$POC_HTTPS_CA_CERT" -noout -subject -issuer -dates -fingerprint -sha256
```

Both subject and issuer were `CN=Caddy Local Authority - 2026 ECC Root`.
The public root certificate comes from the SSH-authenticated server's Caddy
storage; no private key is copied. Re-source the **updated** `poc-common.sh`
after transferring it to the VPS. The CA-aware helper uses sudo to read Caddy's
protected storage and runs curl with `-q` to ignore ambient curl configuration.
For an immediate fix before transferring updates, replace only `poc_https` in
your current shell with:

```bash
poc_https() {
  poc_sudo curl -q --noproxy '*' \
    --cacert "${POC_HTTPS_CA_CERT:?Set the verified HTTPS CA path}" \
    --fail --silent --show-error "$@"
}
```

Persist the export in `$HOME/backstage-poc.env.sh` and the function in the actual
`POC_TOOLS_DIR/poc-common.sh`, or transfer the updated companion which supports
both CA and explicitly selected pin mode. Existing pin files are not used in
CA mode. Do not rerun identity installation merely to update this shell helper.
[Caddy local CA documentation](https://caddyserver.com/docs/automatic-https#local-https).

### Obtain the LDAP leaf pin (and optional legacy HTTPS pin)

If current server leaf certificates are already available from a trusted working
installation, copy the LDAP public leaf certificate to its selected pin path.
Use the HTTPS leaf path only for an endpoint using explicit pin mode. Do not
copy private keys. A CA certificate alone is not a server-leaf pin unless
that exact certificate is what the service presents.

You can capture candidates with the following commands. An unverified network
capture does not authenticate its own fingerprint: compare the LDAP candidate
with the existing working deployment/NetOps record or another trusted channel
before installing it. No newly issued certificate is required. For HTTPS, the
capture is from the existing Caddy listener on the SSH-authenticated VPS itself.

```bash
set -o pipefail
export POC_LDAP_HOST="$(python3 -c 'import os; from urllib.parse import urlsplit; print(urlsplit(os.environ["POC_LDAP_URL"]).hostname)')"
export POC_LDAP_PORT="$(python3 -c 'import os; from urllib.parse import urlsplit; print(urlsplit(os.environ["POC_LDAP_URL"]).port or 636)')"
openssl s_client -connect "$POC_LDAP_HOST:$POC_LDAP_PORT" -servername "$POC_LDAP_HOST" \
  -showcerts </dev/null 2>/dev/null | openssl x509 -outform PEM > "$HOME/ldap-server.candidate.pem"
openssl x509 -in "$HOME/ldap-server.candidate.pem" -noout -subject -issuer -dates -fingerprint -sha256
```

After checking that fingerprint against the trusted existing service:

```bash
poc_sudo install -d -m 0700 "$POC_IDENTITY_CONFIG_DIR"
poc_sudo install -m 0644 "$HOME/ldap-server.candidate.pem" "$POC_LDAP_PIN_CERT"
```

For the verified Caddy-root setup, **skip this next block**. It is only for
another HTTPS endpoint whose CA cannot be validated and for which you have
explicitly set `POC_HTTPS_CA_CERT=''`:

```bash
openssl s_client -connect "127.0.0.1:$POC_HTTPS_LOCAL_PORT" -servername "$POC_BACKSTAGE_HOST" \
  -showcerts </dev/null 2>/dev/null | openssl x509 -outform PEM > "$HOME/https-server.candidate.pem"
openssl x509 -in "$HOME/https-server.candidate.pem" -noout -subject -dates -fingerprint -sha256
poc_sudo install -m 0644 "$HOME/https-server.candidate.pem" "$POC_HTTPS_PIN_CERT"
```

If HTTPS listens on another local port, use that port for the capture. If a pin
mismatch later appears, investigate a real rotation/endpoint change; do not
silently recapture and accept a different peer. If `openssl x509` cannot parse
the input at all, identify the actual PEM/DER server certificate first—the
workaround accepts legacy extensions, not arbitrary non-certificate data.

## 3. Render and start the identity stack

The identity database/role have already been created. Verify through the
selected service, using psql variable quoting:

```bash
poc_backstage exec -T "$POC_PG_SERVICE" psql -X -U "$POC_PG_ADMIN" -d postgres \
  -v db="$POC_IDENTITY_DB" <<'SQL'
SELECT datname, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname = :'db';
SQL
bash "$POC_TOOLS_DIR/start-keycloak-shared.sh"
```

The first run prompts for that **existing** role password and a new
`bootstrap-admin` password. Existing matching protected credentials are retained.
The renderer writes JSON (valid YAML) Compose/config files at the exported
paths. Its local rollout record saves the original wrapper, command and image;
it does not alter database credentials or invoke any backup system.

The stack has Keycloak capped at 1 GiB/512 MiB heap and the small relay capped at
64 MiB. It shares PostgreSQL using the separate identity role. Keycloak's new
HTTP listener and the relay's diagnostic port bind **127.0.0.1 only**. The relay
joins both selected application networks without joining Kiwi to Backstage's
PostgreSQL network. No second database or public LDAP/HTTP port is added.

```bash
poc_identity logs -f --tail=50 "$POC_KEYCLOAK_SERVICE" "$POC_LDAP_RELAY_SERVICE"
```

Once startup completes, Ctrl+C ends log following only. Verify:

```bash
curl --noproxy '*' --fail --silent --show-error \
  "$POC_KEYCLOAK_LOCAL_URL/realms/master/.well-known/openid-configuration" \
  | jq '{issuer, authorization_endpoint, token_endpoint, jwks_uri}'
poc_identity ps
poc_sudo docker stats --no-stream
```

The issuer and authorization URL must use the public HTTPS origin/path. Local
metadata's backchannel endpoints should use loopback HTTP. When queried from
Backstage's network later, those endpoints must use its private Keycloak alias.
No default `sslRequired=none` realm downgrade is made: the application realm
uses Keycloak's `external` policy, which permits private addresses while requiring
HTTPS externally.
[Keycloak URL construction](https://github.com/keycloak/keycloak/blob/26.8.2/services/src/main/java/org/keycloak/protocol/oidc/OIDCWellKnownProvider.java),
[external/private SSL policy](https://github.com/keycloak/keycloak/blob/26.8.2/common/src/main/java/org/keycloak/common/enums/SslRequired.java).

If the relay rejects the certificate, verify that the installed pin is the actual
peer leaf, the configured endpoint is right, and the certificate/key/TLS protocol
is usable by current OpenSSL. Do not treat a rejection as a reason to remove the
pin. Stunnel preserves ordinary TLS cryptographic checks; it is the legacy CA
chain requirement that this design replaces.

## 4. Add the generated `/sso` route to Caddy

```bash
poc_sudo cat "$POC_STATE_DIR/Caddy.backstage.snippet"
poc_sudo nano "$POC_CADDY_FILE"
```

Merge the generated Backstage hostname block into the actual file. It already
contains your origin, SSO path, listener port and access snippet. Preserve other
sites, including Kiwi, and existing certificate (`tls`) directives and headers.
The generated snippet does not select or replace your HTTPS certificate. Use `handle`, not
`handle_path`: the `/sso` prefix must reach Keycloak unchanged.

Unlike the older guide, the existing IP gate can stay at the site level. Only
browsers use the public SSO route; internal token exchange no longer traverses
Caddy. No Docker-subnet exception to the public site allowlist is needed.

```bash
poc_sudo caddy validate --config "$POC_CADDY_FILE" --adapter caddyfile
# Only after validation succeeds:
poc_sudo systemctl reload "$POC_CADDY_SERVICE"
poc_https --connect-to "$POC_BACKSTAGE_HOST:$POC_HTTPS_PORT:127.0.0.1:$POC_HTTPS_LOCAL_PORT" \
  "$POC_BACKSTAGE_ORIGIN$POC_KEYCLOAK_PATH/realms/master/.well-known/openid-configuration" \
  | jq '{issuer, authorization_endpoint}'
```

If loopback is outside the existing IP allowlist, permit it deliberately or run
the pinned check from an already-approved client. A 403 is the access policy,
not a certificate or LDAP failure. Browser access still needs the right NetOps
allowlist even if every server-side check passes.

## 5. Resolve administrator identities, including those outside `ou=users`

**Do not equate directory administration with application administration.**
The privileged bind identity `cn=admin,...` may be a special LDAP root DN with
no searchable person entry, UID or email. Such a DN cannot be promoted to a
Backstage or Kiwi login. Use the administrators' personal directory accounts;
this does not revoke their directory privileges.

Prepare either/both modes in the operator profile:

- **Explicit personal UIDs:** set `POC_APP_ADMIN_UIDS` and/or
  `POC_LDAP_ADMIN_UIDS` to the approved space-separated UIDs. For example, if the
  pilot is also the intended application administrator, deliberately set
  `POC_APP_ADMIN_UIDS` to that actual UID.
- **Real administrator group:** set its exact `POC_LDAP_ADMIN_GROUP_DN`, wherever
  it exists, and membership attribute. The resolver supports `memberUid`
  (UIDs), `member` (person DNs), and `uniqueMember` (person DNs, optional bit-string
  suffix). It reads direct membership only; it does not recursively grant rights
  through unknown nested groups.

`POC_LDAP_USER_BASE` should be the common naming base, e.g. `dc=ntp,dc=local`,
not an assumption that every person is beneath `ou=users`. If administrators
live in a different searchable naming context, set `POC_LDAP_ADMIN_BASE` too.
The resolver deduplicates overlapping searches; the IdP creates separate
read-only providers for distinct selected bases. If a directory-admin group or
UID is not visible anonymously, use the field-confirmed personal UID list for
now. An authenticated reader would require an explicit future configuration
change; the root bind password is not used as a workforce password.

Run the read-only resolver through the **existing working Kiwi LDAP connection**.
It creates no Kiwi profiles and grants no privileges:

```bash
poc_kiwi exec -T \
  -e POC_PILOT_UID -e POC_APP_ADMIN_UIDS -e POC_LDAP_ADMIN_UIDS \
  -e POC_LDAP_USER_BASE -e POC_LDAP_ADMIN_BASE -e POC_LDAP_OBJECT_CLASS \
  -e POC_LDAP_UID_ATTRIBUTE -e POC_LDAP_ADMIN_GROUP_DN -e POC_LDAP_ADMIN_GROUP_ATTRIBUTE \
  "$POC_KIWI_SERVICE" "$POC_KIWI_MANAGE" shell --no-imports \
  -c 'import sys; exec(compile(sys.stdin.read(), "directory-resolver", "exec"), {"__name__": "__main__"})' \
  < "$POC_TOOLS_DIR/resolve-directory-users.py" > "$HOME/poc-directory-users.json" &&
python3 -m json.tool "$HOME/poc-directory-users.json" &&
poc_sudo install -d -m 0700 "$POC_STATE_DIR" &&
poc_sudo install -m 0600 "$HOME/poc-directory-users.json" "$POC_IDENTITIES_FILE"
```

Inspect the actual UID/DN/base and administrator flag before applying grants.
If the resolver reports no person entry, do not invent a local account matching
a root DN. Confirm a personal UID/base with the field team. If no administrator
is selected, users can sign in read-only but no human gets Backstage writes.
Configure at least one intentional personal application administrator before
normal content administration.

The list is a **reviewed snapshot**, not continuous directory-role sync. Repeat
resolution and deployment after intended membership changes; revoke old grants
explicitly as described below.

## 6. Configure LDAP federation and the OIDC client

```bash
poc_sudo python3 "$POC_TOOLS_DIR/configure-keycloak-pilot.py" configure
```

Authenticate to Keycloak as `bootstrap-admin` (or a permanent master admin).
The helper imports only the resolved people through the pinned relay, using
read-only `uid`/`cn`/`entryUUID`/`inetOrgPerson` mappings. Explicit `givenName`/`sn`
mappers avoid splitting concatenated CNs. It refuses disabled/non-LDAP username
collisions. It disables local signup, email activation, password reset and
unused OIDC grants. Passwords remain in LDAP; no SMTP is configured.

For each person, confirm their authoritative unique `mail` value by typing it.
Only then does the helper mark that person's email verified for Backstage's
email resolver. The value must be directory-controlled, not freely editable by
ordinary users. If that cannot be established, use a reviewed immutable-subject
resolver instead; do not falsely verify a mutable email.

The helper writes the protected `POC_OIDC_ENV` and
`POC_IDENTITY_DIR/pilot-user.yaml`, containing all selected catalog Users plus
`group:corporate/ldap-admins` for the selected administrators. Client/session
secrets are not printed; the session secret is preserved on reruns. Its
**metadata URL is private HTTP**, while the returned issuer remains public HTTPS.
The callback is still the exact existing origin plus
`/api/auth/oidc/handler/frame`.

Test private discovery from the application network before cutover:

```bash
poc_sudo docker run --rm --memory=256m --memory-swap=256m \
  --network "$POC_DOCKER_NETWORK" node:24-trixie-slim node -e '
fetch(process.argv[1]).then(async r => {
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const m = await r.json();
  const issuer = process.argv[2];
  if (m.issuer !== issuer) throw new Error("Unexpected public issuer");
  for (const key of ["token_endpoint", "userinfo_endpoint", "jwks_uri"]) {
    if (new URL(m[key]).origin !== process.argv[3]) throw new Error(`Non-private ${key}`);
  }
  console.log("Public issuer and private token/user-info/JWKS routes: PASS");
}).catch(e => { console.error(e.message); process.exit(1); });
' "http://$POC_KEYCLOAK_ALIAS:8080$POC_KEYCLOAK_PATH/realms/$POC_KEYCLOAK_REALM/.well-known/openid-configuration" \
  "$POC_BACKSTAGE_ORIGIN$POC_KEYCLOAK_PATH/realms/$POC_KEYCLOAK_REALM" \
  "http://$POC_KEYCLOAK_ALIAS:8080"
```

Stop if that check fails; do not let Node silently fall back to the broken public
CA chain. The private URLs and public issuer are a supported Keycloak split,
not rewritten/unsigned tokens. Ordinary HTTPS validation elsewhere is unchanged.

## 7. Install the Backstage sign-in and administrator policy

Backstage OSS has no Django-style superuser flag. This PoC currently uses an
allow-all policy, so an “admin” label alone would not restrict anyone. The
included `ldapAdminPolicy.ts.example` replaces that policy: administrators in
the trusted catalog group get supported permissioned actions; others get reads;
non-admin writes/unknown actions are denied. Anonymous HTTP access is still
controlled by Backstage's authentication layer. Service-to-service catalog reads
needed during sign-in remain possible.

This does not create a universal bypass for plugins/custom APIs that never
consult Backstage permissions. It does not grant Keycloak master or VPS root
privileges. Review permission coverage before treating it as production RBAC.
Restrict write access to the catalog source for Users/Groups: that membership
is a trusted authorization input, so an ordinary user must not be able to edit
the admin group's source or register a competing identity entity.
[Permission framework](https://backstage.io/docs/permissions/overview/),
[custom policies](https://backstage.io/docs/permissions/writing-a-policy/).

```bash
cd "$POC_REPO_DIR"
git status --short
mkdir -p "$POC_BACKSTAGE_SOURCE/packages/app/src/modules" "$POC_BACKSTAGE_SOURCE/packages/backend/src/modules"
cp "$POC_TOOLS_DIR/corporateSignIn.tsx.example" "$POC_BACKSTAGE_SOURCE/packages/app/src/modules/corporateSignIn.tsx"
cp "$POC_TOOLS_DIR/ldapAdminPolicy.ts.example" "$POC_BACKSTAGE_SOURCE/packages/backend/src/modules/ldapAdminPolicy.ts"
poc_sudo cat "$POC_IDENTITY_DIR/pilot-user.yaml" > "$POC_CATALOG_DIR/corporate-users.yaml"
```

In `POC_BACKSTAGE_SOURCE/packages/backend/src/index.ts`:

- Keep `backend.add(import('@backstage/plugin-auth-backend'));`.
- Replace the Guest-provider registration with
  `backend.add(import('@backstage/plugin-auth-backend-module-oidc-provider'));`.
- Replace the **allow-all policy module** registration with
  `backend.add(import('./modules/ldapAdminPolicy'));`. Register exactly one policy.

In `POC_BACKSTAGE_SOURCE/packages/app/src/App.tsx`, add:

```tsx
import { corporateSignIn } from './modules/corporateSignIn';
// Append corporateSignIn to the existing features array; preserve the other features.
```

Add `- ./corporate-users.yaml` under the existing `spec.targets` in
`POC_CATALOG_LOCATION`. Keep existing targets. Check that real email addresses
are unique across all catalog User namespaces and publish them only to the
intended repository/catalog audience. Commit reviewed source/catalog changes
through your usual process; no credentials belong in them.

## 8. Build and cut over on the 4 GB VPS

No backup prerequisite or timer manipulation is part of this procedure. Record
what is running first. This build window briefly stops only Backstage and its
new Keycloak container; PostgreSQL, the relay and Kiwi remain running.

```bash
poc_backstage ps
poc_identity ps
free -h
poc_sudo swapon --show
df -h / /var/lib/docker
poc_backstage stop "$POC_BACKSTAGE_SERVICE"
poc_identity stop "$POC_KEYCLOAK_SERVICE"
```

Use the existing Linux build helper with bounded resources. If no helper image
exists, build it from the exported Dockerfile path shown below. Do not use
the old 4 GiB Node heap on a 3.8 GiB host. The profile uses a 2 GiB heap and 3 GiB
container limit. For builds needing more memory, use an external Linux builder
of the same architecture or provision filesystem-appropriate swap deliberately;
do not repeatedly run an unbounded build while Kiwi is serving.

```bash
# Run only if the selected build-helper image does not already exist:
# poc_sudo docker build -f "$POC_BUILD_DOCKERFILE" -t "$POC_BUILD_IMAGE" "$POC_BUILD_MOUNT"
build_shell() {
  poc_sudo docker run --rm --init --memory="$POC_BUILD_MEMORY" --memory-swap="$POC_BUILD_MEMORY_SWAP" --cpus=2 \
    --user "$(id -u):$(id -g)" --env HOME=/tmp --env NODE_OPTIONS="--max-old-space-size=$POC_NODE_HEAP_MB" \
    --mount "type=bind,src=$POC_BUILD_MOUNT,dst=/workspace" \
    --workdir "$POC_BUILD_WORKDIR" \
    "$POC_BUILD_IMAGE" bash -euc "$1"
}
build_shell '
  node .yarn/releases/yarn-4.13.0.cjs workspace backend add --exact @backstage/plugin-auth-backend-module-oidc-provider@0.4.22 @backstage/backend-plugin-api@1.11.0
  node .yarn/releases/yarn-4.13.0.cjs workspace app add --exact @backstage/core-app-api@1.20.6
  node .yarn/releases/yarn-4.13.0.cjs install --immutable
  node .yarn/releases/yarn-4.13.0.cjs tsc
  node .yarn/releases/yarn-4.13.0.cjs build:backend
'
git diff --check
```

The pins target Backstage 1.56.0. If using a different release, align them with
that release before building. If the checkout is outside the exported repository
root, set `POC_BUILD_MOUNT` and `POC_BUILD_WORKDIR` once in the profile rather than
copying macOS native dependencies into Linux.

Read the selected new release/image from the local state record, then stage
published data. Reuse the existing TechDocs output; auth changes do not require
rebuilding every service/documentation site.

```bash
export POC_NEW_RELEASE_DIR="$(poc_sudo python3 -c 'import json,os; print(json.load(open(os.path.join(os.environ["POC_STATE_DIR"],"rollout.json")))["release_dir"])')"
export POC_NEW_IMAGE="$(poc_sudo python3 -c 'import json,os; print(json.load(open(os.path.join(os.environ["POC_STATE_DIR"],"rollout.json")))["image"])')"
python3 "$POC_PUBLIC_STAGER" "$POC_NEW_RELEASE_DIR" "$POC_BACKSTAGE_ORIGIN"
```

The repository's stager expects its existing TechDocs tree. If missing, copy the
currently deployed published TechDocs into that location first, using your
actual old release directory. Do not overwrite an existing new release during
a resume: inspect it, verify its catalog matches the intended grant list, and
continue. For a different repository layout, set `POC_PUBLIC_STAGER` to its
appropriate stager; its arguments are new release directory and HTTPS origin.

Build using the saved **base** Compose wrapper plus the generated override. It
preserves all base flags/env and gives only Backstage a new image/public mount;
it does not change the main `RELEASE_ID` or rebuild other services.

```bash
export POC_BASE_WRAPPER="$POC_STATE_DIR/backstage-compose.base"
poc_sudo "$POC_BASE_WRAPPER" -f "$POC_OIDC_COMPOSE" config --quiet
poc_sudo "$POC_BASE_WRAPPER" -f "$POC_OIDC_COMPOSE" build "$POC_BACKSTAGE_SERVICE"
poc_sudo docker image inspect "$POC_NEW_IMAGE" --format '{{.Id}}'
poc_identity start "$POC_KEYCLOAK_SERVICE"
# Wait until local discovery is responding again before activating:
poc_sudo python3 "$POC_TOOLS_DIR/configure-poc-runtime.py" activate
poc_backstage up -d --no-deps --no-build --pull never "$POC_BACKSTAGE_SERVICE"
poc_backstage logs --tail=100 "$POC_BACKSTAGE_SERVICE"
```

On a build failure, start the previously serving containers with their existing
wrapper/image instead. Before activation, source edits alone do not replace the
serving image. After activation, use section 11 for rollback.

## 9. Verify sign-in, browser TLS and administrator rights

```bash
poc_backstage ps
poc_identity ps
curl --noproxy '*' --fail --show-error "http://127.0.0.1:$POC_BACKSTAGE_PORT/.backstage/health/v1/readiness"
poc_backstage exec -T "$POC_BACKSTAGE_SERVICE" node -e '
fetch(process.env.AUTH_OIDC_METADATA_URL).then(async r => {
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const m=await r.json(); console.log({issuer:m.issuer, token_endpoint:m.token_endpoint, jwks_uri:m.jwks_uri});
}).catch(e=>{console.error(e.message);process.exit(1);});
'
poc_sudo docker stats --no-stream
```

Use a fresh browser session from an allowlisted network. Keep the existing
working browser certificate workaround if already configured. For the confirmed Caddy endpoint, trust its verified root certificate through
your approved browser/OS procedure. If a different endpoint
rejects the non-correctable CA, an isolated Chrome/Chromium PoC profile can use
an **SPKI allowlist for the known HTTPS server key**, rather than a global
certificate-error disable. On your workstation, obtain the public HTTPS peer
certificate through your trusted SSH/file-transfer path first. Then set these
workstation-specific variables (macOS Chrome example):

```bash
# Workstation only; use your actual browser executable and copied public leaf file.
export POC_BROWSER_BIN='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
export POC_BROWSER_PROFILE="$HOME/.backstage-poc-browser"
export POC_BROWSER_PEER_CERT="$HOME/poc-https-server.pem"
export POC_BACKSTAGE_ORIGIN='https://YOUR_ACTUAL_BACKSTAGE_HOST'
export POC_BROWSER_SPKI="$(openssl x509 -in "$POC_BROWSER_PEER_CERT" -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha256 -binary | openssl base64 -A)"
"$POC_BROWSER_BIN" --user-data-dir="$POC_BROWSER_PROFILE" \
  --ignore-certificate-errors-spki-list="$POC_BROWSER_SPKI" "$POC_BACKSTAGE_ORIGIN"
```

Use that profile only for this PoC; the exception authenticates the known public
key rather than CA/extension compliance. Do not add the blanket
`--ignore-certificate-errors` flag. The explicit non-default profile is required
for the SPKI option. This still cannot bypass a NetOps/Caddy 403.
[Chromium implementation](https://chromium.googlesource.com/chromium/src/+/HEAD/services/network/ignore_errors_cert_verifier.h).

Acceptance:

1. Backstage offers Company account with no Guest option. Sign-in goes to the
   existing public hostname/path, accepts the correct UID/LDAP password and
   rejects a wrong password. Callback returns to the same public origin.
2. User settings identify `user:corporate/uid`. Catalog, TechDocs and app routes
   load; the issuer stays HTTPS and the actual backend uses private endpoints.
3. A selected administrator can perform a permissioned write such as registering
   a test catalog location. A normal user can read but the same write is denied.
   Test the backend API as well as the UI. Unknown/unpermissioned custom plugins
   need their own controls; an “admin” identity alone does not secure them.
4. Sign out/in after changing membership so old ownership/session claims do not
   masquerade as current grants. Check OOM/restarts; the 1 GiB Keycloak budget is
   for the PoC, not a production capacity promise.
5. Kiwi's existing checks still pass. Use its updated resume guide for deliberate
   administrator promotion and for removing its process-wide TLS monkeypatch.

## 10. Add or revoke application administrators later

Edit the **saved operator profile**: add the personal UID to
`POC_APP_ADMIN_UIDS` or `POC_LDAP_ADMIN_UIDS`, or resolve the real admin group.
Source it again, repeat directory resolution and Keycloak configuration, then
copy the regenerated `pilot-user.yaml` into the source catalog file and the
active release's corresponding catalog location. Reconcile via your normal
catalog refresh/redeploy workflow; start a fresh sign-in. No permission-policy
code rebuild is required just for membership once the module is installed.

For removing rights, regenerate the catalog without that membership and revoke
old sessions/tokens as appropriate. A new directory snapshot does not instantly
revoke already-issued Backstage claims. For Kiwi, remove flags explicitly using
its guide; the grant helper intentionally does not bulk-demote people.

For the **separate Keycloak control-plane admin**, the helper still supports:

```bash
poc_sudo python3 "$POC_TOOLS_DIR/configure-keycloak-pilot.py" admin-user
# After a separate successful login as the new permanent master administrator:
poc_sudo python3 "$POC_TOOLS_DIR/configure-keycloak-pilot.py" retire-bootstrap
poc_identity up -d --force-recreate "$POC_KEYCLOAK_SERVICE"
```

Those are master-realm recovery/operations accounts, not the way to make someone
an administrator of Backstage or Kiwi. Store credentials privately. Bootstrap
retirement authenticates as the tested permanent admin before deleting the
temporary account. There is no SMTP step.

## 11. Roll back a failed cutover

```bash
poc_backstage stop "$POC_BACKSTAGE_SERVICE"
poc_sudo python3 "$POC_TOOLS_DIR/configure-poc-runtime.py" rollback
poc_backstage up -d --no-deps --no-build --pull never "$POC_BACKSTAGE_SERVICE"
```

The original wrapper and its selected image/config are restored. If the old
installation was the IP-restricted Guest demo, rollback restores that behavior;
it is not an automatic LDAP-outage bypass. The new identity files and database
remain for diagnosis. Leave PostgreSQL and Kiwi alone. Do not restore a whole
SQL dump or delete volumes as a quick auth fix. Restore the old Caddy block
manually only if necessary, preserving unrelated site changes and validating
before reload.

Backups, restore drills, cloud storage, monitoring/production sizing and broader
RBAC are post-PoC work. Successful login does not imply those have been done.

## Local checks and troubleshooting

Companions are locally syntax/type/logic checked; no claim is made that these
revised paths, legacy pins, group ACLs or actual browser sign-in have already
been exercised on your VPS.

```bash
python3 "$POC_REPO_DIR/scripts/test_keycloak_pilot_helper.py"
```

| Symptom | First check |
| --- | --- |
| Missing POC variable / wrong path | Edit saved profile once; source it and `poc-common.sh`; use `poc_sudo` so values cross sudo |
| Peer rejected | Actual LDAP server leaf pin, endpoint, deliberate rotation, readable pin; do not substitute just the CA |
| curl error 90 on HTTPS | Compare stored/served keys; on this VPS select `POC_HTTPS_CA_CERT` for the verified Caddy root and use the updated helper |
| Node goes to public HTTPS token URL | `KC_HOSTNAME_BACKCHANNEL_DYNAMIC`, internal metadata URL, all token/user-info/JWKS endpoint origins |
| Browser certificate error | Existing managed exception or isolated server-key SPKI profile; not global bypass |
| 403 Access restricted | Actual browser/VPN source versus Caddy gate; neither TLS pinning nor LDAP changes it |
| Administrator absent | Search naming base(s), real personal UID/group and ACLs; root bind DNs may not be person entries |
| Everyone still writes | Replace allow-all module, enable new policy, deploy fresh image and refresh identities |
| Identity resolution failure | Authoritative verified unique email, loaded corporate Users/Group, completed catalog processing |
| Build OOM | Stop only Backstage/Keycloak, bounded helper, appropriate swap or external builder; preserve Kiwi |

## Prepare a transfer bundle (workstation)

From the updated repository, make a bundle containing the two guides and their
companions/tests, with no runtime passwords or certificates:

```bash
python3 scripts/bundle_ldap_resume.py /tmp/backstage-openldap-resume.tar.gz
```

Transfer that archive through your existing SSH/file-transfer route and inspect
`tar -tzf` before extracting it into your actual VPS checkout. Preserve local
edits and your operator profile. The archive deliberately excludes the old
backup helper and historical fixed-path Compose templates.
