"""LDAP-only authentication and directory-managed account flows for Kiwi TCMS.

Referenced by dotted paths in local_settings.py; do not import this module
while Django settings are still loading.
"""
import logging
import os
import re

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import HttpResponseNotFound
from django_python3_ldap.auth import LDAPBackend
from django_python3_ldap.ldap import connection
from django_python3_ldap.utils import format_search_filter
from guardian.backends import ObjectPermissionBackend
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

logger = logging.getLogger(__name__)


def format_username(model_fields):
    """Resolve the actual DN by anonymous, exact UID search before user bind.

    connection() without credentials does not invoke this formatter. It reuses
    the configured TLS, endpoint and timeouts. Reader credentials are forbidden
    here because that library path would invoke this formatter recursively.
    """
    if (getattr(settings, "LDAP_AUTH_CONNECTION_USERNAME", None)
            or getattr(settings, "LDAP_AUTH_CONNECTION_PASSWORD", None)):
        raise ImproperlyConfigured("DN discovery uses anonymous search; remove LDAP reader credentials")
    with connection() as anonymous:
        if anonymous is None:
            raise PermissionDenied("Anonymous LDAP connection failed")
        # The raw ldap3 connection is exposed by pinned django-python3-ldap 0.16.1.
        raw = anonymous._connection
        try:
            raw.search(
                settings.LDAP_AUTH_SEARCH_BASE,
                format_search_filter(model_fields),
                attributes=[settings.LDAP_AUTH_USER_FIELDS["username"]],
                size_limit=2,
            )
        except LDAPException as exc:
            # Convert inside the context: its generator also catches LDAPException.
            logger.warning("LDAP DN search failed (%s)", type(exc).__name__)
            raise PermissionDenied("LDAP DN search failed") from exc
        entries = [entry for entry in raw.response if entry["type"] == "searchResEntry"]
        if raw.result.get("result") != 0 or len(entries) != 1 or not entries[0].get("dn"):
            raise PermissionDenied("Expected exactly one eligible LDAP user")
        return entries[0]["dn"]


class LDAPOnlyBackend(LDAPBackend):
    """Keep inherited model permissions, but require an active LDAP login."""

    def authenticate(self, request=None, **credentials):
        user = super().authenticate(request, **credentials)
        return user if user is not None and self.user_can_authenticate(user) else None

    async def aauthenticate(self, request=None, **credentials):
        user = await super().aauthenticate(request, **credentials)
        return user if user is not None and self.user_can_authenticate(user) else None


class ObjectPermissionsOnlyBackend(ObjectPermissionBackend):
    """Guardian permissions without a password authentication fallback."""

    def authenticate(self, request=None, **credentials):
        return None

    async def aauthenticate(self, request=None, **credentials):
        return None


def eligible_filters(ldap_fields):
    """AND exact, escaped lookup values with NetOps' approved LDAP predicate.

    Attribute names come from the trusted LDAP field mapping, not user input.
    The required filter is an administrator-managed LDAP expression.
    """
    filters = [
        f"({attribute}={escape_filter_chars(str(value))})"
        for attribute, value in ldap_fields.items()
    ]
    required_filter = os.environ["LDAP_REQUIRED_FILTER"]
    if "{username}" in required_filter:
        raise ImproperlyConfigured(
            "LDAP_REQUIRED_FILTER is static; the entered UID is already added automatically"
        )
    return [*filters, required_filter]


_LOCAL_ACCOUNT_PATHS = (
    re.compile(r"^/accounts/(?:register|confirm|passwordreset)(?:/|$)"),
    re.compile(r"^/accounts/\d+/reset-user-email(?:/|$)"),
    re.compile(r"^/admin/password_change(?:/|$)"),
    re.compile(r"^/admin/auth/user/(?:add(?:/|$)|[^/]+/password(?:/|$))"),
)


class BlockLocalAccountFlowsMiddleware:
    """Reject local creation, password-reset and email-activation endpoints."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if any(pattern.match(request.path_info) for pattern in _LOCAL_ACCOUNT_PATHS):
            return HttpResponseNotFound(
                "Account credentials and email changes are managed by your directory.",
                content_type="text/plain",
            )
        return self.get_response(request)
