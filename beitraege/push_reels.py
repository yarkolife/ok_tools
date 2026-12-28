"""The notifications about reels, and about what somebody publishes by hand.

Registered in ``push`` like those in push_kinds.py. None of them has a mail:
what the shared address gets about reels does not depend on the phones. The
text names only the matter and the title.
"""

from . import by_hand
from .models import PLATFORM_INSTAGRAM
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext
from notifications import push
from notifications.models import PushMessage


TODAY = 'reels.today'
STORY = 'reels.story'
OPEN = 'beitraege.open'
MISSING = 'reels.missing'
DONE = 'reels.done'

STORY_DELAY = timedelta(minutes=30)


def _posts_by_hand(user) -> bool:
    return by_hand.is_switched_on() and by_hand.may_post_reels(user)


def _publishes_by_hand(user) -> bool:
    return by_hand.is_switched_on() and by_hand.may_publish(user)


def _names(cards) -> str:
    """At most three titles. The name of a file is nothing for a locked phone."""
    titles = [card.title if card.kind == by_hand.POST or card.number else 'Reel' for card in cards]
    return _three(titles)


def _three(titles) -> str:
    return ', '.join(titles[:3]) + (' …' if len(titles) > 3 else '')


def _reel_url(number) -> str:
    return reverse('beitraege:reel', args=[number]) if number else reverse('beitraege:reels')


# ---------------------------------------------------------------------------
# What to say right now; None when nothing is left to do
# ---------------------------------------------------------------------------

def _today_text(day: str, user=None):
    today = timezone.localdate()
    cards = [card for card in by_hand.due_cards(user) if card.kind == by_hand.REEL and card.day == today]
    if day != today.isoformat() or not cards:
        return None
    with push.site_language():
        title = ngettext('Publish a reel today', 'Publish %(count)s reels today', len(cards)) % {
            'count': len(cards)}
    return title, _names(cards), reverse('beitraege:veroeffentlichen')


def _open_text(cards):
    if not cards:
        return None
    with push.site_language():
        title = ngettext('Not published yet', '%(count)s not published yet', len(cards)) % {
            'count': len(cards)}
    return title, _names(cards), reverse('beitraege:veroeffentlichen')


def _missing_text(day: str):
    """Also nothing when the day is not ahead any more: the title says "tomorrow"."""
    day = date.fromisoformat(day)
    if day <= timezone.localdate() or not by_hand.reels_possible():
        return None
    from tools.services.reel_suggestions import premieres_without_reel

    missing = premieres_without_reel(day)
    if not missing:
        return None
    with push.site_language():
        title = ngettext('Premiere tomorrow without a reel', '%(count)s premieres tomorrow without a reel',
                         len(missing)) % {'count': len(missing)}
    return (title, _three([entry['title'] for entry in missing]),
            _reel_url(missing[0]['number'] if len(missing) == 1 else None))


def _still_story(message) -> bool:
    from tools.models import ReelByHand
    from tools.models import ReelPost

    post, mark = message.subject.split(':')
    if mark:
        online = ReelByHand.objects.filter(
            pk=mark, platform=PLATFORM_INSTAGRAM, state=ReelByHand.PUBLISHED).exists()
    else:
        online = ReelPost.objects.filter(pk=post, status=ReelPost.STATUS_PUBLISHED).exists()
    # Marked, taken back and marked again: once is enough.
    return online and not PushMessage.objects.filter(
        Q(sent_at__isnull=False) | Q(collection__sent_at__isnull=False),
        user=message.user, kind=STORY, subject__startswith=f'{post}:',
    ).exclude(pk=message.pk).exists()


def _still_done(message) -> bool:
    """The reel has not been made again since."""
    from tools.models import Reel

    pk, outcome, mark = message.subject.split('|')
    reel = Reel.objects.filter(pk=pk)
    if outcome == 'failed':
        return reel.filter(render_state=Reel.FAILED, render_token=mark).exists()
    return reel.filter(render_state='', rendered_at=datetime.fromisoformat(mark)).exists()


def _tells_story(user) -> bool:
    """The page of the reel, where it leads to, is for staff."""
    return by_hand.may_post_reels(user) and by_hand.may_make_reels(user)


