# Company Backstage: deployment and operations

This is the single source of truth for the Backstage application and its VPS
deployment. It replaces the demo deployment, LDAP pilot, resume, repair and
full-directory Backstage guides. Backstage remains at **1.56.0**, as approved.

Read this on one screen and use **Bash over SSH** on the other. The repository
containing this guide and the VPS application repository are separate. **Do not
transfer this repository, download a bundle, synchronize folders or pull code to
follow this guide.** Every new/replaced application and deployment file is
included in full below, with its `nano` destination. Commands that install files
or build images operate only on files already created manually on the VPS.

The result is Catalog, API Docs, TechDocs, Search, organization views and user
settings, ready for actual GitLab repositories and Jira links. There are no demo
services, fictional catalog records, guest sign-in, allow-all policy, Scaffolder,
Kubernetes, MCP, notifications or fictional Jira adapter.

## Decisions and boundaries

| Item | Decision |
| --- | --- |
| Source checkout | `/home/debian/proj/backstage-poc` |
| Backstage application | Directly at the checkout root: `package.json`, `packages/app/`, `packages/backend/` |
| Deployment code within that checkout | `deploy/backstage/` |
| New Compose project | `backstage` |
| New services | `backstage`, `postgres`, `keycloak`, `ldap-relay` |
| Releases | `/srv/backstage/releases/0001`, then `0002`, etc. |
| Selected release | `/srv/backstage/current` |
| Operator wrapper | `/usr/local/sbin/backstage-compose` |
| **All editable deployment inputs and secrets** | **`/etc/backstage/secrets.env`** |
| Public trust material | `/etc/backstage/certs/` |
| New PostgreSQL volume | `backstage-postgres-data` |
| Published real documentation | `/srv/backstage/techdocs/` |
| Private migration/recovery records | `/srv/backstage/migration/` |
| Existing Backstage data | Fresh plugin databases and catalog; no demo data imported |
| Existing Keycloak | Preserve realm `backstage`, people, federation links, client IDs/secrets and existing master administrators |
| Kiwi | Keep its existing checkout alongside Backstage under `/home/debian/proj`; do not infer or change its directory name |
| Existing relay for Kiwi | Keep it running, including its networks, files and wrapper |
| Caddy | Keep the host service, root certificate, access restrictions and Kiwi routing |

The host already has working SSH, Docker/Compose, Caddy, DNS and HTTPS. This is
an application consolidation, not an OS reinstall. The new services reuse the
existing loopback upstream ports **7007** and **8180** after the old applications
stop. The new relay's diagnostic port is loopback-only **12389**; Kiwi retains
its existing relay and **11389** listener. Only Caddy handles public HTTP/HTTPS.
Check that 12389 and the new volume/project name are unused before starting.

## 1. Review the file manifest

The appendix contains the complete replacements. Keep the existing Backstage
1.56.0 scaffold files not listed for removal: `backstage.json`, `tsconfig.json`,
the pinned `.yarn/releases/yarn-4.13.0.cjs`, required Yarn patches, normal
frontend entry point, generic Backstage logos/navigation helpers and public
icons. Regenerate `yarn.lock` on the VPS after changing the manifests; do not
paste a lockfile from another repository. Preserve your Git history.

Create the prescribed directories, then edit the appendix files one by one:

```bash
cd /home/debian/proj/backstage-poc
mkdir -p deploy/backstage packages/backend/src/modules packages/app/src/modules/nav .yarn/patches
sudo apt-get update
sudo apt-get install -y python3 ldap-utils curl openssl
sudo docker compose version
sudo /usr/local/sbin/acme-compose ps
sudo /usr/local/sbin/identity-compose ps
sudo /usr/local/sbin/kiwi-compose ps
sudo ss -ltn '( sport = :12389 )'
sudo docker volume ls --filter name=backstage-postgres-data
```

The last two commands must show no existing listener/volume with the selected
name. If either exists, inspect it; do not delete or initialize over it. The old
wrappers are used only to identify the current deployment and capture the
identity database. The new runtime never imports an old helper.

After replacing the appendix files, remove obsolete application source before
installing dependencies. Otherwise `tsc` still checks the old Home/demo modules
and can fail on dependencies removed from the new package manifests:

```bash
git rm -r --ignore-unmatch -- packages/app/src/modules/demo \
  packages/app/src/modules/delivery packages/app/src/modules/home \
  packages/app/src/modules/corporateSignIn.tsx \
  packages/backend/src/modules/ldapAdminPolicy.ts \
  packages/app/public/activation-architecture.svg
```

If one of those files has uncommitted edits, review them before removal; do not
force-delete unknown work. These are source files in the checkout, not mounted
legacy runtime configs. Keep the old Compose files, wrappers and release mounts
through preparation and migration: those are needed to identify/recover the
running containers. Their removal is in section 8. Editing application source
does not replace the running container image.

## 2. Capture identity and centralize all editable inputs

After creating the appendix files, install the new wrapper from the VPS file:

```bash
sudo install -m 0755 /home/debian/proj/backstage-poc/deploy/backstage/backstage-compose /usr/local/sbin/backstage-compose &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/prepare.py &&
sudo nano /etc/backstage/secrets.env
```

Preparation reads the **running containers**, not a guessed config path. It
captures the old Backstage/PostgreSQL/Keycloak container IDs, existing public
origin, client/session secrets, exact Keycloak image, LDAP upstream and the
working public peer pin. It copies the already-established Caddy root and LDAP
pin locally on the VPS. It generates new database-role passwords, without
printing them. It neither stops a service nor changes a database.

**Edit only `/etc/backstage/secrets.env`** for deployment-specific values. Fill
the generated `REPLACE_` fields: GitLab HTTPS origin/read token, Jira HTTPS origin
and initial personal administrator UID. Any missing existing OIDC value is also
marked there. Check the preserved Backstage HTTPS origin and LDAP host/port.
The helper refuses to overwrite existing preparation, preventing accidental
secret regeneration during a retry.

`ADMIN_UIDS` is a space-separated list of approved personal UIDs;
`ADMIN_GROUP_UUIDS` is an optional space-separated list of exact LDAP group
entryUUIDs. Keep single quotes around each dotenv value, including spaces and
LDAP expressions. The supported values are single-line and contain no literal
single quote. No shell sourcing or exported global configuration is required.

The initial people scope is `dc=ntp,dc=local` with
`(&(objectClass=inetOrgPerson)(uid=*))`. Review it against NetOps' actual admission
and disabled-account policy before widening. Preserve applicable lock/workforce
clauses; no AD/Samba-specific attribute is assumed. Actual DNs remain CN-based;
login is by unique `uid`, with readable `entryUUID` for each person/group.
People outside `ou=users` are covered by the common base. Anonymous enumeration
must be authorized; a root bind DN without a personal UID is not a login.

The generated values remain outside Git. Existing Keycloak client credentials
are preserved, not replaced. `KEYCLOAK_IMAGE` selects the currently installed
version; the release tool rejects a different image ID during this migration.
This procedure does not upgrade Keycloak or require a new bootstrap account.

Validate the edited settings and audit the approved directory scope through
Kiwi's **existing** 11389 relay before starting the maintenance window:

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/prepare.py --check &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/audit_directory.py --legacy
```

Compare the counts with NetOps and confirm the selected administrators are
eligible. Correct errors before continuing. Preparation also rejects an occupied
new Compose project/volume and checks the existing upstream ports and shared
Keycloak/PostgreSQL network; a mismatch needs review, not guessed values.

## 3. Preserve Keycloak and build release 0001

The following starts the maintenance window. It stops the captured demo
application containers and Keycloak, while keeping old PostgreSQL, Kiwi, Caddy
and the existing LDAP relay running. It dumps **only Keycloak**, validates the
dump's archive structure and keeps it root-only on the VPS.

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/database.py dump
```

Do not restart the old Keycloak after taking this snapshot if proceeding with
cutover; that would create identity changes missing from the restore. A failed
dump leaves the old database intact. Recovery before accepting the new system
is covered below.

Build in Linux with the checked-in Node/Yarn versions. The first installation
updates the VPS lockfile to match the new dependency manifests; subsequent
installs must pass `--immutable`. The explicit build config also prevents an
old ignored `app-config.local.yaml` from affecting the frontend bundle.
The helper obtains the pinned Yarn tool from
its official npm package and writes that tool into the VPS checkout. Application
source is still entered manually; no file comes from this authoring repository:

```bash
cd /home/debian/proj/backstage-poc &&
sudo docker build -f deploy/backstage/Dockerfile.build -t local/backstage-build:node24 deploy/backstage &&
sudo docker run --rm --init --memory=2g --memory-swap=3g --cpus=2 \
  --user "$(id -u):$(id -g)" --env HOME=/tmp \
  --env NODE_OPTIONS=--max-old-space-size=1536 \
  --mount "type=bind,src=$PWD,dst=/workspace" --workdir /workspace \
  local/backstage-build:node24 bash -euc '
mkdir -p .yarn/releases
install -m 0644 /opt/backstage-yarn/node_modules/@yarnpkg/cli-dist/bin/yarn.js .yarn/releases/yarn-4.13.0.cjs
node .yarn/releases/yarn-4.13.0.cjs install
node .yarn/releases/yarn-4.13.0.cjs install --immutable
node .yarn/releases/yarn-4.13.0.cjs tsc
node .yarn/releases/yarn-4.13.0.cjs build:backend --config /workspace/app-config.yaml
' &&
sudo docker build -f deploy/backstage/Dockerfile -t local/backstage:0001 . &&
sudo docker build -f deploy/backstage/Dockerfile.ldap-relay -t local/backstage-ldap-relay:debian13 deploy/backstage &&
sudo docker pull postgres:17-trixie &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/release.py stage 0001
```

