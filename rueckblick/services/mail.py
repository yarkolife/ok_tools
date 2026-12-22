"""The mail with the personal link to a review."""

from ..models import Rueckblick
from ..models import RueckblickConfig
from .build import language
from .build import names
from .build import organization_name
from datetime import timedelta
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template import loader
from django.urls import reverse
from django.utils import timezone
from django.utils import translation
import logging
import re


logger = logging.getLogger('django')


def review_url(review, name='show') -> str:
    """Absolute address of a review page (``SITE_BASE_URL`` + path)."""
    base = (getattr(settings, 'SITE_BASE_URL', '') or '').rstrip('/')
    if not base:
        raise RuntimeError('SITE_BASE_URL is not set; the mail needs an absolute link.')
    return base + reverse(f'rueckblick:{name}', args=[review.token])


PLACEHOLDERS = ('name', 'year', 'organization', 'story_url', 'wide_url', 'zip_url', 'page_url')
LINKS = ('story_url', 'wide_url', 'zip_url', 'page_url')
_PLACEHOLDER = re.compile(r'\{(\w+)\}')


def _standard(template_name: str) -> str:
    """The built-in text in the mail language, with ``{placeholders}`` instead of values."""
    context = {
        'review': {'year': '{year}'},
        'first_name': '{name}',
        'organization': '{organization}',
        'story_url': '{story_url}',
        'wide_url': '{wide_url}',
        'zip_url': '{zip_url}',
        'url': '{page_url}',
    }
    with translation.override(language()):
        return loader.render_to_string(template_name, context)


def standard_subject() -> str:
    """The built-in subject, e.g. for the settings form."""
    return ''.join(_standard('email/rueckblick_subject.txt').splitlines()).strip()


def standard_body() -> str:
    """The built-in text, e.g. for the settings form."""
    return _standard('email/rueckblick_body.txt').strip() + '\n'


def fill(text: str, values: dict) -> str:
    """Put the values into the known ``{placeholders}``; anything else stays as written."""
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


def compose(review, config=None) -> tuple[str, str]:
    """Subject and text of the mail of a review, from the settings or the standard."""
    config = config or RueckblickConfig.get_config()
    _full, first = names(review.user)
    values = {
        'name': first,
        'year': review.year,
        'organization': organization_name(),
        'story_url': review_url(review, 'story'),
        'wide_url': review_url(review, 'wide'),
        'zip_url': review_url(review, 'archive'),
        'page_url': review_url(review),
    }
    subject = fill(config.mail_subject.strip() or standard_subject(), values)
    body = fill(config.mail_body.strip() or standard_body(), values)
    return ''.join(subject.splitlines()), body.strip() + '\n'


def send(review, to_email=None) -> None:
    """Send the review mail; to another address (a test) the review is not marked as mailed."""
    subject, body = compose(review)
    EmailMessage(subject, body,
                 (getattr(settings, 'DEFAULT_FROM_EMAIL', '') or getattr(settings, 'EMAIL_HOST_USER', '') or ''),
                 [to_email or review.user.email]).send()
    if not to_email:
        Rueckblick.objects.filter(pk=review.pk).update(
            mailed_at=timezone.now(), mail_due_at=None, mail_attempts=0)


RETRY_AFTER = timedelta(minutes=30)     # a refused mail waits, e.g. for the provider's hourly limit
MAX_ATTEMPTS = 5                        # then it leaves the queue and counts as open again


def sendable():
    """Reviews that can be mailed: rendered, of an active user with an address."""
    return (Rueckblick.objects
            .filter(rendered_at__isnull=False, user__is_active=True)
            .exclude(user__email=''))


def queue(reviews) -> int:
    """Put reviews into the mail queue; those already waiting keep their place."""
    pks = list(reviews.filter(mail_due_at__isnull=True).values_list('pk', flat=True))
    return (Rueckblick.objects.filter(pk__in=pks, mail_due_at__isnull=True)
            .update(mail_due_at=timezone.now(), mail_attempts=0))


def queue_all(year: int) -> int:
    """Queue every rendered review of the year that has not been mailed yet."""
    return queue(sendable().filter(year=year, mailed_at__isnull=True))


def cancel_queue(year: int) -> int:
    """Take the waiting reviews of the year out of the queue; they stay open."""
    return (Rueckblick.objects.filter(year=year, mail_due_at__isnull=False)
            .update(mail_due_at=None, mail_attempts=0))


def send_due() -> int:
    """Mail the next few waiting reviews (``mails_per_minute``), called every minute.

    Each review is locked while it is mailed, so two runs at the same time
    never send it twice. After a failure the run ends: the server probably
    refuses the next one too.
    """
    sent = 0
    if not sendable().filter(mail_due_at__lte=timezone.now()).exists():
        return sent
    for _number in range(RueckblickConfig.get_config().mails_per_minute):
        with transaction.atomic():
            review = (sendable().filter(mail_due_at__lte=timezone.now())
                      .select_related('user')
                      .select_for_update(skip_locked=True, of=('self',))
                      .order_by('mail_due_at', 'pk').first())
            if review is None:
                break
            try:
                with transaction.atomic():
                    send(review)
                sent += 1
            except Exception:
                logger.exception('Year in review mail to user %s failed', review.user_id)
                attempts = review.mail_attempts + 1
                Rueckblick.objects.filter(pk=review.pk).update(
                    mail_attempts=attempts,
                    mail_due_at=None if attempts >= MAX_ATTEMPTS else timezone.now() + RETRY_AFTER)
                break
    return sent
