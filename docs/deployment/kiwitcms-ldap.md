# Resume Kiwi OpenLDAP: legacy certificates and administrators

Backstage now uses the [production guide](backstage.md). This file remains a
Kiwi transition runbook pending its own consolidation. Preserve Kiwi and its
existing relay. Do not rerun the old Backstage/Keycloak runtime setup after the
production cutover; it can restart retired containers on the same ports.
The [Kiwi administrator checklist](ldap-admin-checklist.md) remains applicable.

Updated 9 December 2026. The deployed instance has passed LDAP authentication,
form submission, CSRF, sessions, dashboard and static-file checks. Registration
and password-reset routes return 404; one dead reset link outside the form is
cosmetic. Preserve this working instance while applying deliberate changes.

Backups/cloud storage are deferred after the PoC and are not a prerequisite.
No AWS account, Restic setup or backup job is invoked here.

## 1. Use the shared exported operator configuration

Use the same edited `poc.env.sh.example` profile as the
existing `poc.env.sh` operator profile used for Kiwi. Its example remains at
`docs/deployment/examples/ldap/poc.env.sh.example`; do not use it to configure
the new Backstage deployment.
Copy it to your operator home and enter actual paths, wrapper/service names,
networks, URLs, search bases and personal admin UIDs **once**. It contains no
passwords. On each SSH reconnect:

```bash
source "$HOME/backstage-poc.env.sh"
source "$POC_TOOLS_DIR/poc-common.sh"
poc_kiwi ps
```

In particular, fill `POC_KIWI_COMPOSE`, `POC_KIWI_SERVICE`, `POC_KIWI_MANAGE`,
`POC_KIWI_NETWORK`, `POC_KIWI_SETTINGS`, `POC_KIWI_ENV`, and the shared LDAP/pin/
administrator variables. Commands use those exports; `poc_sudo` passes them
across sudo. Do not put passwords in exported `POC_*` variables.

## 2. Keep the correct LDAP model

The module is **`tcms.kiwi_auth.ldap`**, and both synchronous/asynchronous LDAP
login require an active Kiwi profile. The formatter searches by escaped UID,
gets exactly one eligible person's actual **CN-based DN**, then the backend
binds with that DN and the person's password. There is no DN-template expansion
from first/last name and no AD UPN domain.

```python
AUTHENTICATION_BACKENDS = [
    "tcms.kiwi_auth.ldap.LDAPOnlyBackend",
    "tcms.kiwi_auth.ldap.ObjectPermissionsOnlyBackend",
]
LDAP_AUTH_FORMAT_USERNAME = "tcms.kiwi_auth.ldap.format_username"
LDAP_AUTH_FORMAT_SEARCH_FILTERS = "tcms.kiwi_auth.ldap.eligible_filters"
```

`LDAP_REQUIRED_FILTER` is an additional **static** eligibility predicate, with
parentheses; it never substitutes `{username}`. The entered UID is already
added automatically. `LDAP_USER_DN_TEMPLATE` is unused: remove it from an old
`.env` only together with any Compose `${LDAP_USER_DN_TEMPLATE:?...}` entry.
Do not regenerate DB credentials, add a local `ModelBackend`, run
`initial_setup`/`createsuperuser`, enable SMTP, or activate accounts by email.

## 3. Legacy CA workaround, scoped to LDAP

The malformed self-signed CA is not being replaced. The updated shared recipe
runs a **pinned stunnel relay** on the actual Kiwi network. It authenticates the
LDAP server's current leaf certificate directly; CA-chain extension compliance
is waived. See the Backstage guide's certificate section for creating/checking
the leaf pin and starting the shared relay. A CA certificate is not a peer pin
unless the server actually presents that exact certificate.

