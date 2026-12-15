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
