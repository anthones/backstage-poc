#!/usr/bin/env python3
"""Render this PoC's files using exported POC_* variables. No cloud/backup setup."""
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from urllib.parse import urlsplit


def var(name):
    value = os.environ.get('POC_' + name, '')
    if not value or 'REPLACE_WITH' in value or '\n' in value or '\r' in value:
        raise RuntimeError('Set POC_' + name + ' in your operator profile')
    return value


def private(path, text):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as handle:
        handle.write(text)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def wrapper(path, arguments):
    private(path, '#!/bin/sh\nset -eu\nexec ' + shlex.join(arguments) + ' "$@"\n')
    Path(path).chmod(0o755)


def render():
    origin = var('BACKSTAGE_ORIGIN').rstrip('/')
    parsed = urlsplit(origin)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.path or parsed.query or parsed.fragment:
        raise RuntimeError('POC_BACKSTAGE_ORIGIN must be an HTTPS origin without a path')
    context = var('KEYCLOAK_PATH').rstrip('/')
    if not context.startswith('/'):
        raise RuntimeError('POC_KEYCLOAK_PATH must start with /')
    directory = Path(var('IDENTITY_DIR'))
    directory.mkdir(parents=True, exist_ok=True)
    config_dir = Path(var('IDENTITY_CONFIG_DIR'))
    config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_dir = Path(var('STATE_DIR'))
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    https_trust = 'HTTPS_CA_CERT' if os.environ.get('POC_HTTPS_CA_CERT') else 'HTTPS_PIN_CERT'
    for name in ('LDAP_PIN_CERT', https_trust):
        subprocess.run(['openssl', 'x509', '-in', var(name), '-noout'], check=True)
    ldap = urlsplit(var('LDAP_URL'))
    if ldap.scheme != 'ldaps' or not ldap.hostname:
        raise RuntimeError('POC_LDAP_URL must use ldaps://')
    port = ldap.port or 636
    host = '[' + ldap.hostname + ']' if ':' in ldap.hostname else ldap.hostname
    relay_config = ('foreground = yes\npid =\nclient = yes\nsslVersionMin = TLSv1.2\n'
                    '[ldap]\naccept = 0.0.0.0:' + var('LDAP_RELAY_PORT') + '\nconnect = '
                    + host + ':' + str(port) + '\nsni = ' + ldap.hostname
                    + '\nverifyChain = no\nverifyPeer = yes\nCAfile = /pins/server.pem\n')
    # Public peer certificate is the identity pin; legacy CA constraints are not used.
    private(config_dir / 'stunnel.conf', relay_config)
    (config_dir / 'stunnel.conf').chmod(0o644)
    env_path = Path(var('IDENTITY_ENV'))
    if env_path.exists():
        values = dict(line.split('=', 1) for line in env_path.read_text().splitlines()
                      if line and not line.startswith('#') and '=' in line)
        if values.get('KC_HOSTNAME') != origin + context or not values.get('KC_DB_PASSWORD'):
            raise RuntimeError('Existing identity env differs; inspect it before changing origins/passwords')
    else:
        password = getpass('Existing identity database-role password: ')
        admin = getpass('Choose bootstrap-admin password: ')
        if not password or not admin or admin != getpass('Repeat bootstrap-admin password: '):
            raise RuntimeError('Passwords are empty or administrator confirmation differs')
        if any('\n' in value or '\r' in value for value in (password, admin)):
            raise RuntimeError('Passwords must be single-line')
        values = {'KC_DB_PASSWORD': password, 'KC_BOOTSTRAP_ADMIN_PASSWORD': admin,
                  'KC_HOSTNAME': origin + context}
        private(env_path, ''.join(key + '=' + value + '\n' for key, value in values.items()))
    kc = var('KEYCLOAK_SERVICE')
    relay = var('LDAP_RELAY_SERVICE')
    networks = {'application': {'external': True, 'name': var('DOCKER_NETWORK')}}
    relay_networks = {'application': {'aliases': [var('LDAP_RELAY_ALIAS')]}}
    kiwi_network = var('KIWI_NETWORK')
    if kiwi_network != var('DOCKER_NETWORK'):
        networks['kiwi'] = {'external': True, 'name': kiwi_network}
        relay_networks['kiwi'] = {'aliases': [var('LDAP_RELAY_ALIAS')]}
    environment = {
        'KC_DB': 'postgres', 'KC_DB_URL': 'jdbc:postgresql://' + var('PG_SERVICE') + ':5432/' + var('IDENTITY_DB'),
        'KC_DB_USERNAME': var('IDENTITY_DB_USER'), 'KC_DB_POOL_INITIAL_SIZE': '1',
        'KC_DB_POOL_MIN_SIZE': '1', 'KC_DB_POOL_MAX_SIZE': '5', 'KC_HTTP_ENABLED': 'true',
        'KC_HTTP_RELATIVE_PATH': context, 'KC_HOSTNAME_BACKCHANNEL_DYNAMIC': 'true',
        'KC_PROXY_HEADERS': 'xforwarded', 'JAVA_OPTS_KC_HEAP': '-Xms128m -Xmx512m',
    }
    if values.get('KC_BOOTSTRAP_ADMIN_PASSWORD'):
        environment['KC_BOOTSTRAP_ADMIN_USERNAME'] = 'bootstrap-admin'
    compose = {'services': {
        relay: {'image': var('LDAP_RELAY_IMAGE'), 'build': {'context': str(Path(var('TOOLS_DIR')) / 'ldap-relay')},
                'volumes': [str(config_dir / 'stunnel.conf') + ':/etc/stunnel/stunnel.conf:ro',
                            var('LDAP_PIN_CERT') + ':/pins/server.pem:ro'],
                'ports': ['127.0.0.1:' + var('LDAP_RELAY_HOST_PORT') + ':' + var('LDAP_RELAY_PORT')],
                'networks': relay_networks, 'mem_limit': '64m', 'init': True, 'restart': 'unless-stopped'},
        kc: {'image': var('KEYCLOAK_IMAGE'), 'command': ['start', '--cache=local'],
             'env_file': [{'path': str(env_path), 'format': 'raw'}], 'environment': environment,
             'ports': ['127.0.0.1:' + var('KEYCLOAK_PORT') + ':8080'],
             'networks': {'application': {'aliases': [var('KEYCLOAK_ALIAS')]}},
             'mem_limit': '1g', 'init': True, 'restart': 'unless-stopped'},
    }, 'networks': networks}
    private(directory / 'compose.yaml', json.dumps(compose, indent=2) + '\n')
    wrapper(var('IDENTITY_COMPOSE'), ['docker', 'compose', '--project-name', var('IDENTITY_PROJECT'),
                                    '--project-directory', str(directory), '-f', str(directory / 'compose.yaml')])
    state_path = state_dir / 'rollout.json'
    if not state_path.exists():
        base_wrapper = state_dir / 'backstage-compose.base'
        source_wrapper = os.environ.get('POC_ORIGINAL_BACKSTAGE_COMPOSE') or var('BACKSTAGE_COMPOSE')
        if var('OIDC_COMPOSE') in Path(source_wrapper).read_text():
            raise RuntimeError('Select the pre-OIDC wrapper with POC_ORIGINAL_BACKSTAGE_COMPOSE; do not snapshot an overlay wrapper')
        shutil.copy2(source_wrapper, base_wrapper)
        base_wrapper.chmod(0o755)
        identifier = run(var('BACKSTAGE_COMPOSE'), 'ps', '-q', var('BACKSTAGE_SERVICE'))
        inspected = json.loads(run('docker', 'inspect', identifier))[0]
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        command = inspected['Config']['Cmd']
        pair = ['--config', var('BACKSTAGE_CONFIG_TARGET')]
        if command[-2:] == pair:
            command = command[:-2]
        record = {'base_wrapper': str(base_wrapper), 'command': command,
                  'old_image': inspected['Config']['Image'], 'old_image_id': inspected['Image'],
                  'release_dir': str(Path(var('RELEASE_ROOT')) / ('oidc-' + stamp)),
                  'image': var('BACKSTAGE_IMAGE_REPOSITORY') + ':oidc-' + stamp}
        private(state_path, json.dumps(record, indent=2) + '\n')
    record = json.loads(state_path.read_text())
    auth = {'auth': {'environment': 'production', 'session': {'secret': '${AUTH_SESSION_SECRET}'},
                    'providers': {'guest': None, 'oidc': {'production': {
                        'metadataUrl': '${AUTH_OIDC_METADATA_URL}', 'clientId': '${AUTH_OIDC_CLIENT_ID}',
                        'clientSecret': '${AUTH_OIDC_CLIENT_SECRET}',
                        'callbackUrl': origin + '/api/auth/oidc/handler/frame', 'prompt': 'auto',
                        'signIn': {'resolvers': [{'resolver': 'emailMatchingUserEntityProfileEmail'}]}}}}},
            'permission': {'enabled': True},
            'pocAccess': {'adminGroup': 'group:corporate/ldap-admins'}}
    private(var('BACKSTAGE_CONFIG'), json.dumps(auth, indent=2) + '\n')
    Path(var('BACKSTAGE_CONFIG')).chmod(0o644)  # Mounted into non-root Node; contains references, not secrets.
    overlay = {'services': {var('BACKSTAGE_SERVICE'): {
        'image': record['image'], 'env_file': [{'path': var('OIDC_ENV'), 'format': 'raw'}],
        'command': record['command'] + ['--config', var('BACKSTAGE_CONFIG_TARGET')],
        'volumes': [var('BACKSTAGE_CONFIG') + ':' + var('BACKSTAGE_CONFIG_TARGET') + ':ro',
                    record['release_dir'] + '/public:' + var('PUBLISHED_TARGET') + ':ro'],
    }}}
    private(var('OIDC_COMPOSE'), json.dumps(overlay, indent=2) + '\n')
    snippet = (parsed.netloc + ' {\n    import ' + var('CADDY_ACCESS_SNIPPET')
               + '\n    @sso path ' + context + ' ' + context + '/*\n'
               + '    handle @sso {\n        reverse_proxy 127.0.0.1:' + var('KEYCLOAK_PORT') + '\n    }\n'
               + '    handle {\n        @health path /.backstage/health/*\n'
               + '        respond @health 404\n        reverse_proxy 127.0.0.1:' + var('BACKSTAGE_PORT') + '\n    }\n    log\n}\n')
    private(state_dir / 'Caddy.backstage.snippet', snippet)
    print('Rendered selected paths/services. No backups, AWS, database recreation or active Backstage wrapper changes.')


