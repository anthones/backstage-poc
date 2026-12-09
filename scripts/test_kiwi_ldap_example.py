"""Regression checks for the deployable Kiwi LDAP example, without a directory.

Run with the example's pinned LDAP dependencies plus Django and django-guardian:
    python scripts/test_kiwi_ldap_example.py
Kiwi's package defaults are stubbed; LDAP bind/search uses ldap3's mock directory.
"""
import atexit
import asyncio
import importlib
import os
from pathlib import Path
import runpy
import ssl
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'docs/deployment/examples/kiwitcms-ldap'
WORK = tempfile.TemporaryDirectory(prefix='kiwi-ldap-test-')
atexit.register(WORK.cleanup)
os.environ.update(KIWI_FQDN='tcms.example.test', LDAP_URL='ldaps://ldap.example.test:636',
                  LDAP_SEARCH_BASE='dc=ntp,dc=local',
                  # A stale template must not override the discovered CN DN.
                  LDAP_USER_DN_TEMPLATE='uid={username},ou=people,dc=ntp,dc=local',
                  LDAP_REQUIRED_FILTER='(description=kiwi-approved)')
for name, location in [('tcms', EXAMPLE / 'tcms'), ('tcms.kiwi_auth', EXAMPLE / 'tcms/kiwi_auth'),
                       ('tcms.settings', EXAMPLE / 'tcms/settings')]:
    package = types.ModuleType(name)
    package.__path__ = [str(location)]
    sys.modules[name] = package
common = types.ModuleType('tcms.settings.common')
common.INSTALLED_APPS = ['django.contrib.auth', 'django.contrib.contenttypes', 'guardian']
common.MIDDLEWARE = []
common.TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': []}]
sys.modules[common.__name__] = common
real_exists = os.path.exists
# The production CA mount is unavailable here; TLS configuration is checked below.
with patch('ldap3.core.tls.path.exists', side_effect=lambda p: p == '/Kiwi/ldap-ca.pem' or real_exists(p)):
    config = runpy.run_path(str(EXAMPLE / 'local_settings.py'))
from django.conf import settings
settings.configure(**{k: v for k, v in config.items() if k.isupper()}, SECRET_KEY='test-only',
                   DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3',
                                         'NAME': str(Path(WORK.name) / 'test.sqlite3')}})
import django
django.setup()
from django.core.management import call_command
from django.contrib.auth import authenticate, aauthenticate, get_user_model, get_backends
from django.utils.module_loading import import_string
import ldap3
RealConnection = ldap3.Connection
DN = 'cn=AliceExample,ou=users,dc=ntp,dc=local'


def directory(pool, **kwargs):
    connection = RealConnection(ldap3.Server('mock'), client_strategy=ldap3.MOCK_SYNC, **kwargs)
    connection.strategy.add_entry(DN, {'objectClass': ['inetOrgPerson'], 'uid': 'alice',
                                      'sn': 'Example', 'givenName': 'Alice',
                                      'description': 'kiwi-approved', 'userPassword': 'secret'})
    return connection


class LDAPExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command('migrate', verbosity=0)
        cls.module = importlib.import_module('tcms.kiwi_auth.ldap')

    def test_package_paths_and_tls(self):
        expected = ['tcms.kiwi_auth.ldap.LDAPOnlyBackend',
                    'tcms.kiwi_auth.ldap.ObjectPermissionsOnlyBackend']
        self.assertEqual(settings.AUTHENTICATION_BACKENDS, expected)
        self.assertEqual(len(get_backends()), 2)
        self.assertIs(import_string(expected[0]), self.module.LDAPOnlyBackend)
        self.assertEqual(settings.LDAP_AUTH_CONNECT_ARGS['tls'].validate, ssl.CERT_REQUIRED)
        self.assertEqual(settings.LDAP_AUTH_CONNECT_ARGS['tls'].ca_certs_file, '/Kiwi/ldap-ca.pem')
        self.assertEqual(settings.LDAP_AUTH_OBJECT_CLASS, 'inetOrgPerson')
        self.assertEqual(settings.LDAP_AUTH_USER_FIELDS['username'], 'uid')
        self.assertFalse(settings.LDAP_AUTH_USE_TLS)
        self.assertEqual(settings.EMAIL_BACKEND, 'django.core.mail.backends.dummy.EmailBackend')

    def test_scoped_relay_mode_and_bad_configuration(self):
        from django.core.exceptions import ImproperlyConfigured
        with patch.dict(os.environ, LDAP_TRANSPORT='relay', LDAP_URL='ldap://private-relay:1389',
                        LDAP_RELAY_HOST='private-relay'):
            relay = runpy.run_path(str(EXAMPLE / 'local_settings.py'))
            self.assertFalse(relay['LDAP_AUTH_CONNECT_USE_SSL'])
            self.assertEqual(relay['LDAP_AUTH_CONNECT_ARGS'], {})
            with patch.dict(os.environ, LDAP_URL='ldap://unreviewed-host:1389'):
                with self.assertRaises(ImproperlyConfigured):
                    runpy.run_path(str(EXAMPLE / 'local_settings.py'))
            with patch.dict(os.environ, LDAP_TRANSPORT='typo'):
                with self.assertRaises(ImproperlyConfigured):
                    runpy.run_path(str(EXAMPLE / 'local_settings.py'))

    def test_dn_and_filter_escape(self):
        self.assertEqual(self.module.eligible_filters({'uid': '*)(uid=*)'}),
                         [r'(uid=\2a\29\28uid=\2a\29)', '(description=kiwi-approved)'])
        from django.core.exceptions import ImproperlyConfigured
        with patch.dict(os.environ, LDAP_REQUIRED_FILTER='(uid={username})'):
            with self.assertRaises(ImproperlyConfigured):
                self.module.eligible_filters({'uid': 'alice'})

    @patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=directory)
    def test_discovery_uses_actual_dn(self, factory):
        self.assertEqual(self.module.format_username({'username': 'alice'}), DN)
        self.assertIsNone(factory.call_args.kwargs['user'])
        self.assertIsNone(factory.call_args.kwargs['password'])
        from django.core.exceptions import PermissionDenied
        for username in ('missing', 'alice*)(uid=*)'):
            with self.assertRaises(PermissionDenied):
                self.module.format_username({'username': username})

    def test_duplicate_uids_and_search_errors_denied(self):
        def ambiguous(pool, **kwargs):
            conn = directory(pool, **kwargs)
            conn.strategy.add_entry('cn=AnotherAlice,ou=users,dc=ntp,dc=local', {
                'objectClass': ['inetOrgPerson'], 'uid': 'alice', 'sn': 'Another',
                'description': 'kiwi-approved', 'userPassword': 'other-password',
            })
            return conn
        with patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=ambiguous):
            self.assertIsNone(authenticate(username='alice', password='secret'))

        def broken_search(pool, **kwargs):
            from ldap3.core.exceptions import LDAPSocketReceiveError
            conn = directory(pool, **kwargs)
            def fail(*args, **kwargs):
                raise LDAPSocketReceiveError('Simulated connection loss')
            conn.search = fail
            return conn
        with patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=broken_search):
            self.assertIsNone(authenticate(username='alice', password='secret'))

    def test_reader_settings_rejected_without_recursion(self):
        from django.core.exceptions import ImproperlyConfigured
        from django.test import override_settings
        with override_settings(LDAP_AUTH_CONNECTION_USERNAME='reader'):
            with self.assertRaises(ImproperlyConfigured):
                self.module.format_username({'username': 'alice'})

    def test_global_and_object_permissions_preserved(self):
        from django.contrib.auth.models import Permission
        from guardian.shortcuts import assign_perm
        user = get_user_model().objects.create_user('permission-check')
        target = get_user_model().objects.create_user('object-target')
        permission = Permission.objects.get(content_type__app_label='auth', codename='change_user')
        user.user_permissions.add(permission)
        self.assertTrue(user.has_perm('auth.change_user'))
        assign_perm('auth.change_user', user, target)
        self.assertTrue(user.has_perm('auth.change_user', target))

    @patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=directory)
    def test_bind_search_provision_and_denials(self, factory):
        user = authenticate(username='alice', password='secret')
        self.assertIsNotNone(user)
        self.assertIsNone(factory.call_args_list[0].kwargs['user'])
        self.assertEqual(factory.call_args.kwargs['user'], DN)
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_active)
        self.assertEqual(user.email, '')  # No mail attribute or activation needed.
        self.assertIsNone(authenticate(username='alice', password='wrong'))
        self.assertIsNone(authenticate(username='alice', password=''))
        with patch.dict(os.environ, LDAP_REQUIRED_FILTER='(description=not-approved)'):
            self.assertIsNone(authenticate(username='alice', password='secret'))
        user.is_active = False
        user.save(update_fields=['is_active'])
        self.assertIsNone(authenticate(username='alice', password='secret'))
        self.assertIsNone(asyncio.run(aauthenticate(username='alice', password='secret')))
        get_user_model().objects.create_user('local-only', password='valid-local-password')
        self.assertIsNone(authenticate(username='local-only', password='valid-local-password'))
        user.is_active = True
        user.save(update_fields=['is_active'])
        self.assertIsNotNone(asyncio.run(aauthenticate(username='alice', password='secret')))

    def test_account_flows_blocked(self):
        from django.test import RequestFactory
        from django.http import HttpResponse
        middleware = self.module.BlockLocalAccountFlowsMiddleware(lambda r: HttpResponse())
        for method in ('get', 'post'):
            for path in ('/accounts/register/', '/accounts/confirm/key/', '/accounts/passwordreset/',
                         '/accounts/1/reset-user-email/', '/admin/password_change/',
                         '/admin/auth/user/add/', '/admin/auth/user/1/password/'):
                self.assertEqual(middleware(getattr(RequestFactory(), method)(path)).status_code, 404)
        self.assertEqual(middleware(RequestFactory().get('/accounts/login/')).status_code, 200)


if __name__ == '__main__':
    unittest.main()
