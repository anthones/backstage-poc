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
