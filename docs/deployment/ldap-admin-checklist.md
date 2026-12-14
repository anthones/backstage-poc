# LDAP administrator checklist: Kiwi and Backstage

Use this after the LDAP pilot works. Commands run in **Bash over SSH on the
VPS**. Known wrapper/service names are literal; replace `/PATH/TO/CHECKOUT`
with the checkout containing these examples. No `POC_TOOLS_DIR` is required.

Application permissions are independent:

| Target | What grants administrator access | Where the person signs in |
| --- | --- | --- |
| Kiwi | Active profile with `is_staff=True` and `is_superuser=True` for full administration | Kiwi, using their personal LDAP UID/password |
| Backstage | The deployed custom permission policy accepts their User ref or an approved Group ref | Normal Company account sign-in through Keycloak |
| Keycloak management | Separate control-plane administrator assignment | Keycloak administration console; outside this checklist |

Directory administration, membership in an arbitrary LDAP group, or a root bind
DN such as `cn=admin,dc=ntp,dc=local` grants none of these automatically.

## 1. Identify the Kiwi administrator screen

**Grappelli is expected.** Kiwi includes it as the presentation layer for its
Django admin site. It does not introduce another identity provider or another
password. Our custom `registration/custom_login.html` changes the normal Kiwi
login form; it does not replace `admin/login.html`, so `/admin/login/` can look
different. [Kiwi settings](https://github.com/kiwitcms/Kiwi/blob/master/tcms/settings/common.py),
[Grappelli](https://grappelliproject.com/).

- [ ] Check that the browser is on your actual Kiwi HTTPS hostname, at `/admin/`
  or `/admin/login/`, with the expected certificate trust.
- [ ] Use the person's **UID and own LDAP password**, including on the Grappelli
  form. There is no new local administrator password to create.
- [ ] If ordinary Kiwi login works but admin login rejects the same account,
  check its active/staff flags below. Django's admin gate requires both
  `is_active` and `is_staff`; a staff member still needs model permissions unless
  granted superuser rights. [Django admin permissions](https://docs.djangoproject.com/en/5.2/ref/contrib/admin/#django.contrib.admin.AdminSite.has_permission).

Confirm the installed templates and backends without changing anything:

```bash
sudo /usr/local/sbin/kiwi-compose exec -T web /Kiwi/manage.py shell --no-imports -c '
from django.conf import settings
from django.template.loader import get_template
from django.urls import resolve
print("Authentication backends:", settings.AUTHENTICATION_BACKENDS)
print("Grappelli installed:", "grappelli" in settings.INSTALLED_APPS)
for template in ("registration/custom_login.html", "admin/login.html"):
    print(template, "->", get_template(template).origin.name)
for path in ("/accounts/login/", "/admin/login/"):
    match = resolve(path)
    print(path, "->", match.view_name, match.func.__module__)
'
```

The backends should be `tcms.kiwi_auth.ldap.LDAPOnlyBackend` and
`tcms.kiwi_auth.ldap.ObjectPermissionsOnlyBackend`. The ordinary custom template
should resolve under `/Kiwi/ldap-templates/`; the admin template normally comes
from Grappelli unless deliberately overridden. If the screen is instead a
browser-native HTTP authentication dialog, or sends Kiwi to an unexpected SSO
host, inspect the proxy/redirect separately; that is a different symptom.

## 2. Before granting either platform

- [ ] Obtain approval for a **personal LDAP UID** and the intended platform.
  Confirm it is one unique eligible person, not the directory bind identity.
- [ ] The application's search base/filter includes that person under the real
  admission and account-disable policy. Do not bypass those filters to grant
  rights. People outside `ou=users` need a base that covers their actual OU.
- [ ] Review existing local account collisions, case variants and disabled
  profiles. Preserve the original profile PK and history; do not silently adopt
  a different local account or reactivate a disabled one.
- [ ] Keep one tested administrator or the existing SSH recovery session open.

## 3. Grant full Kiwi administrator access to one LDAP user

This works with the current LDAP-only pilot as well as the full-directory
deployment. It uses the existing reviewed promotion helper and the running
Kiwi connection, including the relay. Trusted SSH administration can provision
the profile without knowing the person's password; their subsequent login
still requires LDAP authentication.

- [ ] Install the helper from this checkout, once:

```bash
cd /PATH/TO/CHECKOUT
sudo install -d -m 0755 /srv/acme-identity/directory-sync
sudo install -m 0644 docs/deployment/examples/ldap/kiwi-admins.py /srv/acme-identity/directory-sync/kiwi-admins.py
```

- [ ] Run this for each approved personal UID. It resolves the actual eligible
  CN-based DN, refuses local-password/case collisions and inactive profiles,
  then grants staff and superuser flags in a transaction. It sets an unusable
  local password and preserves other profile fields/history.

```bash
read -r -p 'Approved personal LDAP UID to make a Kiwi administrator: ' KIWI_ADMIN_UID
export KIWI_ADMIN_UID
sudo /usr/local/sbin/kiwi-compose exec -T -e KIWI_ADMIN_UID web /Kiwi/manage.py shell --no-imports -c '
import os, re, sys
from django.contrib.auth import get_user_model
from django_python3_ldap.ldap import connection
from ldap3 import BASE
from tcms.kiwi_auth.ldap import format_username
uid = os.environ["KIWI_ADMIN_UID"].strip()
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", uid):
    raise SystemExit("Enter one valid personal LDAP UID")
User = get_user_model()
for name in User.objects.values_list("username", flat=True).iterator():
    if name.casefold() == uid.casefold() and name != uid:
        raise SystemExit("Review the case-variant existing Kiwi username first")
existing = User.objects.filter(username=uid).first()
if existing is not None and existing.has_usable_password():
    raise SystemExit("Matching local-password profile: review ownership before adopting it")
dn = format_username({"username": uid})
with connection() as directory:
    if directory is None:
        raise SystemExit("LDAP connection failed")
    raw = directory._connection
    raw.search(dn, "(objectClass=*)", search_scope=BASE, attributes=["uid"], size_limit=2)
    entries = [e for e in raw.response if e["type"] == "searchResEntry"]
    if raw.result.get("result") != 0 or len(entries) != 1:
        raise SystemExit("Could not confirm the directory UID spelling")
    actual = entries[0]["attributes"].get("uid", [])
    if (actual if isinstance(actual, list) else [actual]) != [uid]:
        raise SystemExit("Rerun with the exact UID spelling stored in LDAP")
namespace = {"__name__": "kiwi_admin_checklist"}
exec(compile(sys.stdin.read(), "kiwi-admins", "exec"), namespace)
namespace["promote"]({"users": [{"uid": uid, "dn": dn, "admin": True}]})
user = User.objects.get(username=uid)
print("UID:", user.get_username())
print("active/staff/superuser:", user.is_active, user.is_staff, user.is_superuser)
print("Usable local password:", user.has_usable_password())
' < /srv/acme-identity/directory-sync/kiwi-admins.py
unset KIWI_ADMIN_UID
```

Expected: the intended UID, `True True True`, and `Usable local password: False`.
If a matching profile has a usable local password, stop and review its identity;
only after confirming ownership deliberately set an unusable password on that
existing profile and rerun. No local password or activation email is needed.

- [ ] Have the person sign out/in at Kiwi using their own LDAP credentials,
  then open `/admin/`. The Grappelli form uses those same credentials if shown.
- [ ] Confirm admin pages open and an ordinary LDAP user remains denied admin
  access. Changing DB flags requires no image rebuild or container restart.
- [ ] Record who approved the grant and the UID, without passwords. These flags
  are persistent grants: LDAP group sync does not set or automatically clear
  them. Repeat this reviewed per-person procedure for directory administrators.

## 4. Grant Backstage administrator access

There is no separate Backstage administrator password or universal `/admin/`
page. This repository's policy grants supported permissioned writes; each
plugin exposes its own UI. It does not grant Keycloak administration.

### After the full-directory rollout

- [ ] Complete [the full-directory guide](ldap-full-directory-sync.md), including
  deployment of the updated `ldapAdminPolicy` module, replacement of allow-all,
  `permission.enabled: true`, and the UID sign-in resolver. Merely changing a
  list in JSON cannot install a permission policy in an old backend image.
- [ ] Confirm `user:corporate/<lowercase-uid>` exists in the catalog and the
  person can sign in as an ordinary user through the existing LDAP federation.
  If absent, resolve the scope/sync failure before granting rights.
- [ ] Edit the shared scope and append the approved UID to
  `backstage_admin_uids`, retaining existing approved administrators:

```bash
sudo nano /etc/poc/ldap-directory.json
```

For example, that field alone might become:

```json
"backstage_admin_uids": ["existing_admin", "new_admin"]
```

- [ ] Render and recreate only Backstage, using the wrapper already containing
  the final directory Compose layer:

```bash
sudo python3 /srv/acme-identity/directory-sync/render_directory.py
sudo /usr/local/sbin/acme-compose config --quiet && \
  sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never --force-recreate backstage
```

No rebuild, LDAP write, Keycloak role grant or rerun of the pilot helper's
`configure` action is needed for subsequent list changes.

- [ ] Have the person sign out/in. Their identity must remain
  `user:corporate/<lowercase-uid>`. Verify a permissioned write, such as registering
  a disposable test catalog Location, and confirm an ordinary user cannot do
  the same write. Remove the disposable test entry afterwards. A successful
  sign-in or an admin-looking label alone does not verify authorization.

For group-based administration, put only approved imported group **entryUUIDs**
in `backstage_admin_group_uuids`; the policy matches `group:directory/<uuid>`.
Review the actual resolved membership, including any inherited group relations,
then render/recreate and test with fresh sessions. Supported LDAP schemas are
`member`, `uniqueMember` and `memberUid`. A group CN alone is not a grant.
The legacy configured `pocAccess.adminGroup` also remains an authorization path;
review its membership when auditing or revoking access.

### If still on the working pilot

The older policy authorizes membership of `group:corporate/ldap-admins` (or the
actual configured `pocAccess.adminGroup`); it does not read the new UID lists.

- [ ] Confirm the trusted admin policy is already deployed instead of allow-all.
- [ ] For an **already onboarded** catalog/Keycloak user, update the maintained
  admin Group document to include `user:corporate/<lowercase-uid>` in
  `spec.members`, preserving other members. If the User source explicitly lists
  `spec.memberOf`, keep its admin membership consistent too.
- [ ] Update both the maintained source and the corresponding active published
  catalog file; refresh that catalog source and verify the resulting membership
  relation. Locate the active root with:

```bash
sudo docker inspect --format '{{range .Mounts}}{{if eq .Destination "/published"}}{{println .Source}}{{end}}{{end}}' \
  "$(sudo /usr/local/sbin/acme-compose ps -q backstage)"
```

- [ ] Start a fresh sign-in and run the same admin/ordinary-user write checks.
  If the person is not yet admitted by the pilot's one-user LDAP filter or does
  not have a catalog User, complete full-directory onboarding first. This
  checklist does not silently widen the pilot or fabricate a matching identity.
  Once LDAP owns the User, use the full-directory procedure above; do not edit
  generated LDAP User documents or rerun the pilot configuration action.

## 5. Revoke and recheck

- [ ] **Kiwi:** remove the two flags for the exact person:

```bash
read -r -p 'Personal UID whose Kiwi administrator flags should be removed: ' KIWI_ADMIN_UID
export KIWI_ADMIN_UID
sudo /usr/local/sbin/kiwi-compose exec -T -e KIWI_ADMIN_UID web /Kiwi/manage.py shell --no-imports -c '
import os
from django.contrib.auth import get_user_model
user = get_user_model().objects.get(username=os.environ["KIWI_ADMIN_UID"].strip())
user.is_staff = False
user.is_superuser = False
user.save(update_fields=["is_staff", "is_superuser"])
print("Removed Kiwi administrator flags from:", user.get_username())
'
unset KIWI_ADMIN_UID
```

- [ ] **Backstage:** remove the UID list grant or relevant admin-group membership,
  including any legacy `pocAccess.adminGroup` path; render/recreate for config
  changes, or synchronize/refresh for membership changes. Check there is no
  second authorization path retaining the rights.
- [ ] Review Kiwi group/object permissions separately, and revoke sessions/tokens
  under the established operator process when removing access. Existing
  Backstage tokens can retain old ownership claims until revoked/expired; a
  fresh-session check alone does not invalidate an older token.
- [ ] Verify denied admin access while ordinary access remains as intended. For
  departure/compromise, also apply the directory admission and application
  disable/session-revocation procedure. Keep user PKs/history, and retain a
  tested recovery administrator.
