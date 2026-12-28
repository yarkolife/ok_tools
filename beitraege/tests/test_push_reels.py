"""Notifications on the phone about reels and what is published by hand."""

from beitraege import by_hand
from beitraege import push_reels
from beitraege.models import PLATFORM_FACEBOOK
from beitraege.models import PLATFORM_INSTAGRAM
from beitraege.models import BeitragsConfig
from beitraege.notify import remind_by_hand
from beitraege.tests.test_beitraege import beitrag  # noqa: F401 (fixtures)
from beitraege.tests.test_beitraege import autor  # noqa: F401
from beitraege.tests.test_beitraege import channel  # noqa: F401
from beitraege.tests.test_beitraege import freigeber  # noqa: F401
from beitraege.tests.test_beitraege import thema  # noqa: F401
from beitraege.tests.test_by_hand import evening  # noqa: F401
from beitraege.tests.test_by_hand import hand  # noqa: F401
from beitraege.tests.test_by_hand import publisher  # noqa: F401
from beitraege.tests.test_by_hand import reels  # noqa: F401
from beitraege.tests.test_by_hand import waiting  # noqa: F401
from beitraege.tests.test_mitteilungen import on  # noqa: F401
from beitraege.tests.test_mitteilungen import out  # noqa: F401
from beitraege.tests.test_mitteilungen import phone
from beitraege.tests.test_reels_app import broadcast  # noqa: F401
from beitraege.tests.test_reels_app import no_model  # noqa: F401
from beitraege.tests.test_reels_app import staff  # noqa: F401
from datetime import timedelta
from django.urls import reverse
from django.utils import timezone
from notifications import push
from notifications.models import NotificationConfig
from notifications.models import PushMessage
from notifications.models import PushPreference
from notifications.tasks import build_daily_digest
from tools import reel_posts
from tools.models import Reel
from tools.models import ReelPost
from tools.services import reels as studio
from unittest import mock
import pytest


PUBLISH = '/beitraege/veroeffentlichen/'
REEL = '/beitraege/reels/19204/'
MISSING = 'tools.services.reel_suggestions.premieres_without_reel'

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def awake(on):  # noqa: F811
    NotificationConfig.objects.update(push_quiet=False)


def _daily(missing=()):
    with mock.patch('notifications.tasks.run_scan', return_value={}), \
            mock.patch(MISSING, return_value=list(missing)) as asked:
        build_daily_digest()
    return asked


def _told(kind):
    return list(PushMessage.objects.filter(kind=kind).order_by('pk'))


def _later():
    """As if the time had passed."""
    PushMessage.objects.filter(state=PushMessage.WAITING).update(
        due_at=timezone.now() - timedelta(minutes=1), created_at=timezone.now() - timedelta(minutes=1))


def test_every_person_sees_only_their_kinds(broadcast, publisher, staff, freigeber, user):
    def codes(user):
        return {kind.code for kind in push.kinds_for(user)}

    makes = {push_reels.MISSING, push_reels.DONE}
    assert codes(staff) == makes
    assert codes(publisher) == makes | {push_reels.TODAY, push_reels.STORY, push_reels.OPEN}
    assert push_reels.OPEN in codes(freigeber) and push_reels.TODAY not in codes(freigeber)
    assert not codes(user)  # a member
    BeitragsConfig.objects.update(instagram_mode='auto', facebook_mode='off')
    assert codes(publisher) == makes | {push_reels.STORY}


def test_reel_of_the_day(broadcast, publisher, staff, out):
    phone(publisher), phone(staff)
    _daily()
    _daily()
    (message,) = _told(push_reels.TODAY)
    assert message.user == publisher and message.url == PUBLISH
    assert (message.title, message.body) == ('Publish a reel today', 'Backtag (Demo)')
    assert push.deliver(message.pk) == PushMessage.SENT and len(out) == 1


def test_published_before_the_message_goes_out(broadcast, reels, publisher, out):
    phone(publisher)
    _daily()
    for platform in (PLATFORM_INSTAGRAM, PLATFORM_FACEBOOK):
        if not reels.by_hand.filter(platform=platform).exists():
            by_hand.mark_reel(reels, platform, publisher, by_hand.PUBLISHED)
    (message,) = _told(push_reels.TODAY)
    assert push.deliver(message.pk) == PushMessage.DROPPED and not out


def test_premiere_tomorrow(broadcast, staff, out):
    phone(staff)
    one = {'number': 19300, 'title': 'Chor (Demo)'}
    tomorrow = timezone.localdate() + timedelta(days=1)
    assert _daily([one]).call_args.args == (tomorrow,)
    (message,) = _told(push_reels.MISSING)
    assert message.url == '/beitraege/reels/19300/' and message.body == 'Chor (Demo)'
    with mock.patch(MISSING, return_value=[]):
        assert push.deliver(message.pk) == PushMessage.DROPPED
    # "Tomorrow" would be wrong the next day.
    with mock.patch(MISSING, return_value=[one]):
        assert not push_reels._missing_text(timezone.localdate().isoformat())


