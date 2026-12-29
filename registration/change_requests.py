"""Requests to change data the staff already checked.

A verified profile is locked. Its owner may ask for a change; the old data
stay in use until somebody of the staff accepts. ``Handler`` says for one kind
of record which fields may be asked for and what accepting does, so further
kinds of records can use the same table, pages and rules.
"""

from . import accounts
from .models import ChangeRequest
from .models import Profile
from dataclasses import dataclass
from django.conf import settings
from django.contrib.admin.models import CHANGE
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Model
from django.urls import reverse
from django.utils import formats
from django.utils import timezone
from django.utils import translation
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from typing import Any
import datetime
import hashlib
import json
import logging


logger = logging.getLogger('django')


class ChangeRequestError(Exception):
    """The request can not be handled this way; the text is for the page."""


@dataclass(frozen=True)
class Row:
    """One field of a request for display."""

    name: str
    label: Any
    old: str
    new: str
    # The staff changed the data after the request was written.
    moved: bool
    at_request: str


class Handler:
    """Rules for one kind of record; this is what most kinds have in common."""

    model = None
    label = ''
    # Names of the fields that may be asked for, in the order of the page.
    fields = ()
    # Changes of these need a look at the ID document.
    identity = frozenset()
    needs_signature = False

    def field(self, name):
        """Model field behind a name."""
        return self.model._meta.get_field(name)

    def holder(self, target, name):
        """Record that holds the field."""
        return target

    def title(self, target) -> str:
        """Name of the record for lists and notifications."""
        return str(target)

    def current(self, target) -> dict:
        """Values in use now, ready for JSON."""
        return {name: to_json(getattr(self.holder(target, name), self.field(name).attname))
                for name in self.fields if self.holder(target, name)}

    def initial(self, values: dict) -> dict:
        """Stored values as a form expects them."""
        return {name: from_json(self.field(name), value) for name, value in values.items()}

    def prepare(self, target, values: dict) -> dict:
        """Values as they are stored."""
        return values

    def check(self, target, values: dict) -> None:
        """Refuse values that can not be used."""

    def may_decide(self, user, change) -> bool:
        """Further limits for whoever may change the record."""
        return True

    def search(self, term: str) -> list:
        """Keys of the records with this text, besides the name of the owner."""
        return []

    def signature(self, target) -> dict | None:
        """The signature in use."""
        return None

    def notes(self, target, change) -> list[str]:
        """Hints for whoever decides."""
        return []


class ProfileHandler(Handler):
    """Personal data of a verified profile, with the e-mail address."""

    model = Profile
    label = _('Profile')
    fields = ('first_name', 'last_name', 'gender', 'birthday', 'street',
              'house_number', 'zipcode', 'city', 'email')
    # Written in the ID document: somebody has to look at it.
    identity = {'first_name', 'last_name', 'birthday'}

    def field(self, name):
        """Model field behind a name."""
        model = get_user_model() if name == 'email' else Profile
        return model._meta.get_field(name)

    def holder(self, profile, name):
        """Record that holds the field."""
        return profile.okuser if name == 'email' else profile

    def locked(self, profile) -> bool:
        """Changes need a request; otherwise the owner edits the data directly."""
        return profile.verified

    def owner(self, profile):
        """Profile that may ask."""
        return profile

    def user_url(self, profile) -> str:
        """Page of the user."""
        return reverse('registration:user_data')

    def prepare(self, profile, values: dict) -> dict:
        """A new address in lower case; another case alone is no change."""
        email = values.get('email')
        if not email or not profile.okuser:
            return values
        present = profile.okuser.email or ''
        return {**values, 'email': present if email.lower() == present.lower() else email.lower()}

    def may_decide(self, user, change) -> bool:
        """The address opens the account, see ``accounts.may_manage``."""
        return 'email' not in change.new_values or accounts.may_manage(user, change.profile.okuser)

    def check(self, profile, values: dict) -> None:
        """Refuse an e-mail address that belongs to another account."""
        email = values.get('email')
        if email and accounts.is_taken(email, profile.okuser):
            raise ChangeRequestError(
                _('The e-mail address %(email)s already exists.') % {'email': email})

    def apply(self, profile, change) -> None:
        """Write the values, nothing else of the record."""
        values = self.prepare(profile, change.new_values)
        self.check(profile, values)
        holders = {}
        for name, value in values.items():
            holder = self.holder(profile, name)
            setattr(holder, name, from_json(self.field(name), value))
            holders.setdefault(holder, []).append(name)
        for holder, names in holders.items():
            holder.full_clean(exclude=[
                f.name for f in holder._meta.fields if f.name not in names])
            holder.save(update_fields=names)


HANDLERS = {'registration.profile': ProfileHandler()}


def handler_for(change: ChangeRequest):
    """Rules for the kind of record this request is about."""
    kind = change.content_type
    return HANDLERS.get(f'{kind.app_label}.{kind.model}')


