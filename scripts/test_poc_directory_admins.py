"""Integration checks using Django and ldap3 MOCK_SYNC; no real LDAP/VPS.

Use the same temporary test dependencies as scripts/test_kiwi_ldap_example.py.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / 'scripts/test_kiwi_ldap_example.py'))
from django.core.management import call_command
from django.contrib.auth import authenticate, get_user_model
from ldap3 import Server, MOCK_SYNC


def load(name, filename):
    source = ROOT / 'docs/deployment/examples/ldap' / filename
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


resolver = load('directory_resolver', 'resolve-directory-users.py')
grant = load('kiwi_admin_grants', 'kiwi-admins.py')
ALICE = fixture['DN']
ADMIN = 'cn=DirectoryOperator,ou=operators,dc=ntp,dc=local'
GROUP = 'cn=LDAP Operators,ou=privileged,dc=ntp,dc=local'


def directory(pool, **kwargs):
    conn = fixture['RealConnection'](Server('mock'), client_strategy=MOCK_SYNC, **kwargs)
    conn.strategy.add_entry(ALICE, {'objectClass': ['inetOrgPerson'], 'uid': 'alice',
                                   'sn': 'Example', 'description': 'kiwi-approved', 'userPassword': 'secret'})
    conn.strategy.add_entry(ADMIN, {'objectClass': ['inetOrgPerson'], 'uid': 'operator',
                                   'sn': 'Operator', 'description': 'kiwi-approved', 'userPassword': 'admin-secret'})
    conn.strategy.add_entry(GROUP, {'objectClass': ['groupOfNames'], 'cn': 'LDAP Operators',
                                   'member': [ADMIN], 'uniqueMember': [ADMIN + "#'0101'B"], 'memberUid': ['operator']})
    return conn


class DirectoryAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command('migrate', verbosity=0)

    def setUp(self):
        # Avoid deleting Guardian's anonymous row between tests.
        get_user_model().objects.filter(username__in=['alice', 'operator']).delete()
        self.environment = patch.dict(os.environ, {
            'POC_PILOT_UID': 'alice', 'POC_APP_ADMIN_UIDS': '', 'POC_LDAP_ADMIN_UIDS': '',
            'POC_LDAP_USER_BASE': 'ou=users,dc=ntp,dc=local',
            'POC_LDAP_ADMIN_BASE': 'ou=operators,dc=ntp,dc=local',
            'POC_LDAP_UID_ATTRIBUTE': 'uid', 'POC_LDAP_OBJECT_CLASS': 'inetOrgPerson',
            'POC_LDAP_ADMIN_GROUP_DN': '', 'POC_LDAP_ADMIN_GROUP_ATTRIBUTE': 'member',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.mock = patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=directory)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def test_personal_admin_outside_users_ou(self):
        with patch.dict(os.environ, POC_LDAP_ADMIN_UIDS='operator'):
            manifest = resolver.resolve()
        operator = next(item for item in manifest['users'] if item['uid'] == 'operator')
        self.assertEqual(operator['dn'], ADMIN)
        self.assertEqual(operator['base'], 'ou=operators,dc=ntp,dc=local')
        self.assertTrue(operator['admin'])
        self.assertFalse(get_user_model().objects.filter(username='operator').exists())

    def test_all_three_direct_group_schemas(self):
        for attribute in ('member', 'uniqueMember', 'memberUid'):
            with self.subTest(attribute=attribute), patch.dict(os.environ,
                    POC_LDAP_ADMIN_GROUP_DN=GROUP, POC_LDAP_ADMIN_GROUP_ATTRIBUTE=attribute):
                self.assertEqual(resolver.resolve()['admin_uids'], ['operator'])

    def test_unsearchable_bind_identity_gets_no_fabricated_profile(self):
        with patch.dict(os.environ, POC_LDAP_ADMIN_UIDS='root-bind'):
            with self.assertRaisesRegex(RuntimeError, 'not a person account'):
                resolver.resolve()
        self.assertFalse(get_user_model().objects.filter(username='root-bind').exists())

    def test_grants_directory_profile_but_never_local_password_fallback(self):
        records = {'users': [{'uid': 'operator', 'dn': ADMIN, 'admin': True}]}
        with contextlib.redirect_stdout(io.StringIO()):
            grant.promote(records)
        user = get_user_model().objects.get(username='operator')
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertFalse(user.has_usable_password())
        self.assertIsNone(authenticate(username='operator', password='wrong'))
        self.assertIsNotNone(authenticate(username='operator', password='admin-secret'))

    def test_no_reactivation_or_partial_grants(self):
        user = get_user_model().objects.create_user('operator', is_active=False)
        with self.assertRaisesRegex(RuntimeError, 'Refusing to reactivate'):
            grant.promote({'users': [{'uid': 'operator', 'dn': ADMIN, 'admin': True}]})
        user.refresh_from_db()
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_active)
        with self.assertRaises(Exception):
            grant.promote({'users': [{'uid': 'alice', 'dn': ALICE, 'admin': True},
                                     {'uid': 'missing', 'dn': 'cn=missing', 'admin': True}]})
        self.assertFalse(get_user_model().objects.filter(username='alice').exists())

    def test_empty_grant_list_is_not_a_wildcard(self):
        with self.assertRaisesRegex(RuntimeError, 'No directory-validated'):
            grant.promote({'users': []})


if __name__ == '__main__':
    unittest.main()