def test_the_message_says_what_is_missing_when_it_is_sent(broadcast, staff, out):
    phone(staff)
    _daily([{'number': 1, 'title': 'Eins (Demo)'}])
    (message,) = _told(push_reels.MISSING)
    with mock.patch(MISSING, return_value=[{'number': 2, 'title': 'Zwei (Demo)'}]):
        push.deliver(message.pk)
    assert out[0]['payload']['body'] == 'Zwei (Demo)' and out[0]['payload']['url'] == '/beitraege/reels/2/'
    message.refresh_from_db()
    assert message.body == 'Zwei (Demo)'  # the history too


def test_several_premieres_are_one_message(broadcast, staff):
    phone(staff)
    _daily([{'number': n, 'title': f'Sendung {n}'} for n in range(1, 5)])
    (message,) = _told(push_reels.MISSING)
    assert message.title == '4 premieres tomorrow without a reel'
    assert message.body == 'Sendung 1, Sendung 2, Sendung 3 …' and message.url == '/beitraege/reels/'


def test_premieres_without_reel_reads_drafts_and_skips_what_is_made(broadcast):
    from tools.services.reel_suggestions import premieres_without_reel

    day = timezone.localdate() + timedelta(days=1)
    entries = [{'date': when, 'number': n, 'title': str(n), 'start': '18:00'}
               for when, n in ((day, 1), (day, 1), (day, 2), (day, 19204), (day - timedelta(days=1), 3))]
    Reel.objects.update(render_state=Reel.RENDERING)
    with mock.patch('notifications.checks._own_planned_entries', return_value=(entries, set())) as asked, \
            mock.patch('media_files.utils.numbers_with_reel', return_value={2}):
        assert [entry['number'] for entry in premieres_without_reel(day)] == [1]
    assert asked.call_args.args == (1,) and asked.call_args.kwargs == {'require_confirmed': False, 'drafts': True}


def test_story_half_an_hour_after_the_mark(broadcast, reels, publisher, staff, out):
    phone(publisher), phone(staff)
    reels.refresh_from_db()
    by_hand.mark_reel(reels, PLATFORM_FACEBOOK, publisher, by_hand.PUBLISHED)
    assert not _told(push_reels.STORY)
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    # Whoever published it is the one to share it: they are told as well.
    (message,) = _told(push_reels.STORY)
    assert message.user == publisher and message.url == REEL
    assert timedelta(minutes=29) < message.due_at - timezone.now() <= timedelta(minutes=30)
    push.deliver_due()
    assert not out and not push.recent(publisher).exists()
    _later()
    push.deliver_due()
    assert len(out) == 1 and push.recent(publisher).count() == 1

    by_hand.unmark_reel(reels, PLATFORM_INSTAGRAM)
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    _later()
    push.deliver_due()
    assert len(out) == 1


def test_no_story_when_the_mark_is_taken_back_or_not_needed(broadcast, reels, publisher, out):
    phone(publisher)
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    by_hand.unmark_reel(reels, PLATFORM_INSTAGRAM)
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.SKIPPED)
    _later()
    push.deliver_due()
    assert not out and _told(push_reels.STORY)[0].state == PushMessage.DROPPED


def test_story_waits_for_the_end_of_the_quiet_hours(broadcast, reels, publisher):
    phone(publisher)
    morning = timezone.now() + timedelta(hours=9)
    with mock.patch('notifications.push.quiet_until', return_value=morning) as asked:
        by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    (message,) = _told(push_reels.STORY)
    assert message.held and message.due_at == morning
    assert asked.call_args.args[0] > timezone.now() + timedelta(minutes=29)
    assert not push.recent(publisher).exists()


def test_story_after_publishing_by_the_interface(broadcast, reels, publisher, out):
    phone(publisher)
    ReelPost.objects.update(status=ReelPost.STATUS_PUBLISHED, published_at=timezone.now())
    reels.refresh_from_db()
    reel_posts.send_story_reminder(reels)
    push.deliver_due()
    assert len(out) == 1


def test_evening_names_everything_once(evening, waiting, broadcast, reels, publisher, freigeber, out):
    phone(publisher), phone(freigeber)
    remind_by_hand()
    told = {message.user_id: message for message in _told(push_reels.OPEN)}
    assert told[publisher.pk].body == 'Backtag (Demo)' and told[freigeber.pk].body == waiting.titel
    PushMessage.objects.update(dedup_key='yesterday')
    BeitragsConfig.objects.update(hand_reminded_on=timezone.localdate() - timedelta(days=1))
    remind_by_hand()
    assert len(_told(push_reels.OPEN)) == 2