def to_json(value):
    """Value of a field for the JSON columns; empty is always ''."""
    if value is None or value == []:
        return ''
    if isinstance(value, Model):
        return value.pk
    if isinstance(value, datetime.datetime):
        return value.astimezone(datetime.timezone.utc).isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


def from_json(field, value):
    """Stored value as the model field holds it."""
    if value == '' and field.null and not field.empty_strings_allowed:
        return None
    return field.to_python(value)


def _same(one, other) -> bool:
    """A form changes line ends and outer spaces of a text by itself."""
    if isinstance(one, str) and isinstance(other, str):
        return one.replace('\r\n', '\n').strip() == other.replace('\r\n', '\n').strip()
    return one == other


def display(field, value) -> str:
    """Text of a stored value for people."""
    if value == '':
        return ''
    if isinstance(value, bool):
        return gettext('Yes') if value else gettext('No')
    if isinstance(value, list):
        return ', '.join(str(part) for part in value)
    if field.is_relation:
        return str(field.related_model.objects.filter(pk=value).first() or value)
    value = field.to_python(value)
    if isinstance(value, datetime.datetime):
        return formats.date_format(timezone.localtime(value), 'd.m.Y H:i')
    if field.choices:
        return str(dict(field.flatchoices).get(value, value))
    if isinstance(value, datetime.date):
        return formats.date_format(value, 'd.m.Y')
    return str(value)


def rows(change: ChangeRequest) -> list[Row]:
    """The fields of a request; an open one is compared with the data of now."""
    handler = handler_for(change)
    now = handler.current(change.target) if change.is_open and change.target else change.old_values
    result = []
    for name in handler.fields:
        if name not in change.new_values:
            continue
        field = handler.field(name)
        old = change.old_values.get(name, '')
        result.append(Row(
            name=name, label=field.verbose_name,
            old=display(field, now.get(name, '')),
            new=display(field, change.new_values[name]),
            moved=now.get(name, '') != old,
            at_request=display(field, old)))
    return result


def fingerprint(change: ChangeRequest) -> str:
    """What the page shows: accepting works only for exactly this state."""
    now = handler_for(change).current(change.target)
    signed = (change.signature or {}).get('signature_signed_at')
    seen = [change.new_values, change.reason, signed, {k: now.get(k) for k in change.new_values}]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()[:32]


def for_target(target):
    """All requests about a record, the newest first."""
    return ChangeRequest.objects.filter(
        content_type=ContentType.objects.get_for_model(target), object_id=target.pk)


def open_request(target) -> ChangeRequest | None:
    """The request that waits for a decision; there is never more than one."""
    return for_target(target).filter(status=ChangeRequest.OPEN).first()


def _lock(target):
    """Everything about one record happens one after the other."""
    return type(target).objects.select_for_update().get(pk=target.pk)


@transaction.atomic
def submit(target, values: dict, reason: str, signature: dict | None = None) -> ChangeRequest:
    """Write a new request or change the open one; ``values`` as cleaned by the form."""
    target = _lock(target)
    handler = HANDLERS[target._meta.label_lower]
    if not handler.locked(target):
        raise ChangeRequestError(_('You can change your data directly.'))
    now = handler.current(target)
    values = handler.prepare(target, values)
    wanted = {name: to_json(values[name]) for name in handler.fields
              if name in values and name in now and not _same(to_json(values[name]), now[name])}
    if not wanted:
        raise ChangeRequestError(_('Nothing is different from the present data.'))
    if handler.needs_signature and not signature:
        raise ChangeRequestError(_('Please sign the request.'))
    handler.check(target, wanted)
    change = open_request(target) or ChangeRequest(
        content_type=ContentType.objects.get_for_model(target), object_id=target.pk,
        profile=handler.owner(target))
    change.old_values = {name: now[name] for name in wanted}
    change.new_values = wanted
    change.reason = reason
    change.signature = signature
    change.save()
    return change


@transaction.atomic
def withdraw(target) -> bool:
    """The owner takes the open request back; False if there is none any more."""
    change = open_request(_lock(target))
    if change is None:
        return False
    change.close(ChangeRequest.WITHDRAWN)
    return True


def may_decide(user, change: ChangeRequest) -> bool:
    """Whoever may change the record decides, but not about the own data."""
    kind = change.content_type
    if not user.has_perm(f'{kind.app_label}.change_{kind.model}'):
        return False
    if not handler_for(change).may_decide(user, change):
        return False
    return user.is_superuser or change.profile.okuser_id != user.pk


def _locked_open(change: ChangeRequest) -> ChangeRequest:
    _lock(change.target)
    change = ChangeRequest.objects.get(pk=change.pk)
    if not change.is_open:
        raise ChangeRequestError(
            _('This request was already closed: %(status)s.') % {'status': change.get_status_display()})
    return change


