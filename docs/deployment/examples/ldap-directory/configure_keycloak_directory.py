"""Widen the existing LDAP component without recreating users or OIDC secrets."""
import argparse
from copy import deepcopy
from getpass import getpass
import importlib.util
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit
from directory_inventory import validate


def desired(provider, config):
    if provider.get('providerId') != 'ldap' or provider['id'] != config['keycloak_provider_id']:
        raise ValueError('Select the existing LDAP provider ID, not a user ID')
    current = provider.get('config', {})
    for key, expected in [('enabled', 'true'), ('editMode', 'READ_ONLY'),
                          ('authType', 'none'), ('usernameLDAPAttribute', 'uid'), ('uuidLDAPAttribute', 'entryUUID')]:
        if current.get(key) != [expected]:
            raise ValueError('Review unexpected provider setting: ' + key)
    endpoint = urlsplit(current.get('connectionUrl', [''])[0])
    if (endpoint.scheme != 'ldap' or endpoint.hostname not in ('ldap-relay', 'poc-ldap')
            or endpoint.port != 1389 or endpoint.username or endpoint.password):
        raise ValueError('Keep the tested private LDAP relay URL before widening scope')
    if config['keycloak_full_sync_seconds'] < 900:
        raise ValueError('Use a full-sync interval of at least 900 seconds on this VPS')
    result = deepcopy(provider)
    result['config'].update({
        'usersDn': [config['user_base']], 'customUserSearchFilter': [config['user_filter']],
        'searchScope': ['2'], 'startTls': ['false'], 'pagination': ['true'],
        'batchSizeForSync': [str(config['page_size'])],
        'fullSyncPeriod': [str(config['keycloak_full_sync_seconds'])], 'changedSyncPeriod': ['-1'],
        'syncRegistrations': ['false'], 'removeInvalidUsersEnabled': ['false'],
    })
    return result


def optional_profile(profile):
    result = deepcopy(profile)
    for attribute in result.get('attributes', []):
        if attribute.get('name') in ('email', 'firstName', 'lastName'):
            attribute.pop('required', None)
        if attribute.get('name') in ('username', 'email', 'firstName', 'lastName'):
            attribute.setdefault('permissions', {})['edit'] = ['admin']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default='/etc/poc/ldap-directory.json')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--apply', action='store_true')
    action.add_argument('--restore', type=Path)
    parser.add_argument('--optional-profile-fields', action='store_true',
                        help='Make LDAP email/firstName/lastName optional and user-read-only in this workforce realm')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Run with sudo; uses protected existing helper settings')
    config = validate(json.loads(Path(args.config).read_text()))
    # sudo may drop the pilot's shell exports. Newer helpers read this selector;
    # older installed helpers may have the realm edited directly in their file.
    os.environ.setdefault('POC_KEYCLOAK_REALM', config['realm'])
    spec = importlib.util.spec_from_file_location('installed_pilot', config['keycloak_helper'])
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    if helper.REALM != config['realm']:
        raise ValueError('Installed helper realm differs from the reviewed directory config')
    context = getattr(helper, 'CONTEXT', '/sso')
    origin = helper.read_env(helper.ENV)['KC_HOSTNAME'].removesuffix(context)
    admin = input('Keycloak master administrator: ').strip()
    if not admin:
        raise ValueError('Enter the current master administrator username')
    api = helper.API(origin, admin, getpass('Keycloak administrator password: '))
    root = 'admin/realms/' + quote(config['realm'], safe='')
    realm = api.request('GET', root)
    if not args.restore:
        for key in ('registrationAllowed', 'editUsernameAllowed', 'loginWithEmailAllowed', 'resetPasswordAllowed', 'verifyEmail'):
            if realm.get(key):
                raise ValueError('Keep the LDAP-only workforce realm setting disabled before widening: ' + key)
    endpoint = root + '/components/' + quote(config['keycloak_provider_id'], safe='')
    current = api.request('GET', endpoint)
    updated = desired(current, config)
    profile_endpoint = root + '/users/profile'
    if args.restore:
        previous = json.loads(args.restore.read_text())
        if previous['realm'] != config['realm'] or previous['component']['id'] != current['id']:
            raise ValueError('Rollback record belongs to another realm/provider')
        api.request('PUT', endpoint, previous['component'])
        if 'profile' in previous:
            api.request('PUT', profile_endpoint, previous['profile'])
        print('Restored the saved LDAP component; user rows and OIDC credentials were not replaced')
        return
    print(json.dumps({'realm': config['realm'], 'provider_id': current['id'],
                      'connectionUrl': updated['config']['connectionUrl'],
                      'usersDn': updated['config']['usersDn'],
                      'customUserSearchFilter': updated['config']['customUserSearchFilter'],
                      'fullSyncPeriod': updated['config']['fullSyncPeriod'],
                      'optional_profile_fields': args.optional_profile_fields}, indent=2))
    if not args.apply:
        print('PREVIEW ONLY; use --apply after the full directory audit and Backstage catalog handoff')
        return
    undo = Path('/etc/poc/ldap-directory-keycloak.before.json')
    previous = json.loads(undo.read_text()) if undo.exists() else {'realm': config['realm'], 'component': current}
    if previous['realm'] != config['realm'] or previous['component']['id'] != current['id']:
        raise ValueError('Existing rollback record belongs to another provider')
    profile = api.request('GET', profile_endpoint) if args.optional_profile_fields else None
    if profile is not None and 'profile' not in previous:
        previous['profile'] = profile
    helper.save_private(undo, json.dumps(previous, indent=2) + '\n')
    if profile is not None:
        api.request('PUT', profile_endpoint, optional_profile(profile))
    staged = deepcopy(updated)
    staged['config']['fullSyncPeriod'] = ['-1']  # First sync must pass before scheduling.
    api.request('PUT', endpoint, staged)
    verified = api.request('GET', endpoint)
    for key in ('usersDn', 'customUserSearchFilter', 'fullSyncPeriod'):
        if verified['config'].get(key) != staged['config'][key]:
            raise RuntimeError('Keycloak did not retain directory setting: ' + key)
    result = api.request('POST', root + '/user-storage/' + quote(current['id'], safe='') + '/sync?action=triggerFullSync')
    print('LDAP full-sync result:', json.dumps(result))
    if result.get('failed', 0):
        raise RuntimeError('LDAP sync reported failed users; inspect Keycloak before enabling scheduled Kiwi sync')
    api.request('PUT', endpoint, updated)
    if api.request('GET', endpoint)['config'].get('fullSyncPeriod') != updated['config']['fullSyncPeriod']:
        raise RuntimeError('Initial sync passed but Keycloak did not retain its periodic schedule')
    print('PASS: existing LDAP component widened; no user flags, client secrets or sessions were patched')


if __name__ == '__main__':
    main()
