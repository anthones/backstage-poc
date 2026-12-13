"""Offline checks for variable-driven legacy-TLS PoC configuration."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs/deployment/examples/ldap/configure-poc-runtime.py'
spec = importlib.util.spec_from_file_location('poc_runtime', SOURCE)
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix='poc custom paths ')
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.original = self.root / 'actual-platform'
        self.original.write_text('#!/bin/sh\nexec docker compose -f original.yaml "$@"\n')
        self.original.chmod(0o755)
        variables = {
            'BACKSTAGE_ORIGIN': 'https://portal.example.test', 'KEYCLOAK_PATH': '/identity',
            'IDENTITY_DIR': str(self.root / 'idp-dir'), 'IDENTITY_CONFIG_DIR': str(self.root / 'idp-config'),
            'STATE_DIR': str(self.root / 'state'), 'IDENTITY_ENV': str(self.root / 'private/idp.env'),
            'LDAP_PIN_CERT': str(self.root / 'ldap.pem'), 'HTTPS_PIN_CERT': str(self.root / 'https.pem'),
            'LDAP_URL': 'ldaps://directory.example.test:1636', 'KEYCLOAK_SERVICE': 'actual-idp',
            'LDAP_RELAY_SERVICE': 'actual-tunnel', 'LDAP_RELAY_IMAGE': 'local/test-relay:pinned',
            'LDAP_RELAY_ALIAS': 'internal-directory', 'LDAP_RELAY_PORT': '1389',
            'LDAP_RELAY_HOST_PORT': '11389', 'KIWI_NETWORK': 'real-kiwi-net',
            'DOCKER_NETWORK': 'real-platform-net', 'TOOLS_DIR': str(SOURCE.parent),
            'PG_SERVICE': 'actual-db', 'IDENTITY_DB': 'identity_store', 'IDENTITY_DB_USER': 'identity_role',
            'KEYCLOAK_IMAGE': 'quay.io/keycloak/keycloak:26.8.2', 'KEYCLOAK_PORT': '18180',
            'KEYCLOAK_ALIAS': 'internal-idp', 'IDENTITY_COMPOSE': str(self.root / 'identity-wrapper'),
            'IDENTITY_PROJECT': 'custom-identity', 'BACKSTAGE_COMPOSE': str(self.original),
            'BACKSTAGE_SERVICE': 'actual-portal', 'RELEASE_ROOT': str(self.root / 'releases'),
            'BACKSTAGE_IMAGE_REPOSITORY': 'local/portal', 'BACKSTAGE_CONFIG': str(self.root / 'private/oidc.yaml'),
            'BACKSTAGE_CONFIG_TARGET': '/custom/config/oidc.yaml', 'OIDC_ENV': str(self.root / 'private/oidc.env'),
            'OIDC_COMPOSE': str(self.root / 'oidc-layer.yaml'), 'PUBLISHED_TARGET': '/custom/published',
            'CADDY_ACCESS_SNIPPET': 'actual_access', 'BACKSTAGE_PORT': '17007',
            'KIWI_COMPOSE': str(self.root / 'kiwi-wrapper'), 'KIWI_SERVICE': 'actual-tcms',
            'LDAP_USER_BASE': 'dc=example,dc=test',
        }
        self.environment = {'POC_' + key: value for key, value in variables.items()}
        self.patch_env = patch.dict(os.environ, self.environment)
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        Path(variables['KIWI_COMPOSE']).write_text('#!/bin/sh\nexec docker compose -f kiwi.yaml "$@"\n')

    def render(self):
        inspected = [{'Config': {'Cmd': ['node', 'custom-server', '--config', 'custom-base.yaml'],
                                 'Image': 'local/old-portal:old'}, 'Image': 'sha256:old'}]
        with patch.object(runtime.subprocess, 'run') as openssl, \
             patch.object(runtime.subprocess, 'check_output', side_effect=['CID\n', json.dumps(inspected)]), \
             patch.object(runtime, 'getpass', side_effect=['DB-SECRET', 'ADMIN-SECRET', 'ADMIN-SECRET']), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            runtime.render()
        self.assertNotIn('SECRET', output.getvalue())
        return openssl

    def test_custom_names_paths_and_pinned_relay(self):
        openssl = self.render()
        self.assertEqual(openssl.call_count, 2)
        compose = json.loads((self.root / 'idp-dir/compose.yaml').read_text())
        self.assertEqual(set(compose['services']), {'actual-idp', 'actual-tunnel'})
        self.assertEqual(compose['services']['actual-idp']['environment']['KC_DB_URL'],
                         'jdbc:postgresql://actual-db:5432/identity_store')
        self.assertEqual(compose['services']['actual-idp']['environment']['KC_HOSTNAME_BACKCHANNEL_DYNAMIC'], 'true')
        self.assertEqual(compose['services']['actual-idp']['ports'], ['127.0.0.1:18180:8080'])
        self.assertEqual(compose['networks']['kiwi']['name'], 'real-kiwi-net')
        tunnel = (self.root / 'idp-config/stunnel.conf').read_text()
        self.assertIn('verifyPeer = yes', tunnel)
        self.assertIn('verifyChain = no', tunnel)
        self.assertIn('connect = directory.example.test:1636', tunnel)
        self.assertNotIn('verifyPeer = no', tunnel)
        auth_path = self.root / 'private/oidc.yaml'
        self.assertTrue(json.loads(auth_path.read_text())['permission']['enabled'])
        self.assertEqual(stat.S_IMODE(auth_path.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE((self.root / 'private/idp.env').stat().st_mode), 0o600)
        overlay = json.loads((self.root / 'oidc-layer.yaml').read_text())
        portal = overlay['services']['actual-portal']
        self.assertEqual(portal['command'][:4], ['node', 'custom-server', '--config', 'custom-base.yaml'])
        self.assertEqual(portal['command'][-2:], ['--config', '/custom/config/oidc.yaml'])
        self.assertNotIn('NODE_TLS_REJECT_UNAUTHORIZED', str(overlay))
        with contextlib.redirect_stdout(io.StringIO()):
            runtime.select(True)
            self.assertIn('oidc-layer.yaml', self.original.read_text())
            runtime.select(False)
        self.assertIn('original.yaml', self.original.read_text())

    def test_kiwi_relay_preserves_existing_eligibility(self):
        self.render()
        with contextlib.redirect_stdout(io.StringIO()):
            runtime.kiwi_relay()
        layer = json.loads((self.root / 'state/kiwi-relay.override.yaml').read_text())
        env = layer['services']['actual-tcms']['environment']
        self.assertEqual(env['LDAP_TRANSPORT'], 'relay')
        self.assertEqual(env['LDAP_URL'], 'ldap://internal-directory:1389')
        self.assertEqual(env['LDAP_SEARCH_BASE'], 'dc=example,dc=test')
        self.assertNotIn('LDAP_REQUIRED_FILTER', env)

    def test_caddy_ca_mode_does_not_require_https_leaf_pin(self):
        ca = str(self.root / 'Caddy root.crt')
        with patch.dict(os.environ, POC_HTTPS_CA_CERT=ca, POC_HTTPS_PIN_CERT=''):
            openssl = self.render()
        self.assertEqual(openssl.call_args_list[1].args[0],
                         ['openssl', 'x509', '-in', ca, '-noout'])


class HTTPSHelperTests(unittest.TestCase):
    def invoke(self, ca='', status=0):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / 'curl.args'
            script = '''
source "$POC_COMMON_FILE"
poc_sudo() { printf '%s\\n' "$@" > "$POC_CALL_LOG"; return "$POC_TEST_CURL_STATUS"; }
curl() { printf '%s\\n' "$@" > "$POC_CALL_LOG"; return "$POC_TEST_CURL_STATUS"; }
poc_https_pin() { printf '%s\\n' 'sha256//test-only'; }
poc_https --connect-to portal:443:127.0.0.1:443 https://portal/sso/realms/master/.well-known/openid-configuration
'''
            result = subprocess.run(['bash', '-c', script], capture_output=True, text=True,
                env={**os.environ, 'POC_COMMON_FILE': str(SOURCE.parent / 'poc-common.sh'),
                     'POC_CALL_LOG': str(log), 'POC_TEST_CURL_STATUS': str(status),
                     'POC_HTTPS_CA_CERT': ca})
            return result, log.read_text().splitlines()

    def test_ca_mode_verifies_chain_and_preserves_arguments(self):
        result, args = self.invoke('/private/Caddy root.crt')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(args[:2], ['curl', '-q'])
        self.assertEqual(args[args.index('--cacert') + 1], '/private/Caddy root.crt')
        self.assertNotIn('--insecure', args)
        self.assertNotIn('--pinnedpubkey', args)
        self.assertEqual(args[-3:], ['--connect-to', 'portal:443:127.0.0.1:443',
                                    'https://portal/sso/realms/master/.well-known/openid-configuration'])

    def test_ca_validation_failure_does_not_fall_back_to_insecure(self):
        result, args = self.invoke('/wrong/root.crt', status=60)
        self.assertEqual(result.returncode, 60)
        self.assertIn('--cacert', args)
        self.assertNotIn('--insecure', args)

    def test_explicit_pin_mode_remains_available(self):
        result, args = self.invoke()
        self.assertEqual(result.returncode, 0)
        self.assertIn('--insecure', args)
        self.assertEqual(args[args.index('--pinnedpubkey') + 1], 'sha256//test-only')
        self.assertNotIn('--cacert', args)


if __name__ == '__main__':
    unittest.main()
