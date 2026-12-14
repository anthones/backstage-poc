"""Full-directory audit/group reconciliation against ldap3's mock and SQLite."""
import contextlib
import copy
import importlib.util
import json
import os
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'docs/deployment/examples/ldap-directory'
sys.path.insert(0, str(EXAMPLES))
import directory_inventory as inventory
import render_directory
import configure_keycloak_directory as keycloak
fixture = runpy.run_path(str(ROOT / 'scripts/test_kiwi_ldap_example.py'))
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import override_settings
from ldap3 import Server, MOCK_SYNC

BASE = 'dc=ntp,dc=local'
ALICE = fixture['DN']
BOB = 'cn=BobRealName,ou=operators,' + BASE
IDS = [f'00000000-0000-0000-0000-{number:012d}' for number in range(1, 20)]
GROUP_DNS = ['cn=Engineers,' + BASE, 'cn=Reviewers,' + BASE, 'cn=Unix Users,' + BASE]


def config():
    data = json.loads((EXAMPLES / 'directory.example.json').read_text())
    data.update(keycloak_provider_id='provider-id', backstage_admin_uids=['alice'],
                user_filter='(&(objectClass=inetOrgPerson)(uid=*)(description=kiwi-approved))', page_size=1)
    return inventory.validate(data)


def directory():
    raw = fixture['RealConnection'](Server('mock'), client_strategy=MOCK_SYNC)
    raw.strategy.add_entry(ALICE, {'objectClass': 'inetOrgPerson', 'uid': 'alice', 'entryUUID': IDS[0],
                                  'sn': 'Example', 'description': 'kiwi-approved', 'userPassword': 'secret'})
    raw.strategy.add_entry(BOB, {'objectClass': 'inetOrgPerson', 'uid': 'bob', 'entryUUID': IDS[1],
                                'sn': 'RealName', 'description': 'kiwi-approved', 'userPassword': 'bob-secret'})
    raw.strategy.add_entry(GROUP_DNS[0], {'objectClass': 'groupOfNames', 'cn': 'Engineers',
                                        'entryUUID': IDS[2], 'member': [ALICE, BOB]})
    raw.strategy.add_entry(GROUP_DNS[1], {'objectClass': 'groupOfUniqueNames', 'cn': 'Reviewers',
                                        'entryUUID': IDS[3], 'uniqueMember': [ALICE + "#'01'B"]})
    raw.strategy.add_entry(GROUP_DNS[2], {'objectClass': 'posixGroup', 'cn': 'Unix Users',
                                        'entryUUID': IDS[4], 'memberUid': ['bob']})
    raw.bind()
    return raw


class InventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command('migrate', verbosity=0)

    def setUp(self):
        self.config = config()
        self.raw = directory()
        get_user_model().objects.filter(username__in=['alice', 'bob']).delete()
        Group.objects.all().delete()

    def test_all_group_formats_and_multpage_inventory(self):
        result = inventory.collect(self.raw, self.config)
        self.assertEqual(result['counts'], {'users': 2, 'groups': 3})
        groups = {g['name']: g for g in result['groups']}
        self.assertEqual(groups['Engineers']['members'], ['alice', 'bob'])
        self.assertEqual(groups['Reviewers']['members'], ['alice'])
        self.assertEqual(groups['Unix Users']['members'], ['bob'])
        self.assertEqual(result['unresolved_group_members'], 0)

    def test_duplicate_uid_and_missing_uuid_fail_before_mutation(self):
        self.raw.strategy.add_entry('cn=Duplicate,' + BASE, {'objectClass': 'inetOrgPerson',
            'uid': 'ALICE', 'entryUUID': IDS[7], 'description': 'kiwi-approved'})
        with self.assertRaisesRegex(ValueError, 'Duplicate UID'):
            inventory.collect(self.raw, self.config)
        self.assertEqual(Group.objects.count(), 0)

    def test_search_failure_and_missing_paging_control_rejected(self):
        for result in ({'result': 4, 'description': 'sizeLimitExceeded'}, {'result': 0}):
            self.raw.result = result
            self.raw.response = []
            with patch.object(self.raw, 'search', return_value=True):
                with self.assertRaises(RuntimeError):
                    inventory.collect(self.raw, self.config)

    def test_count_drop_and_empty_wrong_scope_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'count drop'):
            inventory.collect(self.raw, self.config, {'users': 100, 'groups': 100})
        self.config['user_filter'] = '(uid=missing)'
        with self.assertRaisesRegex(RuntimeError, 'minimum_users'):
            inventory.collect(self.raw, self.config)

    def test_nested_membership_only_flattens_when_selected(self):
        self.raw.strategy.entries[GROUP_DNS[1]]['uniqueMember'] = [GROUP_DNS[0].encode()]
        direct = inventory.collect(self.raw, self.config)
        self.assertEqual(next(g for g in direct['groups'] if g['name'] == 'Reviewers')['members'], [])
        self.config['flatten_nested_kiwi_groups'] = True
        flat = inventory.collect(self.raw, self.config)
        self.assertEqual(next(g for g in flat['groups'] if g['name'] == 'Reviewers')['members'], ['alice', 'bob'])

    def test_nested_cycles_and_missing_uuid_fail_closed(self):
        self.raw.strategy.entries[GROUP_DNS[1]]['uniqueMember'] = [GROUP_DNS[0].encode()]
        self.raw.strategy.entries[GROUP_DNS[0]]['member'] = [GROUP_DNS[1].encode()]
        with self.assertRaisesRegex(ValueError, 'cycle'):
            inventory.collect(self.raw, self.config)
        self.raw = directory()
        del self.raw.strategy.entries[ALICE]['entryUUID']
        with self.assertRaisesRegex(ValueError, 'entryUUID'):
            inventory.collect(self.raw, self.config)

    def test_group_reconciliation_preserves_flags_and_unmanaged_groups(self):
        User = get_user_model()
        alice = User.objects.create_user('alice', is_staff=True, is_superuser=True, is_active=False,
                                         email='old@example.test', first_name='Old')
        bob = User.objects.create_user('bob')
        personal = Group.objects.create(name='manual-project-role')
        personal.user_set.add(alice)
        stale = Group.objects.create(name='ldap:' + IDS[10])
        stale.user_set.add(bob)
        result = inventory.collect(self.raw, self.config)
        with override_settings(LDAP_AUTH_SEARCH_BASE=BASE), patch.dict(os.environ, LDAP_REQUIRED_FILTER=self.config['user_filter']):
            inventory.apply_groups(result, self.config)
        alice.refresh_from_db()
        self.assertTrue(alice.is_staff)
        self.assertTrue(alice.is_superuser)
        self.assertFalse(alice.is_active)
        self.assertFalse(alice.has_usable_password())
        self.assertEqual(alice.email, '')
        self.assertEqual(alice.first_name, '')
        self.assertTrue(personal.user_set.filter(pk=alice.pk).exists())
        self.assertEqual(stale.user_set.count(), 0)
        self.assertEqual(Group.objects.get(name='ldap:' + IDS[2]).user_set.count(), 2)
        bob.refresh_from_db()
        self.assertFalse(bob.is_staff)
        self.assertFalse(bob.is_superuser)

    def test_missing_profile_or_different_admission_policy_denies_group_apply(self):
        result = inventory.collect(self.raw, self.config)
        with override_settings(LDAP_AUTH_SEARCH_BASE=BASE), patch.dict(os.environ, LDAP_REQUIRED_FILTER=self.config['user_filter']):
            with self.assertRaisesRegex(RuntimeError, 'ldap_sync_users'):
                inventory.apply_groups(result, self.config)
        with self.assertRaisesRegex(RuntimeError, 'differs'):
            inventory.apply_groups(result, self.config)
        self.assertEqual(Group.objects.count(), 0)

    def test_native_bulk_keeps_inactive_admin_and_new_users_unprivileged(self):
        alice = get_user_model().objects.create_user('alice', is_active=False, is_staff=True, is_superuser=True)
        def factory(pool, **kwargs):
            return directory()
        with override_settings(LDAP_AUTH_SEARCH_BASE=BASE), \
             patch.dict(os.environ, LDAP_REQUIRED_FILTER=self.config['user_filter']), \
             patch('django_python3_ldap.ldap.ldap3.Connection', side_effect=factory):
            call_command('ldap_sync_users', verbosity=0)
        alice.refresh_from_db()
        self.assertFalse(alice.is_active)
        self.assertTrue(alice.is_superuser)
        self.assertTrue(alice.is_staff)
        bob = get_user_model().objects.get(username='bob')
        self.assertFalse(bob.is_staff)
        self.assertFalse(bob.is_superuser)
        self.assertFalse(bob.has_usable_password())


