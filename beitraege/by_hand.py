"""Publishing on Instagram and Facebook by hand, from the app on the phone.

OK-Tools prepares the file and the text; a person publishes in the app of
the platform and marks it here. Nothing in this module talks to Meta.

Two kinds of things wait: platforms of approved posts (``BeitragZiel`` with
the status "by hand") and finished reels (``ReelPost`` of the tools, one
``ReelByHand`` per platform once it is done).
"""

from . import workflow
from .models import HAND_PLATFORMS
from .models import PLATFORM_CHOICES
from .models import PLATFORM_FACEBOOK
from .models import PLATFORM_INSTAGRAM
from .models import Beitrag
from .models import BeitragsConfig
from .models import BeitragZiel
from .models import in_platform_order
from .models import person_name
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
import logging


logger = logging.getLogger('django')

POST = 'post'
REEL = 'reel'
# How long something that nobody published stays in the list, and how far it looks ahead.
DAYS_BACK = 7
DAYS_AHEAD = 7
# How long the page of a reel helps with the story.
STORY_DAYS = 2
# Two marks this close, by the same person, were made with one tap.
TOGETHER = timedelta(seconds=2)

OPEN = 'open'
PUBLISHED = 'published'
SKIPPED = 'skipped'


@dataclass
class Channel:
    """One platform of a card."""

    platform: str
    state: str = OPEN
    marked_by: str = ''
    marked_at: datetime | None = None
    permalink: str = ''
    url: str = ''

    @property
    def label(self) -> str:
        return str(dict(PLATFORM_CHOICES)[self.platform])


@dataclass
class Card:
    """A reel or a post with the platforms somebody has to serve."""

    kind: str
    pk: int
    title: str
    day: date
    time: str = ''
    number: int | None = None
    image: str = ''
    channels: list[Channel] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f'{self.kind}|{self.pk}'

    @property
    def is_open(self) -> bool:
        return any(channel.state == OPEN for channel in self.channels)

    @property
    def is_late(self) -> bool:
        return self.is_open and self.day < timezone.localdate()


# ---------------------------------------------------------------------------
# Who and whether
# ---------------------------------------------------------------------------

def reels_possible() -> bool:
    if not apps.is_installed('tools'):
        return False
    from tools.reel_posts import reel_studio_active

    return reel_studio_active()


def may_post_reels(user) -> bool:
    return bool(user.has_perm('tools.publish_reelpost') and reels_possible())


def may_make_reels(user) -> bool:
    """Reel Studio is for all staff, in the app as on the desktop."""
    return bool(user.is_authenticated and user.is_active and user.is_staff and reels_possible())


def may_publish(user) -> bool:
    """Whoever may approve posts or reels also publishes them."""
    if not user.is_authenticated or not user.is_active:
        return False
    return bool(user.has_perm('beitraege.freigeben_alle') or user.beitrag_themen.exists()
                or may_post_reels(user))


def is_switched_on() -> bool:
    return bool(BeitragsConfig.get_config().hand_platforms())


def _window() -> tuple[date, date]:
    today = timezone.localdate()
    return today - timedelta(days=DAYS_BACK), today + timedelta(days=DAYS_AHEAD)


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

def cards(user=None) -> list[Card]:
    """Everything of the last and the next days the user may publish, oldest first.

    Without a user the cards of everybody, for the evening reminder.
    """
    reels = reels_possible() if user is None else may_post_reels(user)
    found = _post_cards(user) + (_reel_cards() if reels else [])
    return sorted(found, key=lambda card: (card.day, card.time or '99', card.title))


def due_cards(user=None) -> list[Card]:
    """What waits today or longer; without a user everything there is."""
    today = timezone.localdate()
    return [card for card in cards(user) if card.is_open and card.day <= today]


def due_count(user) -> int:
    """Number on the tab."""
    return len(due_cards(user))


def finished_reels(numbers) -> set[int]:
    """Numbers whose reel was marked on every platform served by hand in the last days.

    Older marks do not count: a repeat after months may be announced again.
    """
    if not is_switched_on() or not reels_possible():
        return set()
    from tools.models import ReelPost

    since = timezone.now() - timedelta(days=DAYS_BACK)
    numbers, done = set(numbers), set()
    for post in (ReelPost.objects.filter(by_hand__marked_at__gte=since).select_related('license')
                 .prefetch_related('by_hand__marked_by__profile').distinct()):
        if post.number in numbers and all(channel.state != OPEN for channel in reel_channels(post)):
            done.add(post.number)
    return done


def _post_day(beitrag: Beitrag) -> datetime:
    return max(filter(None, (beitrag.publish_at, beitrag.approved_at)), default=beitrag.created_at)


