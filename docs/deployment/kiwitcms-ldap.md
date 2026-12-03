# Kiwi TCMS: OpenLDAP-only authentication

This runbook updates an existing deployment from the [Debian guide](deploy_debian.md).
Keep the database, secret key, uploads, DNS, Caddy and application certificates.
Do not repeat secret/database initialization. Authentication remains LDAP-only,
with no SMTP, email activation or local-password fallback.

## 1. Confirm what the working search establishes

The supplied command uses **OpenLDAP over LDAPS** (no StartTLS), the search base
`dc=ntp,dc=local`, and `inetOrgPerson` entries. It binds as the directory's
`cn=admin,dc=ntp,dc=local`. That is a discovery account, not necessarily a person
who can sign into Kiwi. The command does not establish a regular user's DN,
login attribute, own-profile read rights or application eligibility.

`server.name:99999` is treated as redacted: a real TCP port must be 1–65535.
Use the actual endpoint throughout; `636` below is only an example. Never put
LDAP passwords in commands, Git, `.env`, or build context for this configuration.
No persistent reader/admin password is required: this implementation binds as
the person signing in, then searches for that person's profile.

On the **VPS**, inspect a specific approved person's entry using the same
administrator search, requesting only relevant attributes:

```bash
LDAPTLS_REQCERT=never ldapsearch -LLL -x -H 'ldaps://server.name:636' \
  -D 'cn=admin,dc=ntp,dc=local' -W -b 'dc=ntp,dc=local' \
  '(&(objectClass=inetOrgPerson)(uid=REPLACE_WITH_PILOT_UID))' \
  dn objectClass uid cn givenName sn mail memberOf
```

This reproduces the existing insecure discovery workaround only. Use the
verified trust setup in section 3 for subsequent queries and application login.
If `uid` is absent, inspect the known person's entry in LAM and confirm the login
attribute with NetOps. Do not dump password hashes or entire directory exports.
For an entry such as `uid=alice,ou=people,dc=ntp,dc=local`, the login is `alice`
and the template is `uid={username},ou=people,dc=ntp,dc=local`.

A `cn=Alice Example,...` DN needs the actual CN value in the template. Changing
the RDN to `cn` does not make a short `uid` turn into a full name. The same login
value must match both the DN template and the configured lookup attribute.
If people have different parent OUs, arbitrary CNs, or cannot read their own
profiles, stop here: this fixed-DN implementation needs a search-before-bind
extension and a dedicated read-only reader. Do not use the directory root/admin
account as a permanent application workaround.

## 2. Correct package paths, settings and image

The file belongs at **`tcms/kiwi_auth/ldap.py`** in the Kiwi package. Its dotted
path is **`tcms.kiwi_auth.ldap`**, including the parent packages. `ldap.*` searches
for an unrelated top-level module; it does not mean a file inside `kiwi_auth`.
Do not install `python-ldap` to fix this import error.

The matching deployable examples are in [examples/kiwitcms-ldap](examples/kiwitcms-ldap/).
Change all these values in `/srv/kiwitcms/local_settings.py` together:

```python
AUTHENTICATION_BACKENDS = [
    "tcms.kiwi_auth.ldap.LDAPOnlyBackend",
    "tcms.kiwi_auth.ldap.ObjectPermissionsOnlyBackend",
]
# First item of MIDDLEWARE, retaining the Kiwi defaults after it:
# "tcms.kiwi_auth.ldap.BlockLocalAccountFlowsMiddleware"
LDAP_AUTH_FORMAT_USERNAME = "tcms.kiwi_auth.ldap.format_username"
LDAP_AUTH_FORMAT_SEARCH_FILTERS = "tcms.kiwi_auth.ldap.eligible_filters"
LDAP_AUTH_OBJECT_CLASS = "inetOrgPerson"
LDAP_AUTH_USER_FIELDS = {
    "username": "uid",  # Confirm against the person found above.
    "first_name": "givenName",
    "last_name": "sn",
    "email": "mail",   # Optional profile metadata, no activation.
}
LDAP_AUTH_USER_LOOKUP_FIELDS = ("username",)
```

