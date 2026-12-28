"""Tell approvers about new posts and authors about the outcome.

Approvers get an OK-Tools notification and, if switched on, a mail with a
personal signed link: it opens the check page on the phone without logging
in. The link is bound to the approver, so the approval is recorded with the
right name, and it expires after a week.

Whoever switched on notifications on the phone gets one there too (see
push_kinds.py) and may do without these mails.
"""

from .models import Beitrag
from .models import BeitragsConfig
from .models import person_name
from datetime import timedelta
from django.conf import settings
from django.core import signing
from django.urls import reverse
from django.utils import timezone
from django.utils import translation
import logging


logger = logging.getLogger('django')

TOKEN_SALT = 'beitraege.freigabe'
TOKEN_MAX_AGE = 7 * 24 * 60 * 60
BY_HAND_OPEN = 'beitraege.by_hand_open'


def approval_token(beitrag: Beitrag, user) -> str:
    return signing.dumps({'b': beitrag.pk, 'u': user.pk}, salt=TOKEN_SALT)


def from_token(token: str):
    """``(beitrag, user)`` of a valid link, else ``(None, None)``."""
    from django.contrib.auth import get_user_model

    try:
        data = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None, None
    beitrag = Beitrag.objects.select_related('thema').filter(pk=data.get('b')).first()
    user = get_user_model().objects.filter(pk=data.get('u'), is_active=True).first()
    if beitrag is None or user is None:
        return None, None
    return beitrag, user


def approval_url(beitrag: Beitrag, user) -> str:
    from .workflow import absolute_url

    return absolute_url(reverse('beitraege:freigabe', args=[approval_token(beitrag, user)]))


def _emit(code, beitrag, payload, recipients=None):
    try:
        from notifications.services import emit
    except (ImportError, RuntimeError):  # the app is not installed
        return
    try:
        emit(code, obj=beitrag, payload=payload, recipients=recipients,
             dedup_key=f'{code}|{beitrag.pk}|{beitrag.updated_at:%Y%m%d%H%M%S}')
    except Exception:
        logger.exception('Could not raise %s for post %s', code, beitrag.pk)


def _mail(to_email, template, context) -> bool:
    from registration.email import send_mail

    language = (getattr(settings, 'LANGUAGE_CODE', 'de') or 'de').split('-')[0]
    try:
        with translation.override(language):
            send_mail(
                subject_template_name=f'email/beitrag_{template}_subject.txt',
                email_template_name=f'email/beitrag_{template}_body.txt',
                context=context,
                from_email=(getattr(settings, 'DEFAULT_FROM_EMAIL', '')
                            or getattr(settings, 'EMAIL_HOST_USER', '') or ''),
                to_email=to_email,
            )
        return True
    except Exception:
        logger.exception('Could not send the %s mail for a post to %s', template, to_email)
        return False


def _phones(code, users, beitrag, what, *, by=None, mail=True) -> set[int]:
    """Tell the phones; returns the people whose mail is left out for that.

    ``what`` names the outcome (see push_kinds). ``mail``: there would be one.
    """
    from django.apps import apps

    if not apps.is_installed('notifications'):
        return set()
    from . import push_kinds
    from notifications import push

    try:
        no_mail = {user.pk for user in users if user is not None and push.replaces_mail(user, code)} if mail else set()
        return no_mail & push_kinds.tell(code, users, beitrag, what, by=by, no_mail=no_mail)
    except Exception:
        logger.exception('Could not tell the phones about post %s', beitrag.pk)
        return set()


def phones_about_reels(what: str, *args) -> None:
    """``daily``, ``open``, ``story`` or ``done`` of push_reels; never stops the caller."""
    from django.apps import apps

    if not apps.is_installed('notifications'):
        return
    from . import push_reels
    from notifications import push

    try:
        if push.enabled():
            getattr(push_reels, f'tell_{what}')(*args)
    except Exception:
        logger.exception('Could not tell the phones: %s', what)


def tell_approvers(beitrag: Beitrag) -> None:
    approvers = list(beitrag.approvers())
    author = beitrag.created_by
    _emit('beitraege.submitted', beitrag, {
        'titel': beitrag.titel,
        'thema': beitrag.thema.name,
        'autor': person_name(author),
    }, recipients=approvers)
    mail = BeitragsConfig.get_config().approval_mail
    no_mail = _phones('beitraege.approval', approvers, beitrag, 'submitted', by=author, mail=mail)
    if not mail:
        return
    for user in approvers:
        if user.pk not in no_mail:
            mail_approver(beitrag, user)


def mail_approver(beitrag: Beitrag, user) -> bool:
    return _mail(user.email, 'freigabe', {
        'beitrag': beitrag,
        'empfaenger': person_name(user),
        'autor': person_name(beitrag.created_by),
        'url': approval_url(beitrag, user),
    })


def tell_author_rejected(beitrag: Beitrag, by) -> None:
    author = beitrag.created_by
    if author is None:
        return
    _emit('beitraege.rejected', beitrag, {
        'titel': beitrag.titel,
        'grund': beitrag.rejection_note[:200],
    }, recipients=[author])
    if author.pk not in _phones('beitraege.own', [author], beitrag, 'rejected', by=by):
        mail_rejected(beitrag, author, by)


def mail_rejected(beitrag: Beitrag, author, by) -> bool:
    if not author.email:
        return True
    from .workflow import absolute_url
    return _mail(author.email, 'abgelehnt', {
        'beitrag': beitrag,
        'von': person_name(by),
        'url': absolute_url(reverse('beitraege:bearbeiten', args=[beitrag.pk])),
    })


