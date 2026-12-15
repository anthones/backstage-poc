"""Offline checks for release integrity, identity settings and paged LDAP audit."""
import hashlib
import contextlib
import io
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'deploy/backstage'))
import common
import release
import keycloak
import audit_directory
import cleanup
import prepare
import database
import verify as running


def values():
    return dict(BACKSTAGE_ORIGIN='https://backstage.company.test', GITLAB_ORIGIN='https://git.company.test',
                GITLAB_HOST='git.company.test', JIRA_ORIGIN='https://jira.company.test', LDAP_HOST='ldap.company.test',
                LDAP_PORT='636', LDAP_USER_BASE='dc=ntp,dc=local', LDAP_GROUP_BASE='dc=ntp,dc=local',
                LDAP_USER_FILTER='(&(objectClass=inetOrgPerson)(uid=*))',
                LDAP_GROUP_FILTER='(|(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))',
                ADMIN_UIDS='Alice', ADMIN_GROUP_UUIDS='', GITLAB_TOKEN='private-token', AUTH_OIDC_CLIENT_SECRET='private-secret',
                AUTH_OIDC_CLIENT_ID='backstage', AUTH_SESSION_SECRET='fixture-session', KEYCLOAK_IMAGE='fixture-keycloak',
                POSTGRES_ADMIN_PASSWORD='fixture-admin', BACKSTAGE_DB_PASSWORD='fixture-app', KEYCLOAK_DB_PASSWORD='fixture-identity')