def test_the_evening_message_needs_something_open(evening, broadcast, reels, publisher, out):
    phone(publisher)
    remind_by_hand()
    for platform in (PLATFORM_INSTAGRAM, PLATFORM_FACEBOOK):
        if not reels.by_hand.filter(platform=platform).exists():
            by_hand.mark_reel(reels, platform, publisher, by_hand.SKIPPED)
    assert push.deliver(_told(push_reels.OPEN)[0].pk) == PushMessage.DROPPED


@pytest.fixture
def rendering(broadcast, staff):
    Reel.objects.update(render_state=Reel.RENDERING, render_token='t' * 32, render_by=staff, render_job={
        'payload': {'output_name': 'neu.mp4'}, 'name': 'neu.mp4', 'settings': {}, 'cut': None})
    phone(staff)
    return Reel.objects.get()


def _render(reel, **kwargs):
    with mock.patch('tools.services.okmq_reel.render_reel_blocking', **kwargs), \
            mock.patch('tools.services.reels._tell_others'):
        return studio.render(reel.pk, reel.render_token)


def test_ready_only_for_whoever_wants_it(rendering, staff, out):
    _render(rendering, return_value={'file': 'neu.mp4'})
    assert not _told(push_reels.DONE)


@pytest.mark.parametrize('works', [True, False])
def test_ready_or_failed(rendering, staff, publisher, out, works):
    PushPreference.objects.create(user=staff, kinds={push_reels.DONE: True})
    phone(publisher)
    if works:
        _render(rendering, return_value={'file': 'neu.mp4'})
    else:
        with pytest.raises(RuntimeError):
            _render(rendering, side_effect=RuntimeError('secret detail'))
    (message,) = _told(push_reels.DONE)
    assert message.user == staff and message.url == REEL and message.body == 'Backtag (Demo)'
    assert message.title == ('Reel is ready' if works else 'Reel could not be made')
    # Somebody else has it made again before the message goes out.
    Reel.objects.update(render_state=Reel.RENDERING, render_token='x', render_by=publisher)
    assert push.deliver(message.pk) == PushMessage.DROPPED
    Reel.objects.update(render_state='' if works else Reel.FAILED, rendered_at=timezone.now())
    PushMessage.objects.update(state=PushMessage.WAITING)
    assert push.deliver(message.pk) == PushMessage.DROPPED and not out


def test_the_evening_only_names_what_the_person_may_still_see(evening, waiting, broadcast, publisher, out):
    phone(publisher)
    waiting.thema.freigeber.add(publisher)
    remind_by_hand()
    (message,) = _told(push_reels.OPEN)
    assert message.title == '2 not published yet'
    waiting.thema.freigeber.remove(publisher)
    push.deliver(message.pk)
    assert out[0]['payload']['title'] == 'Not published yet' and out[0]['payload']['body'] == 'Backtag (Demo)'


def test_no_file_name_on_the_locked_phone(reels, publisher, evening):
    phone(publisher)
    remind_by_hand()
    assert _told(push_reels.OPEN)[0].body == 'Reel'


def test_trouble_with_the_phones_stops_nothing(broadcast, reels, publisher):
    phone(publisher)
    with mock.patch('beitraege.push_reels.tell_story', side_effect=RuntimeError):
        by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    assert reels.by_hand.filter(platform=PLATFORM_INSTAGRAM).exists()


def test_switched_off_nobody_is_told(broadcast, reels, publisher):
    phone(publisher)
    NotificationConfig.objects.update(push_enabled=False)
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED)
    _daily([{'number': 1, 'title': 'x'}])
    assert not PushMessage.objects.exists()


def test_the_page_of_the_reel_helps_with_the_story(client, broadcast, reels, publisher, staff):
    broadcast.mediathek_url = 'https://media.example.org/w/abc'
    broadcast.save()
    page = reverse('beitraege:reel', args=[19204])
    client.force_login(publisher)
    assert 'storyBox' not in client.get(page).content.decode()
    by_hand.mark_reel(reels, PLATFORM_INSTAGRAM, publisher, by_hand.PUBLISHED, 'https://www.instagram.com/reel/x/')
    content = client.get(page).content.decode()
    assert 'https://media.example.org/w/abc' in content and 'https://www.instagram.com/reel/x/' in content
    client.force_login(staff)
    assert 'storyBox' not in client.get(page).content.decode()
    reels.by_hand.update(marked_at=timezone.now() - timedelta(days=3))
    client.force_login(publisher)
    assert 'storyBox' not in client.get(page).content.decode()
