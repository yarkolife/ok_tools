"""Notifications on the phone: who gets what, when, and on which device.

An app declares its kinds with :func:`register` and reports with
:func:`tell`. Independent of the notification centre in the admin: people
choose on the phone, not through their subscriptions, and also authors
without staff rights may be told.

Every notification is a ``PushMessage`` first; the page of the app shows them
as history. Delivery happens in the worker (``deliver``); a task looks every
minute for repeats and for the end of the quiet hours (``deliver_due``).
The protocol itself is in ``webpush``.
"""

from dataclasses import dataclass
from datetime import datetime
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from notifications import webpush
from notifications.models import NotificationConfig
from notifications.models import PushDevice
from notifications.models import PushMessage
from notifications.models import PushPreference
from typing import Any
from typing import Callable
from typing import Dict
from typing import Iterable
from typing import List
from typing import Optional
from typing import Set
from urllib.parse import urlsplit
import base64
import hashlib
import logging


logger = logging.getLogger('django')

TRIAL = 'trial'
COLLECTION = 'collection'
LIFETIME = timedelta(hours=24)
TRIAL_LIFETIME = timedelta(minutes=5)
REPEAT_AFTER = (60, 300, 900)
STALE = timedelta(minutes=10)
MAX_DEVICES = 10
SESSION_KEY = 'push_device'


@dataclass(frozen=True)
class Kind:
    """One kind of notification a person can switch on or off."""

    code: str
    label: Any
    help: Any
    may: Callable[[Any], bool]
    # Is there still something to do? Asked right before sending.
    still: Callable[[PushMessage], bool] = lambda message: True
    # Sends the mail that was left out because the phone was to be told; False if it failed.
    mail: Optional[Callable[[PushMessage], bool]] = None
    default: bool = True
    # Title, text and link as they are right before sending; None when nothing is left to do.
    text: Optional[Callable[[PushMessage], Optional[tuple]]] = None


_kinds: Dict[str, Kind] = {}


def register(kind: Kind) -> Kind:
    _kinds[kind.code] = kind
    return kind


def enabled() -> bool:
    config = NotificationConfig.get_config()
    return config.enabled and config.push_enabled


def kinds_for(user) -> List[Kind]:
    """The kinds this person can receive with their rights."""
    return [kind for kind in _kinds.values() if kind.may(user)]


def has_kinds(user) -> bool:
    return any(kind.may(user) for kind in _kinds.values())


def wants(user, kind: Kind) -> bool:
    preference = PushPreference.objects.filter(user=user).first()
    return (preference.kinds if preference else {}).get(kind.code, kind.default)


# ---------------------------------------------------------------------------
# Keys of the server
# ---------------------------------------------------------------------------

