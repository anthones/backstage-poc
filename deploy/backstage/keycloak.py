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
