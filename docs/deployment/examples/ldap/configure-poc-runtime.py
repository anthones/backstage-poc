#!/usr/bin/env python3
"""Kiwi transition helper only; Backstage uses deploy/backstage instead."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def var(name):
    value = os.environ.get('POC_' + name, '')
    if not value or 'REPLACE_WITH' in value or '\n' in value or '\r' in value:
        raise RuntimeError('Set POC_' + name + ' in your operator profile')
    return value


def private(path, text):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w') as handle:
        handle.write(text)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def wrapper(path, arguments):
    private(path, '#!/bin/sh\nset -eu\nexec ' + shlex.join(arguments) + ' "$@"\n')
    Path(path).chmod(0o755)


def kiwi_relay():
    state = Path(var('STATE_DIR'))
    base = state / 'kiwi-compose.base'
    overlay = state / 'kiwi-relay.override.yaml'
    if not base.exists():
        if str(overlay) in Path(var('KIWI_COMPOSE')).read_text():
            raise RuntimeError('Find the pre-relay Kiwi wrapper before taking a rollback copy')
        shutil.copy2(var('KIWI_COMPOSE'), base)
        base.chmod(0o755)
    environment = {
        'LDAP_TRANSPORT': 'relay', 'LDAP_RELAY_HOST': var('LDAP_RELAY_ALIAS'),
        'LDAP_URL': 'ldap://' + var('LDAP_RELAY_ALIAS') + ':' + var('LDAP_RELAY_PORT'),
        'LDAP_SEARCH_BASE': var('LDAP_USER_BASE'),
    }
    if os.environ.get('POC_KIWI_ELIGIBILITY_FILTER'):
        environment['LDAP_REQUIRED_FILTER'] = os.environ['POC_KIWI_ELIGIBILITY_FILTER']
    private(overlay, json.dumps({'services': {var('KIWI_SERVICE'): {'environment': environment}}}, indent=2) + '\n')
    wrapper(var('KIWI_COMPOSE'), [str(base), '-f', str(overlay)])
    print('Selected private pinned relay for Kiwi; existing admission filter preserved unless explicitly supplied')


if __name__ == '__main__':
    try:
        {'kiwi-relay': kiwi_relay}[sys.argv[1]]()
    except (KeyError, IndexError, RuntimeError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