def _post_channel(ziel: BeitragZiel) -> Channel:
    state = {BeitragZiel.STATUS_BY_HAND: OPEN, BeitragZiel.STATUS_SKIPPED: SKIPPED}.get(ziel.status, PUBLISHED)
    return Channel(
        platform=ziel.plattform, state=state,
        marked_by=person_name(ziel.marked_by) if ziel.marked_by else '',
        marked_at=ziel.marked_at, permalink=ziel.permalink,
        url=reverse('beitraege:von_hand', args=[POST, ziel.beitrag_id, ziel.plattform]))


def post_channels(beitrag: Beitrag) -> list[Channel]:
    return [_post_channel(ziel) for ziel in in_platform_order(beitrag.ziele.all())
            if ziel.plattform in HAND_PLATFORMS and ziel.aktiv
            and (ziel.status in workflow.HAND or ziel.published_by_hand)]


def _post_cards(user=None) -> list[Card]:
    from .links import preview_url

    first, _last = _window()
    since = timezone.make_aware(datetime.combine(first, datetime.min.time()))
    posts = (Beitrag.objects.filter(approved_at__isnull=False, ziele__plattform__in=HAND_PLATFORMS)
             .filter(ziele__status__in=[*workflow.HAND, BeitragZiel.STATUS_PUBLISHED])
             .select_related('thema').prefetch_related('ziele__marked_by__profile', 'fotos').distinct())
    if user is not None and not user.has_perm('beitraege.freigeben_alle'):
        posts = posts.filter(thema__freigeber=user)
    found = []
    for beitrag in posts.order_by('-approved_at')[:200]:
        moment = _post_day(beitrag)
        channels = post_channels(beitrag)
        if moment < since or not channels:
            continue
        photo = next(iter(beitrag.fotos.all()), None)
        found.append(Card(
            kind=POST, pk=beitrag.pk, title=beitrag.titel, day=timezone.localtime(moment).date(),
            image=preview_url(photo, 'instagram') if photo else '', channels=channels))
    return found


def _reel_channel(post, platform: str, mark) -> Channel | None:
    """The state of a reel on one platform; None if OK-Tools serves it itself."""
    if mark is None:
        served = (post.status == post.STATUS_PUBLISHED if platform == PLATFORM_INSTAGRAM
                  else post.facebook_status == post.FACEBOOK_PUBLISHED)
        if served or not BeitragsConfig.get_config().by_hand(platform):
            return None
    return Channel(
        platform=platform, state=mark.state if mark else OPEN,
        marked_by=person_name(mark.marked_by) if mark and mark.marked_by else '',
        marked_at=mark.marked_at if mark else None, permalink=mark.permalink if mark else '',
        url=reverse('beitraege:von_hand', args=[REEL, post.pk, platform]))


def reel_channels(post) -> list[Channel]:
    marks = {mark.platform: mark for mark in post.by_hand.all()}
    channels = [_reel_channel(post, platform, marks.get(platform)) for platform in HAND_PLATFORMS]
    return [channel for channel in channels if channel]


def _reel_cards() -> list[Card]:
    from tools.models import ReelPost
    from tools.reel_posts import reel_date_from_filename
    from tools.services.reels import broadcasts
    from tools.services.reels import reel_day

    first, last = _window()
    # Wider than the window: a broadcast may have been moved after the reel was made.
    margin = timedelta(days=30)
    posts = list(ReelPost.objects.filter(
        scheduled_at__date__gte=first - margin, scheduled_at__date__lte=last + margin,
    ).select_related('license').prefetch_related('by_hand__marked_by__profile'))
    if not posts:
        return []
    licenses = {post.license_id: post.license for post in posts if post.license_id}
    times = broadcasts(list(licenses.values()), since=first - margin)
    found = []
    for post in posts:
        planned = times.get(post.license_id, [])
        day = reel_day(reel_date_from_filename(post.filename), timezone.localdate(post.created_at),
                       [when for when, _start in planned])
        channels = reel_channels(post)
        if day is None or not first <= day <= last or not channels:
            continue
        found.append(Card(
            kind=REEL, pk=post.pk, title=getattr(post.license, 'title', '') or post.filename,
            number=post.number, day=day, time=next((start for when, start in planned if when == day), ''),
            image=reverse('beitraege:reel_bild', args=[post.pk]), channels=channels))
    return found


def story_of(number: int) -> dict:
    """What helps to share the reel as a story, in the first days after Instagram."""
    from tools.models import ReelPost

    since = timezone.now() - timedelta(days=STORY_DAYS)
    for post in ReelPost.objects.filter(license__number=number).select_related('license').order_by('-pk'):
        mark = post.by_hand.filter(platform=PLATFORM_INSTAGRAM, state=PUBLISHED, marked_at__gte=since).first()
        if mark or (post.status == post.STATUS_PUBLISHED and post.published_at and post.published_at >= since):
            return {'instagram': mark.permalink if mark else post.permalink,
                    'mediathek': post.license.mediathek_url or ''}
    return {}