The short private LDAP hop stays inside the selected Docker networks; the relay
uses TLS 1.2+ to the real directory. There is no `ssl.SSLContext.wrap_socket`
process-wide monkeypatch and no globally disabled HTTPS verification in the new
settings. This is an explicit PoC transport tradeoff, not a claim the CA is now
standards-compliant.
[stunnel pinning](https://www.stunnel.org/auth.html#certificate-pinning).

First verify the relay from the existing serving container, before editing the
working settings. This test performs an anonymous UID search only; it changes
no Kiwi accounts:

```bash
poc_kiwi exec -T -e POC_LDAP_RELAY_ALIAS -e POC_LDAP_RELAY_PORT \
  -e POC_LDAP_USER_BASE -e POC_LDAP_UID_ATTRIBUTE -e POC_PILOT_UID \
  "$POC_KIWI_SERVICE" "$POC_KIWI_MANAGE" shell --no-imports -c '
import os
from ldap3 import Server, Connection, SUBTREE, NONE
from ldap3.utils.conv import escape_filter_chars
server=Server(os.environ["POC_LDAP_RELAY_ALIAS"], port=int(os.environ["POC_LDAP_RELAY_PORT"]), get_info=NONE, connect_timeout=5)
with Connection(server, auto_bind=True, raise_exceptions=True, receive_timeout=10) as conn:
    attribute=os.environ["POC_LDAP_UID_ATTRIBUTE"]
    uid=escape_filter_chars(os.environ["POC_PILOT_UID"])
    conn.search(os.environ["POC_LDAP_USER_BASE"], f"({attribute}={uid})", search_scope=SUBTREE, attributes=[attribute], size_limit=2)
    assert len(conn.entries)==1, "Expected one pilot entry through the pinned relay"
    print("Pinned LDAP relay search: PASS")
'
```

If it fails, keep Kiwi's current working transport and investigate the relay
pin, DNS/network membership or LDAP ACL. Once it passes, save a **local config
rollback copy**, merge the new TLS block from the supplied settings and remove
the old process-wide monkeypatch from your actual settings file:

```bash
poc_sudo install -d -m 0700 "$POC_STATE_DIR"
poc_sudo install -m 0600 "$POC_KIWI_SETTINGS" "$POC_STATE_DIR/kiwi-settings.before-relay.py"
poc_sudo nano "$POC_KIWI_SETTINGS"
```

Copy the `urlsplit` and `ImproperlyConfigured` imports and the TLS/transport block
from `examples/kiwitcms-ldap/local_settings.py`. Preserve all your other site,
DB, template, no-mail and account-flow settings. Delete the `_ctx_wrap_socket_safe`
function and the assignment to `ssl.SSLContext.wrap_socket` once this relay mode
is selected. Do not replace your whole settings file and lose unrelated values.

Select a generated Compose environment override using your **existing** wrapper:

```bash
poc_sudo python3 "$POC_TOOLS_DIR/configure-poc-runtime.py" kiwi-relay
poc_kiwi config --quiet
poc_kiwi up -d --no-deps --force-recreate "$POC_KIWI_SERVICE"
```

The override sets `LDAP_TRANSPORT=relay`, `LDAP_RELAY_HOST`, the private
`LDAP_URL`, and `LDAP_SEARCH_BASE` from `POC_LDAP_USER_BASE`. It preserves your existing admission filter unless you deliberately
set `POC_KIWI_ELIGIBILITY_FILTER`. The baseline `.env` may still hold the old
upstream URL; the final Compose layer now selects the running transport.
Use the actual `POC_LDAP_URL` in the operator profile for the remote LDAPS peer.

## 4. Resolve application and directory administrators

Set the profile's **personal** `POC_APP_ADMIN_UIDS` and/or `POC_LDAP_ADMIN_UIDS`,
or the real directory-admin group DN and membership attribute. A privileged
`cn=admin,...` root/bind DN may have no UID/person entry and cannot be used as a
Kiwi login. Administrators outside `ou=users` are supported through the common
`POC_LDAP_USER_BASE` or an additional `POC_LDAP_ADMIN_BASE`; do not assume their
accounts are absent merely because they were not under the old narrow base.

Use the retained read-only `resolve-directory-users.py` through Kiwi’s existing
Django shell and operator profile; it is independent of the new Backstage
production guide.
It supports direct `member`, `uniqueMember` and `memberUid` group membership,
resolves actual UIDs/DNs, rejects missing/ambiguous people, and saves the reviewed
JSON list at `POC_IDENTITIES_FILE`. Do not fabricate a local user for a bind DN.
If the group is unreadable, use field-confirmed personal UIDs until a deliberate
reader configuration is available. Unknown nested memberships confer no rights.

Kiwi's user search base in your settings/env must also cover the selected people.
If their actual entries require multiple unrelated naming contexts, configure
that directory lookup deliberately before granting rights; the existing Kiwi
backend has one search base. Its eligibility filter must admit the selected
administrators under the same disabled/lock policy. Directory administration
alone never bypasses the application admission filter.

If changing admission, put the complete approved static expression in
`POC_KIWI_ELIGIBILITY_FILTER`, source the profile and re-run `kiwi-relay` plus
web recreation. Preserve normal account-disable rules; do not blindly OR in an
administrator condition that bypasses them. Leaving it empty preserves the old
policy. `(objectClass=inetOrgPerson)` admits all matching people and is appropriate
only if that is the intended PoC policy.

## 5. Add/promote approved LDAP people to Kiwi administrator

The following grants **Kiwi** `is_staff` and `is_superuser` to all reviewed admin
records (explicit personal UIDs and/or resolved directory group). It provisions
missing profiles from the current directory, checks unique current DN and
eligibility again, refuses to reactivate a locally inactive profile, and sets
an unusable local password. All database grants commit together. It requires
trusted VPS sudo access but no other person's LDAP password; it does not bypass
LDAP authentication on subsequent sign-in.

```bash
export POC_DIRECTORY_USERS_JSON="$(poc_sudo cat "$POC_IDENTITIES_FILE")"
poc_kiwi exec -T -e POC_DIRECTORY_USERS_JSON \
  "$POC_KIWI_SERVICE" "$POC_KIWI_MANAGE" shell --no-imports \
  -c 'import sys; exec(compile(sys.stdin.read(), "kiwi-admins", "exec"), {"__name__": "__main__"})' \
  < "$POC_TOOLS_DIR/kiwi-admins.py"
unset POC_DIRECTORY_USERS_JSON
```

Review existing username collisions/privileges before intentionally promoting
an old row. The output must list only the intended personal accounts. Sign in
again using each person's **UID and own LDAP password**, then visit `/admin/`.
LDAP/root bind credentials are not a replacement for a personal account.

A directory/group snapshot is a grant input, not automatic ongoing role sync.
Removing a UID from the profile does not silently demote an existing superuser.
To revoke one person's flags, use an explicit UID and revoke their sessions
through your chosen operator process (do not clear everyone indiscriminately):

```bash
read -r -p 'Personal UID whose Kiwi administrator flags should be removed: ' POC_REVOKE_UID
export POC_REVOKE_UID
poc_kiwi exec -T -e POC_REVOKE_UID "$POC_KIWI_SERVICE" "$POC_KIWI_MANAGE" shell --no-imports -c '
import os
from django.contrib.auth import get_user_model
user=get_user_model().objects.get(username=os.environ["POC_REVOKE_UID"])
user.is_staff=False
user.is_superuser=False
user.save(update_fields=["is_staff","is_superuser"])
print("Removed Kiwi administrator flags from:", user.get_username())
'
unset POC_REVOKE_UID
```

Remaining group/object permissions can still confer specific rights; review
those separately when offboarding. Do not disable the last intended administrator
without another tested administrator or SSH recovery path.

## 6. Recheck the working instance

```bash
poc_kiwi exec "$POC_KIWI_SERVICE" "$POC_KIWI_MANAGE" shell --no-imports -c '
from getpass import getpass
from django.contrib.auth import authenticate
username=input("Personal UID: ").strip()
user=authenticate(username=username,password=getpass("Directory password: "))
print("Kiwi sign-in:", user.get_username() if user else "FAILED")
if user:
    print("active/staff/superuser:", user.is_active, user.is_staff, user.is_superuser)
'
```

Expect administrator flags true only for intentionally promoted accounts; normal
users remain normal. Re-run the existing page/session/static checks. Both correct
and wrong password behavior and inactive-user denial must remain intact. The
no-SMTP/no-activation/no-local-password policy is unchanged.

For the existing private Kiwi HTTPS upstream, use its already-established
certificate/name if it is valid; if it uses the same broken CA, apply the same
**server-key pin** pattern as the shared HTTPS helper with a pin for that actual
Kiwi upstream leaf—not a different Caddy/LDAP certificate.

If a relay cutover fails, restore the saved settings and original Kiwi wrapper
from `POC_STATE_DIR/kiwi-compose.base`, then recreate only the selected Kiwi
service. This returns its previously working transport while you diagnose the
pin; do not reset DB secrets or create local-password fallback accounts.
