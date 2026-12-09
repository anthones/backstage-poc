"""Offline regression checks for the Backstage continuation's Admin REST helper.

Run: python3 scripts/test_keycloak_pilot_helper.py
No VPS/network access, credentials, database or third-party packages required.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

SOURCE = Path(__file__).resolve().parents[1] / 'docs/deployment/examples/ldap/configure-keycloak-pilot.py'
spec = importlib.util.spec_from_file_location('keycloak_pilot', SOURCE)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
ORIGIN = 'https://catalog.example.test'


class FakeAPI:
    def __init__(self):
        self.realm = None
        self.components = []
        self.client = None
        self.user = {'id': 'pilot-id', 'username': 'alice', 'enabled': True,
                     'email': 'alice@example.test', 'firstName': 'Alice', 'lastName': 'Example',
                     'emailVerified': False}
        self.sync_failed = False
        self.collision = False
        self.serial = 0
        self.username = 'bootstrap-admin'

    def request(self, method, path, data=None, **kwargs):
        route = urlsplit(path).path
        query = parse_qs(urlsplit(path).query)
        root = 'admin/realms/acmesecure'
        if route == 'admin/realms' and method == 'POST':
            self.realm = {'id': 'realm-id', **copy.deepcopy(data)}
            return None
        if route == root:
            if method == 'GET':
                return copy.deepcopy(self.realm)
            self.realm.update(copy.deepcopy(data))
            return None
        if route == root + '/components':
            if method == 'GET':
                items = self.components
                for parameter, key in [('parent', 'parentId'), ('type', 'providerType'), ('name', 'name')]:
                    if parameter in query:
                        items = [item for item in items if item.get(key) == query[parameter][0]]
                return copy.deepcopy(items)
            self.serial += 1
            component = {'id': f'component-{self.serial}', **copy.deepcopy(data)}
            self.components.append(component)
            if data['providerId'] == 'ldap':
                self.user['federationLink'] = 'different-provider' if self.collision else component['id']
                self.components.append({'id': 'auto-fullname', 'name': 'full name',
                                        'providerId': 'full-name-ldap-mapper', 'parentId': component['id'],
                                        'providerType': 'org.keycloak.storage.ldap.mappers.LDAPStorageMapper'})
            return None
        if route.startswith(root + '/components/'):
            identifier = route.rsplit('/', 1)[1]
            if method == 'DELETE':
                self.components = [item for item in self.components if item['id'] != identifier]
            else:
                index = next(i for i, item in enumerate(self.components) if item['id'] == identifier)
                self.components[index] = copy.deepcopy(data)
            return None
        if '/user-storage/' in route:
            return {'added': 1, 'updated': 0, 'failed': int(self.sync_failed)}
        if route == root + '/users':
            return [copy.deepcopy(self.user)]
        if route == root + '/users/pilot-id':
            if method == 'GET':
                return copy.deepcopy(self.user)
            self.user.update(copy.deepcopy(data))
            return None
        if route == root + '/clients':
            if method == 'GET':
                return [copy.deepcopy(self.client)] if self.client else []
            self.client = {'id': 'client-id', **copy.deepcopy(data)}
            return None
        if route == root + '/clients/client-id':
            self.client.update(copy.deepcopy(data))
            return None
        if route.endswith('/default-client-scopes'):
            return [{'name': 'email'}, {'name': 'profile'}]
        if route.endswith('/client-secret'):
            return {'value': 'FAKE-CLIENT-SECRET'}
        raise AssertionError(f'Unexpected REST operation: {method} {path}')


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.secret_path = Path(self.work.name) / 'oidc.env'
        self.entity_path = Path(self.work.name) / 'pilot.yaml'
        self.patches = [patch.object(helper, 'OIDC_ENV', self.secret_path),
                        patch.object(helper, 'PILOT_ENTITY', self.entity_path),
                        patch.object(helper.subprocess, 'check_output', return_value='ldaps://ldap.example.test:636\n')]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def configure(self, api, email='alice@example.test'):
        output = io.StringIO()
        with patch('builtins.input', side_effect=['alice', email]), contextlib.redirect_stdout(output):
            helper.configure(api, ORIGIN)
        return output.getvalue()

    def test_cn_directory_and_client_configured_with_stable_secret(self):
        api = FakeAPI()
        output = self.configure(api)
        provider = next(item for item in api.components if item['providerId'] == 'ldap')
        self.assertEqual(provider['config']['authType'], ['none'])
        self.assertEqual(provider['config']['rdnLDAPAttribute'], ['cn'])
        self.assertEqual(provider['config']['usernameLDAPAttribute'], ['uid'])
        self.assertEqual(provider['config']['customUserSearchFilter'], ['(|(uid=alice))'])
        self.assertEqual(provider['config']['editMode'], ['READ_ONLY'])
        self.assertFalse(any(item['providerId'] == 'full-name-ldap-mapper' for item in api.components))
        self.assertEqual(len(api.components), 5)
        self.assertTrue(all(item['config']['read.only'] == ['true'] for item in api.components if item['providerId'] != 'ldap'))
        self.assertFalse(api.client['publicClient'])
        self.assertFalse(api.client['directAccessGrantsEnabled'])
        self.assertEqual(api.client['redirectUris'], [ORIGIN + '/api/auth/oidc/handler/frame'])
        self.assertTrue(api.user['emailVerified'])
        self.assertNotIn('FAKE-CLIENT-SECRET', output)
        original = helper.read_env(self.secret_path)
        self.configure(api)
        self.assertEqual(original['AUTH_SESSION_SECRET'], helper.read_env(self.secret_path)['AUTH_SESSION_SECRET'])
        self.assertEqual(stat.S_IMODE(self.secret_path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(self.entity_path.read_text())['metadata'], {'namespace': 'corporate', 'name': 'alice'})

    def test_unconfirmed_email_does_not_export_or_verify(self):
        api = FakeAPI()
        with self.assertRaisesRegex(RuntimeError, 'confirmation did not match'):
            self.configure(api, 'wrong@example.test')
        self.assertFalse(api.user['emailVerified'])
        self.assertIsNone(api.client)
        self.assertFalse(self.secret_path.exists())

    def test_reviewed_people_in_multiple_bases_export_admin_group(self):
        api = FakeAPI()
        api.realm = {'id': 'realm-id'}
        operator = {'id': 'operator-id', 'username': 'operator', 'enabled': True,
                    'email': 'operator@example.test', 'emailVerified': False,
                    'federationLink': 'admins-provider'}
        api.user['federationLink'] = 'users-provider'
        manifest = Path(self.work.name) / 'people.json'
        manifest.write_text(json.dumps({'users': [
            {'uid': 'alice', 'base': 'ou=users,dc=example', 'admin': False},
            {'uid': 'operator', 'base': 'ou=operators,dc=example', 'admin': True},
        ]}))
        original_request = api.request

        def request(method, path, data=None, **kwargs):
            parsed = urlsplit(path)
            if parsed.path.endswith('/users') and parse_qs(parsed.query).get('username') == ['operator']:
                return [copy.deepcopy(operator)]
            if parsed.path.endswith('/users/operator-id'):
                if method == 'PUT':
                    operator.update(data)
                    return None
                return copy.deepcopy(operator)
            return original_request(method, path, data, **kwargs)

        with patch.dict(os.environ, POC_IDENTITIES_FILE=str(manifest)), \
             patch.object(api, 'request', side_effect=request), \
             patch.object(helper, 'configure_provider', side_effect=['users-provider', 'admins-provider']) as providers, \
             patch('builtins.input', side_effect=['alice@example.test', 'operator@example.test']), \
             contextlib.redirect_stdout(io.StringIO()):
            helper.configure(api, ORIGIN)
        self.assertEqual([call.args[3:5] for call in providers.call_args_list],
                         [('ou=users,dc=example', ['alice']), ('ou=operators,dc=example', ['operator'])])
        entities = [json.loads(item) for item in self.entity_path.read_text().split('\n---\n')]
        self.assertEqual(entities[0]['spec']['memberOf'], [])
        self.assertEqual(entities[1]['spec']['memberOf'], ['group:corporate/ldap-admins'])
        self.assertEqual(entities[2]['spec']['members'], ['user:corporate/operator'])
        self.assertEqual(helper.read_env(self.secret_path)['AUTH_OIDC_METADATA_URL'],
                         'http://poc-sso:8080/sso/realms/acmesecure/.well-known/openid-configuration')

    def test_failed_sync_and_identity_collision_fail_closed(self):
        for option, message in [('sync_failed', 'LDAP sync'), ('collision', 'collides')]:
            api = FakeAPI()
            setattr(api, option, True)
            with self.assertRaisesRegex(RuntimeError, message):
                self.configure(api)
            self.assertIsNone(api.client)
            self.assertFalse(self.secret_path.exists())

    def test_other_issuer_not_overwritten(self):
        self.secret_path.write_text('AUTH_OIDC_CLIENT_ID=some-other-client\n')
        with self.assertRaisesRegex(RuntimeError, 'another issuer/client'):
            self.configure(FakeAPI())
        self.assertEqual(self.secret_path.read_text(), 'AUTH_OIDC_CLIENT_ID=some-other-client\n')

    def test_filter_escaping_and_private_raw_values(self):
        self.assertEqual(helper.ldap_escape('a*)(uid=*)\\\x00'), r'a\2a\29\28uid=\2a\29\5c\00')
        value = 'a$#"\'\\=z'
        helper.save_private(self.secret_path, 'SECRET=' + value + '\n')
        self.assertEqual(helper.read_env(self.secret_path)['SECRET'], value)
        self.assertEqual(stat.S_IMODE(self.secret_path.stat().st_mode), 0o600)

    def test_http_error_does_not_echo_secret_body(self):
        error = HTTPError(helper.BASE + 'realms/master/protocol/openid-connect/token', 401,
                          'Unauthorized', {}, io.BytesIO(b'PRIVATE-TOKEN PRIVATE-PASSWORD'))
        api = helper.API(ORIGIN, 'bootstrap-admin', 'PRIVATE-PASSWORD')
        with patch.object(helper.OPENER, 'open', side_effect=error):
            with self.assertRaises(RuntimeError) as caught:
                api.login()
        self.assertNotIn('PRIVATE', str(caught.exception))

    def test_bootstrap_cannot_retire_itself(self):
        with self.assertRaisesRegex(RuntimeError, 'permanent administrator'):
            helper.retire_bootstrap(FakeAPI(), ORIGIN)

    def test_admin_transport_stays_on_loopback_with_https_proxy_context(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"status":"ok"}'
        api = helper.API(ORIGIN, 'bootstrap-admin', 'FAKE-PASSWORD')
        api.token = 'FAKE-TOKEN'
        with patch.object(helper.OPENER, 'open', return_value=response) as transport:
            self.assertEqual(api.request('GET', 'admin/serverinfo'), {'status': 'ok'})
        request = transport.call_args.args[0]
        self.assertEqual(request.full_url, 'http://127.0.0.1:8180/sso/admin/serverinfo')
        self.assertEqual(request.get_header('Host'), 'catalog.example.test')
        self.assertEqual(request.get_header('X-forwarded-proto'), 'https')


if __name__ == '__main__':
    unittest.main()