def collect_reels() -> int:
    """Posts for the reels already made for the coming days (after switching on)."""
    if not reels_possible():
        return 0
    from tools.reel_posts import drafts_for_existing_reels

    try:
        return len(drafts_for_existing_reels())
    except Exception:
        logger.exception('Could not collect the finished reels for publishing by hand')
        return 0


# ---------------------------------------------------------------------------
# Marking
# ---------------------------------------------------------------------------

def _already(name: str) -> ValidationError:
    return ValidationError(_('%(name)s was faster: this is already marked.') % {
        'name': name or _('Somebody')})


def serves_facebook(platform: str) -> bool:
    """Whether what is published on this platform appears on Facebook by itself."""
    return platform == PLATFORM_INSTAGRAM and BeitragsConfig.get_config().marks_facebook_along()


def _marked_together(one, other) -> bool:
    return bool(one.marked_at and other.marked_at and one.marked_by_id == other.marked_by_id
                and abs(one.marked_at - other.marked_at) < TOGETHER)


def mark_post(ziel: BeitragZiel, user, state: str, permalink: str = '') -> None:
    """Published or not needed; refuses if somebody else was faster."""
    with transaction.atomic():
        ziel = BeitragZiel.objects.select_for_update().get(pk=ziel.pk)
        if ziel.status != BeitragZiel.STATUS_BY_HAND:
            raise _already(person_name(ziel.marked_by) if ziel.marked_by else '')
        now = timezone.now()
        published = state == PUBLISHED
        ziel.status = BeitragZiel.STATUS_PUBLISHED if published else BeitragZiel.STATUS_SKIPPED
        ziel.permalink = permalink if published else ''
        ziel.published_at = now if published else None
        ziel.marked_by, ziel.marked_at = user, now
        ziel.save(update_fields=['status', 'permalink', 'published_at', 'marked_by', 'marked_at'])
        if published and serves_facebook(ziel.plattform):
            ziel.beitrag.ziele.filter(
                plattform=PLATFORM_FACEBOOK, aktiv=True, status=BeitragZiel.STATUS_BY_HAND).update(
                status=BeitragZiel.STATUS_PUBLISHED, published_at=now, marked_by=user, marked_at=now)
        _settle(ziel.beitrag)


def unmark_post(ziel: BeitragZiel) -> None:
    with transaction.atomic():
        ziel = BeitragZiel.objects.select_for_update().get(pk=ziel.pk)
        if not (ziel.status == BeitragZiel.STATUS_SKIPPED or ziel.published_by_hand):
            return
        if serves_facebook(ziel.plattform) and ziel.published_by_hand:
            for other in ziel.beitrag.ziele.filter(plattform=PLATFORM_FACEBOOK):
                if other.published_by_hand and _marked_together(ziel, other):
                    _reopen(other)
        _reopen(ziel)
        _settle(ziel.beitrag)


def _reopen(ziel: BeitragZiel) -> None:
    ziel.status = BeitragZiel.STATUS_BY_HAND
    ziel.permalink, ziel.published_at, ziel.marked_by, ziel.marked_at = '', None, None, None
    ziel.save(update_fields=['status', 'permalink', 'published_at', 'marked_by', 'marked_at'])


def _settle(beitrag: Beitrag) -> None:
    # While OK-Tools publishes the other platforms it sets the status itself.
    if beitrag.status not in (Beitrag.STATUS_APPROVED, Beitrag.STATUS_PUBLISHING):
        workflow.settle(beitrag)


def mark_reel(post, platform: str, user, state: str, permalink: str = '') -> None:
    from tools.models import ReelByHand

    try:
        with transaction.atomic():
            mark = ReelByHand.objects.create(post=post, platform=platform, state=state, marked_by=user,
                                             permalink=permalink if state == PUBLISHED else '')
            if state == PUBLISHED and serves_facebook(platform):
                ReelByHand.objects.get_or_create(
                    post=post, platform=PLATFORM_FACEBOOK, defaults={'state': state, 'marked_by': user})
    except IntegrityError:
        mark = ReelByHand.objects.filter(post=post, platform=platform).first()
        raise _already(person_name(mark.marked_by) if mark and mark.marked_by else '')
    if platform == PLATFORM_INSTAGRAM and state == PUBLISHED:
        from .notify import phones_about_reels

        phones_about_reels('story', post, mark)


def unmark_reel(post, platform: str) -> None:
    mark = post.by_hand.filter(platform=platform).first()
    if mark is None:
        return
    if mark.state == PUBLISHED and serves_facebook(platform):
        other = post.by_hand.filter(platform=PLATFORM_FACEBOOK, state=PUBLISHED).first()
        if other and _marked_together(mark, other):
            other.delete()
    mark.delete()