push.register(push.Kind(
    code=TODAY, label=gettext_lazy('Reels to publish today'),
    help=gettext_lazy('On the day of the broadcast, when a finished reel has to be published by hand.'),
    may=_posts_by_hand, text=lambda message: _today_text(message.subject, message.user)))
push.register(push.Kind(
    code=STORY, label=gettext_lazy('Share a reel as a story'),
    help=gettext_lazy('Half an hour after the reel went online on Instagram.'),
    may=_tells_story, still=_still_story))
push.register(push.Kind(
    code=OPEN, label=gettext_lazy('Not published in the evening'),
    help=gettext_lazy('What is still waiting under Publish in the evening.'),
    may=_publishes_by_hand, text=lambda message: _open_text([
        card for card in by_hand.due_cards(message.user) if card.key in message.subject.split()])))
push.register(push.Kind(
    code=MISSING, label=gettext_lazy('Premiere tomorrow without a reel'),
    help=gettext_lazy('The day before, also when the plan is still a draft.'),
    may=by_hand.may_make_reels, text=lambda message: _missing_text(message.subject)))
push.register(push.Kind(
    code=DONE, label=gettext_lazy('My reel is ready'),
    help=gettext_lazy('As soon as a reel you are having made is ready, or could not be made.'),
    may=by_hand.may_make_reels, still=_still_done, default=False))


# ---------------------------------------------------------------------------
# Telling
# ---------------------------------------------------------------------------

def _people():
    """Everybody with a phone; ``push.tell`` asks for the rights."""
    return get_user_model().objects.filter(is_active=True, push_devices__isnull=False).distinct()


def _tell(kind: str, users, text, subject: str, day: date) -> None:
    if text:
        title, body, url = text
        push.tell(kind, users, title=title, body=body, url=url, subject=subject, dedup_key=f'{kind}|{day}')


def tell_daily() -> None:
    """With the daily check: reels to publish today, premieres tomorrow without one."""
    if not _people().exists():
        return
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)
    if by_hand.is_switched_on():
        _tell(TODAY, _people(), _today_text(today.isoformat()), today.isoformat(), today)
    _tell(MISSING, _people(), _missing_text(tomorrow.isoformat()), tomorrow.isoformat(), tomorrow)


def tell_open() -> None:
    """In the evening; every reel and post is named only once to a person."""
    now = timezone.localtime()
    since = now - timedelta(days=by_hand.DAYS_BACK + 1)
    for user in _people():
        if not _publishes_by_hand(user):
            continue
        told = {key for subject in PushMessage.objects.filter(
            user=user, kind=OPEN, created_at__gte=since).values_list('subject', flat=True)
            for key in subject.split()}
        # What does not fit into the subject is named the next evening.
        cards, room = [], PushMessage._meta.get_field('subject').max_length
        for card in by_hand.due_cards(user):
            if card.key not in told and len(card.key) < room:
                cards.append(card)
                room -= len(card.key) + 1
        _tell(OPEN, [user], _open_text(cards), ' '.join(card.key for card in cards), now.date())


def tell_story(post, mark=None) -> None:
    """``mark``: published by hand just now. Without it OK-Tools did it half an hour ago."""
    with push.site_language():
        title = _('Share the reel as a story')
    push.tell(STORY, _people(), title=title, body=getattr(post.license, 'title', '') or 'Reel',
              url=_reel_url(post.number), subject=f'{post.pk}:{mark.pk if mark else ""}',
              dedup_key=f'{STORY}|{post.pk}|{mark.pk if mark else ""}',
              delay=STORY_DELAY if mark else None)


def tell_done(reel, token: str, failed: bool) -> None:
    """To whoever had the reel made. ``reel`` is as this job left it, not as it is now."""
    with push.site_language():
        title = _('Reel could not be made') if failed else _('Reel is ready')
    outcome = f'failed|{token}' if failed else f'ready|{reel.rendered_at.isoformat()}'
    push.tell(DONE, [reel.render_by], title=title, body=reel.license.title,
              url=_reel_url(reel.license.number), subject=f'{reel.pk}|{outcome}',
              dedup_key=f'{DONE}|{reel.pk}|{token}')
