"""The mail with the personal link to a review."""

from ..models import Rueckblick
from ..models import RueckblickConfig
from .build import language
from .build import names
from .build import organization_name
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from django.utils import translation
import logging


logger = logging.getLogger('django')


def review_url(review, name='show') -> str:
    """Absolute address of a review page (``SITE_BASE_URL`` + path)."""
    base = (getattr(settings, 'SITE_BASE_URL', '') or '').rstrip('/')
    if not base:
        raise RuntimeError('SITE_BASE_URL is not set; the mail needs an absolute link.')
    return base + reverse(f'rueckblick:{name}', args=[review.token])


def send(review, to_email=None) -> None:
    """Send the review mail; to another address (a test) the review is not marked as mailed."""
    from registration.email import send_mail

    config = RueckblickConfig.get_config()
    _full, first = names(review.user)
    context = {
        'review': review,
        'first_name': first,
        'organization': organization_name(),
        'mail_text': config.mail_text.strip(),
        'url': review_url(review),
        'story_url': review_url(review, 'story'),
        'wide_url': review_url(review, 'wide'),
        'zip_url': review_url(review, 'archive'),
    }
    with translation.override(language()):
        send_mail(
            subject_template_name='email/rueckblick_subject.txt',
            email_template_name='email/rueckblick_body.txt',
            context=context,
            from_email=(getattr(settings, 'DEFAULT_FROM_EMAIL', '')
                        or getattr(settings, 'EMAIL_HOST_USER', '') or ''),
            to_email=to_email or review.user.email,
        )
    if not to_email:
        Rueckblick.objects.filter(pk=review.pk).update(mailed_at=timezone.now())


def send_all(year: int) -> int:
    """Mail every rendered review of the year that has not been mailed yet."""
    sent = 0
    reviews = (Rueckblick.objects
               .filter(year=year, rendered_at__isnull=False, mailed_at__isnull=True,
                       user__is_active=True)
               .exclude(user__email='')
               .select_related('user', 'user__profile'))
    for review in reviews:
        try:
            send(review)
            sent += 1
        except Exception:
            logger.exception('Year in review mail to user %s failed', review.user_id)
    return sent
