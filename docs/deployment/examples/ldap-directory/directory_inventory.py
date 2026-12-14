"""Paged OpenLDAP audit and optional Kiwi group reconciliation.

Run via Kiwi manage.py shell. No user credentials, passwords or privilege flags
are imported. Audit is the default; group mutation requires an explicit mode.
"""
import json
import os
import re
import uuid

PAGED = '1.2.840.113556.1.4.319'  # RFC 2696; used by OpenLDAP too.
UID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}')


def validate(config):
    if 'REPLACE_WITH' in json.dumps(config):
        raise ValueError('Fill every REPLACE_WITH value in directory.json')
    for key in ('user_base', 'group_base', 'user_filter', 'group_filter'):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError('Missing directory setting: ' + key)
    for key in ('user_filter', 'group_filter'):
        if not config[key].startswith('(') or not config[key].endswith(')') or '{username}' in config[key]:
            raise ValueError('Use a complete static LDAP expression: ' + key)
    if not 1 <= config['page_size'] <= 1000:
        raise ValueError('page_size must be between 1 and 1000')
    if not 0 <= config['maximum_drop_fraction'] < 1:
        raise ValueError('maximum_drop_fraction must be between 0 and 1')
    for kind in ('users', 'groups'):
        if not 0 <= config['minimum_' + kind] <= config['maximum_' + kind]:
            raise ValueError('Invalid inventory count limits')
    for key in ('backstage_admin_uids', 'backstage_admin_group_uuids'):
        if not isinstance(config.get(key), list) or any(not isinstance(item, str) for item in config[key]):
            raise ValueError(key + ' must be an array of strings')
    if not isinstance(config.get('flatten_nested_kiwi_groups'), bool):
        raise ValueError('flatten_nested_kiwi_groups must be a JSON boolean')
    return config


def values(entry, name):
    attrs = {k.lower(): v for k, v in entry.get('attributes', {}).items()}
    value = attrs.get(name.lower(), [])
    if value is None:
        return []
    return [str(v) for v in (value if isinstance(value, (list, tuple)) else [value])]


def single(entry, name):
    result = values(entry, name)
    if len(result) != 1 or not result[0]:
        raise ValueError('Expected one readable ' + name + ' at ' + entry['dn'])
    return result[0]


def read_all(raw, base, predicate, attributes, config, maximum):
    from ldap3 import SUBTREE
    result, cookie, seen_cookies = [], None, set()
    while True:
        raw.search(base, predicate, search_scope=SUBTREE, attributes=attributes,
                   paged_size=config['page_size'], paged_cookie=cookie,
                   paged_criticality=True, size_limit=0)
        if raw.result.get('result') != 0:
            raise RuntimeError('Incomplete LDAP search: ' + str(raw.result.get('description', 'unknown')))
        if any(item['type'] == 'searchResRef' for item in raw.response):
            raise RuntimeError('LDAP referrals require an explicit scope review')
        result.extend(item for item in raw.response if item['type'] == 'searchResEntry')
        if len(result) > maximum:
            raise RuntimeError('LDAP count exceeds the reviewed maximum; no groups changed')
        control = raw.result.get('controls', {}).get(PAGED)
        if control is None:
            raise RuntimeError('LDAP paging control missing; refusing a potentially partial inventory')
        cookie = control.get('value', {}).get('cookie')
        if not cookie:
            return result
        marker = repr(cookie)
        if marker in seen_cookies:
            raise RuntimeError('LDAP paging cookie repeated')
        seen_cookies.add(marker)