Merge the supplied complete settings file to retain dummy mail, account-flow
blocking, CSRF/hosts and the login template. Remove
`LDAP_AUTH_ACTIVE_DIRECTORY_DOMAIN` and the AD principal formatter. Do not add
Django's stock `ModelBackend`; the custom LDAP backend already supplies global
permissions, and the Guardian wrapper supplies object permissions without
accepting local passwords.

Edit `/srv/kiwitcms/.env`, preserving every existing image/database/application
secret. Remove `LDAP_DOMAIN` and set the four LDAP values:

```dotenv
LDAP_URL=ldaps://server.name:636
LDAP_SEARCH_BASE=dc=ntp,dc=local
LDAP_USER_DN_TEMPLATE='uid={username},ou=people,dc=ntp,dc=local'
LDAP_REQUIRED_FILTER='(uid=alice)'
```

The DN and `alice` above are **examples**, not discovered values. The pilot
filter deliberately admits one approved person. `(objectClass=inetOrgPerson)`
as the required filter admits every matching person under the search base;
use it only if that is the intended access policy. OpenLDAP does not require
`memberOf`, and AD's `userAccountControl` predicate is inapplicable. A
`posixGroup` with `memberUid` needs a separate group lookup; do not put that
group attribute into a user-entry filter. Ask NetOps to confirm any membership
and lock/expiry rules. This example does not mirror groups or grant roles.

In `/srv/kiwitcms/compose.yaml`, replace the old `LDAP_DOMAIN` environment entry
with `LDAP_USER_DN_TEMPLATE`; the web service must contain:

```yaml
environment:
  # Retain all existing database, FQDN and secret variables.
  LDAP_URL: ${LDAP_URL:?Set LDAP_URL}
  LDAP_SEARCH_BASE: ${LDAP_SEARCH_BASE:?Set LDAP_SEARCH_BASE}
  LDAP_USER_DN_TEMPLATE: ${LDAP_USER_DN_TEMPLATE:?Set LDAP_USER_DN_TEMPLATE}
  LDAP_REQUIRED_FILTER: ${LDAP_REQUIRED_FILTER:?Set LDAP_REQUIRED_FILTER}
# Append to existing volumes, not a replacement for them:
volumes:
  - ./ldap-ca.pem:/Kiwi/ldap-ca.pem:ro
```

The supplied Dockerfile discovers Kiwi's installed package location and copies
`tcms/kiwi_auth/ldap.py` there. A host source edit alone cannot change an already
built/running image. If maintaining that file in a Kiwi fork, keep it versioned
there too; ensure the derived image uses the same reviewed copy rather than
overwriting it with an older template.

After the existing backup and before cutover, prepare/build from the updated
repository templates (**Bash on the VPS**):

```bash
KIWI_GUIDE_FILES=/srv/acmesecure/repo/docs/deployment/examples/kiwitcms-ldap
install -d -m 0755 /srv/kiwitcms/ldap/tcms/kiwi_auth
cp "$KIWI_GUIDE_FILES/Dockerfile.ldap" /srv/kiwitcms/ldap/
cp "$KIWI_GUIDE_FILES/tcms/kiwi_auth/ldap.py" /srv/kiwitcms/ldap/tcms/kiwi_auth/
cp -R "$KIWI_GUIDE_FILES/templates" /srv/kiwitcms/ldap/
# Select your already-reviewed base tag; do not silently upgrade Kiwi here.
BASE_IMAGE='local/kiwitcms-base:REPLACE_WITH_EXISTING_REVIEWED_TAG'
KIWI_IMAGE="local/kiwitcms:openldap-$(date -u +%Y%m%dT%H%M%SZ)"
sudo docker build --build-arg "KIWI_BASE=$BASE_IMAGE" \
  -f /srv/kiwitcms/ldap/Dockerfile.ldap -t "$KIWI_IMAGE" /srv/kiwitcms/ldap
printf 'Set KIWI_IMAGE in /srv/kiwitcms/.env to %s\n' "$KIWI_IMAGE"
```