class DeploymentTests(unittest.TestCase):
    def test_config_only_release_keeps_active_images_without_legacy_records(self):
        for app_override in ('current', None):
            with self.subTest(app_override=app_override), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                source = root / 'source/deploy/backstage'
                source.mkdir(parents=True)
                for name in ('compose.yaml', 'postgres-init.sh'):
                    (source / name).write_text((ROOT / 'deploy/backstage' / name).read_text())
                state = root / 'state'
                active = state / 'releases/0001'
                active.mkdir(parents=True)
                (state / 'current').symlink_to(active)
                compose = json.loads((source / 'compose.yaml').read_text())
                images = {service: 'sha256:' + str(index + 1) * 64 for index, service in enumerate(compose['services'])}
                for service, image in images.items():
                    compose['services'][service]['image'] = image
                (active / 'compose.yaml').write_text(json.dumps(compose))
                (active / 'app-config.runtime.yaml').write_text('original')
                (active / 'postgres-init.sh').write_text((source / 'postgres-init.sh').read_text())
                (active / 'stunnel.conf').write_text(release.relay_config(values()))
                manifest = {'images': images, 'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in active.iterdir()}}
                (active / 'manifest.json').write_text(json.dumps(manifest))
                args = ['release.py', 'stage', '0002'] + (['--image', app_override] if app_override else [])
                inputs = {**values(), 'KEYCLOAK_IMAGE': 'tag-now-points-to-another-image'}
                with patch.object(release, 'STATE', state), patch.object(release, 'SOURCE', root / 'source'), \
                     patch.object(release, 'require_root'), patch.object(release, 'read_env', return_value=inputs), \
                     patch.object(release, 'legacy', side_effect=FileNotFoundError('Migration record disposed')), \
                     patch.object(release, 'output', return_value='sha256:' + '9' * 64), patch.object(release, 'run'), \
                     patch.object(sys, 'argv', args), contextlib.redirect_stdout(io.StringIO()):
                    release.main()
                staged = json.loads((state / 'releases/0002/manifest.json').read_text())
                selected = json.loads((state / 'releases/0002/compose.yaml').read_text())
                for service in ('postgres', 'keycloak', 'ldap-relay'):
                    self.assertEqual(staged['images'][service], images[service])
                self.assertEqual(staged['images']['backstage'], images['backstage'] if app_override else 'sha256:' + '9' * 64)
                for service, filename in [('postgres', 'postgres-init.sh'), ('ldap-relay', 'stunnel.conf')]:
                    self.assertTrue(any(v.startswith(str(active / filename) + ':')
                                        for v in selected['services'][service]['volumes']))
                (active / 'stunnel.conf').write_text('accidentally changed old bound file')
                with patch.object(release, 'output'), patch.object(release, 'run'):
                    with self.assertRaisesRegex(ValueError, 'Bound configuration'):
                        release.verify(state / 'releases/0002')

    def test_ignored_sync_cannot_enable_periodic_synchronization(self):
        self.assertTrue(keycloak.sync_succeeded({'failed': 0, 'ignored': False}))
        for result in ({'failed': 0, 'ignored': True}, {'failed': 1}, {}, None):
            with self.subTest(result=result):
                self.assertFalse(keycloak.sync_succeeded(result))

    def test_unready_keycloak_does_not_prompt_for_credentials(self):
        with patch.object(keycloak, 'require_root'), patch.object(keycloak, 'read_env', return_value=values()), \
             patch.object(keycloak, 'wait_for_keycloak', side_effect=RuntimeError('not ready')), \
             patch('builtins.input') as username, patch.object(keycloak, 'getpass') as password, \
             patch.object(keycloak, 'API') as api, patch.object(sys, 'argv', ['keycloak.py']):
            with self.assertRaisesRegex(RuntimeError, 'not ready'):
                keycloak.main()
            username.assert_not_called()
            password.assert_not_called()
            api.assert_not_called()

    def test_https_warmup_retries_bad_gateway_then_accepts_success(self):
        responses = [subprocess.CompletedProcess([], 0, '502', ''), subprocess.CompletedProcess([], 0, '200', '')]
        with patch.object(running.subprocess, 'run', side_effect=responses), patch.object(running.time, 'sleep') as sleep:
            running.wait_for_https('https://backstage.company.test', '/')
            sleep.assert_called_once_with(2)

    def test_https_trust_or_access_failures_are_not_retried_as_startup(self):
        for result in [subprocess.CompletedProcess([], 0, '403', ''),
                       subprocess.CompletedProcess([], 60, '000', 'certificate verification failed')]:
            with self.subTest(code=result.returncode), patch.object(running.subprocess, 'run', return_value=result), \
                 patch.object(running.time, 'sleep') as sleep:
                with self.assertRaisesRegex(ValueError, 'HTTPS check failed'):
                    running.wait_for_https('https://backstage.company.test', '/')
                sleep.assert_not_called()

    def test_private_file_write_failure_keeps_previous_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.env'
            common.private(path, 'preserved credentials')
            with patch.object(common.os, 'replace', side_effect=PermissionError('write failed')):
                with self.assertRaises(PermissionError):
                    common.private(path, 'replacement credentials')
            self.assertEqual(path.read_text(), 'preserved credentials')
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_pasted_build_stops_before_staging_when_compilation_fails(self):
        text = (ROOT / 'docs/deployment/backstage.md').read_text()
        import re
        block = next(block for block in re.findall(r'```bash\n(.*?)```', text, re.S)
                     if 'docker run' in block and 'release.py stage 0001' in block)
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / 'trace'
            stubs = '''
cd() { return 0; }
sudo() {
  printf '%s\\n' "$*" >> "$TRACE"
  if [[ "$1 $2" == 'docker run' ]]; then return 1; fi
  return 0
}
'''
            import os
            result = subprocess.run(['bash', '-c', stubs + block], capture_output=True, text=True,
                                    env={**os.environ, 'TRACE': str(trace)})
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('release.py stage 0001', trace.read_text())

    def test_settings_keep_secret_references_and_stable_refs(self):
        config = release.settings(values())
        self.assertEqual(config['companyAccess']['adminUsers'], ['user:corporate/alice'])
        self.assertNotIn('private-token', json.dumps(config))
        self.assertNotIn('private-secret', json.dumps(config))
        self.assertNotIn('signIn', config['auth']['providers']['oidc']['production'])
        provider = config['catalog']['providers']['ldapOrg']['companyDirectory']
        self.assertEqual(provider['target'], 'ldap://ldap-relay:1389')
        self.assertNotIn('bind', provider)
        self.assertEqual(config['integrations']['gitlab'][0]['host'], 'git.company.test')

    def test_empty_or_invalid_admin_selection_is_rejected(self):
        for selection in ('', '*', 'admin/other', 'admin@company'):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                release.settings({**values(), 'ADMIN_UIDS': selection})

    def test_release_numbers_cannot_escape_the_release_root(self):
        for number in ('../0001', '/tmp/0001', '0000', '1', '00001'):
            with self.subTest(number=number), self.assertRaises(ValueError):
                release.release_path(number)

    def test_manifest_rejects_tampering_and_symlinked_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            compose = json.loads((ROOT / 'deploy/backstage/compose.yaml').read_text())
            images = {service: 'sha256:' + str(index) * 64 for index, service in enumerate(compose['services'])}
            for service, image in images.items():
                compose['services'][service]['image'] = image
            (path / 'compose.yaml').write_text(json.dumps(compose))
            for name in ('app-config.runtime.yaml', 'postgres-init.sh', 'stunnel.conf'):
                (path / name).write_text('original')
            manifest = {'images': images, 'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}}
            (path / 'manifest.json').write_text(json.dumps(manifest))
            with patch.object(release, 'output'), patch.object(release, 'run'):
                release.verify(path)
                (path / 'stunnel.conf').write_text('changed')
                with self.assertRaisesRegex(ValueError, 'changed'):
                    release.verify(path)
                (path / 'stunnel.conf').unlink()
                (path / 'stunnel.conf').symlink_to(path / 'postgres-init.sh')
                with self.assertRaises(ValueError):
                    release.verify(path)

    def test_keycloak_provider_update_preserves_ids_and_unrelated_settings(self):
        original = {'id': 'preserved-id', 'name': 'company-openldap', 'config': {
            'enabled': ['true'], 'editMode': ['READ_ONLY'], 'usernameLDAPAttribute': ['uid'],
            'uuidLDAPAttribute': ['entryUUID'], 'rdnLDAPAttribute': ['cn'], 'custom': ['preserve']}}
        updated = keycloak.provider_settings(original, values())
        self.assertEqual(updated['id'], original['id'])
        self.assertEqual(updated['config']['custom'], ['preserve'])
        self.assertEqual(updated['config']['rdnLDAPAttribute'], ['cn'])
        self.assertEqual(updated['config']['fullSyncPeriod'], ['-1'])
        self.assertNotIn('connectionUrl', original['config'])

    def test_optional_profile_keeps_uid_required_and_other_validation(self):
        profile = {'attributes': [
            {'name': 'username', 'required': {'roles': ['user']}},
            {'name': 'email', 'required': {'roles': ['user']}, 'validations': {'email': {}}},
            {'name': 'custom', 'required': {'roles': ['user']}}]}
        changed = keycloak.user_profile(profile)
        self.assertIn('required', changed['attributes'][0])
        self.assertNotIn('required', changed['attributes'][1])
        self.assertEqual(changed['attributes'][1]['validations'], {'email': {}})
        self.assertEqual(changed['attributes'][2], profile['attributes'][2])
        self.assertEqual(changed['attributes'][0]['permissions']['edit'], ['admin'])

    def test_ldif_handles_base64_dns_and_referrals(self):
        parsed = audit_directory.entries('dn:: Y249QWxpY2UsZGM9bnRwLGRjPWxvY2Fs\nuid: Alice\n\nref: ldap://elsewhere\n')
        self.assertEqual(parsed[0]['dn'], ['cn=Alice,dc=ntp,dc=local'])
        self.assertIn('ref', parsed[1])

    def test_inventory_rejects_ambiguous_ids_missing_admin_and_empty_scope(self):
        person = {'uid': ['Alice'], 'entryuuid': ['00000000-0000-0000-0000-000000000001']}
        self.assertEqual(audit_directory.validate([person], [], values()), {'users': 1, 'groups': 0})
        for people in ([], [person, {**person, 'uid': ['alice']}], [{**person, 'uid': ['bob']}], [{'uid': ['Alice']} ]):
            with self.subTest(people=people), self.assertRaises(ValueError):
                audit_directory.validate(people, [], values())

    def test_settings_file_has_no_shell_execution_and_requires_complete_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'secrets.env'
            path.write_text(''.join(key + "='" + value + "'\n" for key, value in values().items()))
            with patch.object(common, 'ENV', path):
                self.assertEqual(common.read_env()['GITLAB_HOST'], 'git.company.test')
                path.write_text(path.read_text().replace('private-token', 'REPLACE_TOKEN'))
                with self.assertRaisesRegex(ValueError, 'Fill all'):
                    common.read_env()

    def test_cleanup_refuses_a_kiwi_service_even_if_inventory_is_wrong(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'current').mkdir()
            snapshot = {'retired': [{'id': 'kiwi-id', 'service': 'web'}]}
            with patch.object(cleanup, 'STATE', state), patch.object(cleanup, 'require_root'), \
                 patch.object(cleanup, 'legacy', return_value=snapshot), patch.object(cleanup, 'verify'), \
                 patch.object(sys, 'argv', ['cleanup.py', '--apply']), patch.object(cleanup, 'run') as commands:
                with self.assertRaisesRegex(ValueError, 'unapproved'):
                    cleanup.main()
                commands.assert_not_called()

    def test_prepare_preserves_credentials_without_printing_or_regenerating_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pin = root / 'ldap.pem'
            pin.write_text('public pinned certificate')
            ca = root / 'caddy.crt'
            ca.write_text('verified public Caddy root')
            tunnel = root / 'stunnel.conf'
            tunnel.write_text('connect = ldap.company.test:636\nverifyPeer = yes\n')
            def item(identifier, service, env):
                return {'Id': identifier, 'Image': 'sha256:' + identifier, 'Name': '/' + identifier,
                        'Config': {'Image': 'preserved-image', 'Env': [k + '=' + v for k, v in env.items()],
                                   'Labels': {'com.docker.compose.service': service}}, 'Mounts': []}
            app = item('app', 'backstage', {'BACKSTAGE_ORIGIN': 'https://backstage.company.test',
                'AUTH_OIDC_CLIENT_ID': 'backstage', 'AUTH_OIDC_CLIENT_SECRET': 'PRESERVED-CLIENT-SECRET',
                'AUTH_SESSION_SECRET': 'PRESERVED-SESSION-SECRET'})
            app['NetworkSettings'] = {'Ports': {'7007/tcp': [{'HostPort': '7007'}]}}
            pg = item('old-pg', 'postgres', {'POSTGRES_USER': 'old_bootstrap'})
            pg['NetworkSettings'] = {'Networks': {'old': {'Aliases': ['postgres']}}}
            kc = item('identity', 'keycloak', {'KC_DB_URL': 'jdbc:postgresql://postgres:5432/old_identity',
                                               'KC_HTTP_RELATIVE_PATH': '/sso'})
            kc['NetworkSettings'] = {'Networks': {'old': {'Aliases': ['keycloak']}},
                                     'Ports': {'8080/tcp': [{'HostPort': '8180'}]}}
            relay = item('relay', 'ldap-relay', {})
            relay['Mounts'] = [{'Type': 'bind', 'Destination': target, 'Source': str(source)}
                               for target, source in [('/pins/server.pem', pin), ('/etc/stunnel/stunnel.conf', tunnel)]]
            settings = root / 'etc/secrets.env'
            with patch.object(prepare, 'require_root'), patch.object(prepare, 'CONFIG', root / 'etc'), \
                 patch.object(prepare, 'ENV', settings), patch.object(prepare, 'STATE', root / 'state'), \
                 patch.object(prepare, 'Path', side_effect=lambda p: ca if str(p).startswith('/var/lib/caddy/') else Path(p)), \
                 patch.object(prepare, 'container', side_effect=[app, pg, kc, relay]), \
                 patch.object(prepare, 'output', side_effect=['', '', 'postgres (PostgreSQL) 17.7', 'app\nold-pg', json.dumps([app, pg])]), \
                 patch.object(sys, 'argv', ['prepare.py']), \
                 contextlib.redirect_stdout(io.StringIO()) as logged:
                prepare.main()
                self.assertIn('PRESERVED-CLIENT-SECRET', settings.read_text())
                self.assertIn('PRESERVED-SESSION-SECRET', settings.read_text())
                self.assertNotIn('SECRET', logged.getvalue())
                self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
                record = json.loads((root / 'state/migration/legacy.json').read_text())
                self.assertNotIn('SECRET', json.dumps(record))
                self.assertEqual(record['database'], 'old_identity')
                with self.assertRaisesRegex(SystemExit, 'already exists'):
                    prepare.main()

    def test_occupied_new_project_is_rejected_before_legacy_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(prepare, 'require_root'), patch.object(prepare, 'ENV', root / 'absent.env'), \
                 patch.object(prepare, 'STATE', root), patch.object(prepare, 'output', return_value='existing-container'), \
                 patch.object(prepare, 'container') as capture, patch.object(sys, 'argv', ['prepare.py']):
                with self.assertRaisesRegex(ValueError, 'project is already in use'):
                    prepare.main()
                capture.assert_not_called()

    def test_invalid_settings_cannot_stop_legacy_services(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(database, 'require_root'), patch.object(database, 'STATE', root), \
                 patch.object(database, 'legacy', return_value={}), \
                 patch.object(database, 'read_env', side_effect=ValueError('unfilled settings')), \
                 patch.object(database, 'run') as commands, patch.object(sys, 'argv', ['database.py', 'dump']):
                with self.assertRaisesRegex(ValueError, 'unfilled'):
                    database.main()
                commands.assert_not_called()

    def test_identity_restore_refuses_nonempty_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'migration').mkdir()
            (root / 'migration/keycloak.dump').write_bytes(b'fixture dump')
            with patch.object(database, 'require_root'), patch.object(database, 'STATE', root), \
                 patch.object(database, 'legacy', return_value={}), patch.object(database, 'output', side_effect=['new-pg', '12']), \
                 patch.object(database, 'run') as commands, patch.object(sys, 'argv', ['database.py', 'restore']):
                with self.assertRaisesRegex(SystemExit, 'nonempty'):
                    database.main()
                commands.assert_not_called()
                self.assertFalse((root / 'migration/keycloak-restored').exists())


if __name__ == '__main__':
    unittest.main()
