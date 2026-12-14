# Synchronize OpenLDAP users and groups into Backstage and Kiwi

Prepared 14 December 2026, after approval of the working pilot. This is the
continuation for **Backstage 1.56.0**, Keycloak realm **`backstage`**, and the
existing LDAP-only Kiwi instance. It expands the approved people scope and
keeps authentication, application profiles and administrator rights explicit.

For per-person grants, verification and revocation, use the
[administrator checklist](ldap-admin-checklist.md), including Kiwi's Grappelli
admin login screen and the separate Backstage permission-policy requirements.

The scope is every approved **person entry with a UID**, plus organizational
groups. LDAP configuration objects, root/bind DNs without a person UID, service
accounts and computers are not automatically application users. Keep any
existing account-disable/admission clauses when removing the pilot UID clause.

## 1. What will synchronize

| Component | Source and result | Refresh |
| --- | --- | --- |
| Keycloak workforce provider | LDAP people → existing federated users, UID/name/profile fields | Full sync hourly; passwords stay in LDAP |
| Backstage catalog | LDAP people/groups → `User` and `Group` entities and memberships | Native LDAP provider every 15 minutes |
| Kiwi profiles | Eligible LDAP people → existing/new local profiles | Django LDAP bulk command every 15 minutes |
| Kiwi groups | LDAP group memberships → reserved `ldap:<entryUUID>` Django groups | Same guarded job, after profile sync |
| Application administrators | Explicit approved UID refs and/or specifically selected LDAP group UUIDs | Reviewed configuration; not “everyone imported” |

The existing relay continues to authenticate the remote LDAPS peer. Clients use
`ldap://ldap-relay:1389` only inside the VPS's private Docker networks; the
loopback diagnostic listener is `127.0.0.1:11389`. HTTPS through Caddy retains
its verified local-root trust. No certificate reissuance, SMTP, email activation,
AWS account, backup job or database recreation is part of this procedure.