def collect(raw, config, previous=None):
    users = read_all(raw, config['user_base'], config['user_filter'],
                     ['uid', 'cn', 'entryUUID', 'givenName', 'sn', 'mail'], config, config['maximum_users'])
    groups = read_all(raw, config['group_base'], config['group_filter'],
                      ['cn', 'entryUUID', 'objectClass', 'member', 'uniqueMember', 'memberUid'],
                      config, config['maximum_groups'])
    counts = {'users': len(users), 'groups': len(groups)}
    for kind, count in counts.items():
        if count < config['minimum_' + kind]:
            raise RuntimeError('LDAP inventory below minimum_' + kind)
        old = (previous or {}).get(kind, 0)
        if old and count < old * (1 - config['maximum_drop_fraction']):
            raise RuntimeError('Large ' + kind + ' count drop; review scope/ACLs before reconciling')
    people, by_dn, by_uid, seen_uuids = [], {}, {}, set()
    for entry in users:
        uid = single(entry, 'uid')
        if not UID.fullmatch(uid):
            raise ValueError('UID is unsuitable for the Backstage catalog: ' + uid)
        identifier = str(uuid.UUID(single(entry, 'entryUUID')))
        if uid.casefold() in by_uid or identifier in seen_uuids:
            raise ValueError('Duplicate UID (case-insensitive) or entryUUID in user scope')
        seen_uuids.add(identifier)
        person = {'uid': uid, 'dn': entry['dn'], 'uuid': identifier, 'mail': values(entry, 'mail'),
                  'first_name': (values(entry, 'givenName') or [''])[0],
                  'last_name': (values(entry, 'sn') or [''])[0]}
        people.append(person)
        by_dn[entry['dn'].strip().casefold()] = uid
        by_uid[uid.casefold()] = uid
    directory_groups, group_by_dn = [], {}
    for entry in groups:
        identifier = str(uuid.UUID(single(entry, 'entryUUID')))
        if identifier in seen_uuids:
            raise ValueError('Duplicate entryUUID in directory scope')
        seen_uuids.add(identifier)
        item = {'uuid': identifier, 'name': single(entry, 'cn'), 'dn': entry['dn'],
                'members': [], 'children': [], 'unresolved_members': 0}
        directory_groups.append(item)
        group_by_dn[entry['dn'].strip().casefold()] = identifier
    for entry, group in zip(groups, directory_groups):
        members, children, unresolved = set(), set(), 0
        dns = values(entry, 'member') + [re.sub(r"#'[01]*'B$", '', dn, flags=re.I)
                                        for dn in values(entry, 'uniqueMember')]
        for dn in dns:
            key = dn.strip().casefold()
            if key in by_dn:
                members.add(by_dn[key])
            elif key in group_by_dn:
                children.add(group_by_dn[key])
            else:
                unresolved += 1
        for uid in values(entry, 'memberUid'):
            if not UID.fullmatch(uid):
                raise ValueError('Invalid memberUid in directory group')
            if uid.casefold() in by_uid:
                members.add(by_uid[uid.casefold()])
            else:
                unresolved += 1
        group.update(members=sorted(members), children=sorted(children), unresolved_members=unresolved)
    indexed = {group['uuid']: group for group in directory_groups}
    computed = {}
    def closure(identifier, visiting):
        if identifier in visiting:
            raise ValueError('Nested LDAP groups contain a cycle')
        if identifier in computed:
            return computed[identifier]
        group = indexed[identifier]
        members = set(group['members'])
        for child in group['children']:
            members.update(closure(child, visiting | {identifier}))
        computed[identifier] = members
        return members
    for group in directory_groups:
        effective = closure(group['uuid'], set())
        if config['flatten_nested_kiwi_groups']:
            group['members'] = sorted(effective)
    mail_users = {}
    for person in people:
        for mail in person['mail']:
            mail_users.setdefault(mail.casefold(), set()).add(person['uid'])
    return {'counts': counts, 'users': people, 'groups': directory_groups,
            'missing_mail_users': [p['uid'] for p in people if not p['mail']],
            'duplicate_mail_values': sorted(mail for mail, uids in mail_users.items() if len(uids) > 1),
            'unresolved_group_members': sum(g['unresolved_members'] for g in directory_groups)}