Do that `.env` edit and merge `local_settings.py` before the checks below.
Do not recreate web until the candidate image and configuration pass them.

## 3. Trust the self-signed directory certificates

`LDAPTLS_REQCERT=never` configures the OpenLDAP command-line client for that
process. Kiwi uses Python **ldap3**, whose TLS settings are separate. It also
runs in a container; trusting a certificate on the VPS alone is insufficient.

Obtain the public root/intermediate CA certificates from NetOps over a verified
channel. For a truly self-signed server certificate, obtain and verify that
certificate as the trust anchor; renewal requires replacing it. A self-signed
root CA is normal: clients must explicitly trust it. Do not copy private keys.
Do not trust a certificate solely because an unauthenticated connection returned
it. The LDAP hostname must match the certificate SAN; use the certified DNS name
or have NetOps reissue the certificate if it does not.

```bash
sudo install -m 0644 /PATH/TO/VERIFIED-LDAP-TRUST-BUNDLE.pem /srv/kiwitcms/ldap-ca.pem
# Inspect the first certificate; confirm the expected fingerprint with NetOps.
openssl x509 -in /srv/kiwitcms/ldap-ca.pem -noout -subject -issuer -fingerprint -sha256
openssl s_client -connect server.name:636 -servername server.name \
  -CAfile /srv/kiwitcms/ldap-ca.pem -verify_hostname server.name \
  -verify_return_error </dev/null
LDAPTLS_REQCERT=demand LDAPTLS_CACERT=/srv/kiwitcms/ldap-ca.pem \
  ldapsearch -LLL -x -H 'ldaps://server.name:636' \
  -D 'uid=alice,ou=people,dc=ntp,dc=local' -W -b 'dc=ntp,dc=local' \
  '(&(objectClass=inetOrgPerson)(uid=alice))' dn uid givenName sn mail
```

Use the real person's DN and password in that last check. Expect successful
certificate verification and exactly the expected profile. An admin search
succeeding does not establish the person's bind/read permissions.

The supplied `/srv/kiwitcms/local_settings.py` keeps verification enabled:

```python
import ssl
from ldap3 import Tls
LDAP_AUTH_CONNECT_USE_SSL = True
LDAP_AUTH_USE_TLS = False  # LDAPS; no -ZZ / StartTLS in the supplied command.
LDAP_AUTH_CONNECT_ARGS = {
    "tls": Tls(validate=ssl.CERT_REQUIRED, ca_certs_file="/Kiwi/ldap-ca.pem"),
}
```

