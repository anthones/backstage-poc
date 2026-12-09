"""Provision/promote directory-validated users via trusted SSH. Run in Django shell.

Input is the JSON produced by resolve-directory-users.py; no local credentials
or activation flows are used. All database promotions commit together.
"""
import json
import os
from django.contrib.auth import get_user_model
from django.db import transaction
from django_python3_ldap.ldap import connection
from tcms.kiwi_auth.ldap import format_username


def promote(records):
    admins = [record for record in records['users'] if record.get('admin')]
    if not admins:
        raise RuntimeError('No directory-validated personal administrators selected')
    for record in admins:
        # The resolver's saved result must still match the current eligible entry.
        if format_username({'username': record['uid']}).lower() != record['dn'].lower():
            raise RuntimeError('Directory identity changed; resolve the administrator list again')
    with transaction.atomic():
        for record in admins:
            existing = get_user_model().objects.filter(username=record['uid']).first()
            if existing is not None and not existing.is_active:
                raise RuntimeError('Refusing to reactivate a locally disabled Kiwi profile')
            with connection() as directory:
                if directory is None:
                    raise RuntimeError('LDAP connection failed')
                user = directory.get_user(username=record['uid'])
            if user is None or not user.is_active:
                raise RuntimeError('No active eligible directory profile')
            user.is_staff = True
            user.is_superuser = True
            user.set_unusable_password()
            user.save(update_fields=['is_staff', 'is_superuser', 'password'])
            print('Promoted directory user:', user.get_username())


if __name__ == '__main__':
    promote(json.loads(os.environ['POC_DIRECTORY_USERS_JSON']))
