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