def select(active):
    record = json.loads((Path(var('STATE_DIR')) / 'rollout.json').read_text())
    if active:
        wrapper(var('BACKSTAGE_COMPOSE'), [record['base_wrapper'], '-f', var('OIDC_COMPOSE')])
    else:
        shutil.copy2(record['base_wrapper'], var('BACKSTAGE_COMPOSE'))
    print('Selected OIDC overlay' if active else 'Restored original Backstage wrapper')


def kiwi_relay():
    state = Path(var('STATE_DIR'))
    base = state / 'kiwi-compose.base'
    overlay = state / 'kiwi-relay.override.yaml'
    if not base.exists():
        if str(overlay) in Path(var('KIWI_COMPOSE')).read_text():
            raise RuntimeError('Find the pre-relay Kiwi wrapper before taking a rollback copy')
        shutil.copy2(var('KIWI_COMPOSE'), base)
        base.chmod(0o755)
    environment = {
        'LDAP_TRANSPORT': 'relay', 'LDAP_RELAY_HOST': var('LDAP_RELAY_ALIAS'),
        'LDAP_URL': 'ldap://' + var('LDAP_RELAY_ALIAS') + ':' + var('LDAP_RELAY_PORT'),
        'LDAP_SEARCH_BASE': var('LDAP_USER_BASE'),
    }
    if os.environ.get('POC_KIWI_ELIGIBILITY_FILTER'):
        environment['LDAP_REQUIRED_FILTER'] = os.environ['POC_KIWI_ELIGIBILITY_FILTER']
    private(overlay, json.dumps({'services': {var('KIWI_SERVICE'): {'environment': environment}}}, indent=2) + '\n')
    wrapper(var('KIWI_COMPOSE'), [str(base), '-f', str(overlay)])
    print('Selected private pinned relay for Kiwi; existing admission filter preserved unless explicitly supplied')


if __name__ == '__main__':
    try:
        {'render': render, 'activate': lambda: select(True), 'rollback': lambda: select(False),
         'kiwi-relay': kiwi_relay}[sys.argv[1]]()
    except (KeyError, IndexError, RuntimeError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
