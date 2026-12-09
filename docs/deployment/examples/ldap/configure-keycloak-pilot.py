#!/usr/bin/env python3
"""Configure reviewed LDAP people through loopback Keycloak Admin REST.

Run as root on the VPS. No third-party Python packages; never prints credentials.
See ../../backstage-openldap-resume.md before use. This is not a general realm
migration tool: exported POC_* values select the realm/client and directory bases.
"""
import argparse
import hashlib
from getpass import getpass
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

REALM = os.environ.get("POC_KEYCLOAK_REALM", "acmesecure")
CONTEXT = os.environ.get("POC_KEYCLOAK_PATH", "/sso").rstrip("/")
CLIENT_ID = os.environ.get("POC_OIDC_CLIENT_ID", "backstage")
BASE = "http://127.0.0.1:" + os.environ.get("POC_KEYCLOAK_PORT", "8180") + CONTEXT + "/"
ENV = Path(os.environ.get("POC_IDENTITY_ENV", "/etc/acme-identity/runtime.env"))
OIDC_ENV = Path(os.environ.get("POC_OIDC_ENV", "/etc/acmesecure/oidc.env"))
PILOT_ENTITY = Path(os.environ.get("POC_IDENTITY_DIR", "/srv/acme-identity")) / "pilot-user.yaml"
INTERNAL_ORIGIN = "http://" + os.environ.get("POC_KEYCLOAK_ALIAS", "poc-sso") + ":8080"

OPENER = build_opener(ProxyHandler({}))  # Keep loopback admin credentials away from environment proxies.


def read_env(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if line and not line.startswith("#") and "=" in line)