def tell_author_changed(beitrag: Beitrag, by) -> None:
    """The approver corrected the post: the author sees what it looks like now."""
    author = beitrag.created_by
    if author is None or author.pk == getattr(by, 'pk', None):
        return
    _emit('beitraege.changed', beitrag, {
        'titel': beitrag.titel,
        'von': person_name(by),
    }, recipients=[author])
    if author.pk not in _phones('beitraege.own', [author], beitrag, 'changed', by=by):
        mail_changed(beitrag, author, by)


def mail_changed(beitrag: Beitrag, author, by) -> bool:
    if not author.email:
        return True
    from .workflow import absolute_url
    return _mail(author.email, 'geaendert', {
        'beitrag': beitrag,
        'von': person_name(by),
        'url': absolute_url(reverse('beitraege:pruefen', args=[beitrag.pk])),
    })


def tell_author_withdrawn(beitrag: Beitrag, by, platforms) -> None:
    author = beitrag.created_by
    if author is None or author.pk == getattr(by, 'pk', None):
        return
    _emit('beitraege.withdrawn', beitrag, {
        'titel': beitrag.titel,
        'plattformen': ', '.join(platforms),
        'von': person_name(by),
    }, recipients=[author])
    _phones('beitraege.own', [author], beitrag, 'withdrawn', by=by, mail=False)


def tell_failed(beitrag: Beitrag) -> None:
    errors = '; '.join(
        f'{z.get_plattform_display()}: {z.error[:120]}'
        for z in beitrag.ziele.filter(aktiv=True, status='failed'))
    recipients = [u for u in [beitrag.approved_by, beitrag.created_by] if u is not None]
    _emit('beitraege.failed', beitrag, {
        'titel': beitrag.titel,
        'fehler': errors[:300],
    }, recipients=recipients or None)
    _phones('beitraege.own', recipients, beitrag, 'failed', mail=False)


def remind_by_hand() -> bool:
    """One notification in the evening about what nobody has marked yet.

    Runs with the task that publishes posts. Every reel and post is named only
    once: the notification stays open until all of them are marked.
    """
    from . import by_hand

    now, config = timezone.localtime(), BeitragsConfig.get_config()
    if not config.hand_platforms() or now.time() < config.hand_reminder_time:
        return False
    # Claimed first, so that two workers never remind twice.
    if not (BeitragsConfig.objects.filter(pk=config.pk)
            .exclude(hand_reminded_on=now.date()).update(hand_reminded_on=now.date())):
        return False
    phones_about_reels('open')
    try:
        from notifications import registry
        from notifications.models import NotificationEvent
        from notifications.services import emit
        from notifications.services import subscribers
    except (ImportError, RuntimeError):
        return False
    try:
        since = now - timedelta(days=by_hand.DAYS_BACK + 1)
        told = {key for payload in NotificationEvent.objects.filter(
            event_type=BY_HAND_OPEN, occurred_at__gte=since).values_list('payload', flat=True)
            for key in payload.get('karten', [])}
        cards = [card for card in by_hand.due_cards() if card.key not in told]
        if not cards:
            return False
        keys = {card.key for card in cards}
        recipients = [user for user in subscribers(registry.get(BY_HAND_OPEN)) if by_hand.may_publish(user)
                      and keys & {card.key for card in by_hand.due_cards(user)}]
        titles = [card.title for card in cards]
        return emit(BY_HAND_OPEN, recipients=recipients, dedup_key=f'{BY_HAND_OPEN}|{now:%Y-%m-%d}', payload={
            'anzahl': len(cards),
            'titel': ', '.join(titles[:3]) + (' …' if len(titles) > 3 else ''),
            'karten': sorted(keys),
            'url': reverse('beitraege:veroeffentlichen'),
        }) is not None
    except Exception:
        logger.exception('Could not remind of what waits for publishing by hand')
        return False


def tell_author_received(beitrag: Beitrag, submitted: bool) -> None:
    """Receipt for a post sent by mail, with the link to check or finish it."""
    author = beitrag.created_by
    if author is None or not author.email:
        return
    from .workflow import absolute_url
    page = 'pruefen' if submitted else 'bearbeiten'
    _mail(author.email, 'eingang', {
        'beitrag': beitrag,
        'submitted': submitted,
        'fotos': beitrag.fotos.count(),
        'url': absolute_url(reverse(f'beitraege:{page}', args=[beitrag.pk])),
    })


def tell_code_missing(user, subject: str) -> None:
    """Tell a colleague that the mail lacked the code (the code is not repeated).

    Marked as an automatic reply, so out-of-office answers do not bounce back
    and our own mailbox ignores answers to it.
    """
    from .workflow import absolute_url
    from django.core.mail import EmailMessage
    from django.template.loader import render_to_string
    from django.urls import reverse

    if not user.email:
        return
    language = (getattr(settings, 'LANGUAGE_CODE', 'de') or 'de').split('-')[0]
    context = {'subject': subject, 'url': absolute_url(reverse('beitraege:neu'))}
    try:
        with translation.override(language):
            title = render_to_string('email/beitrag_code_fehlt_subject.txt', context).strip()
            body = render_to_string('email/beitrag_code_fehlt_body.txt', context)
        EmailMessage(
            subject=' '.join(title.splitlines()), body=body,
            from_email=(getattr(settings, 'DEFAULT_FROM_EMAIL', '') or getattr(settings, 'EMAIL_HOST_USER', '')),
            to=[user.email],
            headers={'Auto-Submitted': 'auto-replied', 'X-Auto-Response-Suppress': 'All'},
        ).send()
    except Exception:
        logger.exception('Could not tell %s about the missing code', user.email)
