"""Render additive, non-secret full-directory config for the approved VPS."""
import json
from pathlib import Path
import subprocess
import sys
from directory_inventory import UID, validate


def render(config, command):
    admins = config['backstage_admin_uids']
    if any(not UID.fullmatch(uid) for uid in admins):
        raise ValueError('Use approved personal UIDs for backstage_admin_uids')
    import uuid
    admin_groups = [str(uuid.UUID(item)) for item in config['backstage_admin_group_uuids']]
    settings = {
        'auth': {'environment': 'production', 'providers': {'oidc': {'production': {'signIn': None}}}},
        'permission': {'enabled': True},
        'pocAccess': {'adminUsers': ['user:corporate/' + uid.lower() for uid in admins],
                      'adminGroups': ['group:directory/' + gid for gid in admin_groups]},
        'catalog': {'providers': {'ldapOrg': {'companyDirectory': {
            'target': 'ldap://ldap-relay:1389',
            'vendor': {'dnAttributeName': 'dn', 'uuidAttributeName': 'entryUUID'},
            'users': [{'dn': config['user_base'], 'options': {
                'scope': 'sub', 'filter': config['user_filter'],
                'attributes': ['uid', 'cn', 'mail', 'entryUUID'],
                'paged': {'pageSize': config['page_size']}, 'sizeLimit': config['maximum_users'] + 1,
                'timeLimit': 120},
                'set': {'metadata.namespace': 'corporate'},
                'map': {'rdn': 'uid', 'name': 'uid', 'displayName': 'cn', 'email': 'mail', 'memberOf': None}}],
            'groups': [{'dn': config['group_base'], 'options': {
                'scope': 'sub', 'filter': config['group_filter'],
                'attributes': ['cn', 'description', 'entryUUID', 'member', 'uniqueMember', 'memberUid'],
                'paged': {'pageSize': config['page_size']}, 'sizeLimit': config['maximum_groups'] + 1,
                'timeLimit': 120},
                'set': {'metadata.namespace': 'directory'},
                'map': {'rdn': 'entryUUID', 'name': 'entryUUID', 'displayName': 'cn', 'members': 'member', 'memberOf': None}}],
            'schedule': {'frequency': {'minutes': 15}, 'timeout': {'minutes': 10},
                         'initialDelay': {'seconds': 30}},
        }}}},
    }
    target = '/etc/backstage/app-config.directory.yaml'
    pair = ['--config', target]
    if command[-2:] == pair:
        command = command[:-2]
    if target in command:
        raise ValueError('Review the existing directory config order before adding another layer')
    backstage = {'services': {'backstage': {
        'image': config['backstage_image'], 'command': [*command, *pair],
        'volumes': ['/etc/poc/app-config.directory.yaml:' + target + ':ro'],
    }}}
    kiwi = {'services': {'web': {'environment': {
        'LDAP_SEARCH_BASE': config['user_base'], 'LDAP_REQUIRED_FILTER': config['user_filter'],
    }}}}
    return settings, backstage, kiwi


if __name__ == '__main__':
    config = validate(json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else '/etc/poc/ldap-directory.json').read_text()))
    container = subprocess.check_output(['/usr/local/sbin/acme-compose', 'ps', '-q', 'backstage'], text=True).strip()
    running = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]
    documents = render(config, running['Config']['Cmd'])
    for name, data in zip(('app-config.directory.yaml', 'compose.directory-backstage.yaml', 'compose.directory-kiwi.yaml'), documents):
        path = Path('/etc/poc') / name
        path.write_text(json.dumps(data, indent=2) + '\n')
        path.chmod(0o644)  # Values/refs only, no credentials. Node needs config readability.
        print('Rendered', path)