def save_private(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".oidc-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def ldap_escape(value):
    for old, new in (("\\", r"\5c"), ("*", r"\2a"), ("(", r"\28"),
                     (")", r"\29"), ("\x00", r"\00")):
        value = value.replace(old, new)
    return value


class API:
    def __init__(self, origin, username, password):
        self.origin, self.username, self.password = origin, username, password
        self.token = None

    def request(self, method, path, data=None, form=False, authenticated=True,
                missing=False, retry=True):
        if authenticated and self.token is None:
            self.login()
        public = urlsplit(self.origin)
        headers = {"Host": public.netloc, "X-Forwarded-Proto": "https",
                   "X-Forwarded-Host": public.netloc,
                   "X-Forwarded-Port": str(public.port or 443)}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.token
        body = None
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
            body = (urlencode(data) if form else json.dumps(data)).encode()
        try:
            with OPENER.open(Request(BASE + path, body, headers, method=method), timeout=180) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except HTTPError as error:
            if error.code == 404 and missing:
                return None
            if error.code == 401 and authenticated and retry:
                self.login()
                return self.request(method, path, data, form=form, missing=missing, retry=False)
            # Never echo response/request bodies: they may contain secrets.
            raise RuntimeError(f"Keycloak {method} {path}: HTTP {error.code}; inspect Keycloak logs") from None

    def login(self):
        response = self.request("POST", "realms/master/protocol/openid-connect/token", {
            "grant_type": "password", "client_id": "admin-cli",
            "username": self.username, "password": self.password,
        }, form=True, authenticated=False)
        self.token = response["access_token"]


def one(items, description):
    if len(items) != 1:
        raise RuntimeError(f"Expected exactly one {description}; found {len(items)}")
    return items[0]


def upsert_component(api, parent, desired):
    query = urlencode({"parent": parent, "type": desired["providerType"], "name": desired["name"]})
    path = f"admin/realms/{REALM}/components"
    matches = api.request("GET", path + "?" + query)
    if not matches:
        api.request("POST", path, desired)
        matches = api.request("GET", path + "?" + query)
    else:
        current = one(matches, desired["name"])
        if current["providerId"] != desired["providerId"]:
            raise RuntimeError("Component name already belongs to a different provider")
        desired["id"] = current["id"]
        api.request("PUT", path + "/" + quote(current["id"], safe=""), desired)
    return one(matches, desired["name"])["id"]


def configure_provider(api, root, realm_id, base, uids, number):
    uid_attr = os.environ.get("POC_LDAP_UID_ATTRIBUTE", "uid")
    ldap_url = "ldap://" + os.environ.get("POC_LDAP_RELAY_ALIAS", "poc-ldap") + ":" + os.environ.get("POC_LDAP_RELAY_PORT", "1389")
    predicate = "(|" + "".join(f"({uid_attr}={ldap_escape(uid)})" for uid in uids) + ")"
    config = {
        "enabled": "true", "vendor": "other", "editMode": "READ_ONLY",
        "connectionUrl": ldap_url, "usersDn": base,
        "authType": "none", "usernameLDAPAttribute": uid_attr, "rdnLDAPAttribute": "cn",
        "uuidLDAPAttribute": "entryUUID", "userObjectClasses": os.environ.get("POC_LDAP_OBJECT_CLASS", "inetOrgPerson"),
        "customUserSearchFilter": predicate, "searchScope": "2",
        "importEnabled": "true", "syncRegistrations": "false",
        "useTruststoreSpi": "always", "connectionPooling": "true",
        "connectionTimeout": "5000", "readTimeout": "10000",
        "pagination": "true", "fullSyncPeriod": "-1", "changedSyncPeriod": "-1",
    }
    desired = {
        "name": "company-openldap-" + hashlib.sha256(base.casefold().encode()).hexdigest()[:12], "providerId": "ldap",
        "providerType": "org.keycloak.storage.UserStorageProvider", "parentId": realm_id,
        "config": {key: [value] for key, value in config.items()},
    }
    providers = api.request("GET", root + "/components?" + urlencode({"parent": realm_id, "type": desired["providerType"]}))
    matching = [item for item in providers if item["providerId"] == "ldap" and item.get("config", {}).get("usersDn") == [base]]
    if not matching and base == os.environ.get("POC_LDAP_USER_BASE", "dc=ntp,dc=local"):
        matching = [item for item in providers if item["providerId"] == "ldap"
                    and item["name"] in ("company-openldap", "company-openldap-1")]
    if matching:
        current = one(matching, "existing directory provider for this base")
        ldap_id = current["id"]
        desired["id"] = ldap_id
        api.request("PUT", root + "/components/" + quote(ldap_id, safe=""), desired)
    else:
        ldap_id = upsert_component(api, realm_id, desired)
    # cn-as-RDN makes Keycloak auto-create a full-name mapper. Replace it with
    # explicit givenName/sn mappings; concatenated CNs are not split reliably.
    for mapper in api.request("GET", root + "/components?" + urlencode({"parent": ldap_id})):
        if mapper["providerId"] == "full-name-ldap-mapper":
            api.request("DELETE", root + "/components/" + quote(mapper["id"], safe=""))
    for model, attribute in (("username", uid_attr), ("firstName", "givenName"),
                             ("lastName", "sn"), ("email", "mail")):
        # Find auto-created attribute mappers by their mapped field, not UI label.
        mappers = api.request("GET", root + "/components?" + urlencode({"parent": ldap_id}))
        existing = [m for m in mappers if m["providerId"] == "user-attribute-ldap-mapper"
                    and m.get("config", {}).get("user.model.attribute") == [model]]
        name = one(existing, model + " mapper")["name"] if existing else model
        upsert_component(api, ldap_id, {
            "name": name, "providerId": "user-attribute-ldap-mapper",
            "providerType": "org.keycloak.storage.ldap.mappers.LDAPStorageMapper", "parentId": ldap_id,
            "config": {"user.model.attribute": [model], "ldap.attribute": [attribute],
                       "read.only": ["true"], "always.read.value.from.ldap": ["true"],
                       "is.mandatory.in.ldap": ["true" if model == "username" else "false"]},
        })
    sync = api.request("POST", root + f"/user-storage/{quote(ldap_id, safe='')}/sync?action=triggerFullSync")
    if sync.get("failed", 0):
        raise RuntimeError("LDAP sync reported failed users; inspect Keycloak logs")
    return ldap_id


def configure(api, origin):
    manifest_path = os.environ.get("POC_IDENTITIES_FILE", "")
    if manifest_path and not Path(manifest_path).is_file():
        raise RuntimeError("Resolve and review the directory manifest before configuring Keycloak")
    if manifest_path and Path(manifest_path).exists():
        selected = json.loads(Path(manifest_path).read_text())["users"]
    else:
        uid = input("Approved pilot LDAP uid: ").strip()
        selected = [{"uid": uid, "base": os.environ.get("POC_LDAP_USER_BASE", "dc=ntp,dc=local"), "admin": False}]
    if not selected:
        raise RuntimeError("Resolve at least one approved directory person first")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", item["uid"]) for item in selected):
        raise RuntimeError("Selected UID must also be a valid personal Backstage entity name")
    root = f"admin/realms/{REALM}"
    realm = api.request("GET", root, missing=True)
    if realm is None:
        api.request("POST", "admin/realms", {"realm": REALM, "enabled": True})
        realm = api.request("GET", root)
    api.request("PUT", root, {
        "enabled": True, "sslRequired": "external", "registrationAllowed": False, "resetPasswordAllowed": False,
        "editUsernameAllowed": False, "loginWithEmailAllowed": False,
        "duplicateEmailsAllowed": False, "verifyEmail": False,
    })
    bases = list(dict.fromkeys(item["base"] for item in selected))
    provider_ids = {}
    for number, base in enumerate(bases, 1):
        provider_ids[base] = configure_provider(api, root, realm["id"], base,
                                               [item["uid"] for item in selected if item["base"] == base], number)
    entities = []
    emails = set()
    for record in selected:
        uid = record["uid"]
        user = one(api.request("GET", root + "/users?" + urlencode({"username": uid, "exact": "true"})), "directory user")
        if user.get("federationLink") != provider_ids[record["base"]] or not user.get("enabled"):
            raise RuntimeError("User is disabled or collides with a non-LDAP user; resolve that first")
        email = user.get("email", "")
        if not email or email.lower() in emails:
            raise RuntimeError("Every selected person needs a unique authoritative LDAP mail value")
        emails.add(email.lower())
        print("LDAP person:", user["username"], "| directory email:", email, "| application admin:", bool(record.get("admin")))
        print("Confirm this is the unique authoritative email and the ordinary directory user cannot change it.")
        if input("Type the exact confirmed email: ").strip() != email:
            raise RuntimeError("Email confirmation did not match; no client export performed")
        api.request("PUT", root + "/users/" + quote(user["id"], safe=""), {"emailVerified": True})
        verified = api.request("GET", root + "/users/" + quote(user["id"], safe=""))
        if not verified.get("emailVerified") or verified.get("email") != email:
            raise RuntimeError("Keycloak did not retain the confirmed verified email; review the LDAP mapper")
        entities.append({"apiVersion": "backstage.io/v1alpha1", "kind": "User",
            "metadata": {"namespace": "corporate", "name": uid.lower()},
            "spec": {"profile": {"displayName": (user.get("firstName", "") + " " + user.get("lastName", "")).strip() or uid,
                                 "email": email},
                     "memberOf": ["group:corporate/ldap-admins"] if record.get("admin") else []}})
    clients = api.request("GET", root + "/clients?" + urlencode({"clientId": CLIENT_ID}))
    client = {
        "clientId": CLIENT_ID, "name": "Backstage", "enabled": True,
        "protocol": "openid-connect", "publicClient": False,
        "clientAuthenticatorType": "client-secret", "standardFlowEnabled": True,
        "directAccessGrantsEnabled": False, "implicitFlowEnabled": False,
        "serviceAccountsEnabled": False,
        "redirectUris": [origin + "/api/auth/oidc/handler/frame"], "webOrigins": [origin],
    }
    if clients:
        client_id = one(clients, "backstage client")["id"]
        api.request("PUT", root + "/clients/" + quote(client_id, safe=""), client)
    else:
        api.request("POST", root + "/clients", client)
        client_id = one(api.request("GET", root + "/clients?" + urlencode({"clientId": CLIENT_ID})), "backstage client")["id"]
    scopes = api.request("GET", root + "/clients/" + quote(client_id, safe="") + "/default-client-scopes")
    if not {"profile", "email"}.issubset({scope["name"] for scope in scopes}):
        raise RuntimeError("Backstage client needs the profile and email default client scopes")
    secret = api.request("GET", root + "/clients/" + quote(client_id, safe="") + "/client-secret")["value"]
    destination = OIDC_ENV
    previous = read_env(destination)
    if previous and (previous.get("AUTH_OIDC_CLIENT_ID") != CLIENT_ID
                     or previous.get("AUTH_OIDC_METADATA_URL") not in (origin + CONTEXT + f"/realms/{REALM}/.well-known/openid-configuration", INTERNAL_ORIGIN + CONTEXT + f"/realms/{REALM}/.well-known/openid-configuration")):
        raise RuntimeError("Existing oidc.env belongs to another issuer/client; review before replacing")
    # Preserve optional NODE_EXTRA_CA_CERTS and the session secret on reruns.
    previous.update({
        "AUTH_SESSION_SECRET": previous.get("AUTH_SESSION_SECRET") or secrets.token_hex(32),
        "AUTH_OIDC_METADATA_URL": INTERNAL_ORIGIN + CONTEXT + f"/realms/{REALM}/.well-known/openid-configuration",
        "AUTH_OIDC_CLIENT_ID": CLIENT_ID, "AUTH_OIDC_CLIENT_SECRET": secret,
    })
    save_private(destination, "".join(f"{key}={value}\n" for key, value in previous.items()))
    admin_members = ["user:corporate/" + item["uid"].lower() for item in selected if item.get("admin")]
    if admin_members:
        entities.append({"apiVersion": "backstage.io/v1alpha1", "kind": "Group",
                         "metadata": {"namespace": "corporate", "name": "ldap-admins"},
                         "spec": {"type": "team", "children": [], "members": admin_members}})
    PILOT_ENTITY.write_text("\n---\n".join(json.dumps(entity, indent=2) for entity in entities) + "\n")
    print("PASS: selected directory users, read-only mappers and confidential OIDC client")
    print("Saved", str(OIDC_ENV), "(mode 0600); credentials were not printed")
    print("Saved", str(PILOT_ENTITY), "with explicit administrator group membership")


def admin_user(api, origin):
    username = input("New permanent master-realm administrator username: ").strip()
    if not username or username == "bootstrap-admin":
        raise RuntimeError("Choose a nonempty username other than bootstrap-admin")
    email = input("Administrator contact email: ").strip()
    if not email:
        raise RuntimeError("Administrator contact email is required")
    password = getpass("New administrator password: ")
    if not password or password != getpass("Repeat new administrator password: "):
        raise RuntimeError("Administrator passwords are empty or do not match")
    path = "admin/realms/master"
    if api.request("GET", path + "/users?" + urlencode({"username": username, "exact": "true"})):
        raise RuntimeError("Username already exists; do not reset an existing administrator through this helper")
    api.request("POST", path + "/users", {
        "username": username, "enabled": True, "firstName": "Platform", "lastName": "Administrator",
        "email": email, "requiredActions": [],
        "credentials": [{"type": "password", "value": password, "temporary": False}],
    })
    user = one(api.request("GET", path + "/users?" + urlencode({"username": username, "exact": "true"})), "new administrator")
    role = api.request("GET", path + "/roles/admin")
    api.request("POST", path + "/users/" + quote(user["id"], safe="") + "/role-mappings/realm", [role])
    verification = API(origin, username, password)
    verification.request("GET", "admin/serverinfo")
    print("PASS: permanent administrator authenticated and accessed the administration API")
    print("Record its credentials. Remove bootstrap-admin only after a separate successful login.")


def retire_bootstrap(api, origin):
    if api.username == "bootstrap-admin":
        raise RuntimeError("Authenticate as the tested permanent administrator, not bootstrap-admin")
    api.request("GET", "admin/serverinfo")
    path = "admin/realms/master/users"
    users = api.request("GET", path + "?username=bootstrap-admin&exact=true")
    if users:
        user = one(users, "bootstrap-admin")
        api.request("DELETE", path + "/" + quote(user["id"], safe=""))
    values = read_env(ENV)
    values.pop("KC_BOOTSTRAP_ADMIN_PASSWORD", None)
    values.pop("KC_BOOTSTRAP_ADMIN_USERNAME", None)
    save_private(ENV, "".join(f"{key}={value}\n" for key, value in values.items()))
    compose = Path(os.environ.get("POC_IDENTITY_DIR", "/srv/acme-identity")) / "compose.yaml"
    # Rendered Compose is JSON (valid YAML); remove only the bootstrap setting.
    document = json.loads(compose.read_text())
    service = os.environ.get("POC_KEYCLOAK_SERVICE", "keycloak")
    document["services"][service]["environment"].pop("KC_BOOTSTRAP_ADMIN_USERNAME", None)
    save_private(compose, json.dumps(document, indent=2) + "\n")
    print("PASS: bootstrap-admin retired and bootstrap credentials removed; recreate Keycloak to remove its old environment")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["configure", "admin-user", "retire-bootstrap"])
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo: reads/writes protected configuration")
    env = read_env(ENV)
    hostname = env.get("KC_HOSTNAME", "")
    if not hostname.startswith("https://") or not hostname.endswith(CONTEXT):
        raise SystemExit("Expected KC_HOSTNAME=https://YOUR_BACKSTAGE_HOST/sso in runtime.env")
    origin = hostname[:-len(CONTEXT)]
    username = input("Keycloak master administrator [bootstrap-admin]: ").strip() or "bootstrap-admin"
    password = getpass("Keycloak administrator password: ")
    api = API(origin, username, password)
    api.login()
    {"configure": configure, "admin-user": admin_user, "retire-bootstrap": retire_bootstrap}[args.action](api, origin)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
