"""Shared production deployment primitives; never import a legacy helper."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from urllib.parse import urlsplit

SOURCE = Path('/home/debian/proj/backstage-poc')
CONFIG = Path('/etc/backstage')
STATE = Path('/srv/backstage')
ENV = CONFIG / 'secrets.env'


def run(*args, **kwargs):
    return subprocess.run(list(args), check=True, **kwargs)


def output(*args):
    return subprocess.check_output(list(args), text=True).strip()


def require_root():
    if os.geteuid() != 0:
        raise SystemExit('Run with sudo')


def private(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write(value)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_env():
    result = {}
    for line in ENV.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, value = line.split('=', 1)
        parts = shlex.split(value, comments=True)
        if len(parts) > 1:
            raise ValueError('Quote spaces in the central settings file: ' + key)
        result[key] = parts[0] if parts else ''
    if any('REPLACE_' in value for value in result.values()):
        raise ValueError('Fill all REPLACE_ values in /etc/backstage/secrets.env first')
    required = ('BACKSTAGE_ORIGIN', 'GITLAB_ORIGIN', 'JIRA_ORIGIN', 'GITLAB_TOKEN',
                'LDAP_HOST', 'LDAP_PORT', 'LDAP_USER_BASE', 'LDAP_GROUP_BASE',
                'LDAP_USER_FILTER', 'LDAP_GROUP_FILTER', 'ADMIN_UIDS', 'KEYCLOAK_IMAGE',
                'POSTGRES_ADMIN_PASSWORD', 'BACKSTAGE_DB_PASSWORD', 'KEYCLOAK_DB_PASSWORD',
                'AUTH_OIDC_CLIENT_ID', 'AUTH_OIDC_CLIENT_SECRET', 'AUTH_SESSION_SECRET')
    for key in required:
        if not result.get(key, '').strip():
            raise ValueError('Fill the required central setting: ' + key)
    result.setdefault('ADMIN_GROUP_UUIDS', '')
    for key in ('BACKSTAGE_ORIGIN', 'GITLAB_ORIGIN', 'JIRA_ORIGIN'):
        value = urlsplit(result[key])
        if (value.scheme != 'https' or not value.hostname or value.username or value.password
                or value.path not in ('', '/') or value.query or value.fragment):
            raise ValueError('Use an HTTPS origin without a path: ' + key)
        result[key] = result[key].rstrip('/')
    result['GITLAB_HOST'] = urlsplit(result['GITLAB_ORIGIN']).netloc
    if not 1 <= int(result['LDAP_PORT']) <= 65535:
        raise ValueError('Invalid LDAP_PORT')
    for key in ('LDAP_USER_FILTER', 'LDAP_GROUP_FILTER'):
        if not result[key].startswith('(') or not result[key].endswith(')') or '{username}' in result[key]:
            raise ValueError('Use a complete static LDAP filter: ' + key)
    return result


def container(wrapper, service):
    identity = output(wrapper, 'ps', '-q', service)
    if not identity or '\n' in identity:
        raise ValueError('Expected one running legacy service: ' + service)
    return json.loads(output('docker', 'inspect', identity))[0]


def environment(item):
    return dict(value.split('=', 1) for value in item['Config']['Env'] if '=' in value)


def legacy():
    return json.loads((STATE / 'migration/legacy.json').read_text())
