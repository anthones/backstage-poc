"""Read-only directory resolver. Run through Kiwi manage.py shell, never as a bare host script.

Outputs JSON only. No privileges are granted. Anonymous search uses the same
configured LDAP transport as Kiwi (working legacy settings or the pinned relay).
"""
import json
import os
import re
import sys
from django_python3_ldap.ldap import connection
from ldap3 import BASE, SUBTREE
from ldap3.utils.conv import escape_filter_chars


def values(entry, name):
    result = entry.get('attributes', {}).get(name, [])
    return result if isinstance(result, list) else [result]


def resolve():
    uid_attr = os.environ.get('POC_LDAP_UID_ATTRIBUTE', 'uid')
    object_class = os.environ.get('POC_LDAP_OBJECT_CLASS', 'inetOrgPerson')
    bases = list(dict.fromkeys(base for base in (
        os.environ['POC_LDAP_USER_BASE'], os.environ.get('POC_LDAP_ADMIN_BASE', '')) if base))
    admins = set(os.environ.get('POC_APP_ADMIN_UIDS', '').split())
    admins.update(os.environ.get('POC_LDAP_ADMIN_UIDS', '').split())
    requested = {os.environ['POC_PILOT_UID'], *admins}
    group_dn = os.environ.get('POC_LDAP_ADMIN_GROUP_DN', '')
    with connection() as wrapped:
        if wrapped is None:
            raise RuntimeError('Directory connection failed')
        raw = wrapped._connection

        def search(base, scope, query, attributes):
            raw.search(base, query, search_scope=scope, attributes=attributes, size_limit=2)
            if raw.result.get('result') != 0:
                raise RuntimeError('LDAP search did not finish successfully')
            return [entry for entry in raw.response if entry['type'] == 'searchResEntry']

        if group_dn:
            attribute = os.environ.get('POC_LDAP_ADMIN_GROUP_ATTRIBUTE', 'member')
            if attribute not in ('member', 'uniqueMember', 'memberUid'):
                raise RuntimeError('Use member, uniqueMember, or memberUid for group membership')
            groups = search(group_dn, BASE, '(objectClass=*)', [attribute])
            if len(groups) != 1 or not values(groups[0], attribute):
                raise RuntimeError('Admin group missing, empty, or unreadable; no implicit admin grant')
            for member in values(groups[0], attribute):
                if attribute == 'memberUid':
                    admins.add(str(member))
                else:
                    # uniqueMember may carry an optional RFC 4517 bit-string suffix.
                    dn = re.sub(r"#'[01]+'B$", '', str(member), flags=re.IGNORECASE)
                    entries = search(dn, BASE, '(objectClass=*)', [uid_attr])
                    if len(entries) != 1 or len(values(entries[0], uid_attr)) != 1:
                        raise RuntimeError('A group member has no unique readable UID; use personal accounts')
                    admins.add(str(values(entries[0], uid_attr)[0]))
            requested.update(admins)
        users_by_dn = {}
        for uid in sorted(requested):
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}', uid):
                raise RuntimeError('Replace placeholder/invalid UID; use a valid personal Backstage identity')
            matches = {}
            query = f'(&(objectClass={escape_filter_chars(object_class)})({uid_attr}={escape_filter_chars(uid)}))'
            for base in bases:
                for entry in search(base, SUBTREE, query, [uid_attr, 'mail', 'givenName', 'sn']):
                    matches.setdefault(entry['dn'].lower(), {**entry, 'search_base': base})
            if len(matches) != 1:
                raise RuntimeError(f'UID {uid!r}: expected one person entry across configured bases; a root/bind DN is not a person account')
            entry = next(iter(matches.values()))
            actual_uid = values(entry, uid_attr)
            if len(actual_uid) != 1:
                raise RuntimeError('User entry must have one UID')
            key = entry['dn'].casefold()
            previous = users_by_dn.get(key, {})
            users_by_dn[key] = {'uid': str(actual_uid[0]), 'dn': entry['dn'], 'base': entry['search_base'],
                                'admin': bool(previous.get('admin')) or uid in admins}
    users = list(users_by_dn.values())
    return {'users': users, 'admin_uids': sorted(user['uid'] for user in users if user['admin'])}


if __name__ == '__main__':
    try:
        print(json.dumps(resolve(), indent=2))
    except Exception as error:
        print('Directory resolution failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)