The chained block stops before staging if any build step fails. Correct the
failure before retrying; it must not fall through to an older image tag. The
compiler container is bounded; the Docker daemon's
image builds have their own resource usage. Inspect `free -h`, `df -h` and
`sudo docker stats --no-stream` throughout; the swap setting does not create
swap. The approximately 4 GB shared VPS needs measured acceptance with Kiwi
running. The configured budgets are starting limits, not a capacity guarantee. Each
Backstage plugin pool is limited to five connections through
`backend.database.knexConfig.pool`; this is not a connection-string option.
[Database pool configuration](https://backstage.io/docs/backend-system/core-services/database/).

Staging creates `/srv/backstage/releases/0001/` with the runtime config, Compose
file, database initialization script, relay config and an integrity manifest.
Each service is pinned to its **actual local image ID**. Passwords/tokens remain
references to the central settings file, outside the release directory.
Staging neither selects the release nor recreates a container.

## 4. Activate, restore the preserved identity database and audit LDAP

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/release.py activate 0001 &&
sudo /usr/local/sbin/backstage-compose up -d --no-build --pull never postgres ldap-relay &&
sudo /usr/local/sbin/backstage-compose ps
```

Wait for the new PostgreSQL service to be healthy. Its TCP healthcheck waits for
the final server after initialization. The new volume creates separate
`backstage` and `keycloak` roles. Only `backstage` has `CREATEDB`, for its plugin
databases; neither application is the PostgreSQL superuser.

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/database.py restore &&
ldapsearch -LLL -x -H ldap://127.0.0.1:12389 -s base -b '' namingContexts &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/audit_directory.py
```

Restore uses a single transaction, preserves Keycloak's internal IDs, assigns
objects to the new `keycloak` database role and refuses a nonempty destination.
It does not restore old Backstage plugin databases. If it fails, investigate;
do not start Keycloak against a partial or guessed database.

The audit uses critical paged searches, checks unique UID/entryUUID values and
confirms selected admins are inside the eligible scope. Compare its counts with
NetOps' expected counts. An LDAP ACL can expose a complete-looking subset; a
successful search alone cannot establish the intended population. Missing or
ambiguous UIDs must be resolved, never linked by display name or guessed DN.

The relay uses the **already verified LDAP leaf certificate** with
`verifyPeer=yes`, retaining the established workaround for the legacy chain.
It does not use a downloaded unverified certificate as a new trust anchor.
The Caddy HTTPS root is separate from that LDAP pin. There is no global TLS
verification disable or `NODE_TLS_REJECT_UNAUTHORIZED=0`.
[stunnel peer pinning](https://www.stunnel.org/?page=faq),
[Keycloak hostname/backchannel behavior](https://www.keycloak.org/server/hostname).

## 5. Start Keycloak and widen the preserved workforce provider

```bash
sudo /usr/local/sbin/backstage-compose up -d --no-build --pull never keycloak &&
sudo /usr/local/sbin/backstage-compose logs --tail=80 keycloak &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/keycloak.py
```

The helper waits up to three minutes for the restored realm before prompting.
Then authenticate using the **existing master-realm
administrator**, not the LDAP root bind identity. Preview checks the existing
realm/provider/client and exact redirect URL; it does not create replacements.
Once the scope and directory audit are approved:

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/keycloak.py --apply
```

The updater preserves provider ID, federation links, mappers and client secrets,
switches its private relay URL to this stack, widens the approved search scope
and runs a full sync. Hourly full synchronization is enabled only after the
initial result succeeds. A failed or ignored/skipped sync leaves the periodic
task disabled; the helper verifies that the final hourly schedule was retained.
Changed-only synchronization remains disabled until timestamp semantics are
deliberately configured. A root-only pre-change settings record is retained.

LDAP profile fields are user-read-only; email/first name/last name become
optional. Personal `uid` remains the identity key. No SMTP, email activation,
bulk email verification, password reset or local workforce registration is
introduced. Existing duplicate-email policy and other profile validators remain;
investigate shared aliases if Keycloak rejects imports rather than invent mail
addresses. Do not run old pilot configuration actions after this cutover.

## 6. Start Backstage and verify the complete path

```bash
sudo /usr/local/sbin/backstage-compose up -d --no-build --pull never backstage &&
sudo /usr/local/sbin/backstage-compose logs --tail=100 backstage &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/verify.py &&
sudo /usr/local/sbin/kiwi-compose ps &&
sudo ss -ltnp
```

The first LDAP catalog task starts after 30 seconds, then runs every 15 minutes.
Wait for representative people and groups before sign-in acceptance. The UID
resolver requires a real `user:corporate/<lowercase-uid>` catalog entity; it
does not create identities for unknown users or match by email. Groups are
`group:directory/<entryUUID>` with CN as display name. `member`, `uniqueMember`
and `memberUid` are combined, including nested DN group relationships.

Catalog rules permit User/Group entities only from this LDAP provider. A real
repository cannot publish a forged administrator Group. GitLab source can
publish Component/API/System/Resource/Domain/Location records under the normal
catalog rules. Scoped GitLab credentials and trusted catalog source ownership
remain essential; Backstage's reader token can expose the repositories it reads
to the portal's readership, independently of each employee's GitLab permissions.

The verification command checks selected image IDs, config mount/command,
strict HTTPS through Caddy and private OIDC discovery. Browser-facing issuer and
authorization URLs stay HTTPS. The check waits for transient startup/502 errors
for up to two minutes per HTTPS route, while TLS trust failures and access-denied
responses fail immediately. Token/user-info/JWKS requests use the private
Keycloak service URL. Caddy continues sending `/sso` unchanged to
`127.0.0.1:8180` and Backstage to `127.0.0.1:7007`. Its Kiwi block, certificate
store and access restrictions stay intact. If your current routes differ,
review `/etc/caddy/Caddyfile`, validate with `sudo caddy validate --config
/etc/caddy/Caddyfile --adapter caddyfile`, then reload Caddy only after resolving
the difference. Do not replace the whole shared Caddyfile.

Verify in the browser before cleanup:

- An ordinary LDAP person can use Company account sign-in and sees their correct
  corporate User ref. Test someone outside the former pilot OU and someone
  without mail if present in the approved scope.
- A selected administrator can register an approved test Location; an ordinary
  user is denied that same permissioned write. Remove the test Location after
  checking. Plugins/APIs without permission checks need their own controls.
- The catalog contains intended LDAP organization data, without fictional
  services, templates, guest accounts or demo Jira data.
- The retained Keycloak master administrator still works, workforce accounts
  keep their federation links, and LDAP bind/auth failures are rejected.
- Kiwi's existing personal LDAP login, admin login and pages still work. Its
  original relay remains running and its container has not been recreated.
- Check memory, restarts/OOM, scheduled sync duration and logs under ordinary
  load. The limits for PostgreSQL/Keycloak/Backstage are 384 MB/768 MB/1 GB;
  increase host capacity deliberately if the measured workload needs more.

## 7. Add actual repositories, TechDocs and Jira links

Use a GitLab reader identity limited to the intended repositories, with the
tested API/repository-read scopes required by your GitLab version. Store its
token only in the central settings file. In Backstage's Catalog Import page,
register a real repository's `catalog-info.yaml`; use actual ownership refs
from the imported LDAP organization. New repositories are normal catalog data,
not deployment placeholders to add to this guide.

Self-managed GitLab HTTPS uses strict certificate validation. The existing
Caddy root is mounted for its established use; it does not automatically trust
an unrelated GitLab CA. If GitLab has a different private issuer, obtain and
approve its public CA material and add it to the trusted certificate bundle
deliberately. Do not disable Node TLS verification.
[GitLab integration](https://backstage.io/docs/integrations/gitlab/locations/).

TechDocs is external: repository CI builds approved documentation, and a
protected publication process places the resulting entity-specific output under
`/srv/backstage/techdocs/`. The backend mounts that path read-only. No fictional
sites are copied. Until a real entity's artifact is published, its TechDocs page
will not have content; deployment does not manufacture documentation. Publication
and source-reader permissions must match the intended portal audience. Configure
the actual CI publisher as a separate, reviewed integration before promising
automated documentation updates.

Jira initially uses real project/issue links in catalog entities' `metadata.links`.
Use the Jira origin recorded in the central settings file and the actual
project/issue URL from Jira. The normal entity About card renders those links;
no Jira credentials, fake issues, proxy or extra container is needed. Embedded
Jira data is a later integration requiring the actual deployment/version and
issue-security checks.

## Administrator access

The production policy grants permissioned writes only to `ADMIN_UIDS` and
`ADMIN_GROUP_UUIDS` from the central settings file. It has no automatic legacy
admin-group fallback. An LDAP bind administrator is not automatically a portal
administrator, and a Backstage grant does not grant Keycloak control-plane access.
These are portal-wide administrator grants; domain-scoped administration is not
implemented by this initial policy. In Keycloak, verify a permanent master-realm
administrator in a separate session before retiring any unused bootstrap account.
Keep those control-plane grants separate from the workforce realm.

To grant or revoke a personal UID/group, edit the central file, audit that the
selected identities are eligible, then create a config-only release using the
existing application image. For example, while 0001 is active:

For a grant, first confirm the person can sign in normally and their catalog
User exists. Review actual group membership before selecting a group UUID.
The imported Group entity name is its entryUUID; use its Members/Relations views
to review the actual people and nested groups before adding that UUID to the
central administrator list. Its display CN alone is not an authorization key.

```bash
sudo nano /etc/backstage/secrets.env &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/audit_directory.py &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/release.py stage 0002 --image current &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/release.py activate 0002 &&
sudo /usr/local/sbin/backstage-compose up -d --no-deps --no-build --pull never --force-recreate backstage &&
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/verify.py
```

Use the next unused four-digit release number each time. Sign out/in and test
both administrator and ordinary-user behavior. Revoking a grant requires
reviewing other approved group paths and old token/session claims. For departure
or compromise, apply the directory's authoritative disable/admission policy and
revoke Keycloak/application sessions/tokens under their configured lifetimes;
periodic synchronization alone does not promise immediate revocation. Do not
delete/recycle a departed person's UID to link a different person to their history.

## 8. Retire the captured demo deployment

Only after browser acceptance:

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/cleanup.py
```

Review the **actual captured names/IDs**. The report excludes Kiwi, Caddy,
the old relay and all volumes. Then explicitly remove captured retired
application containers and any of their images that Docker considers unused:

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/cleanup.py --apply
```

To also retire the old PostgreSQL container, first inspect its remaining users
and dependencies. The following option rejects unexpected databases, requires
the successful Keycloak restore record and retains the database volume:

```bash
sudo python3 /home/debian/proj/backstage-poc/deploy/backstage/cleanup.py --apply --old-postgres --old-release-folders
```

Only captured release folders under `/srv/poc/releases/` are eligible; a folder
still mounted by any remaining container is rejected. Other old folder layouts
are reported in the migration inventory and need a separate exact-path review.
There is no `docker system prune`, volume purge or guessed directory deletion.
Retained database volumes and migration records are recovery material, not active
application state. Dispose of them only after the retention/recovery decision.

Keep the old identity wrapper/config/pin files needed by Kiwi's relay until
Kiwi's own consolidation. Disable any existing automation that would restart
the retired demo stack or backup script, after reviewing its actual service
definition; do not guess timer names. Do not run old stack-wide `up` commands.

### Retire obsolete source files

Now remove the following **tracked demo/obsolete files**, after reviewing the
path list against this checkout. Preparation/migration no longer depend on these
Compose definitions. This names known demo content, not real repositories
that you might register later:

```bash
git rm -r --ignore-unmatch -- services frontend integrations catalog compose.yaml requirements.txt deploy/vps \
  examples catalog-info.yaml \
  app-config.production.yaml app-config.scm.example.yaml \
  packages/backend/Dockerfile
```

If Git refuses because a demo file has local edits, review those edits before
removing it; do not add `--force` indiscriminately. Retire old demo launch/setup/
verification scripts and old Backstage deployment guides if present in the VPS
repository. Retain Kiwi source, its operator files and the working relay. Files
under this guide-authoring repository's `docs/deployment/examples/` remain only
for Kiwi's separate transition; none are dependencies of this deployment.

Ignored/untracked generated demo folders can remain after `git rm`. Preview them
with `git clean -nd -- services frontend integrations catalog examples`.
Remove only reviewed disposable demo output, never unknown files or sibling
checkouts. There is no host-wide prune or wildcard deletion in this procedure.


## 9. Subsequent releases and recovery

For a source change, edit on the VPS, install/test/build with the same Linux
helper, then build `local/backstage:0003` (or the next unused number). Stage,
verify and activate that same number. Recreate the application with `backstage-compose up -d --no-deps --no-build
--pull never backstage`; the wrapper reads the physical selected release directory,
not the checkout's current Compose file or an exported shell variable.

Follow-up releases inherit the active PostgreSQL, Keycloak and relay image
IDs, rather than resolving their tags again. A config-only release uses
`--image current` for Backstage too. Unchanged PostgreSQL/relay bind sources are
retained, so advancing the release directory does not restart those services.
The migration inventory is needed for the first cutover and its recovery/cleanup,
but not for ordinary releases afterwards. Infrastructure image upgrades are a
separate reviewed change.

Changing a relay config or another infrastructure setting needs deployment of
the affected service as well; recreating Backstage alone does not apply it.
Verification checks every declared host bind against the running containers and
the snapshotted config, so an unapplied service change fails the check. Keep
accepted production release folders while any service still mounts their files.

The release manifest pins images and checks file hashes. Editing a staged file
causes verification failure; stage a new release instead. Record the selected
number and exact images. A Git commit can be recorded as optional source
metadata, but is not a release naming prerequisite. Secret rotations remain in
the central file; database-role password rotation also needs the matching SQL
role update, not just an environment edit.
The database initialization script runs only for a new volume; editing it does
not migrate roles or schema in an existing database.

For a compatible application/config rollback, verify and activate the previously
accepted number, then recreate Backstage. Keep current database volumes. Image
rollback does not undo database migrations: review compatibility before rolling
back a release that changed schema. The pre-cutover Keycloak dump is a migration
snapshot, not an ongoing backup of later identity changes.

Before accepting the new system, if cutover fails, stop only the new project and
restart the captured old applications using their saved IDs:

```bash
sudo /usr/local/sbin/backstage-compose stop
sudo python3 -c 'import json, subprocess; from pathlib import Path; old=json.loads(Path("/srv/backstage/migration/legacy.json").read_text()); subprocess.run(["docker", "start", old["postgres"]["id"], old["keycloak"]["id"], old["backstage"]["id"]], check=True)'
```

Do not use this old-database recovery after new Keycloak identity changes have
been accepted; it would return to stale state. Caddy routing is unchanged, and
the old PostgreSQL volume remains available until separately retired. If no
release has been activated yet, omit the first command.

This deployment does not require AWS or install an off-host backup provider.
Before an actual production operating handoff, assign backup/restore ownership,
retention, a tested destination and recovery objectives for both plugin databases
and Keycloak. The local migration dump alone is not disaster recovery. Keep that
decision separate from building/deploying the app rather than inventing an AWS
account or silently scheduling a backup job.

## 10. What to push after manual changes

Commit the curated `packages/` application source and root app configuration, dependency manifests and
regenerated `yarn.lock`, required Yarn release/patches, `.gitignore` rules and
`deploy/backstage/` code. Include the reviewed tracked removals of demo code and
obsolete deployment code. The exact VPS replacement paths are the appendix headings below; their
authoring references live under `backstage/` here, while their VPS paths are
at the checkout root. No directory synchronization is implied. Unchanged scaffold files remain
versioned. Tests in this authoring
repository validate that set and can be added to the VPS repository manually
if wanted, but are not a runtime dependency.

Keep `/etc/backstage`, installed certificates, tokens/passwords, `/srv/backstage`,
database files, build output, `node_modules`, caches and migration exports out
of Git. Ignore rules do not untrack an already committed secret: inspect the
staged filenames/content and handle any exposed credential deliberately.

Stage only the reviewed file manifest and tracked deletions, then inspect
`git diff --cached --stat`, `git diff --cached --check` and `git status --short`
before your one commit/push. There is no `git add .` or automatic push command.
This guide's local repository is a separate review/push decision from the VPS
application repository.

## Complete files for manual editing

For each destination below, open the shown `nano` command and **replace the
entire file** with the following block. These are complete files, not patches.
JSON blocks saved as `.yaml` are valid YAML and are used deliberately so the
deployment tools can parse them with Python's standard library. Do not edit
deployment values in these source files: preparation/central settings are the
one place for those values.

<!-- Embedded files follow. -->

### `.gitignore`

```bash
nano /home/debian/proj/backstage-poc/.gitignore
```

<!-- source:backstage/.gitignore -->
```text
# macOS
.DS_Store

# Logs
logs
*.log
npm-debug.log*
yarn-debug.log*
yarn-error.log*

# Coverage directory generated when running tests with coverage
coverage

# Dependencies
node_modules/

# Yarn files
.pnp.*
.yarn/*
!.yarn/patches
!.yarn/plugins
!.yarn/releases
!.yarn/sdks
!.yarn/versions

# Node version directives
.nvmrc

# dotenv environment variables file
.env
.env.test
.env.*
*.env
*.pem
*.key
*.crt
*.p12
*.pfx
*.dump
__pycache__/
.venv/
.pytest_cache/

# Build output
dist
dist-types

# Temporary change files created by Vim
*.swp

# MkDocs build output
site

# Local configuration files
*.local.yaml

# Sensitive credentials
*-credentials.yaml

# vscode database functionality support files
*.session.sql

# E2E test reports
e2e-test-report/

# Cache
.cache/

# Generated TechDocs publication cache; sources live in domain repositories.
.techdocs/
```

### `.dockerignore`

```bash
nano /home/debian/proj/backstage-poc/.dockerignore
```

<!-- source:backstage/.dockerignore -->
```text
.git
.yarn/cache
.yarn/install-state.gz
node_modules
packages/*/src
packages/*/node_modules
plugins
*.local.yaml
```

### `.yarnrc.yml`

```bash
nano /home/debian/proj/backstage-poc/.yarnrc.yml
```

<!-- source:backstage/.yarnrc.yml -->
```text
nodeLinker: node-modules
npmMinimalAgeGate: 3d
npmPreapprovedPackages:
  - '@backstage/*'

yarnPath: .yarn/releases/yarn-4.13.0.cjs
```

### `package.json`

```bash
nano /home/debian/proj/backstage-poc/package.json
```

<!-- source:backstage/package.json -->
```json
{
  "name": "root",
  "version": "1.0.0",
  "private": true,
  "engines": {
    "node": "22 || 24"
  },
  "scripts": {
    "start": "backstage-cli repo start",
    "build:backend": "yarn workspace backend build",
    "build:all": "backstage-cli repo build --all",
    "tsc": "tsc",
    "tsc:full": "tsc --skipLibCheck false --incremental false",
    "clean": "backstage-cli repo clean",
    "test": "backstage-cli repo test",
    "test:all": "backstage-cli repo test --coverage",
    "test:e2e": "playwright test",
    "fix": "backstage-cli repo fix",
    "lint": "backstage-cli repo lint --since origin/master",
    "lint:all": "backstage-cli repo lint",
    "prettier:check": "prettier --check .",
    "new": "backstage-cli new"
  },
  "backstage": {
    "cli": {
      "new": {
        "globals": {
          "license": "UNLICENSED"
        }
      }
    }
  },
  "workspaces": [
    "packages/*",
    "plugins/*"
  ],
  "devDependencies": {
    "@backstage/cli": "^0.36.7",
    "@backstage/cli-defaults": "^0.1.7",
    "@backstage/e2e-test-utils": "^0.1.2",
    "@jest/environment-jsdom-abstract": "^30.5.0",
    "@playwright/test": "^1.32.3",
    "@types/jest": "^30.0.0",
    "jest": "^30.5.0",
    "jsdom": "^27.1.0",
    "node-gyp": "^10.0.0",
    "prettier": "^2.3.2",
    "typescript": "~5.8.0"
  },
  "resolutions": {
    "@yarnpkg/core": "4.9.1",
    "@types/react": "^18",
    "@types/react-dom": "^18",
    "@backstage/plugin-techdocs-react@npm:^1.4.0": "patch:@backstage/plugin-techdocs-react@npm%3A1.4.0#~/.yarn/patches/@backstage-plugin-techdocs-react-npm-1.4.0-98c34fb1d1.patch"
  },
  "prettier": "@backstage/cli/config/prettier",
  "lint-staged": {
    "*.{js,jsx,ts,tsx,mjs,cjs}": [
      "eslint --fix",
      "prettier --write"
    ],
    "*.{json,md}": [
      "prettier --write"
    ]
  },
  "packageManager": "yarn@4.13.0"
}
```

### `packages/app/package.json`

```bash
nano /home/debian/proj/backstage-poc/packages/app/package.json
```

<!-- source:backstage/packages/app/package.json -->
```json
{
  "name": "app",
  "version": "0.0.0",
  "private": true,
  "bundled": true,
  "backstage": {
    "role": "frontend"
  },
  "scripts": {
    "start": "backstage-cli package start",
    "build": "backstage-cli package build",
    "clean": "backstage-cli package clean",
    "test": "backstage-cli package test",
    "lint": "backstage-cli package lint"
  },
  "dependencies": {
    "@backstage/cli": "^0.36.7",
    "@backstage/core-app-api": "1.20.6",
    "@backstage/core-components": "^0.18.15",
    "@backstage/core-plugin-api": "^1.12.11",
    "@backstage/frontend-defaults": "^0.5.7",
    "@backstage/frontend-plugin-api": "^0.18.2",
    "@backstage/integration-react": "^1.2.23",
    "@backstage/plugin-api-docs": "^0.14.6",
    "@backstage/plugin-app-module-user-settings": "^0.1.3",
    "@backstage/plugin-app-react": "^0.2.8",
    "@backstage/plugin-auth": "^0.1.13",
    "@backstage/plugin-catalog": "^2.0.10",
    "@backstage/plugin-catalog-graph": "^0.6.9",
    "@backstage/plugin-catalog-import": "^0.13.19",
    "@backstage/plugin-org": "^0.8.0",
    "@backstage/plugin-search": "^1.7.9",
    "@backstage/plugin-techdocs": "^1.19.0",
    "@backstage/plugin-techdocs-module-addons-contrib": "^1.1.41",
    "@backstage/plugin-user-settings": "^0.9.8",
    "@backstage/ui": "^0.19.0",
    "@material-ui/core": "^4.12.2",
    "@material-ui/icons": "^4.9.1",
    "react": "^18.0.2",
    "react-dom": "^18.0.2",
    "react-router": "^6.30.2",
    "react-router-dom": "^6.30.2"
  },
  "devDependencies": {
    "@backstage/frontend-test-utils": "^0.6.5",
    "@playwright/test": "^1.32.3",
    "@testing-library/dom": "^9.0.0",
    "@testing-library/jest-dom": "^6.0.0",
    "@testing-library/react": "^14.0.0",
    "@testing-library/user-event": "^14.0.0",
    "@types/react-dom": "*",
    "cross-env": "^7.0.0"
  },
  "browserslist": {
    "production": [
      ">0.2%",
      "not dead",
      "not op_mini all"
    ],
    "development": [
      "last 1 chrome version",
      "last 1 firefox version",
      "last 1 safari version"
    ]
  },
  "files": [
    "dist"
  ]
}
```

### `packages/backend/package.json`

```bash
nano /home/debian/proj/backstage-poc/packages/backend/package.json
```

<!-- source:backstage/packages/backend/package.json -->
```json
{
  "name": "backend",
  "version": "0.0.0",
  "main": "dist/index.cjs.js",
  "types": "src/index.ts",
  "private": true,
  "backstage": {
    "role": "backend"
  },
  "scripts": {
    "start": "backstage-cli package start",
    "build": "backstage-cli package build",
    "lint": "backstage-cli package lint",
    "test": "backstage-cli package test",
    "clean": "backstage-cli package clean"
  },
  "dependencies": {
    "@backstage/backend-defaults": "^0.18.1",
    "@backstage/backend-plugin-api": "1.11.0",
    "@backstage/config": "^1.3.10",
    "@backstage/errors": "1.3.2",
    "@backstage/plugin-app-backend": "^0.5.19",
    "@backstage/plugin-auth-backend": "^0.30.2",
    "@backstage/plugin-auth-backend-module-oidc-provider": "0.4.22",
    "@backstage/plugin-auth-node": "^0.7.7",
    "@backstage/plugin-catalog-backend": "^4.0.1",
    "@backstage/plugin-catalog-backend-module-ldap": "0.12.10",
    "@backstage/plugin-catalog-backend-module-logs": "^0.1.27",
    "@backstage/plugin-permission-backend": "^0.7.17",
    "@backstage/plugin-permission-common": "^0.9.12",
    "@backstage/plugin-permission-node": "^0.11.5",
    "@backstage/plugin-search-backend": "^2.1.8",
    "@backstage/plugin-search-backend-module-catalog": "^0.3.20",
    "@backstage/plugin-search-backend-module-pg": "^0.5.60",
    "@backstage/plugin-search-backend-module-techdocs": "^0.4.19",
    "@backstage/plugin-search-backend-node": "^1.4.9",
    "@backstage/plugin-techdocs-backend": "^2.4.0",
    "@backstage/plugin-user-settings-backend": "^0.4.8",
    "app": "link:../app",
    "better-sqlite3": "^12.0.0",
    "node-gyp": "^10.0.0",
    "pg": "^8.11.3"
  },
  "devDependencies": {
    "@backstage/cli": "^0.36.7"
  },
  "files": [
    "dist"
  ]
}
```

### `app-config.yaml`

```bash
nano /home/debian/proj/backstage-poc/app-config.yaml
```

<!-- source:backstage/app-config.yaml -->
```json
{
  "app": {
    "title": "Backstage",
    "packages": {
      "include": [
        "@backstage/plugin-api-docs",
        "@backstage/plugin-auth",
        "@backstage/plugin-catalog-graph",
        "@backstage/plugin-catalog-import",
        "@backstage/plugin-org",
        "@backstage/plugin-search",
        "@backstage/plugin-techdocs",
        "@backstage/plugin-techdocs-module-addons-contrib",
        "@backstage/plugin-user-settings",
        "@backstage/plugin-app-module-user-settings"
      ]
    },
    "extensions": [
      {
        "page:catalog": {
          "config": {
            "path": "/"
          }
        }
      },
      {
        "entity-content:techdocs": {
          "config": {
            "filter": {
              "$any": [
                {
                  "metadata.annotations.backstage.io/techdocs-ref": {
                    "$exists": true
                  }
                },
                {
                  "metadata.annotations.backstage.io/techdocs-entity": {
                    "$exists": true
                  }
                }
              ]
            }
          }
        }
      }
    ]
  },
  "organization": {
    "name": "company"
  },
  "auth": {
    "environment": "production"
  },
  "permission": {
    "enabled": true
  },
  "catalog": {
    "locations": [],
    "rules": [
      {
        "allow": [
          "Component",
          "API",
          "System",
          "Resource",
          "Domain",
          "Location"
        ]
      },
      {
        "allow": [
          "User",
          "Group"
        ],
        "locations": [
          {
            "type": "ldap",
            "pattern": "//companyDirectory/**"
          }
        ]
      }
    ]
  },
  "companyAccess": {
    "adminUsers": [],
    "adminGroups": []
  }
}
```

### `packages/backend/src/index.ts`

```bash
nano /home/debian/proj/backstage-poc/packages/backend/src/index.ts
```

<!-- source:backstage/packages/backend/src/index.ts -->
```ts
import { createBackend } from '@backstage/backend-defaults';

const backend = createBackend();
backend.add(import('@backstage/plugin-app-backend'));
backend.add(import('@backstage/plugin-auth-backend'));
backend.add(import('./modules/oidcUidProvider'));
backend.add(import('@backstage/plugin-catalog-backend'));
backend.add(import('@backstage/plugin-catalog-backend-module-ldap'));
backend.add(import('./modules/ldapDirectoryTransforms'));
backend.add(import('@backstage/plugin-catalog-backend-module-logs'));
backend.add(import('@backstage/plugin-permission-backend'));
backend.add(import('./modules/adminPolicy'));
backend.add(import('@backstage/plugin-techdocs-backend'));
backend.add(import('@backstage/plugin-search-backend'));
backend.add(import('@backstage/plugin-search-backend-module-pg'));
backend.add(import('@backstage/plugin-search-backend-module-catalog'));
backend.add(import('@backstage/plugin-search-backend-module-techdocs'));
backend.add(import('@backstage/plugin-user-settings-backend'));
backend.start();
```

### `packages/backend/src/modules/ldapDirectoryTransforms.ts`

```bash
nano /home/debian/proj/backstage-poc/packages/backend/src/modules/ldapDirectoryTransforms.ts
```

<!-- source:backstage/packages/backend/src/modules/ldapDirectoryTransforms.ts -->
```ts
import { createBackendModule } from '@backstage/backend-plugin-api';
import { InputError } from '@backstage/errors';
import {
  defaultGroupTransformer,
  defaultUserTransformer,
  LDAP_RDN_ANNOTATION,
  ldapOrgEntityProviderTransformsExtensionPoint,
} from '@backstage/plugin-catalog-backend-module-ldap';
import type {
  GroupTransformer,
  UserTransformer,
} from '@backstage/plugin-catalog-backend-module-ldap';

const uidPattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/;
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const directoryUserTransformer: UserTransformer = async (vendor, config, entry) => {
  const values = vendor.decodeStringAttribute(entry, 'uid') ?? [];
  if (values.length !== 1 || !uidPattern.test(values[0])) {
    throw new InputError('LDAP user must have one UID suitable for a Backstage entity name');
  }
  const entity = await defaultUserTransformer(vendor, config, entry);
  if (entity) {
    entity.metadata.name = values[0].toLowerCase();
    entity.metadata.namespace = 'corporate';
    entity.metadata.annotations = {
      ...entity.metadata.annotations,
      [LDAP_RDN_ANNOTATION]: values[0].toLowerCase(),
    };
  }
  return entity;
};

export const directoryGroupTransformer: GroupTransformer = async (vendor, config, entry) => {
  const uuids = vendor.decodeStringAttribute(entry, 'entryUUID') ?? [];
  if (uuids.length !== 1 || !uuidPattern.test(uuids[0])) {
    throw new InputError('LDAP group must have one readable entryUUID');
  }
  // In 0.12.10 the provider reads map.members AFTER this transformer returns.
  // DN references also cover nested groups. UID references are fully qualified
  // so a filtered-out UID cannot accidentally resolve to a group's CN alias.
  const members = new Set(vendor.decodeStringAttribute(entry, 'member') ?? []);
  for (const value of vendor.decodeStringAttribute(entry, 'uniqueMember') ?? []) {
    members.add(value.replace(/#'[01]*'B$/i, ''));
  }
  for (const value of vendor.decodeStringAttribute(entry, 'memberUid') ?? []) {
    if (!uidPattern.test(value)) throw new InputError('Invalid memberUid in LDAP group');
    members.add(`user:corporate/${value.toLowerCase()}`);
  }
  entry.member = [...members];
  const entity = await defaultGroupTransformer(vendor, config, entry);
  if (entity) {
    entity.metadata.name = uuids[0].toLowerCase();
    entity.metadata.namespace = 'directory';
    entity.spec.type = 'ldap';
  }
  return entity;
};

export default createBackendModule({
  pluginId: 'catalog',
  moduleId: 'openldap-directory-transforms',
  register(reg) {
    reg.registerInit({
      deps: { transforms: ldapOrgEntityProviderTransformsExtensionPoint },
      async init({ transforms }) {
        transforms.setUserTransformer(directoryUserTransformer);
        transforms.setGroupTransformer(directoryGroupTransformer);
      },
    });
  },
});
```

### `packages/backend/src/modules/oidcUidProvider.ts`

```bash
nano /home/debian/proj/backstage-poc/packages/backend/src/modules/oidcUidProvider.ts
```

<!-- source:backstage/packages/backend/src/modules/oidcUidProvider.ts -->
```ts
import { createBackendModule } from '@backstage/backend-plugin-api';
import { AuthenticationError } from '@backstage/errors';
import {
  authProvidersExtensionPoint,
  createOAuthProviderFactory,
} from '@backstage/plugin-auth-node';
import type { OAuthAuthenticatorResult, SignInResolver } from '@backstage/plugin-auth-node';
import { oidcAuthenticator } from '@backstage/plugin-auth-backend-module-oidc-provider';
import type { OidcAuthResult } from '@backstage/plugin-auth-backend-module-oidc-provider';

export const directoryUidResolver: SignInResolver<OAuthAuthenticatorResult<OidcAuthResult>> = async (info, ctx) => {
  // The OIDC authenticator verifies the configured issuer, token and protocol
  // response before calling this resolver. No username comes from URL input.
  const { userinfo, tokenset } = info.result.fullProfile;
  const claims = tokenset.claims();
  const uid = userinfo.preferred_username;
  if (typeof claims.sub !== 'string' || userinfo.sub !== claims.sub) {
    throw new AuthenticationError('OIDC subject mismatch');
  }
  if (typeof uid !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/.test(uid)) {
    throw new AuthenticationError('A directory-controlled preferred_username is required');
  }
  if (claims.preferred_username !== undefined && claims.preferred_username !== uid) {
    throw new AuthenticationError('OIDC username claims disagree');
  }
  return ctx.signInWithCatalogUser({
    entityRef: { kind: 'User', namespace: 'corporate', name: uid.toLowerCase() },
  });
};

export default createBackendModule({
  pluginId: 'auth',
  moduleId: 'openldap-uid-provider',
  register(reg) {
    reg.registerInit({
      deps: { providers: authProvidersExtensionPoint },
      async init({ providers }) {
        providers.registerProvider({
          providerId: 'oidc',
          factory: createOAuthProviderFactory({
            authenticator: oidcAuthenticator,
            signInResolver: directoryUidResolver,
          }),
        });
      },
    });
  },
});
```

### `packages/backend/src/modules/adminPolicy.ts`

```bash
nano /home/debian/proj/backstage-poc/packages/backend/src/modules/adminPolicy.ts
```

<!-- source:backstage/packages/backend/src/modules/adminPolicy.ts -->
```ts
import { coreServices, createBackendModule } from '@backstage/backend-plugin-api';
import type { UserInfoService } from '@backstage/backend-plugin-api';
import { AuthorizeResult } from '@backstage/plugin-permission-common';
import type { PolicyDecision } from '@backstage/plugin-permission-common';
import type { PermissionPolicy, PolicyQuery, PolicyQueryUser } from '@backstage/plugin-permission-node';
import { policyExtensionPoint } from '@backstage/plugin-permission-node/alpha';

export class AdminPolicy implements PermissionPolicy {
  constructor(
    private readonly userInfo: UserInfoService,
    private readonly adminUsers: string[],
    private readonly adminGroups: string[],
  ) {}

  async handle(request: PolicyQuery, user?: PolicyQueryUser): Promise<PolicyDecision> {
    // Backend authentication still guards API access. Service catalog reads
    // are needed before a person's sign-in identity can be resolved.
    if (request.permission.attributes.action === 'read') return { result: AuthorizeResult.ALLOW };
    if (!user) return { result: AuthorizeResult.DENY };
    const info = await this.userInfo.getUserInfo(user.credentials);
    const admin = this.adminUsers.includes(info.userEntityRef) ||
      info.ownershipEntityRefs.some(ref => this.adminGroups.includes(ref));
    return { result: admin ? AuthorizeResult.ALLOW : AuthorizeResult.DENY };
  }
}

export default createBackendModule({
  pluginId: 'permission',
  moduleId: 'company-admin-policy',
  register(reg) {
    reg.registerInit({
      deps: { policy: policyExtensionPoint, userInfo: coreServices.userInfo, config: coreServices.rootConfig },
      async init({ policy, userInfo, config }) {
        policy.setPolicy(new AdminPolicy(
          userInfo,
          config.getStringArray('companyAccess.adminUsers'),
          config.getStringArray('companyAccess.adminGroups'),
        ));
      },
    });
  },
});
```

### `packages/app/src/App.tsx`

```bash
nano /home/debian/proj/backstage-poc/packages/app/src/App.tsx
```

<!-- source:backstage/packages/app/src/App.tsx -->
```tsx
import { createApp } from '@backstage/frontend-defaults';
import catalogPlugin from '@backstage/plugin-catalog/alpha';
import { navModule } from './modules/nav';
import { companySignIn } from './modules/companySignIn';

export default createApp({
  features: [catalogPlugin, navModule, companySignIn],
});
```

### `packages/app/src/modules/companySignIn.tsx`

```bash
nano /home/debian/proj/backstage-poc/packages/app/src/modules/companySignIn.tsx
```

<!-- source:backstage/packages/app/src/modules/companySignIn.tsx -->
```tsx
import { OAuth2 } from '@backstage/core-app-api';
import type {
  BackstageIdentityApi,
  OpenIdConnectApi,
  ProfileInfoApi,
  SessionApi,
} from '@backstage/core-plugin-api';
import { SignInPage } from '@backstage/core-components';
import {
  ApiBlueprint,
  configApiRef,
  createApiRef,
  createFrontendModule,
  discoveryApiRef,
  oauthRequestApiRef,
} from '@backstage/frontend-plugin-api';
import { SignInPageBlueprint } from '@backstage/plugin-app-react';

const corporateAuthApiRef = createApiRef<
  OpenIdConnectApi & ProfileInfoApi & BackstageIdentityApi & SessionApi
>().with({ id: 'auth.corporate' });

const corporateAuthApi = ApiBlueprint.make({
  name: 'corporate',
  params: defineParams => defineParams({
    api: corporateAuthApiRef,
    deps: {
      configApi: configApiRef,
      discoveryApi: discoveryApiRef,
      oauthRequestApi: oauthRequestApiRef,
    },
    factory: ({ configApi, discoveryApi, oauthRequestApi }) => OAuth2.create({
      configApi,
      discoveryApi,
      oauthRequestApi,
      environment: configApi.getString('auth.environment'),
      provider: { id: 'oidc', title: 'Company account', icon: () => null },
      defaultScopes: ['openid', 'profile', 'email'],
    }),
  }),
});

const companySignInPage = SignInPageBlueprint.make({
  params: {
    loader: async () => props => (
      <SignInPage {...props} provider={{
        id: 'corporate-login',
        title: 'Company account',
        message: 'Sign in with your company account',
        apiRef: corporateAuthApiRef,
      }} />
    ),
  },
});

export const companySignIn = createFrontendModule({
  pluginId: 'app',
  extensions: [corporateAuthApi, companySignInPage],
});
```

### `packages/app/src/modules/nav/Sidebar.tsx`

```bash
nano /home/debian/proj/backstage-poc/packages/app/src/modules/nav/Sidebar.tsx
```

<!-- source:backstage/packages/app/src/modules/nav/Sidebar.tsx -->
```tsx
import {
  Sidebar,
  SidebarDivider,
  SidebarGroup,
  SidebarItem,
  SidebarScrollWrapper,
  SidebarSpace,
} from '@backstage/core-components';
import { NavContentBlueprint } from '@backstage/plugin-app-react';
import { SidebarLogo } from './SidebarLogo';
import MenuIcon from '@material-ui/icons/Menu';
import SearchIcon from '@material-ui/icons/Search';
import { SidebarSearchModal } from '@backstage/plugin-search';
import { UserSettingsSignInAvatar } from '@backstage/plugin-user-settings';

export const SidebarContent = NavContentBlueprint.make({
  params: {
    component: ({ navItems }) => {
      const nav = navItems.withComponent(item => (
        <SidebarItem icon={() => item.icon} to={item.href} text={item.title} />
      ));

      // Skipped items
      nav.take('page:search'); // Using search modal instead

      return (
        <Sidebar>
          <SidebarLogo />
          <SidebarGroup label="Search" icon={<SearchIcon />} to="/search">
            <SidebarSearchModal />
          </SidebarGroup>
          <SidebarDivider />
          <SidebarGroup label="Menu" icon={<MenuIcon />}>
            {nav.take('page:catalog')}
            <SidebarDivider />
            <SidebarScrollWrapper>
              {nav.rest({ sortBy: 'title' })}
            </SidebarScrollWrapper>
          </SidebarGroup>
          <SidebarSpace />
          <SidebarDivider />
          <SidebarGroup
            label="Settings"
            icon={<UserSettingsSignInAvatar />}
            to="/settings"
          >
            {nav.take('page:user-settings')}
          </SidebarGroup>
        </Sidebar>
      );
    },
  },
});
```

### `deploy/backstage/Dockerfile`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/Dockerfile
```

<!-- source:deploy/backstage/Dockerfile -->
```dockerfile
# Context: the VPS application checkout root. Compile native dependencies so the
# serving image needs neither a compiler nor a global Yarn/Corepack setup.
FROM node:24-trixie-slim AS dependencies
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential libsqlite3-dev python3 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /app && chown node:node /app
USER node
WORKDIR /app
COPY --chown=node:node .yarn ./.yarn
COPY --chown=node:node .yarnrc.yml backstage.json yarn.lock package.json ./
COPY --chown=node:node packages/backend/dist/skeleton.tar.gz ./
RUN tar xzf skeleton.tar.gz && rm skeleton.tar.gz
ENV NODE_ENV=production
RUN node .yarn/releases/yarn-4.13.0.cjs workspaces focus --all --production

FROM node:24-trixie-slim
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends libsqlite3-0 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /app && chown node:node /app
USER node
WORKDIR /app
ENV NODE_ENV=production
COPY --from=dependencies --chown=node:node /app ./
COPY --chown=node:node packages/backend/dist/bundle.tar.gz app-config.yaml ./
RUN tar xzf bundle.tar.gz && rm bundle.tar.gz
CMD ["node", "packages/backend", "--config", "app-config.yaml", "--config", "/etc/backstage/app-config.runtime.yaml"]
```

### `deploy/backstage/Dockerfile.build`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/Dockerfile.build
```

<!-- source:deploy/backstage/Dockerfile.build -->
```dockerfile
# Run dependency installation and compilation in the same OS/Node family as
# deploy/backstage/Dockerfile. This image is a build tool, not a server.
FROM node:24-trixie-slim
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       build-essential git libsqlite3-dev python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
RUN npm install --ignore-scripts --no-audit --no-fund --prefix /opt/backstage-yarn @yarnpkg/cli-dist@4.13.0
WORKDIR /workspace
```

### `deploy/backstage/Dockerfile.ldap-relay`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/Dockerfile.ldap-relay
```

<!-- source:deploy/backstage/Dockerfile.ldap-relay -->
```dockerfile
FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends stunnel4 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
USER 65534:65534
ENTRYPOINT ["/usr/bin/stunnel4", "/etc/stunnel/stunnel.conf"]
```

### `deploy/backstage/audit_directory.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/audit_directory.py
```

<!-- source:deploy/backstage/audit_directory.py -->
```python
"""Audit paged anonymous LDAP reads through the pinned relay before admission."""
import base64
import argparse
import json
import re
import subprocess
import uuid
from common import read_env, require_root


def entries(text):
    records, record = [], {}
    for line in text.splitlines() + ['']:
        if not line:
            if 'dn' in record or 'ref' in record:
                records.append(record)
            record = {}
        elif not line.startswith('#'):
            name, value = line.split(':', 1)
            if value.startswith(':'):
                value = base64.b64decode(value[1:].strip(), validate=True).decode('utf-8')
            else:
                value = value.lstrip(' ')
            record.setdefault(name.lower(), []).append(value)
    return records


def search(base, predicate, attributes, endpoint='ldap://127.0.0.1:12389'):
    result = subprocess.run(['ldapsearch', '-LLL', '-o', 'ldif-wrap=no', '-x', '-H',
                             endpoint, '-E', '!pr=200/noprompt', '-s', 'sub',
                             '-b', base, predicate, *attributes], text=True, capture_output=True, timeout=240)
    if result.returncode:
        raise RuntimeError('Paged LDAP search failed; inspect relay/ACL/search limits before proceeding')
    records = entries(result.stdout)
    if any('ref' in record for record in records):
        raise ValueError('Review LDAP referrals before trusting this inventory')
    return records


def validate(users, groups, values):
    people, uuids = {}, set()
    for user in users:
        uid = user.get('uid', [])
        if len(uid) != 1 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}', uid[0]):
            raise ValueError('Every eligible person needs one UID suitable for a catalog entity name')
        if uid[0].lower() in people:
            raise ValueError('Duplicate case-insensitive UID; do not link identities by guessing')
        people[uid[0].lower()] = user
    group_ids = set()
    for entry in [*users, *groups]:
        identifiers = entry.get('entryuuid', [])
        if len(identifiers) != 1:
            raise ValueError('Each user/group needs one readable entryUUID')
        identifier = str(uuid.UUID(identifiers[0]))
        if identifier in uuids:
            raise ValueError('Duplicate entryUUID')
        uuids.add(identifier)
    for group in groups:
        group_ids.add(str(uuid.UUID(group['entryuuid'][0])))
        if len(group.get('cn', [])) != 1:
            raise ValueError('Every imported group needs one readable CN')
    if not people:
        raise ValueError('Empty user scope; do not deploy an empty snapshot')
    for uid in values['ADMIN_UIDS'].split():
        if uid.lower() not in people:
            raise ValueError('Approved administrator is outside the eligible scope: ' + uid)
    for identifier in values['ADMIN_GROUP_UUIDS'].split():
        if str(uuid.UUID(identifier)) not in group_ids:
            raise ValueError('Approved administrator group is outside the group scope')
    return {'users': len(users), 'groups': len(groups)}


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legacy', action='store_true', help='Use the existing 11389 relay for the pre-maintenance audit')
    args = parser.parse_args()
    values = read_env()
    endpoint = 'ldap://127.0.0.1:11389' if args.legacy else 'ldap://127.0.0.1:12389'
    users = search(values['LDAP_USER_BASE'], values['LDAP_USER_FILTER'], ['uid', 'entryUUID'], endpoint)
    groups = search(values['LDAP_GROUP_BASE'], values['LDAP_GROUP_FILTER'], ['cn', 'entryUUID'], endpoint)
    print('Complete paged inventory:', json.dumps(validate(users, groups, values)))
    print('Compare these counts with NetOps expected counts; ACL-limited visibility cannot be inferred from success')


if __name__ == '__main__':
    main()
```

### `deploy/backstage/backstage-compose`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/backstage-compose
```

<!-- source:deploy/backstage/backstage-compose -->
```sh
#!/bin/sh
set -eu
release=$(readlink -e /srv/backstage/current)
case "$release" in
  /srv/backstage/releases/[0-9][0-9][0-9][0-9]) ;;
  *) printf 'No valid active Backstage release\n' >&2; exit 1 ;;
esac
exec docker compose --project-name backstage --project-directory "$release" \
  --env-file /etc/backstage/secrets.env -f "$release/compose.yaml" "$@"
```

### `deploy/backstage/cleanup.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/cleanup.py
```

<!-- source:deploy/backstage/cleanup.py -->
```python
"""Report/remove captured obsolete containers, then only their unused images."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from common import STATE, legacy, output, require_root, run
from release import verify


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--old-postgres', action='store_true', help='Retire the old PostgreSQL container after database review; retain its volume')
    parser.add_argument('--old-release-folders', action='store_true', help='Remove unused old release folders captured under /srv/poc/releases')
    args = parser.parse_args()
    old = legacy()
    path = (STATE / 'current').resolve(strict=True)
    verify(path)
    targets = list(old['retired'])
    allowed = {'backstage', 'keycloak', 'jira-adapter', 'customer-portal', 'tenant-service',
               'subscription-service', 'policy-service', 'provisioning-service',
               'notification-service', 'onboarding-service'}
    if any(item['service'] not in allowed for item in targets):
        raise ValueError('Cleanup inventory includes an unapproved service')
    protected = {old['postgres']['id'], old['relay_id']}
    if any(item['id'] in protected for item in targets):
        raise ValueError('Cleanup inventory includes a protected legacy dependency')
    print('Protected: Kiwi, Caddy, existing LDAP relay and all database volumes')
    if args.old_postgres:
        if not (STATE / 'migration/keycloak-restored').is_file():
            raise ValueError('No successful Keycloak restore was recorded')
        databases = output('docker', 'exec', old['postgres']['id'], 'psql', '-U', old['database_user'],
                           '-d', 'postgres', '-Atc', 'SELECT datname FROM pg_database WHERE NOT datistemplate').splitlines()
        unknown = [name for name in databases if name not in ('postgres', old['database'], old['bootstrap_database']) and not name.startswith('backstage_')]
        if unknown:
            raise ValueError('Old PostgreSQL contains other databases; review dependencies first: ' + ', '.join(unknown))
        targets.append({**old['postgres'], 'name': 'captured old PostgreSQL', 'service': 'postgres'})
    folders = set()
    old_root = Path('/srv/poc/releases')
    for mount in old['backstage']['mounts']:
        source = Path(mount['source'])
        if (old_root.resolve() == old_root and mount['type'] == 'bind' and source.is_relative_to(old_root)
                and len(source.relative_to(old_root).parts) >= 2):
            candidate = old_root / source.relative_to(old_root).parts[0]
            if (candidate.name not in ('.', '..') and not candidate.is_symlink()
                    and candidate.resolve().parent == old_root):
                folders.add(candidate)
    print('Captured old release folders:', ', '.join(str(p) for p in sorted(folders)))
    print(json.dumps(targets, indent=2))
    if not args.apply:
        print('REPORT ONLY; run --apply only after browser acceptance and after checking remaining dependencies')
        return
    from verify import main as verify_running
    verify_running()
    for item in targets:
        exists = subprocess.run(['docker', 'inspect', item['id']], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL).returncode == 0
        if exists:
            run('docker', 'stop', item['id'])
            run('docker', 'rm', item['id'])  # No volume removal and no force.
    remaining = output('docker', 'ps', '-aq').splitlines()
    used = {item['Image'] for item in json.loads(output('docker', 'inspect', *remaining))} if remaining else set()
    current = set(json.loads((path / 'manifest.json').read_text())['images'].values())
    for image in sorted({item['image'] for item in targets} - used - current):
        # Docker may retain an image with multiple tags. Never force removal.
        subprocess.run(['docker', 'image', 'rm', image], check=False)
    if args.old_release_folders:
        mounts = [Path(m['Source']) for item in json.loads(output('docker', 'inspect', *remaining))
                  for m in item['Mounts']] if remaining else []
        for folder in folders:
            if any(source == folder or source.is_relative_to(folder) for source in mounts):
                raise ValueError('An existing container still mounts ' + str(folder))
            if folder.exists():
                shutil.rmtree(folder)
    print('Retired captured containers; unused captured images were removed where Docker allowed it')
    print('All volumes, unselected folders, production releases and all other images were retained')


if __name__ == '__main__':
    main()
```

### `deploy/backstage/common.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/common.py
```

<!-- source:deploy/backstage/common.py -->
```python
"""Shared production deployment primitives; never import a legacy helper."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from urllib.parse import urlsplit

SOURCE = Path('/home/debian/proj/backstage-poc')
CONFIG = Path('/etc/backstage')
STATE = Path('/srv/backstage')
ENV = CONFIG / 'secrets.env'


def run(*args, **kwargs):
    return subprocess.run(list(args), check=True, **kwargs)


def output(*args):
    return subprocess.check_output(list(args), text=True).strip()


def require_root():
    if os.geteuid() != 0:
        raise SystemExit('Run with sudo')


def private(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(value)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_env():
    result = {}
    for line in ENV.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, value = line.split('=', 1)
        parts = shlex.split(value, comments=True)
        if len(parts) > 1:
            raise ValueError('Quote spaces in the central settings file: ' + key)
        result[key] = parts[0] if parts else ''
    if any('REPLACE_' in value for value in result.values()):
        raise ValueError('Fill all REPLACE_ values in /etc/backstage/secrets.env first')
    required = ('BACKSTAGE_ORIGIN', 'GITLAB_ORIGIN', 'JIRA_ORIGIN', 'GITLAB_TOKEN',
                'LDAP_HOST', 'LDAP_PORT', 'LDAP_USER_BASE', 'LDAP_GROUP_BASE',
                'LDAP_USER_FILTER', 'LDAP_GROUP_FILTER', 'ADMIN_UIDS', 'KEYCLOAK_IMAGE',
                'POSTGRES_ADMIN_PASSWORD', 'BACKSTAGE_DB_PASSWORD', 'KEYCLOAK_DB_PASSWORD',
                'AUTH_OIDC_CLIENT_ID', 'AUTH_OIDC_CLIENT_SECRET', 'AUTH_SESSION_SECRET')
    for key in required:
        if not result.get(key, '').strip():
            raise ValueError('Fill the required central setting: ' + key)
    result.setdefault('ADMIN_GROUP_UUIDS', '')
    for key in ('BACKSTAGE_ORIGIN', 'GITLAB_ORIGIN', 'JIRA_ORIGIN'):
        value = urlsplit(result[key])
        if (value.scheme != 'https' or not value.hostname or value.username or value.password
                or value.path not in ('', '/') or value.query or value.fragment):
            raise ValueError('Use an HTTPS origin without a path: ' + key)
        result[key] = result[key].rstrip('/')
    result['GITLAB_HOST'] = urlsplit(result['GITLAB_ORIGIN']).netloc
    if not 1 <= int(result['LDAP_PORT']) <= 65535:
        raise ValueError('Invalid LDAP_PORT')
    for key in ('LDAP_USER_FILTER', 'LDAP_GROUP_FILTER'):
        if not result[key].startswith('(') or not result[key].endswith(')') or '{username}' in result[key]:
            raise ValueError('Use a complete static LDAP filter: ' + key)
    return result


def container(wrapper, service):
    identity = output(wrapper, 'ps', '-q', service)
    if not identity or '\n' in identity:
        raise ValueError('Expected one running legacy service: ' + service)
    return json.loads(output('docker', 'inspect', identity))[0]


def environment(item):
    return dict(value.split('=', 1) for value in item['Config']['Env'] if '=' in value)


def legacy():
    return json.loads((STATE / 'migration/legacy.json').read_text())
```

### `deploy/backstage/compose.yaml`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/compose.yaml
```

<!-- source:deploy/backstage/compose.yaml -->
```json
{
  "services": {
    "postgres": {
      "image": "postgres:17-trixie",
      "environment": {
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": "${POSTGRES_ADMIN_PASSWORD:?Fill central settings}",
        "BACKSTAGE_DB_PASSWORD": "${BACKSTAGE_DB_PASSWORD:?Fill central settings}",
        "KEYCLOAK_DB_PASSWORD": "${KEYCLOAK_DB_PASSWORD:?Fill central settings}"
      },
      "volumes": [
        "postgres-data:/var/lib/postgresql/data",
        "./postgres-init.sh:/docker-entrypoint-initdb.d/10-roles.sh:ro"
      ],
      "healthcheck": {
        "test": [
          "CMD-SHELL",
          "pg_isready -h 127.0.0.1 -U postgres -d postgres"
        ],
        "interval": "5s",
        "timeout": "5s",
        "retries": 30
      },
      "networks": [
        "data"
      ],
      "mem_limit": "384m",
      "restart": "unless-stopped"
    },
    "ldap-relay": {
      "image": "local/backstage-ldap-relay:debian13",
      "user": "65534:65534",
      "volumes": [
        "./stunnel.conf:/etc/stunnel/stunnel.conf:ro",
        "/etc/backstage/certs/ldap-server.pem:/pins/server.pem:ro"
      ],
      "ports": [
        "127.0.0.1:12389:1389"
      ],
      "networks": [
        "directory"
      ],
      "mem_limit": "64m",
      "init": true,
      "restart": "unless-stopped"
    },
    "keycloak": {
      "image": "${KEYCLOAK_IMAGE:?Preserve installed version}",
      "command": [
        "start",
        "--cache=local"
      ],
      "environment": {
        "KC_DB": "postgres",
        "KC_DB_URL": "jdbc:postgresql://postgres:5432/keycloak",
        "KC_DB_USERNAME": "keycloak",
        "KC_DB_PASSWORD": "${KEYCLOAK_DB_PASSWORD:?Fill central settings}",
        "KC_DB_POOL_INITIAL_SIZE": "1",
        "KC_DB_POOL_MIN_SIZE": "1",
        "KC_DB_POOL_MAX_SIZE": "5",
        "KC_HTTP_ENABLED": "true",
        "KC_HTTP_RELATIVE_PATH": "/sso",
        "KC_HOSTNAME": "${BACKSTAGE_ORIGIN}/sso",
        "KC_HOSTNAME_BACKCHANNEL_DYNAMIC": "true",
        "KC_PROXY_HEADERS": "xforwarded",
        "JAVA_OPTS_KC_HEAP": "-Xms128m -Xmx512m"
      },
      "ports": [
        "127.0.0.1:8180:8080"
      ],
      "networks": [
        "data",
        "directory",
        "application"
      ],
      "depends_on": {
        "postgres": {
          "condition": "service_healthy"
        },
        "ldap-relay": {
          "condition": "service_started"
        }
      },
      "mem_limit": "768m",
      "init": true,
      "restart": "unless-stopped"
    },
    "backstage": {
      "image": "local/backstage:0001",
      "command": [
        "node",
        "packages/backend",
        "--config",
        "app-config.yaml",
        "--config",
        "/etc/backstage/app-config.runtime.yaml"
      ],
      "environment": {
        "NODE_ENV": "production",
        "NODE_OPTIONS": "--no-node-snapshot --max-old-space-size=768",
        "BACKSTAGE_DB_PASSWORD": "${BACKSTAGE_DB_PASSWORD:?Fill central settings}",
        "AUTH_OIDC_CLIENT_ID": "${AUTH_OIDC_CLIENT_ID:?Preserve existing client}",
        "AUTH_OIDC_CLIENT_SECRET": "${AUTH_OIDC_CLIENT_SECRET:?Preserve existing secret}",
        "AUTH_SESSION_SECRET": "${AUTH_SESSION_SECRET:?Preserve existing secret}",
        "GITLAB_TOKEN": "${GITLAB_TOKEN:?Fill central settings}",
        "NODE_EXTRA_CA_CERTS": "/etc/backstage/caddy-root.crt"
      },
      "ports": [
        "127.0.0.1:7007:7007"
      ],
      "volumes": [
        "./app-config.runtime.yaml:/etc/backstage/app-config.runtime.yaml:ro",
        "/etc/backstage/certs/caddy-root.crt:/etc/backstage/caddy-root.crt:ro",
        "/srv/backstage/techdocs:/published/techdocs:ro"
      ],
      "networks": [
        "application",
        "data",
        "directory"
      ],
      "depends_on": {
        "postgres": {
          "condition": "service_healthy"
        },
        "keycloak": {
          "condition": "service_started"
        }
      },
      "init": true,
      "mem_limit": "1g",
      "restart": "unless-stopped"
    }
  },
  "networks": {
    "data": {
      "internal": true
    },
    "directory": {},
    "application": {}
  },
  "volumes": {
    "postgres-data": {
      "name": "backstage-postgres-data"
    }
  }
}
```

### `deploy/backstage/database.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/database.py
```

<!-- source:deploy/backstage/database.py -->
```python
"""Preserve Keycloak only; never copy the old Backstage catalog or remove volumes."""
import argparse
from common import STATE, legacy, output, private, read_env, require_root, run


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('dump', 'restore'))
    args = parser.parse_args()
    old = legacy()
    dump = STATE / 'migration/keycloak.dump'
    if args.action == 'dump':
        if dump.exists():
            raise SystemExit('The migration dump already exists; do not silently replace it')
        from release import settings, relay_config
        values = read_env()
        settings(values)
        relay_config(values)
        for item in old['retired']:
            run('docker', 'stop', item['id'])
        private(dump, '')
        try:
            with dump.open('wb') as handle:
                run('docker', 'exec', old['postgres']['id'], 'pg_dump', '-Fc', '--no-owner', '--no-acl',
                    '-U', old['database_user'], '-d', old['database'], stdout=handle)
            if not dump.stat().st_size:
                raise RuntimeError('The Keycloak migration dump is empty')
            with dump.open('rb') as handle:
                run('docker', 'exec', '-i', old['postgres']['id'], 'pg_restore', '--list',
                    stdin=handle, stdout=__import__('subprocess').DEVNULL)
        except BaseException:
            dump.unlink(missing_ok=True)
            raise
        print('Keycloak database captured locally; old Backstage and Keycloak remain stopped')
    else:
        marker = STATE / 'migration/keycloak-restored'
        if marker.exists() or not dump.is_file():
            raise SystemExit('Missing dump or restore already recorded; inspect migration state')
        container = output('/usr/local/sbin/backstage-compose', 'ps', '-q', 'postgres')
        count = output('docker', 'exec', container, 'psql', '-U', 'postgres', '-d', 'keycloak', '-Atc',
                       "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        if count != '0':
            raise SystemExit('Refusing to restore over a nonempty Keycloak database')
        with dump.open('rb') as handle:
            run('docker', 'exec', '-i', container, 'pg_restore', '--exit-on-error', '--single-transaction',
                '--no-owner', '--no-acl', '--role=keycloak', '-U', 'postgres', '-d', 'keycloak', stdin=handle)
        private(marker, 'Restored successfully\n')
        print('Preserved Keycloak restored; the new Backstage plugin databases remain fresh')


if __name__ == '__main__':
    main()
```

### `deploy/backstage/keycloak.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/keycloak.py
```

<!-- source:deploy/backstage/keycloak.py -->
```python
"""Review or update the preserved workforce provider; never recreate users/clients."""
import argparse
from copy import deepcopy
from getpass import getpass
import json
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from common import STATE, private, read_env, require_root


def headers(origin):
    public = urlsplit(origin)
    return {'Host': public.netloc, 'X-Forwarded-Host': public.netloc, 'X-Forwarded-Proto': 'https',
            'X-Forwarded-Port': str(public.port or 443)}


def wait_for_keycloak(origin):
    opener = build_opener(ProxyHandler({}))
    request = Request('http://127.0.0.1:8180/sso/realms/backstage/.well-known/openid-configuration',
                      headers=headers(origin))
    deadline = time.monotonic() + 180
    print('Waiting for the restored Keycloak realm to be ready...', flush=True)
    while True:
        try:
            with opener.open(request, timeout=5) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError('Keycloak did not become ready; inspect keycloak logs before retrying')
        time.sleep(2)


def sync_succeeded(result):
    return isinstance(result, dict) and result.get('failed') == 0 and not result.get('ignored', False)


class API:
    def __init__(self, origin, username, password):
        self.origin = origin
        self.opener = build_opener(ProxyHandler({}))
        self.token = None
        result = self.request('POST', 'realms/master/protocol/openid-connect/token', {
            'grant_type': 'password', 'client_id': 'admin-cli', 'username': username, 'password': password,
        }, form=True)
        self.token = result['access_token']

    def request(self, method, path, data=None, form=False):
        request_headers = headers(self.origin)
        if self.token:
            request_headers['Authorization'] = 'Bearer ' + self.token
        body = None
        if data is not None:
            request_headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
            body = (urlencode(data) if form else json.dumps(data)).encode()
        try:
            with self.opener.open(Request('http://127.0.0.1:8180/sso/' + path, body,
                                          request_headers, method=method), timeout=180) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except HTTPError as error:
            raise RuntimeError(f'Keycloak {method}: HTTP {error.code}; inspect its logs') from None


def one(values, label):
    if len(values) != 1:
        raise ValueError('Expected one existing ' + label + '; found ' + str(len(values)))
    return values[0]


def provider_settings(provider, values):
    result = deepcopy(provider)
    for key, expected in [('enabled', 'true'), ('editMode', 'READ_ONLY'),
                          ('usernameLDAPAttribute', 'uid'), ('uuidLDAPAttribute', 'entryUUID')]:
        if result['config'].get(key) != [expected]:
            raise ValueError('Review the existing LDAP provider setting: ' + key)
    result['config'].update({
        'connectionUrl': ['ldap://ldap-relay:1389'], 'authType': ['none'],
        'usersDn': [values['LDAP_USER_BASE']], 'customUserSearchFilter': [values['LDAP_USER_FILTER']],
        'searchScope': ['2'], 'startTls': ['false'], 'pagination': ['true'],
        'batchSizeForSync': ['200'], 'fullSyncPeriod': ['-1'], 'changedSyncPeriod': ['-1'],
        'syncRegistrations': ['false'], 'removeInvalidUsersEnabled': ['false'],
    })
    return result


def user_profile(profile):
    result = deepcopy(profile)
    for field in result.get('attributes', []):
        if field.get('name') in ('email', 'firstName', 'lastName'):
            field.pop('required', None)
        if field.get('name') in ('username', 'email', 'firstName', 'lastName'):
            field.setdefault('permissions', {})['edit'] = ['admin']
    return result


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    values = read_env()
    wait_for_keycloak(values['BACKSTAGE_ORIGIN'])
    api = API(values['BACKSTAGE_ORIGIN'], input('Existing Keycloak master administrator: ').strip(),
              getpass('Keycloak administrator password: '))
    root = 'admin/realms/backstage'
    realm = api.request('GET', root)
    provider = one(api.request('GET', root + '/components?' + urlencode({
        'parent': realm['id'], 'type': 'org.keycloak.storage.UserStorageProvider',
    })), 'workforce provider')
    if provider.get('providerId') != 'ldap':
        raise ValueError('The existing workforce provider is not LDAP')
    updated = provider_settings(provider, values)
    clients = api.request('GET', root + '/clients?' + urlencode({'clientId': values['AUTH_OIDC_CLIENT_ID']}))
    client = one(clients, 'OIDC client')
    if (client.get('publicClient') or not client.get('standardFlowEnabled')
            or client.get('directAccessGrantsEnabled') or client.get('serviceAccountsEnabled')):
        raise ValueError('Review the existing confidential browser OIDC client flow settings')
    callback = values['BACKSTAGE_ORIGIN'] + '/api/auth/oidc/handler/frame'
    if client.get('redirectUris') != [callback] or client.get('webOrigins') != [values['BACKSTAGE_ORIGIN']]:
        raise ValueError('Existing OIDC client origin/redirect differs; review it without widening callbacks')
    client_endpoint = root + '/clients/' + quote(client['id'], safe='')
    if api.request('GET', client_endpoint + '/client-secret')['value'] != values['AUTH_OIDC_CLIENT_SECRET']:
        raise ValueError('Central OIDC client secret does not match the preserved client')
    print(json.dumps({'realm': 'backstage', 'provider_id': provider['id'],
                      'provider_name': provider['name'], 'users_base': values['LDAP_USER_BASE'],
                      'user_filter': values['LDAP_USER_FILTER'], 'client_id': values['AUTH_OIDC_CLIENT_ID']}, indent=2))
    if not args.apply:
        print('PREVIEW ONLY; review the whole-directory scope before --apply')
        return
    profile = api.request('GET', root + '/users/profile')
    undo = STATE / 'migration/keycloak-settings.before.json'
    if not undo.exists():
        private(undo, json.dumps({'realm': realm, 'provider': provider, 'profile': profile}, indent=2) + '\n')
    api.request('PUT', root, {'registrationAllowed': False, 'resetPasswordAllowed': False,
                            'editUsernameAllowed': False, 'loginWithEmailAllowed': False, 'verifyEmail': False})
    api.request('PUT', root + '/users/profile', user_profile(profile))
    endpoint = root + '/components/' + quote(provider['id'], safe='')
    api.request('PUT', endpoint, updated)
    for key in ('connectionUrl', 'usersDn', 'customUserSearchFilter', 'fullSyncPeriod'):
        if api.request('GET', endpoint)['config'].get(key) != updated['config'][key]:
            raise RuntimeError('Keycloak did not retain ' + key)
    result = api.request('POST', root + '/user-storage/' + quote(provider['id'], safe='') + '/sync?action=triggerFullSync')
    print('Directory synchronization:', json.dumps(result))
    if not sync_succeeded(result):
        raise RuntimeError('Initial LDAP sync did not pass; periodic synchronization remains disabled')
    updated['config']['fullSyncPeriod'] = ['3600']
    api.request('PUT', endpoint, updated)
    if api.request('GET', endpoint)['config'].get('fullSyncPeriod') != ['3600']:
        raise RuntimeError('Keycloak did not retain its hourly synchronization schedule')
    print('Preserved realm/client/provider; full sync scheduled hourly. No user privileges or client secrets replaced.')


if __name__ == '__main__':
    main()
```

### `deploy/backstage/postgres-init.sh`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/postgres-init.sh
```

<!-- source:deploy/backstage/postgres-init.sh -->
```bash
#!/bin/sh
set -eu
psql --username postgres --dbname postgres --set ON_ERROR_STOP=1 <<'SQL'
\getenv backstage_password BACKSTAGE_DB_PASSWORD
\getenv keycloak_password KEYCLOAK_DB_PASSWORD
CREATE ROLE backstage LOGIN CREATEDB PASSWORD :'backstage_password';
CREATE ROLE keycloak LOGIN PASSWORD :'keycloak_password';
CREATE DATABASE keycloak OWNER keycloak;
SQL
```

### `deploy/backstage/prepare.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/prepare.py
```

<!-- source:deploy/backstage/prepare.py -->
```python
"""Capture the running deployment locally; create the single settings file."""
import json
import argparse
from pathlib import Path
import re
import secrets
import shutil
from common import CONFIG, ENV, STATE, container, environment, output, private, read_env, require_root


def mount(item, target):
    matches = [m['Source'] for m in item['Mounts'] if m['Destination'] == target and m['Type'] == 'bind']
    if len(matches) != 1:
        raise ValueError('Expected one existing bind mount for ' + target)
    return Path(matches[0])


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Validate the edited central settings without changing services')
    args = parser.parse_args()
    if args.check:
        from release import settings, relay_config
        values = read_env()
        settings(values)
        relay_config(values)
        print('Central settings validated; no containers or database changed')
        return
    if ENV.exists() or (STATE / 'migration/legacy.json').exists():
        raise SystemExit('Preparation already exists; review it instead of replacing credentials/state')
    if output('docker', 'ps', '-aq', '--filter', 'label=com.docker.compose.project=backstage'):
        raise ValueError('The new backstage Compose project is already in use; inspect it before migration')
    if 'backstage-postgres-data' in output('docker', 'volume', 'ls', '--quiet').splitlines():
        raise ValueError('The new PostgreSQL volume already exists; do not initialize over existing data')
    app = container('/usr/local/sbin/acme-compose', 'backstage')
    database = container('/usr/local/sbin/acme-compose', 'postgres')
    identity = container('/usr/local/sbin/identity-compose', 'keycloak')
    relay = container('/usr/local/sbin/identity-compose', 'ldap-relay')
    app_env, db_env, identity_env = map(environment, (app, database, identity))
    for item, port, expected in ((app, '7007/tcp', '7007'), (identity, '8080/tcp', '8180')):
        bindings = item['NetworkSettings']['Ports'].get(port) or []
        if not any(binding['HostPort'] == expected for binding in bindings):
            raise ValueError('Existing upstream port differs from the Caddy-preserving cutover: ' + expected)
    jdbc = identity_env.get('KC_DB_URL', '')
    match = re.fullmatch(r'jdbc:postgresql://([^/:]+):5432/([A-Za-z0-9_]+)', jdbc)
    if not match or identity_env.get('KC_HTTP_RELATIVE_PATH') != '/sso':
        raise ValueError('Review the existing Keycloak database URL or /sso path before cutover')
    networks = database['NetworkSettings']['Networks']
    shared = set(networks) & set(identity['NetworkSettings']['Networks'])
    if not any(match[1] in ([database['Name'].lstrip('/')] + (network.get('Aliases') or []))
               for name, network in networks.items() if name in shared):
        raise ValueError('Existing Keycloak is not using the selected legacy PostgreSQL container')
    version = output('docker', 'exec', database['Id'], 'postgres', '--version')
    if not re.match(r'postgres \(PostgreSQL\) 17\.', version):
        raise ValueError('This migration expects the established PostgreSQL major version 17')
    relay_text = mount(relay, '/etc/stunnel/stunnel.conf').read_text()
    upstream = re.search(r'^\s*connect\s*=\s*([^\s]+):([0-9]+)\s*$', relay_text, re.M)
    if not upstream or not re.search(r'^\s*verifyPeer\s*=\s*yes\s*$', relay_text, re.M | re.I):
        raise ValueError('The running relay must already use verified peer pinning')
    peer = mount(relay, '/pins/server.pem')
    if 'PRIVATE KEY' in peer.read_text():
        raise ValueError('The LDAP peer pin must contain public certificates only')
    root = Path('/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt')
    if not root.is_file():
        raise ValueError('Expected the previously verified Caddy local root certificate')
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    CONFIG.chmod(0o700)
    (CONFIG / 'certs').mkdir(mode=0o755, exist_ok=True)
    STATE.mkdir(mode=0o755, parents=True, exist_ok=True)
    (STATE / 'migration').mkdir(mode=0o700, exist_ok=True)
    (STATE / 'releases').mkdir(mode=0o755, exist_ok=True)
    (STATE / 'techdocs').mkdir(mode=0o755, exist_ok=True)
    for source, name in ((peer, 'ldap-server.pem'), (root, 'caddy-root.crt')):
        destination = CONFIG / 'certs' / name
        shutil.copyfile(source, destination)
        destination.chmod(0o644)
    records = {'backstage': app, 'postgres': database, 'keycloak': identity}
    # Preserve only identifiers, not the full inspection output containing credentials.
    inventory = {key: {'id': value['Id'], 'image': value['Image'],
                       'mounts': [{'source': m['Source'], 'type': m['Type']} for m in value['Mounts']]}
                 for key, value in records.items()}
    inventory.update(database=match[2], database_user=db_env['POSTGRES_USER'],
                     bootstrap_database=db_env.get('POSTGRES_DB', db_env['POSTGRES_USER']),
                     keycloak_image=identity['Image'], relay_id=relay['Id'])
    old_ids = output('/usr/local/sbin/acme-compose', 'ps', '--all', '--quiet').splitlines()
    old_items = json.loads(output('docker', 'inspect', *old_ids)) if old_ids else []
    retired = {'backstage', 'jira-adapter', 'customer-portal', 'tenant-service', 'subscription-service',
               'policy-service', 'provisioning-service', 'notification-service', 'onboarding-service'}
    inventory['retired'] = [
        {'id': item['Id'], 'image': item['Image'], 'name': item['Name'].lstrip('/'),
         'service': item['Config'].get('Labels', {}).get('com.docker.compose.service')}
        for item in old_items
        if item['Config'].get('Labels', {}).get('com.docker.compose.service') in retired
    ]
    inventory['retired'].append({'id': identity['Id'], 'image': identity['Image'],
                                 'name': identity['Name'].lstrip('/'), 'service': 'keycloak'})
    values = {
        'BACKSTAGE_ORIGIN': app_env.get('BACKSTAGE_ORIGIN') or 'https://REPLACE_BACKSTAGE_HOST',
        'GITLAB_ORIGIN': 'https://REPLACE_GITLAB_HOST',
        'GITLAB_TOKEN': 'REPLACE_GITLAB_READ_TOKEN',
        'JIRA_ORIGIN': 'https://REPLACE_JIRA_HOST',
        'LDAP_HOST': upstream[1].strip('[]'), 'LDAP_PORT': upstream[2],
        'LDAP_USER_BASE': 'dc=ntp,dc=local', 'LDAP_GROUP_BASE': 'dc=ntp,dc=local',
        'LDAP_USER_FILTER': '(&(objectClass=inetOrgPerson)(uid=*))',
        'LDAP_GROUP_FILTER': '(|(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))',
        'ADMIN_UIDS': 'REPLACE_FIRST_PERSONAL_ADMIN_UID', 'ADMIN_GROUP_UUIDS': '',
        'POSTGRES_ADMIN_PASSWORD': secrets.token_hex(32),
        'BACKSTAGE_DB_PASSWORD': secrets.token_hex(32), 'KEYCLOAK_DB_PASSWORD': secrets.token_hex(32),
        'AUTH_OIDC_CLIENT_ID': app_env.get('AUTH_OIDC_CLIENT_ID') or 'REPLACE_EXISTING_CLIENT_ID',
        'AUTH_OIDC_CLIENT_SECRET': app_env.get('AUTH_OIDC_CLIENT_SECRET') or 'REPLACE_EXISTING_CLIENT_SECRET',
        'AUTH_SESSION_SECRET': app_env.get('AUTH_SESSION_SECRET') or 'REPLACE_EXISTING_SESSION_SECRET',
        'KEYCLOAK_IMAGE': identity['Config']['Image'],
    }
    # Single-quoted dotenv values prevent dollar interpolation by Compose.
    if any("'" in value or '\n' in value or '\r' in value for value in values.values()):
        raise ValueError('Review unsupported quoting in existing configuration before continuing')
    private(STATE / 'migration/legacy.json', json.dumps(inventory, indent=2) + '\n')
    private(ENV, ''.join(key + "='" + value + "'\n" for key, value in values.items()))
    print('Prepared /etc/backstage/secrets.env and private local migration records')
    print('Edit the REPLACE_ fields and review the LDAP admission scope; no containers changed')


if __name__ == '__main__':
    main()
```

### `deploy/backstage/release.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/release.py
```

<!-- source:deploy/backstage/release.py -->
```python
"""Stage immutable numbered releases; explicitly activate the verified release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid
from common import CONFIG, ENV, SOURCE, STATE, legacy, output, read_env, require_root, run


def release_path(number):
    if not re.fullmatch(r'[0-9]{4}', number) or number == '0000':
        raise ValueError('Use a four-digit release number starting at 0001')
    return STATE / 'releases' / number


def settings(values):
    admins = values['ADMIN_UIDS'].split()
    if not admins or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}', uid) for uid in admins):
        raise ValueError('Set at least one approved personal ADMIN_UIDS value')
    groups = [str(uuid.UUID(item)) for item in values['ADMIN_GROUP_UUIDS'].split()]
    scope = lambda kind: {
        'dn': values['LDAP_' + kind + '_BASE'],
        'options': {'scope': 'sub', 'filter': values['LDAP_' + kind + '_FILTER'],
                    'paged': {'pageSize': 200}, 'timeLimit': 120,
                    'attributes': (['uid', 'cn', 'mail', 'entryUUID'] if kind == 'USER' else
                                   ['cn', 'description', 'entryUUID', 'member', 'uniqueMember', 'memberUid'])},
        'map': ({'rdn': 'uid', 'name': 'uid', 'displayName': 'cn', 'email': 'mail', 'memberOf': None}
                if kind == 'USER' else {'rdn': 'entryUUID', 'name': 'entryUUID', 'displayName': 'cn',
                                       'members': 'member', 'memberOf': None}),
    }
    origin = values['BACKSTAGE_ORIGIN']
    return {
        'app': {'baseUrl': origin},
        'backend': {'baseUrl': origin, 'listen': {'host': '0.0.0.0', 'port': 7007},
                    'cors': {'origin': origin, 'credentials': True},
                    'database': {'client': 'pg', 'connection': {'host': 'postgres', 'port': 5432,
                                 'user': 'backstage', 'password': '${BACKSTAGE_DB_PASSWORD}'},
                                 'knexConfig': {'pool': {'min': 0, 'max': 5}}}},
        'auth': {'environment': 'production', 'session': {'secret': '${AUTH_SESSION_SECRET}'},
                 'providers': {'oidc': {'production': {
                     'metadataUrl': 'http://keycloak:8080/sso/realms/backstage/.well-known/openid-configuration',
                     'clientId': '${AUTH_OIDC_CLIENT_ID}', 'clientSecret': '${AUTH_OIDC_CLIENT_SECRET}',
                     'callbackUrl': origin + '/api/auth/oidc/handler/frame', 'prompt': 'auto'}}}},
        'integrations': {'gitlab': [{'host': values['GITLAB_HOST'],
                        'apiBaseUrl': values['GITLAB_ORIGIN'] + '/api/v4', 'token': '${GITLAB_TOKEN}'}]},
        'techdocs': {'builder': 'external', 'publisher': {'type': 'local',
                    'local': {'publishDirectory': '/published/techdocs'}}},
        'companyAccess': {'adminUsers': ['user:corporate/' + uid.lower() for uid in admins],
                          'adminGroups': ['group:directory/' + item for item in groups]},
        'catalog': {'providers': {'ldapOrg': {'companyDirectory': {
            'target': 'ldap://ldap-relay:1389',
            'vendor': {'dnAttributeName': 'dn', 'uuidAttributeName': 'entryUUID'},
            'users': [scope('USER')], 'groups': [scope('GROUP')],
            'schedule': {'frequency': {'minutes': 15}, 'timeout': {'minutes': 10},
                         'initialDelay': {'seconds': 30}},
        }}}},
    }


def verify(path):
    if path.is_symlink() or not path.is_dir():
        raise ValueError('Expected a real release directory')
    manifest = json.loads((path / 'manifest.json').read_text())
    for name, expected in manifest['files'].items():
        if name not in ('compose.yaml', 'app-config.runtime.yaml', 'postgres-init.sh', 'stunnel.conf'):
            raise ValueError('Unexpected file in release manifest')
        item = path / name
        if item.is_symlink() or hashlib.sha256(item.read_bytes()).hexdigest() != expected:
            raise ValueError('Release contents changed: ' + name)
    if set(manifest['files']) != {'compose.yaml', 'app-config.runtime.yaml', 'postgres-init.sh', 'stunnel.conf'}:
        raise ValueError('Incomplete release manifest')
    compose = json.loads((path / 'compose.yaml').read_text())
    for service, name, target in (
        ('postgres', 'postgres-init.sh', '/docker-entrypoint-initdb.d/10-roles.sh'),
        ('ldap-relay', 'stunnel.conf', '/etc/stunnel/stunnel.conf'),
    ):
        source = next(volume.split(':')[0] for volume in compose['services'][service]['volumes']
                      if volume.split(':')[1] == target)
        if (path / source).read_bytes() != (path / name).read_bytes():
            raise ValueError('Bound configuration differs from release snapshot: ' + name)
    for service in ('backstage', 'keycloak', 'ldap-relay', 'postgres'):
        image = manifest['images'][service]
        if compose['services'][service]['image'] != image:
            raise ValueError('Image does not match release manifest')
        output('docker', 'image', 'inspect', image)
    run('docker', 'compose', '--project-name', 'backstage', '--project-directory', str(path),
        '--env-file', str(ENV), '-f', str(path / 'compose.yaml'), 'config', '--quiet')


def select_images(number, override, values):
    current = STATE / 'current'
    if current.exists() or current.is_symlink():
        active = current.resolve(strict=True)
        if active != release_path(active.name):
            raise ValueError('Active release is outside the approved release directory')
        verify(active)
        images = json.loads((active / 'manifest.json').read_text())['images'].copy()
        if override != 'current':
            images['backstage'] = output('docker', 'image', 'inspect', '--format', '{{.Id}}',
                                        override or 'local/backstage:' + number)
        return images, active
    if override == 'current':
        raise ValueError('No active application image to reuse')
    tags = {'backstage': override or 'local/backstage:' + number,
            'postgres': 'postgres:17-trixie', 'keycloak': values['KEYCLOAK_IMAGE'],
            'ldap-relay': 'local/backstage-ldap-relay:debian13'}
    images = {service: output('docker', 'image', 'inspect', '--format', '{{.Id}}', tag)
              for service, tag in tags.items()}
    if images['keycloak'] != legacy()['keycloak_image']:
        raise ValueError('Preserve the running Keycloak image version during this migration')
    return images, None


def relay_config(values):
    host = values['LDAP_HOST']
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
        raise ValueError('LDAP_HOST must be a DNS hostname without a port or scheme')
    return ('foreground = yes\npid =\nclient = yes\nsslVersionMin = TLSv1.2\n'
            '[ldap]\naccept = 0.0.0.0:1389\nconnect = ' + host + ':' + values['LDAP_PORT'] +
            '\nsni = ' + host + '\nverifyChain = no\nverifyPeer = yes\nCAfile = /pins/server.pem\n')


def keep_unchanged_mounts(compose, temporary, previous):
    old = json.loads((previous / 'compose.yaml').read_text())
    for service, name, target in (
        ('postgres', 'postgres-init.sh', '/docker-entrypoint-initdb.d/10-roles.sh'),
        ('ldap-relay', 'stunnel.conf', '/etc/stunnel/stunnel.conf'),
    ):
        if (temporary / name).read_bytes() != (previous / name).read_bytes():
            continue
        source, destination, mode = next(volume.split(':') for volume in old['services'][service]['volumes']
                                          if volume.split(':')[1] == target)
        source = str((previous / source).resolve())
        compose['services'][service]['volumes'] = [
            source + ':' + destination + ':' + mode if volume.split(':')[1] == target else volume
            for volume in compose['services'][service]['volumes']
        ]


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage', 'verify', 'activate'))
    parser.add_argument('number')
    parser.add_argument('--image', help='Use current to reuse the active application image, or give a built local image')
    args = parser.parse_args()
    path = release_path(args.number)
    if args.action == 'stage':
        values = read_env()
        if path.exists():
            raise ValueError('Release exists; choose the next number')
        source = SOURCE / 'deploy/backstage'
        compose = json.loads((source / 'compose.yaml').read_text())
        images, previous = select_images(args.number, args.image, values)
        for service, image in images.items():
            compose['services'][service]['image'] = image
        compose['services']['keycloak']['environment']['KC_HOSTNAME'] = values['BACKSTAGE_ORIGIN'] + '/sso'
        temporary = path.with_name('.' + path.name + '.staging')
        temporary.mkdir(mode=0o755)
        try:
            (temporary / 'app-config.runtime.yaml').write_text(json.dumps(settings(values), indent=2) + '\n')
            shutil.copyfile(source / 'postgres-init.sh', temporary / 'postgres-init.sh')
            (temporary / 'stunnel.conf').write_text(relay_config(values))
            if previous:
                keep_unchanged_mounts(compose, temporary, previous)
            (temporary / 'compose.yaml').write_text(json.dumps(compose, indent=2) + '\n')
            files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in temporary.iterdir()}
            (temporary / 'manifest.json').write_text(json.dumps({'release': args.number, 'images': images,
                                                                'files': files}, indent=2) + '\n')
            for item in temporary.iterdir():
                item.chmod(0o644)
            verify(temporary)
            temporary.rename(path)
        except BaseException:
            shutil.rmtree(temporary)
            raise
        print('Staged and verified', path, '; active release was not changed')
    else:
        verify(path)
        if args.action == 'activate':
            link = STATE / '.current.next'
            link.symlink_to(path)
            os.replace(link, STATE / 'current')
            print('Activated', path, '; run backstage-compose up to recreate the selected containers')
        else:
            print('Verified', path)


if __name__ == '__main__':
    main()
```

### `deploy/backstage/verify.py`

```bash
nano /home/debian/proj/backstage-poc/deploy/backstage/verify.py
```

<!-- source:deploy/backstage/verify.py -->
```python
"""Verify local release selection, HTTPS and private OIDC discovery; print no secrets."""
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit
from common import CONFIG, STATE, output, read_env, require_root
from release import verify


def wait_for_https(origin, resource):
    public = urlsplit(origin)
    command = ['curl', '-q', '--noproxy', '*', '--silent', '--show-error', '--max-time', '10',
               '--cacert', str(CONFIG / 'certs/caddy-root.crt'), '--connect-to',
               f'{public.hostname}:{public.port or 443}:127.0.0.1:443',
               '--output', '/dev/null', '--write-out', '%{http_code}', origin + resource]
    deadline = time.monotonic() + 120
    while True:
        result = subprocess.run(command, text=True, capture_output=True)
        status = result.stdout.strip()
        if result.returncode == 0 and status == '200':
            return
        transient = result.returncode in (7, 28, 52, 56) or (
            result.returncode == 0 and status in ('408', '429', '500', '502', '503', '504'))
        if not transient or time.monotonic() >= deadline:
            raise ValueError('HTTPS check failed for ' + resource + ': HTTP ' + status + ' ' + result.stderr.strip())
        time.sleep(2)


def main():
    require_root()
    values = read_env()
    path = (STATE / 'current').resolve(strict=True)
    verify(path)
    manifest = json.loads((path / 'manifest.json').read_text())
    compose = json.loads((path / 'compose.yaml').read_text())
    for service in ('backstage', 'keycloak', 'ldap-relay', 'postgres'):
        identity = output('/usr/local/sbin/backstage-compose', 'ps', '-q', service)
        item = json.loads(output('docker', 'inspect', identity))[0]
        if item['Image'] != manifest['images'][service] or not item['State']['Running']:
            raise ValueError('Service is not running its selected release image: ' + service)
        if item['State'].get('OOMKilled'):
            raise ValueError('Service was OOM-killed: ' + service)
        for volume in compose['services'][service].get('volumes', []):
            source, target, *_ = volume.split(':')
            if not source.startswith(('/', './')):
                continue  # Named PostgreSQL data volume, not a host bind.
            expected = str((path / source).resolve())
            actual = next((m for m in item['Mounts'] if m['Destination'] == target), None)
            if actual is None or actual['Source'] != expected:
                raise ValueError('Service mount does not match its selected release: ' + service + ' ' + target)
        if service == 'backstage':
            if item['Config']['Cmd'][-2:] != ['--config', '/etc/backstage/app-config.runtime.yaml']:
                raise ValueError('Backstage is not loading its runtime configuration')
            mount = next(m for m in item['Mounts'] if m['Destination'] == '/etc/backstage/app-config.runtime.yaml')
            if mount['Source'] != str(path / 'app-config.runtime.yaml'):
                raise ValueError('Backstage runtime mount does not match the active release')
    origin = values['BACKSTAGE_ORIGIN']
    print('Waiting for HTTPS startup through Caddy...', flush=True)
    for resource in ('/', '/sso/realms/backstage/.well-known/openid-configuration'):
        wait_for_https(origin, resource)
    metadata = json.loads(output('/usr/local/sbin/backstage-compose', 'exec', '-T', 'backstage', 'node', '-e', '''
fetch('http://keycloak:8080/sso/realms/backstage/.well-known/openid-configuration')
  .then(async r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); console.log(JSON.stringify(await r.json())); })
  .catch(e => { console.error(e.message); process.exit(1); });
'''))
    if metadata['issuer'] != origin + '/sso/realms/backstage':
        raise ValueError('OIDC issuer does not match the public realm')
    if not metadata['authorization_endpoint'].startswith(origin + '/sso/'):
        raise ValueError('OIDC browser authorization URL is not public HTTPS')
    for key in ('token_endpoint', 'userinfo_endpoint', 'jwks_uri'):
        if not metadata[key].startswith('http://keycloak:8080/sso/'):
            raise ValueError('OIDC backchannel is not using the private service URL: ' + key)
    print('PASS: selected images/config, public HTTPS trust and private OIDC discovery')
    print('Still verify personal sign-in, ordinary/admin authorization and real repository reads in the browser')


if __name__ == '__main__':
    main()
```

### `.yarn/patches/@backstage-plugin-techdocs-react-npm-1.4.0-98c34fb1d1.patch`

```bash
nano /home/debian/proj/backstage-poc/.yarn/patches/@backstage-plugin-techdocs-react-npm-1.4.0-98c34fb1d1.patch
```

<!-- source:backstage/.yarn/patches/@backstage-plugin-techdocs-react-npm-1.4.0-98c34fb1d1.patch -->
```diff
diff --git a/dist/component.esm.js b/dist/component.esm.js
index ba5e64b27d52b4f25c6baa587a19753452344630..97301bbb534c035923d789c60f566331dd05544b 100644
--- a/dist/component.esm.js
+++ b/dist/component.esm.js
@@ -4,35 +4,65 @@ import { create } from 'jss';
 import { jssPreset, StylesProvider } from '@material-ui/styles';
 
 const SHADOW_DOM_STYLE_LOAD_EVENT = "TECH_DOCS_SHADOW_DOM_STYLE_LOAD";
-const useShadowDomStylesEvents = (element) => {
+
+const useShadowDomStylesEvents = element => {
   useEffect(() => {
-    if (!element) {
-      return () => {
-      };
-    }
+    if (!element) return () => {};
+
     const styles = Array.from(
-      element.querySelectorAll(
-        'head > link[rel="stylesheet"]'
-      )
-    ).filter((style) => !style.sheet);
-    let count = styles.length;
-    const event = new CustomEvent(SHADOW_DOM_STYLE_LOAD_EVENT);
-    if (!count) {
-      element.dispatchEvent(event);
-      return () => {
-      };
-    }
-    const handleLoad = () => {
-      if (--count === 0) {
-        element.dispatchEvent(event);
-      }
+      element.querySelectorAll('head > link[rel="stylesheet"]'),
+    );
+
+    const pending = new Set(
+      styles.filter(link => !link.sheet),
+    );
+
+    let notified = false;
+    let timer;
+
+    const notify = () => {
+      if (notified || pending.size > 0) return;
+
+      notified = true;
+      clearInterval(timer);
+
+      element.dispatchEvent(
+        new CustomEvent(SHADOW_DOM_STYLE_LOAD_EVENT),
+      );
     };
-    styles.forEach((style) => {
-      style.addEventListener("load", handleLoad);
+
+    const onLoad = event => {
+      pending.delete(event.currentTarget);
+      notify();
+    };
+
+    const onError = event => {
+      const link = event.currentTarget;
+      console.error('TechDocs stylesheet failed:', link.href);
+      pending.delete(link);
+      notify();
+    };
+
+    styles.forEach(link => {
+      link.addEventListener('load', onLoad);
+      link.addEventListener('error', onError);
     });
+
+    // Recover if the browser missed a load event.
+    timer = setInterval(() => {
+      for (const link of pending) {
+        if (link.sheet) pending.delete(link);
+      }
+      notify();
+    }, 50);
+
+    notify();
+
     return () => {
-      styles.forEach((style) => {
-        style.removeEventListener("load", handleLoad);
+      clearInterval(timer);
+      styles.forEach(link => {
+        link.removeEventListener('load', onLoad);
+        link.removeEventListener('error', onError);
       });
     };
   }, [element]);
```
