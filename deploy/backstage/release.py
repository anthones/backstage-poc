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
                                 'user': 'backstage', 'password': '${BACKSTAGE_DB_PASSWORD}',
                                 'max': 5}}},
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
    for service in ('backstage', 'keycloak', 'ldap-relay', 'postgres'):
        image = manifest['images'][service]
        if compose['services'][service]['image'] != image:
            raise ValueError('Image does not match release manifest')
        output('docker', 'image', 'inspect', image)
    run('docker', 'compose', '--project-name', 'backstage', '--project-directory', str(path),
        '--env-file', str(ENV), '-f', str(path / 'compose.yaml'), 'config', '--quiet')


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage', 'verify', 'activate'))
    parser.add_argument('number')
    parser.add_argument('--image', help='Reuse an already-built local image for a config-only release')
    args = parser.parse_args()
    path = release_path(args.number)
    if args.action == 'stage':
        values = read_env()
        if path.exists():
            raise ValueError('Release exists; choose the next number')
        source = SOURCE / 'deploy/backstage'
        compose = json.loads((source / 'compose.yaml').read_text())
        images = {'backstage': args.image or 'local/backstage:' + args.number,
                  'postgres': 'postgres:17-trixie', 'keycloak': values['KEYCLOAK_IMAGE'],
                  'ldap-relay': 'local/backstage-ldap-relay:debian13'}
        images = {service: output('docker', 'image', 'inspect', '--format', '{{.Id}}', tag)
                  for service, tag in images.items()}
        if images['keycloak'] != legacy()['keycloak_image']:
            raise ValueError('Preserve the running Keycloak image version during this migration')
        for service, image in images.items():
            compose['services'][service]['image'] = image
        compose['services']['keycloak']['environment']['KC_HOSTNAME'] = values['BACKSTAGE_ORIGIN'] + '/sso'
        temporary = path.with_name('.' + path.name + '.staging')
        temporary.mkdir(mode=0o755)
        try:
            (temporary / 'compose.yaml').write_text(json.dumps(compose, indent=2) + '\n')
            (temporary / 'app-config.runtime.yaml').write_text(json.dumps(settings(values), indent=2) + '\n')
            shutil.copyfile(source / 'postgres-init.sh', temporary / 'postgres-init.sh')
            host = values['LDAP_HOST']
            if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
                raise ValueError('LDAP_HOST must be a DNS hostname without a port or scheme')
            (temporary / 'stunnel.conf').write_text(
                'foreground = yes\npid =\nclient = yes\nsslVersionMin = TLSv1.2\n'
                '[ldap]\naccept = 0.0.0.0:1389\nconnect = ' + host + ':' + values['LDAP_PORT'] +
                '\nsni = ' + host + '\nverifyChain = no\nverifyPeer = yes\nCAfile = /pins/server.pem\n')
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
