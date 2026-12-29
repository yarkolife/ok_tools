"""Rules for the accounts: their e-mail addresses and who may change them."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


def find_all(email: str, **conditions) -> list:
    """Accounts with this address, the best match first.

    Upper and lower case are the same address, but old accounts may differ
    only in it: the exact one comes first, then the one in lower case, then
    the oldest.
    """
    if not email:
        return []
    found = get_user_model().objects.filter(email__iexact=email, **conditions)
    return sorted(found, key=lambda user: (
        user.email != email, user.email != email.lower(), user.pk))


def find(email: str, **conditions):
    """The best match of ``find_all`` or None."""
    return next(iter(find_all(email, **conditions)), None)


def is_taken(email: str, account=None) -> bool:
    """Does another account have this address, in whatever case?"""
    return any(user.pk != getattr(account, 'pk', None) for user in find_all(email))


def clean_address(email: str, account=None) -> str:
    """New address of an account in lower case; an unchanged one stays as it is."""
    if account and account.pk and email == account.email:
        return email
    if is_taken(email, account):
        raise ValidationError(
            _('The e-mail address %(email)s already exists.') % {'email': email})
    return email.lower()


def masked(email) -> str:
    """Address for the log."""
    name, at, domain = str(email or '').rpartition('@')
    return f'{name[:1]}***@{domain}' if at else '***'


def may_manage(actor, account) -> bool:
    """Accounts of the staff belong to the superusers and to their owner."""
    if actor.is_superuser or account is None:
        return True
    if account.is_superuser:
        return False
    return not account.is_staff or account.pk == actor.pk
