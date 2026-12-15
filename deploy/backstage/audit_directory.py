"""Audit paged anonymous LDAP reads through the pinned relay before admission."""
import base64
import argparse
import json
import re
import subprocess
import uuid
from common import read_env, require_root


def entries(text):
    records, record = [], {}
    for line in text.splitlines() + ['']:
        if not line:
            if 'dn' in record or 'ref' in record:
                records.append(record)
            record = {}
        elif not line.startswith('#'):
            name, value = line.split(':', 1)
            if value.startswith(':'):
                value = base64.b64decode(value[1:].strip(), validate=True).decode('utf-8')
            else:
                value = value.lstrip(' ')
            record.setdefault(name.lower(), []).append(value)
    return records


def search(base, predicate, attributes, endpoint='ldap://127.0.0.1:12389'):
    result = subprocess.run(['ldapsearch', '-LLL', '-o', 'ldif-wrap=no', '-x', '-H',
                             endpoint, '-E', '!pr=200/noprompt', '-s', 'sub',
                             '-b', base, predicate, *attributes], text=True, capture_output=True, timeout=240)
    if result.returncode:
        raise RuntimeError('Paged LDAP search failed; inspect relay/ACL/search limits before proceeding')
    records = entries(result.stdout)
    if any('ref' in record for record in records):
        raise ValueError('Review LDAP referrals before trusting this inventory')
    return records


def validate(users, groups, values):
    people, uuids = {}, set()
    for user in users:
        uid = user.get('uid', [])
        if len(uid) != 1 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}', uid[0]):
            raise ValueError('Every eligible person needs one UID suitable for a catalog entity name')
        if uid[0].lower() in people:
            raise ValueError('Duplicate case-insensitive UID; do not link identities by guessing')
        people[uid[0].lower()] = user
    group_ids = set()
    for entry in [*users, *groups]:
        identifiers = entry.get('entryuuid', [])
        if len(identifiers) != 1:
            raise ValueError('Each user/group needs one readable entryUUID')
        identifier = str(uuid.UUID(identifiers[0]))
        if identifier in uuids:
            raise ValueError('Duplicate entryUUID')
        uuids.add(identifier)
    for group in groups:
        group_ids.add(str(uuid.UUID(group['entryuuid'][0])))
        if len(group.get('cn', [])) != 1:
            raise ValueError('Every imported group needs one readable CN')
    if not people:
        raise ValueError('Empty user scope; do not deploy an empty snapshot')
    for uid in values['ADMIN_UIDS'].split():
        if uid.lower() not in people:
            raise ValueError('Approved administrator is outside the eligible scope: ' + uid)
    for identifier in values['ADMIN_GROUP_UUIDS'].split():
        if str(uuid.UUID(identifier)) not in group_ids:
            raise ValueError('Approved administrator group is outside the group scope')
    return {'users': len(users), 'groups': len(groups)}


def main():
    require_root()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legacy', action='store_true', help='Use the existing 11389 relay for the pre-maintenance audit')
    args = parser.parse_args()
    values = read_env()
    endpoint = 'ldap://127.0.0.1:11389' if args.legacy else 'ldap://127.0.0.1:12389'
    users = search(values['LDAP_USER_BASE'], values['LDAP_USER_FILTER'], ['uid', 'entryUUID'], endpoint)
    groups = search(values['LDAP_GROUP_BASE'], values['LDAP_GROUP_FILTER'], ['cn', 'entryUUID'], endpoint)
    print('Complete paged inventory:', json.dumps(validate(users, groups, values)))
    print('Compare these counts with NetOps expected counts; ACL-limited visibility cannot be inferred from success')


if __name__ == '__main__':
    main()