@transaction.atomic
def accept(change: ChangeRequest, user, seen: str, id_seen=False, moved_ok=False) -> ChangeRequest:
    """Put the wanted values into use, once and only as shown on the page."""
    change = _locked_open(change)
    handler = handler_for(change)
    if not may_decide(user, change):
        raise ChangeRequestError(_('You may not decide about this request.'))
    if seen != fingerprint(change):
        raise ChangeRequestError(
            _('The request or the data changed in the meantime. Please look at them again.'))
    if any(row.moved for row in rows(change)) and not moved_ok:
        raise ChangeRequestError(
            _('The data changed after the request was written. Please confirm that it is still right.'))
    if handler.identity & set(change.new_values) and not id_seen:
        raise ChangeRequestError(
            _('For a new name or birthday, please confirm that you have seen the ID document.'))
    now = handler.current(change.target)
    if not set(change.new_values) <= set(now):
        raise ChangeRequestError(
            _('The data changed so much that this request can not be applied. Please decline it.'))
    change.old_values = {name: now[name] for name in change.new_values}
    try:
        change.old_signature = handler.signature(change.target)
        handler.apply(change.target, change)
    except ValidationError as error:
        raise ChangeRequestError(' '.join(error.messages))
    change.id_seen = bool(id_seen)
    change.close(ChangeRequest.ACCEPTED, user)
    LogEntry.objects.create(
        user=user, content_type=change.content_type, object_id=change.object_id,
        object_repr=str(change.target)[:200], action_flag=CHANGE,
        change_message=json.dumps([{'changed': {'fields': [
            str(handler.field(name).verbose_name) for name in change.new_values]}}]))
    transaction.on_commit(lambda: send_decision(change))
    return change


@transaction.atomic
def reject(change: ChangeRequest, user, note: str) -> ChangeRequest:
    """Leave the data as they are and tell the owner why."""
    change = _locked_open(change)
    if not may_decide(user, change):
        raise ChangeRequestError(_('You may not decide about this request.'))
    note = note.strip()
    if not note:
        raise ChangeRequestError(_('Please write a reason, the user reads it in the e-mail.'))
    change.decision_note = note
    change.close(ChangeRequest.REJECTED, user)
    transaction.on_commit(lambda: send_decision(change))
    return change


def state(target) -> dict:
    """For the page of the user: the last request, a decided one for 30 days."""
    change = for_target(target).first()
    shown = change and (change.is_open or (
        change.status in (change.ACCEPTED, change.REJECTED)
        and change.decided_at > timezone.now() - datetime.timedelta(days=30)))
    return {'change': change, 'change_rows': rows(change)} if shown else {}


def admin_state(target) -> dict:
    """For the page of the staff: the open request and what was accepted before."""
    found = for_target(target).defer('signature', 'old_signature')
    return {
        'change_request': found.filter(status=ChangeRequest.OPEN).first(),
        'accepted_changes': found.filter(status=ChangeRequest.ACCEPTED),
    }


def close_unneeded(target) -> None:
    """The record is open for editing again, so nobody has to decide any more."""
    ChangeRequest.objects.filter(
        content_type=ContentType.objects.get_for_model(target), object_id=target.pk,
        status=ChangeRequest.OPEN,
    ).update(status=ChangeRequest.UNNEEDED, decided_at=timezone.now())


def recipients(change: ChangeRequest) -> list[str]:
    """The address of the account; after a new address also the old one."""
    # From the database: the account in memory may still have the old address.
    found = list(get_user_model().objects.filter(
        pk=change.profile.okuser_id).values_list('email', flat=True))
    if change.status == ChangeRequest.ACCEPTED and 'email' in change.new_values:
        found.append(change.old_values.get('email'))
    return [address for address in found if address]


def send_decision(change: ChangeRequest) -> None:
    """Mail the decision; a mail server that is down does not undo it."""
    from . import organization_config
    from .email import send_mail

    handler = handler_for(change)
    base = (getattr(settings, 'SITE_BASE_URL', '') or '').rstrip('/')
    # The language of the installation, not that of the person who decides.
    with translation.override(settings.LANGUAGE_CODE):
        context = {
            'first_name': change.profile.first_name,
            'accepted': change.status == ChangeRequest.ACCEPTED,
            'note': change.decision_note,
            'labels': [row.label for row in rows(change)],
            'new_email': change.new_values.get('email', ''),
            'url': f'{base}{handler.user_url(change.target)}' if base else '',
            'about': '' if isinstance(handler, ProfileHandler) else handler.title(change.target),
            'kind': handler.label,
            'ok_name': organization_config.get_organization_name(),
        }
        for address in recipients(change):
            try:
                send_mail(
                    subject_template_name='email/change_request_subject.txt',
                    email_template_name='email/change_request_body.txt',
                    context=context, from_email=settings.EMAIL_HOST_USER, to_email=address)
            except Exception:
                logger.exception('Mail about change request %s was not sent.', change.pk)