Backstage catalog ingestion and OIDC sign-in are separate. This guide adds a
UID-based resolver so people without email can sign in. Email remains optional
profile metadata; no directory-wide `emailVerified=true` operation is needed.
[Backstage LDAP integration](https://backstage.io/docs/integrations/ldap/org/),
[OIDC authenticator](https://github.com/backstage/backstage/blob/master/plugins/auth-backend-module-oidc-provider/src/authenticator.ts).

## 2. Files, paths and identity contracts

Known VPS paths and services are used literally. `/PATH/TO/CHECKOUT` is the
only source-checkout placeholder: replace it with your actual checkout. There
is no requirement for `POC_TOOLS_DIR` or a shell function library.

| Item | Path/name |
| --- | --- |
| Existing wrappers | `/usr/local/sbin/acme-compose`, `/usr/local/sbin/identity-compose`, `/usr/local/sbin/kiwi-compose` |
| Services | `backstage`, `keycloak`, `ldap-relay`, Kiwi `web` |
| Existing installed pilot helper | `/srv/acme-identity/configure-keycloak-pilot.py` |
| Shared approved scope | `/etc/poc/ldap-directory.json` |
| New installed companions | `/srv/acme-identity/directory-sync/` |
| New Backstage host config | `/etc/poc/app-config.directory.yaml` |
| Its container destination | `/etc/backstage/app-config.directory.yaml` |
| New Compose layers | `/etc/poc/compose.directory-backstage.yaml`, `/etc/poc/compose.directory-kiwi.yaml` |
| Kiwi job state | `/var/lib/kiwi-directory-sync/` |

Host paths and container paths differ. Preserve the serving release's mounts
from `/srv/poc/releases/<release_id>/public` to `/published` and its VPS config
to `/etc/backstage/app-config.vps.yaml`. Keep the working OIDC environment/mount
layer from the pilot; the directory layer is added **last**.

Identity contracts to verify before widening:

- `uid` is unique, case-insensitively, across the entire people scope. It is an
  administrator-controlled login identifier, not editable by ordinary users.
  Do not recycle a departed person's UID for another person without a reviewed
  identity/history migration. UID rename is not automatic account linking.
- Each person/group has a readable, unique `entryUUID`. Actual user DNs stay
  CN-based; no `uid=...` bind-DN template is introduced.
- Backstage keeps `user:corporate/<lowercase-uid>`. Directory groups use
  `group:directory/<lowercase-entryUUID>`; `cn` is their display name. UUID names
  avoid collisions/spaces and remain stable when a group is renamed.
- Kiwi usernames retain their directory spelling. Review case variants and any
  existing local row with the same UID before bulk update. Keep its primary key
  when correcting an approved existing profile; do not delete/recreate it.
- Realm `backstage` contains workforce LDAP identities. Keep control-plane
  administrator accounts in `master`. Local workforce accounts with colliding
  UIDs must be reviewed; never silently merge them into LDAP people.

## 3. Install companions and define one approved scope

Transfer the repository changes through your normal route.

For a source-only transfer archive, run this in the local checkout first:

```bash
python3 scripts/bundle_ldap_resume.py /tmp/ldap-full-directory-sync.tar.gz
```

Transfer and extract it into the checkout on the VPS; it includes reviewed
guides/examples/tests, without runtime credentials or directory reports.
Then on the VPS:

```bash
cd /PATH/TO/CHECKOUT
sudo install -d -m 0755 /srv/acme-identity/directory-sync
sudo install -m 0644 docs/deployment/examples/ldap-directory/*.py /srv/acme-identity/directory-sync/
sudo install -m 0755 docs/deployment/examples/ldap-directory/sync-kiwi-directory.sh /usr/local/sbin/sync-kiwi-directory
sudo test -e /etc/poc/ldap-directory.json || sudo install -m 0600 docs/deployment/examples/ldap-directory/directory.example.json /etc/poc/ldap-directory.json
sudo nano /etc/poc/ldap-directory.json
```

Edit the file **before running helpers**:

- Enter the existing LDAP **provider/component ID** from the successful pilot,
  the ID matching the user's `federationLink`. Keep its name/ID; this is not the
  user ID and no replacement provider is created.
- `user_base` defaults to `dc=ntp,dc=local`, covering people in `ou=users` and
  other OUs under that root. `group_base` uses the same common root by default.
  The current Kiwi backend has one search base; unrelated naming contexts need
  a deliberate lookup change before using this recipe.
- Replace only the pilot-specific UID restriction with the approved broad
  `user_filter`. `(&(objectClass=inetOrgPerson)(uid=*))` means all such people;
  use it only if that is the approved population. Preserve real OpenLDAP lock,
  eligibility or workforce restrictions. AD `userAccountControl` rules and
  unconfirmed `memberOf` attributes are not valid substitutes.
- The group filter accepts `groupOfNames`, `groupOfUniqueNames` and `posixGroup`.
  Mixed directories are supported: the adapter combines `member`, `uniqueMember`
  and `memberUid`. Optional uniqueMember bit-string suffixes are stripped.
- Enter at least the approved pilot admin UID in `backstage_admin_uids`. Add
  `backstage_admin_group_uuids` only after identifying the intended real groups.
  An LDAP root bind DN alone grants no application privilege.
- Keep or choose a new, unique `backstage_image` tag. The example tag is
  `local/backstage-directory:full-ldap-20261214`; use the same tag when building.
- Set count limits based on the audit below. Defaults are initial review guards,
  not a capacity guarantee. `minimum_groups=0` is valid only after confirming
  this scope has no groups. A later drop over 20% stops the Kiwi job for review.

This file contains policy/identifiers, not passwords. The renderer derives the
Backstage and Kiwi scopes from it; the Keycloak updater reads the same file.
Do not independently broaden one application's filter and leave the others at
`(uid=pilot)`.

## 4. Audit the whole directory before changing application admission

Check anonymous enumeration through the already-verified relay, including
RootDSE access used by the Backstage provider:

```bash
ldapsearch -LLL -x -H ldap://127.0.0.1:11389 -s base -b '' namingContexts
sudo install -d -m 0700 /var/lib/kiwi-directory-sync
sudo bash -c 'umask 077; /usr/local/sbin/sync-kiwi-directory --audit > /var/lib/kiwi-directory-sync/audit.initial.json'
sudo python3 -m json.tool /var/lib/kiwi-directory-sync/audit.initial.json
```

The audit reads through Kiwi's existing working LDAP connection. It requires
RFC 2696 paging, rejects size-limit/search failures, duplicate UIDs/UUIDs,
missing IDs, out-of-range counts and cyclic nested groups. It changes no DB
rows. Its report includes people, group UUID/CN mappings, memberships and a
count of references outside the approved scope. Review those references: they
can be excluded service accounts or groups outside the selected base; they do
not become app members automatically.

Keep this personal directory report private and out of Git. If enumeration fails or counts differ
from the directory's expected population, fix ACL/base/filter/paging before
proceeding. A successful single-user bind did not establish whole-directory read
access. Do not use the root bind password as a workaround. Adding a service
reader to the current Kiwi formatter is not a configuration-only change: that
formatter intentionally rejects reader credentials to avoid recursion.

Check existing Kiwi rows that overlap directory UIDs. The auditor stops if a
matching row has a usable local password. Review ownership, then deliberately
set an unusable password for the correct existing LDAP profile if appropriate;
preserve its PK, staff/superuser flags and inactive state. Do not adopt unrelated
local accounts merely because usernames match.

The auditor also rejects case-variant existing Kiwi usernames and unexpected
profile-field mappings or custom user-relations hooks. The supported mapping is
UID/givenName/sn/mail only. Review any custom hook before enabling bulk update;
it could otherwise alter roles despite the intended profile-only operation.
Missing and duplicate mail values are reported. Mail is not a Backstage identity
key in this recipe. Keycloak retains the pilot realm's duplicate-email policy:
if shared mail aliases cause import failures, correct the data or deliberately
allow duplicate emails in this dedicated realm **after** UID sign-in is active
and email-based login is disabled. Do not turn the email resolver back on with
non-unique addresses.

Once the reviewed counts are known, raise `minimum_users`/`minimum_groups` to
sensible floors for this deployment and rerun the audit. Empty or partial
snapshots must not become the new membership baseline. The guards detect
incomplete queries and suspicious count changes; they cannot prove an LDAP ACL
has exposed the entire intended population without an external expected count.

## 5. Add the Backstage modules, then build once

Use versions from the Backstage **1.56.0 release manifest**:
`@backstage/plugin-catalog-backend-module-ldap@0.12.10`,
`@backstage/plugin-auth-backend-module-oidc-provider@0.4.22`, and
`@backstage/backend-plugin-api@1.11.0`.
[Release manifest](https://versions.backstage.io/v1/releases/1.56.0/manifest.json).

From the checkout, copy the new modules:

```bash
cd /PATH/TO/CHECKOUT
mkdir -p backstage/packages/backend/src/modules
cp docs/deployment/examples/ldap-directory/ldapDirectoryTransforms.ts.example backstage/packages/backend/src/modules/ldapDirectoryTransforms.ts
cp docs/deployment/examples/ldap-directory/oidcUidProvider.ts.example backstage/packages/backend/src/modules/oidcUidProvider.ts
cp docs/deployment/examples/ldap/ldapAdminPolicy.ts.example backstage/packages/backend/src/modules/ldapAdminPolicy.ts
```

Edit `backstage/packages/backend/src/index.ts`:

```ts
// Keep the existing catalog and auth backend registrations.
backend.add(import('@backstage/plugin-catalog-backend-module-ldap'));
backend.add(import('./modules/ldapDirectoryTransforms'));
backend.add(import('./modules/oidcUidProvider'));
backend.add(import('./modules/ldapAdminPolicy'));
```

**Replace** the built-in OIDC provider registration with `oidcUidProvider`;
register provider ID `oidc` exactly once. Replace the allow-all permission module
with `ldapAdminPolicy`, or update that existing custom module with the supplied
version. Keep the permission backend. Frontend Company account needs no change.
Register only missing modules; do not duplicate an existing LDAP module or
permission policy registration when applying the snippet.

The adapter uses the native provider's reference resolver: DN memberships match
actual DNs, POSIX UID memberships use fully qualified User refs, and nested
DN groups produce parent/child relationships. Organizational groups occupy the
`directory` namespace, so a directory CN named `ldap-admins` cannot replace the
reserved `corporate` administration group. No LDAP `memberOf` overlay is assumed.
This example configures one LDAP catalog provider. If an existing provider already
owns those User refs, update its provider key rather than adding an overlapping
second provider. Transformer extensions apply to LDAP catalog providers in this
backend, so review any other configured directory before sharing this module.

The new OIDC module consumes Keycloak's verified user-info/ID-token response,
checks subject agreement and the directory-controlled `preferred_username`,
then requires the existing catalog User. It has no unknown-user fallback.
The rendered last config sets `signIn: null` to remove the old declarative email
resolver, which otherwise takes priority over a custom resolver. Existing user
refs remain stable; no email verification or local password is added.

Build in the existing Linux helper. If needed, create the helper image once:

```bash
cd /PATH/TO/CHECKOUT
sudo docker build -f deploy/vps/Dockerfile.build -t local/poc-build:node24 .
sudo /usr/local/sbin/acme-compose stop backstage
sudo /usr/local/sbin/identity-compose stop keycloak
sudo docker run --rm --init --memory=3g --memory-swap=5g --cpus=2 \
  --user "$(id -u):$(id -g)" --env HOME=/tmp \
  --env NODE_OPTIONS=--max-old-space-size=2048 \
  --mount "type=bind,src=$PWD,dst=/workspace" --workdir /workspace/backstage \
  local/poc-build:node24 bash -euc '
node .yarn/releases/yarn-4.13.0.cjs workspace backend add --exact @backstage/plugin-catalog-backend-module-ldap@0.12.10 @backstage/plugin-auth-backend-module-oidc-provider@0.4.22 @backstage/backend-plugin-api@1.11.0
node .yarn/releases/yarn-4.13.0.cjs install --immutable
node .yarn/releases/yarn-4.13.0.cjs tsc
node .yarn/releases/yarn-4.13.0.cjs build:backend
'
sudo docker build -f deploy/vps/Dockerfile.backstage -t local/backstage-directory:full-ldap-20261214 backstage
sudo /usr/local/sbin/identity-compose start keycloak
sudo /usr/local/sbin/acme-compose start backstage
```

Stop on a build failure and restart the old containers using the last two
commands. Before the later activation, these starts still use the working pilot
image/config. Keep Kiwi, PostgreSQL and the relay serving throughout. Inspect
available RAM/swap first; the swap allowance is not a command to create swap.
For a population or build exceeding this host's budget, use a same-architecture
Linux builder or increase capacity deliberately rather than unbounded retries.
Commit source and `yarn.lock` changes through your normal process; no credentials
or directory export belongs in that commit.

## 6. Prepare runtime layers and hand off catalog ownership

Render only the new host files, preserving the actual running command:

```bash
sudo python3 /srv/acme-identity/directory-sync/render_directory.py
sudo /usr/local/sbin/acme-compose -f /etc/poc/compose.directory-backstage.yaml config --quiet
sudo /usr/local/sbin/kiwi-compose -f /etc/poc/compose.directory-kiwi.yaml config --quiet
```

The Backstage layer adds the new image and final directory-config mount/flag.
It retains all existing OIDC secrets, auth config, release and published-data
mounts. The Kiwi layer changes only its user search base and required filter;
it keeps the proven transport, backend classes, templates and no-mail settings.

A catalog entity needs one authoritative source. Find any manually published
pilot `User` (for example in `pilot-user.yaml` or `corporate-users.yaml`) and
remove **only that User document** from both the maintained source file and the
active published file. Preserve any separately approved admin Group document
and every unrelated service/location. Find the serving published root with:

```bash
sudo docker inspect --format '{{range .Mounts}}{{if eq .Destination "/published"}}{{println .Source}}{{end}}{{end}}' \
  "$(sudo /usr/local/sbin/acme-compose ps -q backstage)"
```

Use the actual location annotation in the pilot User's catalog page to find its
source. Do not unregister the shared root Location or delete the whole file.
Keep a local copy of the small source file for reversing this handoff. Review
both source and release changes so a future release does not reintroduce the
manual User. User refs remain `user:corporate/<uid>`.

Save the current wrappers, then add each new layer to its existing invocation
before `"$@"`, preserving every prior flag:

```bash
sudo cp -p -n /usr/local/sbin/acme-compose /usr/local/sbin/acme-compose.before-directory
sudo cp -p -n /usr/local/sbin/kiwi-compose /usr/local/sbin/kiwi-compose.before-directory
sudo nano /usr/local/sbin/acme-compose
# Add: -f /etc/poc/compose.directory-backstage.yaml
sudo nano /usr/local/sbin/kiwi-compose
# Add: -f /etc/poc/compose.directory-kiwi.yaml
sudo /usr/local/sbin/acme-compose config --quiet && \
  sudo /usr/local/sbin/acme-compose up -d --no-deps --no-build --pull never backstage
```

The new native catalog task starts after 30 seconds and repeats every 15 minutes.
Confirm the imported Users and Groups in the catalog **before broadening SSO**.
If the pilot User has an ownership conflict, refresh its old source after the
User document was removed. Allow orphan processing to finish. If a retained
orphan needs removal, remove only that orphaned User in the catalog UI, then
let the LDAP provider ingest it. Do not remove the parent/shared Location.
Until the handoff completes, keep the tested pilot session/SSH recovery path.

Inspect backend logs and representative refs: the pilot, an ordinary person in
another OU, and each group schema present. New directory-group display names
come from CN; entity names are UUIDs. A failed LDAP read should be investigated,
not “fixed” by publishing an empty dataset. The native catalog task and Kiwi
job run independently; they are not a cross-application transaction.

## 7. Widen the existing Keycloak provider

Preview the change using the existing installed helper's **API client only**:

```bash
sudo python3 /srv/acme-identity/directory-sync/configure_keycloak_directory.py --optional-profile-fields
```

Confirm realm `backstage`, the original provider ID, private relay URL and broad
approved filter. Then apply:

```bash
sudo python3 /srv/acme-identity/directory-sync/configure_keycloak_directory.py --apply --optional-profile-fields
```

Use the current master-realm administrator. The updater merges the provider
config in place, enables paging and runs one full sync now. It enables the
hourly schedule only after that initial sync passes. If the initial sync fails,
periodic full sync remains disabled; inspect the failure or use the saved
component rollback. With `--optional-profile-fields`, it also makes email/firstName/lastName
optional in the workforce realm's User Profile and makes username/name/email
user-read-only, preserving other validators and fields. This prevents a person
without mail or givenName being trapped at a required profile-update form.
It saves the previous component and changed profile configuration root-only.
It does not replace the
provider, patch user flags, verify everyone’s email, alter the OIDC client or
rewrite client/session secrets. Changed-only synchronization is off initially;
configure it later only after confirming readable timestamp semantics.
[Keycloak LDAP synchronization](https://www.keycloak.org/docs/latest/server_admin/index.html#_ldap).

**Retire the old pilot helper's `configure` action from normal operations.** It
restores a one-UID filter and generates a single-user catalog file. Keep its
installed file for the API client imported by the new tool; do not rerun its
pilot configuration after this migration. No new unattended admin password or
Keycloak service-account secret is needed: Keycloak owns its periodic LDAP task.

## 8. Widen Kiwi and synchronize profiles/groups

Apply its prepared base/filter override only after validating the reviewed
scope and admission policy:

```bash
sudo /usr/local/sbin/kiwi-compose config --quiet && \
  sudo /usr/local/sbin/kiwi-compose up -d --no-deps --no-build --pull never --force-recreate web
sudo bash -c 'umask 077; /usr/local/sbin/sync-kiwi-directory --audit > /var/lib/kiwi-directory-sync/audit.before-apply.json'
sudo /usr/local/sbin/sync-kiwi-directory --apply
```

The job audits a complete paged snapshot first, then runs `ldap_sync_users`,
then reconciles groups atomically. The native command updates the configured
profile fields and gives new users unusable local passwords. Existing local
inactive/staff/superuser flags are preserved with this configuration; the group
helper never writes them. LDAP is still required at subsequent sign-in.
The final reconciliation explicitly clears removed optional name/email metadata;
a multi-valued mail attribute leaves the single email field empty. It never
clears password, active or privilege fields.
[Bulk-sync command](https://github.com/etianen/django-python3-ldap/blob/0.16.1/django_python3_ldap/management/commands/ldap_sync_users.py),
[Profile update implementation](https://github.com/etianen/django-python3-ldap/blob/0.16.1/django_python3_ldap/ldap.py).

The default callback does not synchronize groups, so the supplied companion
handles that separately. `member`, `uniqueMember` and `memberUid` can coexist.
Kiwi groups use `ldap:<entryUUID>`; use the audit's UUID/CN table to identify
them. The stable names retain group PKs and permission assignments through CN
renames. `ldap:` is reserved for this one integration; manual/project groups
outside that prefix are untouched. Imported groups start without permissions;
permissions deliberately attached later follow LDAP-managed membership.
Review any pre-existing `ldap:` groups and their permission assignments before
the first apply; do not claim that prefix for unrelated manual/project groups.

Django groups have no hierarchy. The default mirrors direct user membership.
Set `flatten_nested_kiwi_groups=true` only if effective nested membership is the
approved semantics; the job then expands child groups before assigning users.
Cycles stop the audit. Backstage preserves the organizational group hierarchy.

When a directory group disappears, its managed Kiwi memberships are cleared;
the group row and its permissions are retained. User rows are not deleted or
reactivated by the group job. Registry/history preservation is separate from
session revocation and permission review.

After a successful manual run, install scheduling:

```bash
cd /PATH/TO/CHECKOUT
sudo install -m 0644 docs/deployment/examples/ldap-directory/kiwi-directory-sync.service /etc/systemd/system/
sudo install -m 0644 docs/deployment/examples/ldap-directory/kiwi-directory-sync.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now kiwi-directory-sync.timer
sudo systemctl list-timers kiwi-directory-sync.timer
sudo journalctl -u kiwi-directory-sync.service --since today --no-pager
```

The root job uses existing wrappers/settings, not a directory password. It
serializes runs with `flock`, records success only after all stages pass, and
checks count drops against the last successful inventory. A failed audit must
not be bypassed by clearing state automatically. Review a genuine large
reorganization with NetOps; adjust count floors and the baseline deliberately
before accepting it. No backup timer is created or required.

## 9. Verify access, roles and removal

Before declaring full synchronization complete:

1. Sign in to both apps as a new ordinary LDAP person outside the pilot OU.
   Test one approved account without mail: Backstage now resolves by UID.
2. Confirm existing Kiwi PKs/history remain attached to the same usernames and
   Backstage refs remain `user:corporate/<uid>`. Compare LDAP/Keycloak/catalog/
   Kiwi counts with the agreed scope, not the count of every LDAP object.
3. Confirm each actual group format's members, a removed membership, and the
   chosen nested-group behavior. Use new sessions to avoid stale claims/caches.
4. An approved Backstage admin can perform a permissioned write; an ordinary
   user is denied the same write. If the backend still registers allow-all,
   this boundary is not installed. Custom APIs that skip permissions need their
   own controls. Kiwi staff/superuser remains limited to explicitly approved
   people; group synchronization does not promote anyone to those flags.
5. Check automatic runs in Keycloak task/log status, Backstage LDAP provider
   logs and `journalctl -u kiwi-directory-sync.service`. Check memory, OOM,
   restarts and job duration while both applications serve normal requests.

For directory administrators, choose personal UID refs or exact imported group
UUIDs in `ldap-directory.json`, render again and recreate only Backstage. The
updated policy supports both lists; it does not infer privilege from CN names.
For Kiwi administrator grants, use the separately reviewed LDAP-only promotion
procedure in [the Kiwi runbook](kiwitcms-ldap.md#5-addpromote-approved-ldap-people-to-kiwi-administrator).
Use actual installed script paths/placeholders there if the old POC variables
are not defined. Never bulk-promote all imported people.

**Offboarding is not a delete-and-reimport operation.** A full sync does not
promise immediate revocation of already issued app sessions/tokens. Remove the
person from the authoritative admission scope/disable them under the actual
OpenLDAP policy, revoke Keycloak sessions, and invalidate existing application
sessions/tokens under their configured lifetimes. Explicitly disable the Kiwi
profile and remove staff/superuser/permission grants where required; preserve
test history and user PKs. Remove corresponding explicit Backstage admin UID
refs and revoke old Backstage claims. A locally disabled Keycloak row alone is
not a substitute for a tested authoritative directory disable policy across
native sync/mappers. Do not automatically reactivate disabled profiles.

## 10. Stop or reverse the rollout

Stop the new Kiwi timer first:

```bash
sudo systemctl disable --now kiwi-directory-sync.timer
```

Restore the saved Keycloak component through the same authenticated client:

```bash
sudo python3 /srv/acme-identity/directory-sync/configure_keycloak_directory.py \
  --restore /etc/poc/ldap-directory-keycloak.before.json
```

Restore `/usr/local/sbin/acme-compose.before-directory` and
`/usr/local/sbin/kiwi-compose.before-directory` to their original wrapper paths,
validate, then recreate only Backstage and Kiwi. Restore any pilot User source
document deliberately if returning to the old email-based pilot resolver.
The old image remains selected by the old wrapper/base configuration; preserve
that image/tag until acceptance. Restore source and active published catalog
content together so future releases stay consistent.

This stops recurring imports; it does not erase imported profile rows or
reconstruct previous group memberships. Those changes need an explicit reviewed
reconciliation. It does not restore SQL, delete volumes, alter directory data,
replace secrets or require cloud backup infrastructure. Broader recovery and
production capacity planning remain separate post-PoC work.

## Local validation

The companions are examples for review and execution on the VPS. No production
LDAP credentials or directory writes are required for local validation. Tests
cover the three group formats, CN/UID differences, pagination/truncation,
identity claims, group/privilege preservation and additive config. Successful
local checks do not claim that this full-directory rollout is deployed.

With the existing Python test environment and Backstage dependencies installed:

```bash
python3 scripts/test_directory_sync.py
node scripts/test_directory_sync.cjs
node scripts/test_ldap_admin_policy.cjs
```

The Node directory test requires the pinned LDAP package `0.12.10` installed in
`backstage/node_modules`; alternatively set `DIRECTORY_LDAP_PACKAGE` to an
extracted copy of that exact package. It exercises the native parser, transformers
and relationship resolver with local fixtures, without contacting LDAP.