def _fernet():
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(b'oktools-push:' + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _open_key(config: NotificationConfig) -> str:
    from cryptography.fernet import InvalidToken

    if not (config.push_private_key and config.push_public_key):
        return ''
    try:
        return _fernet().decrypt(config.push_private_key.encode()).decode()
    except InvalidToken:
        return ''


def keys() -> tuple:
    """``(private, public)``, made on first use.

    After a change of SECRET_KEY the stored key cannot be read any more: the
    server gets new ones, and the phones, which only accept the old one, have
    to be switched on again.
    """
    config = NotificationConfig.get_config()
    private = _open_key(config)
    if private:
        return private, config.push_public_key
    with transaction.atomic():
        config = NotificationConfig.objects.select_for_update().get(pk=config.pk)
        private = _open_key(config)
        if private:
            return private, config.push_public_key
        if config.push_private_key:
            logger.warning('The key for phone notifications cannot be read (SECRET_KEY changed?): '
                           'a new one is made, phones have to be switched on again')
            PushDevice.objects.all().delete()
        private, public = webpush.generate_keys()
        NotificationConfig.objects.filter(pk=config.pk).update(
            push_private_key=_fernet().encrypt(private.encode()).decode(), push_public_key=public)
    return private, public


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

def endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()


def add_device(user, endpoint: str, p256dh: str, auth: str, name: str = '') -> PushDevice:
    """Switch on a phone. It belongs to one person only: the last one who did."""
    webpush.check_subscription(endpoint, p256dh, auth)
    device, _created = PushDevice.objects.update_or_create(
        endpoint_hash=endpoint_hash(endpoint),
        defaults={'user': user, 'endpoint': endpoint, 'p256dh': p256dh, 'auth': auth,
                  'name': name[:60], 'failing_since': None})
    for old in PushDevice.objects.filter(user=user)[MAX_DEVICES:]:
        old.delete()
    return device


def known_device(user, endpoint: str) -> Optional[PushDevice]:
    """The phone, if this person switched it on.

    When somebody else is logged in on it now, it is switched off: neither
    may the new person read what is meant for the old one, nor did they ask
    for notifications.
    """
    device = PushDevice.objects.filter(endpoint_hash=endpoint_hash(endpoint)).first()
    if device is not None and device.user_id != user.pk:
        device.delete()
        return None
    return device


def forget_device(sender, request=None, user=None, **kwargs) -> None:
    """Logging out switches off the notifications of this phone."""
    pk = getattr(request, 'session', {}).get(SESSION_KEY)
    if pk and user is not None:
        PushDevice.objects.filter(pk=pk, user=user).delete()


def replaces_mail(user, code: str) -> bool:
    """Whether the phone is told instead of the mailbox."""
    kind = _kinds.get(code)
    if kind is None or not enabled() or not kind.may(user) or not wants(user, kind):
        return False
    return (PushPreference.objects.filter(user=user, mails=False).exists()
            and PushDevice.objects.filter(user=user, failing_since__isnull=True).exists())


# ---------------------------------------------------------------------------
# Quiet hours
# ---------------------------------------------------------------------------

def quiet_until(moment=None) -> Optional[datetime]:
    """The end of the quiet hours ``moment`` falls into, else None."""
    config = NotificationConfig.get_config()
    start, end = config.push_quiet_from, config.push_quiet_to
    if not config.push_quiet or start == end:
        return None
    local = timezone.localtime(moment)
    now = local.time()
    if start < end:
        inside, day = start <= now < end, local.date()
    else:
        inside = now >= start or now < end
        day = local.date() + timedelta(days=1 if now >= start else 0)
    return timezone.make_aware(datetime.combine(day, end)) if inside else None


def quiet_text() -> str:
    config = NotificationConfig.get_config()
    if not config.push_quiet or config.push_quiet_from == config.push_quiet_to:
        return ''
    return f'{config.push_quiet_from:%H:%M}–{config.push_quiet_to:%H:%M}'


# ---------------------------------------------------------------------------
# Telling
# ---------------------------------------------------------------------------

def site_language():
    """Texts are written by workers and by people with other languages: use the site's."""
    return translation.override((getattr(settings, 'LANGUAGE_CODE', 'de') or 'de').split('-')[0])


def tell(code: str, users: Iterable[Any], *, title: str, body: str, url: str,
         dedup_key: str, subject: str = '', actor=None, no_mail: Iterable[int] = (),
         delay: Optional[timedelta] = None) -> Set[int]:
    """Queue a notification for everybody who may and wants to get it.

    Returns the ids of those who have one. ``actor`` did it themselves and is
    not told. ``no_mail`` are the people whose mail is left out if they are
    among those; they get it after all if no phone is reached. ``delay``: not
    before that time; ``still`` is asked again then.
    """
    kind = _kinds[code]
    if not enabled():
        return set()
    no_mail = set(no_mail)
    now, told, seen = timezone.now(), set(), set()
    for user in users:
        if (user is None or user.pk in seen or not user.is_active
                or user.pk == getattr(actor, 'pk', None)):
            continue
        seen.add(user.pk)
        if not (kind.may(user) and wants(user, kind)
                and PushDevice.objects.filter(user=user).exists()):
            continue
        start = now + (delay or timedelta())
        until = quiet_until(start)
        due = until or start
        message, created = PushMessage.objects.get_or_create(
            user=user, dedup_key=dedup_key[:255],
            defaults={'kind': code, 'subject': subject, 'title': title[:200], 'body': body[:300],
                      'url': url, 'held': until is not None, 'due_at': due, 'created_at': start,
                      'expires_at': due + LIFETIME, 'instead_of_mail': user.pk in no_mail})
        told.add(user.pk)
        if created and until is None and not delay:  # deliver_due finds what comes later
            _start(message)
    return told


def trial(device: PushDevice, url: str, delay: int) -> PushMessage:
    """A trial for one phone, also in the quiet hours; late enough to close the app."""
    now = timezone.now()
    with site_language():
        message = PushMessage.objects.create(
            user=device.user, device=device, kind=TRIAL, title=_('Trial notification'),
            body=_('Notifications reach this phone.'), url=url,
            dedup_key=f'{TRIAL}|{device.pk}|{now.isoformat()}',
            due_at=now + timedelta(seconds=delay), expires_at=now + TRIAL_LIFETIME)
    _start(message, delay)
    return message


def _start(message: PushMessage, delay: int = 0) -> None:
    from notifications.tasks import deliver_push

    def start():
        try:
            deliver_push.apply_async(args=[message.pk], countdown=delay or None)
        except Exception:  # broker away: deliver_due finds it within a minute
            logger.warning('Could not start sending phone notification %s', message.pk, exc_info=True)

    transaction.on_commit(start)


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def _is_open(message: PushMessage) -> bool:
    """Is it still this person's business, and still to be done?"""
    if not message.user.is_active:
        return False
    if message.kind in (TRIAL, COLLECTION):
        return True
    kind = _kinds.get(message.kind)
    try:
        return bool(kind and kind.may(message.user) and kind.still(message)
                    and (kind.text is None or kind.text(message)))
    except Exception:
        logger.exception('Could not check phone notification %s', message.pk)
        return False


def _is_wanted(message: PushMessage) -> bool:
    return message.kind in (TRIAL, COLLECTION) or wants(message.user, _kinds[message.kind])


def _finish(message: PushMessage, state: str, **values) -> str:
    """Only the worker that holds the message decides about it."""
    PushMessage.objects.filter(pk=message.pk, state=message.state, claimed_at=message.claimed_at).update(
        state=state, claimed_at=None, **values)
    return state


def _give_up(message: PushMessage) -> str:
    """No phone is told: whoever does without mails gets this one after all."""
    _finish(message, PushMessage.FAILED)
    parts = message.parts.select_related('user') if message.kind == COLLECTION else [message]
    for part in parts:
        if part is not message:
            PushMessage.objects.filter(pk=part.pk).update(state=PushMessage.FAILED)
        _send_owed_mail(part)
    return PushMessage.FAILED


def _send_owed_mail(message: PushMessage) -> None:
    kind = _kinds.get(message.kind)
    # Claimed first, so that nobody gets the mail twice.
    if not (kind and kind.mail and PushMessage.objects.filter(
            pk=message.pk, instead_of_mail=True).update(instead_of_mail=False)):
        return
    if not _is_open(message):
        return
    try:
        sent = kind.mail(message)
    except Exception:
        logger.exception('Could not send the mail instead of phone notification %s', message.pk)
        sent = False
    if not sent:  # deliver_due tries again
        PushMessage.objects.filter(pk=message.pk).update(instead_of_mail=True)


def _text_of(message: PushMessage) -> Optional[tuple]:
    """``(title, body, url)``; a collection only names what is open right now."""
    if message.kind != COLLECTION:
        kind = _kinds.get(message.kind)
        return kind.text(message) if kind and kind.text else (message.title, message.body, message.url)
    opened = [part for part in message.parts.select_related('user').order_by('created_at')
              if _is_open(part) and _is_wanted(part)]
    if not opened:
        return None
    if len(opened) == 1:
        return _text_of(opened[0])
    with site_language():
        title = ngettext('%(count)s notification', '%(count)s notifications', len(opened)) % {
            'count': len(opened)}
    texts = [text for text in map(_text_of, opened) if text]
    names = [body or name for name, body, _url in texts]
    return title, (', '.join(names[:3]) + (' …' if len(names) > 3 else ''))[:300], message.url


def deliver(message_id: int) -> str:
    """Send one message; returns its new state ('' when there is nothing to do)."""
    now = timezone.now()
    if not PushMessage.objects.filter(
            pk=message_id, state=PushMessage.WAITING, due_at__lte=now).update(
            state=PushMessage.SENDING, claimed_at=now):
        return ''
    message = PushMessage.objects.select_related('user', 'device').get(pk=message_id)
    text = _text_of(message) if _is_open(message) else None
    if text is None:
        return _finish(message, PushMessage.DROPPED)
    done = list(message.done_devices)
    if not enabled() or not _is_wanted(message) or message.expires_at <= now:
        return _finish(message, PushMessage.SENT) if done else _give_up(message)
    until = quiet_until(now) if message.kind != TRIAL else None
    if until is not None:
        if done:  # one phone has it: do not repeat it in the morning
            return _finish(message, PushMessage.SENT)
        return _finish(message, PushMessage.WAITING, held=message.kind != COLLECTION,
                       due_at=until, expires_at=until + LIFETIME)

    private, _public = keys()
    title, body, url = text
    if message.kind != COLLECTION and text != (message.title, message.body, message.url):
        # The history shows what the phone showed.
        PushMessage.objects.filter(pk=message.pk).update(title=title[:200], body=body[:300], url=url)
    wait = None
    devices = [message.device] if message.device else PushDevice.objects.filter(user=message.user)
    for device in devices:
        if device.pk in done:
            continue
        try:
            result = webpush.send(
                endpoint=device.endpoint, p256dh=device.p256dh, auth=device.auth,
                payload={'title': title, 'body': body, 'url': url, 'tag': f'{message.kind}-{message.pk}'},
                private_key=private, subject=getattr(settings, 'SITE_BASE_URL', '') or 'https://localhost',
                ttl=int((message.expires_at - now).total_seconds()), topic=f'{message.kind}-{message.pk}')
        except webpush.PushError:
            result = webpush.Result(webpush.GONE, None, '', None)
        if result.outcome == webpush.SENT:
            done.append(device.pk)
            PushMessage.objects.filter(pk=message.pk).update(done_devices=done, sent_at=timezone.now())
            PushDevice.objects.filter(pk=device.pk).update(
                last_success_at=timezone.now(), failing_since=None)
            continue
        logger.warning('Phone notification %s: %s answers %s (%s) %s', message.pk,
                       urlsplit(device.endpoint).hostname, result.status, result.outcome, result.detail)
        if result.outcome == webpush.GONE:
            PushDevice.objects.filter(pk=device.pk).delete()
            continue
        PushDevice.objects.filter(pk=device.pk, failing_since=None).update(failing_since=timezone.now())
        if result.outcome == webpush.RETRY:
            wait = max(wait or 0, result.retry_after or 0)

    if wait is not None and message.attempts < len(REPEAT_AFTER):
        due = timezone.now() + timedelta(seconds=max(wait, REPEAT_AFTER[message.attempts]))
        return _finish(message, PushMessage.WAITING, attempts=message.attempts + 1, due_at=due)
    return _finish(message, PushMessage.SENT) if done else _give_up(message)


def _collect(user_id: int) -> None:
    """The end of the quiet hours: one notification for all that is still open."""
    from django.contrib.auth import get_user_model

    with transaction.atomic():
        # One worker per person, or each would collect a part of the night.
        user = get_user_model().objects.select_for_update().get(pk=user_id)
        now = timezone.now()
        held = PushMessage.objects.filter(
            user=user, state=PushMessage.WAITING, held=True, due_at__lte=now)
        # What is over, no longer open or not wanted: deliver() finds out by itself.
        ids = [m.pk for m in held.select_related('user').order_by('created_at')
               if m.expires_at > now and _is_open(m) and _is_wanted(m)]
        if len(ids) < 2:
            held.update(held=False)
            return
        held.exclude(pk__in=ids).update(held=False)
        collection = PushMessage.objects.create(
            user=user, kind=COLLECTION, title=COLLECTION, url=page_url(),
            dedup_key=f'{COLLECTION}|{ids[-1]}', expires_at=now + LIFETIME)
        PushMessage.objects.filter(pk__in=ids).update(state=PushMessage.COLLECTED, collection=collection)


def page_url() -> str:
    from django.urls import reverse

    return reverse('beitraege:mitteilungen')


def start_mails() -> None:
    """Notifications were switched off: mails left out for waiting ones are due now."""
    from notifications.tasks import deliver_due_push

    def start():
        try:
            deliver_due_push.delay()
        except Exception:
            logger.warning('Could not start the mails left out for phone notifications', exc_info=True)

    if PushMessage.objects.filter(state=PushMessage.WAITING).exists():
        transaction.on_commit(start)


def deliver_due() -> Dict[str, Any]:
    now = timezone.now()
    # A worker that was stopped in the middle leaves a message behind.
    PushMessage.objects.filter(state=PushMessage.SENDING, claimed_at__lt=now - STALE).update(
        state=PushMessage.WAITING, claimed_at=None)
    waiting = PushMessage.objects.filter(state=PushMessage.WAITING)
    if not enabled():
        waiting.update(held=False, due_at=now)
    elif quiet_until(now) is None:
        held = waiting.filter(held=True, due_at__lte=now)
        for user_id in list(held.order_by().values_list('user_id', flat=True).distinct()):
            _collect(user_id)
    count = 0
    due = waiting.filter(held=False, due_at__lte=timezone.now()).order_by('due_at')
    for pk in list(due.values_list('pk', flat=True)[:200]):
        try:
            count += deliver(pk) == PushMessage.SENT
        except Exception:
            logger.exception('Could not send phone notification %s', pk)
    for message in PushMessage.objects.select_related('user').filter(
            state=PushMessage.FAILED, instead_of_mail=True, expires_at__gt=now)[:200]:
        _send_owed_mail(message)
    return {'sent': count}


def recent(user, days: int = 14):
    """What the app shows as history: no trials, no collections, nothing dropped."""
    now = timezone.now()
    # Later than now: meant for later, like the story half an hour after publishing.
    return (PushMessage.objects.filter(user=user, created_at__gte=now - timedelta(days=days), created_at__lte=now)
            .exclude(kind__in=(TRIAL, COLLECTION))
            .exclude(state=PushMessage.DROPPED))
