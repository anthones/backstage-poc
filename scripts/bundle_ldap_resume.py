"""Create a source-only LDAP resume bundle; never includes VPS secrets or backups."""
from pathlib import Path
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    'docs/deployment/backstage-openldap-resume.md',
    'docs/deployment/backstage-openldap-debug-existing.md',
    'docs/deployment/kiwitcms-ldap.md',
    'docs/deployment/ldap-full-directory-sync.md',
    'docs/deployment/ldap-admin-checklist.md',
    'docs/deployment/examples/ldap-directory/directory.example.json',
    'docs/deployment/examples/ldap-directory/directory_inventory.py',
    'docs/deployment/examples/ldap-directory/configure_keycloak_directory.py',
    'docs/deployment/examples/ldap-directory/render_directory.py',
    'docs/deployment/examples/ldap-directory/ldapDirectoryTransforms.ts.example',
    'docs/deployment/examples/ldap-directory/oidcUidProvider.ts.example',
    'docs/deployment/examples/ldap-directory/sync-kiwi-directory.sh',
    'docs/deployment/examples/ldap-directory/kiwi-directory-sync.service',
    'docs/deployment/examples/ldap-directory/kiwi-directory-sync.timer',
    'scripts/test_directory_sync.py',
    'scripts/test_directory_sync.cjs',
    'docs/deployment/examples/ldap/poc.env.sh.example',
    'docs/deployment/examples/ldap/poc-common.sh',
    'docs/deployment/examples/ldap/compose.oidc-config-repair.yaml',
    'docs/deployment/examples/ldap/configure-poc-runtime.py',
    'docs/deployment/examples/ldap/start-keycloak-shared.sh',
    'docs/deployment/examples/ldap/configure-keycloak-pilot.py',
    'docs/deployment/examples/ldap/corporateSignIn.tsx.example',
    'docs/deployment/examples/ldap/ldapAdminPolicy.ts.example',
    'docs/deployment/examples/ldap/resolve-directory-users.py',
    'docs/deployment/examples/ldap/kiwi-admins.py',
    'docs/deployment/examples/ldap/ldap-relay/Dockerfile',
    'docs/deployment/examples/kiwitcms-ldap/local_settings.py',
    'docs/deployment/examples/kiwitcms-ldap/tcms/kiwi_auth/ldap.py',
    'scripts/test_keycloak_pilot_helper.py',
    'scripts/test_poc_runtime.py',
    'scripts/test_kiwi_ldap_example.py',
    'scripts/test_poc_directory_admins.py',
    'scripts/test_ldap_admin_policy.cjs',
    'scripts/bundle_ldap_resume.py',
]


if __name__ == '__main__':
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/backstage-openldap-resume.tar.gz')
    with tarfile.open(destination, 'w:gz') as archive:
        for name in FILES:
            archive.add(ROOT / name, arcname=name, recursive=False)
    print(f'Created {destination} ({len(FILES)} reviewed source files)')