class ConfigurationTests(unittest.TestCase):
    def test_optional_keycloak_metadata_keeps_uid_required_and_other_profile_rules(self):
        original = {'attributes': [
            {'name': 'username', 'required': {'roles': ['user']}, 'permissions': {'view': ['user'], 'edit': ['user']}},
            {'name': 'email', 'required': {'roles': ['user']}, 'validations': {'email': {}}, 'permissions': {'view': ['user']}},
            {'name': 'custom', 'required': {'roles': ['admin']}}]}
        modified = keycloak.optional_profile(original)
        self.assertIn('required', modified['attributes'][0])
        self.assertNotIn('required', modified['attributes'][1])
        self.assertEqual(modified['attributes'][1]['validations'], {'email': {}})
        self.assertEqual(modified['attributes'][0]['permissions']['edit'], ['admin'])
        self.assertEqual(modified['attributes'][2], original['attributes'][2])
        self.assertIn('required', original['attributes'][1])

    def test_renderer_keeps_oidc_secrets_and_runtime_command(self):
        cfg = config()
        command = ['node', 'packages/backend', '--config', '/custom/oidc.yaml']
        app, backstage, kiwi = render_directory.render(cfg, command)
        self.assertIsNone(app['auth']['providers']['oidc']['production']['signIn'])
        self.assertNotIn('secret', json.dumps(app).lower())
        self.assertEqual(backstage['services']['backstage']['command'][:-2], command)
        self.assertEqual(app['pocAccess']['adminUsers'], ['user:corporate/alice'])
        self.assertEqual(kiwi['services']['web']['environment']['LDAP_REQUIRED_FILTER'], cfg['user_filter'])
        self.assertEqual(app['catalog']['providers']['ldapOrg']['companyDirectory']['target'], 'ldap://ldap-relay:1389')

    def test_keycloak_update_preserves_provider_and_unrelated_configuration(self):
        cfg = config()
        provider = {'id': 'provider-id', 'providerId': 'ldap', 'name': 'actual-company-openldap', 'config': {
            'enabled': ['true'], 'editMode': ['READ_ONLY'], 'authType': ['none'],
            'usernameLDAPAttribute': ['uid'], 'uuidLDAPAttribute': ['entryUUID'],
            'connectionUrl': ['ldap://ldap-relay:1389'], 'customUserSearchFilter': ['(uid=alice)'],
            'rdnLDAPAttribute': ['cn'], 'unrelated-setting': ['keep-me']}}
        original = copy.deepcopy(provider)
        result = keycloak.desired(provider, cfg)
        self.assertEqual(provider, original)
        self.assertEqual(result['id'], original['id'])
        self.assertEqual(result['config']['unrelated-setting'], ['keep-me'])
        self.assertEqual(result['config']['customUserSearchFilter'], [cfg['user_filter']])
        self.assertNotIn('emailVerified', json.dumps(result))
        provider['config']['connectionUrl'] = ['ldaps://directory:636']
        with self.assertRaisesRegex(ValueError, 'relay'):
            keycloak.desired(provider, cfg)


if __name__ == '__main__':
    unittest.main()