def apply_groups(snapshot, config):
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db import transaction
    if settings.LDAP_AUTH_SEARCH_BASE.strip().casefold() != config['user_base'].strip().casefold():
        raise RuntimeError('Kiwi search base differs from the approved inventory scope')
    if os.environ.get('LDAP_REQUIRED_FILTER') != config['user_filter']:
        raise RuntimeError('Kiwi LDAP_REQUIRED_FILTER differs from the approved inventory filter')
    User = get_user_model()
    profiles = {u.username: u.pk for u in User.objects.filter(username__in=[u['uid'] for u in snapshot['users']])}
    if len(profiles) != len(snapshot['users']):
        raise RuntimeError('Run ldap_sync_users successfully before reconciling groups')
    desired = {'ldap:' + g['uuid']: [profiles[uid] for uid in g['members']] for g in snapshot['groups']}
    existing = list(Group.objects.filter(name__startswith='ldap:'))
    for group in existing:
        try:
            uuid.UUID(group.name[5:])
        except ValueError:
            raise RuntimeError('Reserved ldap: group prefix already used by an unrelated group') from None
    with transaction.atomic():
        # The native bulk command skips absent LDAP attributes. Clear removed
        # optional metadata explicitly; never touch active/privilege/password fields.
        for person in snapshot['users']:
            User.objects.filter(pk=profiles[person['uid']]).update(
                first_name=person['first_name'], last_name=person['last_name'],
                email=person['mail'][0] if len(person['mail']) == 1 else '')
        for name, ids in desired.items():
            group, _ = Group.objects.get_or_create(name=name)
            group.user_set.set(ids)
        for group in existing:
            if group.name not in desired:
                group.user_set.clear()  # Keep row, PK and permissions; never delete history.
    return len(desired)


def main():
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django_python3_ldap.ldap import connection
    config = validate(json.loads(os.environ['LDAP_DIRECTORY_CONFIG_JSON']))
    expected = {'username': 'uid', 'first_name': 'givenName', 'last_name': 'sn', 'email': 'mail'}
    if settings.LDAP_AUTH_USER_FIELDS != expected:
        raise RuntimeError('Review the LDAP profile mapping; this sync expects only UID/name/email fields')
    hook = getattr(settings, 'LDAP_AUTH_SYNC_USER_RELATIONS', 'django_python3_ldap.utils.sync_user_relations')
    from django_python3_ldap.utils import sync_user_relations
    if hook not in ('django_python3_ldap.utils.sync_user_relations', sync_user_relations):
        raise RuntimeError('Review the custom user-relations hook before this bulk sync')
    previous = json.loads(os.environ.get('LDAP_DIRECTORY_PREVIOUS_COUNTS', '{}'))
    with connection() as wrapped:
        if wrapped is None:
            raise RuntimeError('Directory connection failed')
        snapshot = collect(wrapped._connection, config, previous)
    profiles = get_user_model().objects.filter(username__in=[u['uid'] for u in snapshot['users']])
    spellings = {u['uid'].casefold(): u['uid'] for u in snapshot['users']}
    for username in get_user_model().objects.values_list('username', flat=True).iterator():
        if username.casefold() in spellings and spellings[username.casefold()] != username:
            raise RuntimeError('Review case-variant existing Kiwi username before bulk sync: ' + username)
    collisions = [u.username for u in profiles if u.has_usable_password()]
    if collisions:
        raise RuntimeError('Matching Kiwi profiles have local passwords; review identity ownership first: ' + ', '.join(collisions))
    mode = os.environ.get('LDAP_DIRECTORY_MODE', 'audit')
    if mode == 'groups':
        changed = apply_groups(snapshot, config)
        print(json.dumps({'counts': snapshot['counts'], 'groups_reconciled': changed,
                          'unresolved_group_members': snapshot['unresolved_group_members']}))
    elif mode == 'audit':
        print(json.dumps(snapshot, indent=2))
    else:
        raise ValueError('LDAP_DIRECTORY_MODE must be audit or groups')


if __name__ == '__main__':
    main()