Do not add `CERT_NONE` or assume a VPS environment variable applies here.
For this library's LDAPS mode, the `Tls` object belongs in
`LDAP_AUTH_CONNECT_ARGS`; `LDAP_AUTH_TLS_ARGS` is used when enabling StartTLS.
[ldap3 TLS settings](https://ldap3.readthedocs.io/en/latest/ssltls.html),
[django-python3-ldap connection implementation](https://github.com/etianen/django-python3-ldap/blob/master/django_python3_ldap/ldap.py).

## 4. Test inside the Kiwi container

Validate the candidate Compose configuration without printing its secrets:

```bash
sudo /usr/local/sbin/kiwi-compose config --quiet
sudo /usr/local/sbin/kiwi-compose run --rm --no-deps web /Kiwi/manage.py shell -c '
from django.conf import settings
from django.contrib.auth import get_backends
from tcms.kiwi_auth import ldap
expected = ["tcms.kiwi_auth.ldap.LDAPOnlyBackend", "tcms.kiwi_auth.ldap.ObjectPermissionsOnlyBackend"]
assert list(settings.AUTHENTICATION_BACKENDS) == expected
assert len(get_backends()) == 2
print("Loaded module:", ldap.__file__)
assert settings.EMAIL_BACKEND == "django.core.mail.backends.dummy.EmailBackend"
print("Import and LDAP-only settings checks passed")
'
```

Then validate **container DNS/network, CA chain and hostname**, before entering
any directory password. No database or LDAP bind is needed for this check:

```bash
sudo /usr/local/sbin/kiwi-compose run --rm --no-deps web /Kiwi/manage.py shell -c '
import socket, ssl
from urllib.parse import urlsplit
from django.conf import settings
endpoint = urlsplit(settings.LDAP_AUTH_URL[0])
assert endpoint.scheme == "ldaps", "This check expects LDAPS"
context = ssl.create_default_context(cafile="/Kiwi/ldap-ca.pem")
with socket.create_connection((endpoint.hostname, endpoint.port or 636), timeout=5) as sock:
    with context.wrap_socket(sock, server_hostname=endpoint.hostname) as secure:
        print("Container TLS verified:", secure.version())
'
```

If TLS passes, isolate the actual **user bind and eligibility/profile search**:

```bash
sudo /usr/local/sbin/kiwi-compose run --rm --no-deps web /Kiwi/manage.py shell -c '
from getpass import getpass
from django_python3_ldap.ldap import connection
from tcms.kiwi_auth.ldap import format_username
username = input("Approved personal LDAP uid: ").strip()
print("Expected user DN:", format_username({"username": username}))
with connection(username=username, password=getpass("Directory password: ")) as conn:
    if conn is None:
        raise SystemExit("LDAP bind failed; inspect the warning above")
    if not conn.has_user(username=username):
        raise SystemExit("Bind succeeded but profile lookup failed: check uid, search base, eligibility filter and user read ACL")
    print("User bind and eligible profile lookup passed; no Kiwi privileges changed")
'
```

An `invalidCredentials` result points to the DN/password or directory policy.
A successful bind followed by failed lookup points to the search configuration
or ACLs. TLS/network exceptions precede either. Keep test output private and
redact personal data before sharing. Avoid DEBUG protocol logging of credentials.

## 5. Promote the approved personal account and recreate web

Only after the preceding checks pass, use an authorized personal account to
bootstrap Kiwi administration. OpenLDAP root DN privileges do not imply Kiwi
superuser privileges. Verify any existing local username/privilege collision
before this command; authentication may update an existing Kiwi row.

```bash
sudo /usr/local/sbin/kiwi-compose run --rm --no-deps web /Kiwi/manage.py shell -c '
from getpass import getpass
from django.contrib.auth import authenticate, get_backends
get_backends()
username = input("Approved personal LDAP uid (not cn=admin): ").strip()
user = authenticate(username=username, password=getpass("Directory password: "))
if user is None:
    raise SystemExit("LDAP sign-in failed or the Kiwi profile is inactive; no promotion performed")
user.is_staff = True
user.is_superuser = True
user.set_unusable_password()
user.save(update_fields=["is_staff", "is_superuser", "password"])
print("Promoted LDAP user:", user.get_username())
'
sudo /usr/local/sbin/kiwi-compose up -d --force-recreate --wait --wait-timeout 180 web
sudo /usr/local/sbin/kiwi-compose exec web /Kiwi/manage.py check --deploy
```

Run the prompts from an interactive SSH terminal. Do not run `initial_setup` or
`createsuperuser` on this existing database. Existing inactive Kiwi profiles
stay blocked; investigate deliberate deactivation rather than bulk-activating.
No email is sent and no local password is accepted. Changing backend paths
makes sessions recorded against the old path unusable; users must sign in again.
Use the main guide's Kiwi-only session cleanup when explicit revocation is needed.

Test eligible login, wrong/empty passwords, denied users and locally inactive
profiles, plus browser/RPC and global/object permissions. Directory lock/expiry
must be tested against the actual NetOps policy. LDAP is checked at login;
offboarding also needs local deactivation and session revocation. Back up the
updated `ldap/` build context, settings, `.env` and CA as in the main guide.

Repository regression checks use Django and an ldap3 mock directory:
`python scripts/test_kiwi_ldap_example.py` after installing Django,
`django-guardian`, and the LDAP packages pinned in `Dockerfile.ldap` into a
separate test environment. These checks do not prove connectivity to the live VPS.
