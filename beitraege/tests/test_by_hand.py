"""Instagram and Facebook by hand, from the app on the phone."""

from beitraege import by_hand
from beitraege import workflow
from beitraege.models import PLATFORM_FACEBOOK
from beitraege.models import PLATFORM_INSTAGRAM
from beitraege.models import PLATFORM_WEBSITE
from beitraege.models import Beitrag
from beitraege.models import BeitragsConfig
from beitraege.models import BeitragZiel
from beitraege.tests.test_beitraege import autor  # noqa: F401 (fixtures)
from beitraege.tests.test_beitraege import beitrag  # noqa: F401
from beitraege.tests.test_beitraege import channel  # noqa: F401
from beitraege.tests.test_beitraege import freigeber  # noqa: F401
from beitraege.tests.test_beitraege import thema  # noqa: F401
from datetime import timedelta
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from registration.models import OKUser
from tools import reel_posts
from tools.models import ReelByHand
from tools.models import ReelPost
from tools.models import ToolsConfig
from unittest import mock
import pytest


LIST = '/beitraege/veroeffentlichen/'


@pytest.fixture
def hand(channel):
    channel.instagram_mode = 'hand'
    channel.facebook_mode = 'hand'
    channel.save()
    return channel


@pytest.fixture
def waiting(hand, beitrag, freigeber):
    """An approved post: online on the website, open on Instagram and Facebook."""
    beitrag.status, beitrag.approved_by, beitrag.approved_at = 'publishing', freigeber, timezone.now()
    beitrag.save()
    with mock.patch('beitraege.workflow._publish_website', return_value=('7', 'https://www.example.de/7')), \
            mock.patch('beitraege.workflow._publish_instagram') as instagram, \
            mock.patch('beitraege.workflow._publish_facebook') as facebook, \
            mock.patch('beitraege.notify.tell_failed') as failed:
        workflow.publish(beitrag)
    assert not instagram.called and not facebook.called and not failed.called
    return beitrag


@pytest.fixture
def reels(hand, tmp_path):
    """Reel Studio with one finished reel for today."""
    from media_files.models import StorageLocation

    folder = tmp_path / 'playout'
    (folder / 'reels').mkdir(parents=True)
    config = ToolsConfig.get_config()
    config.reel_studio_enabled = True
    config.reel_render_url = 'http://reel.example'
    config.reel_render_api_key = 'key'
    config.reel_output_storage = StorageLocation.objects.create(
        name='Reels', storage_type='PLAYOUT', path=str(folder), is_active=True)
    config.reel_output_subdir = 'reels'
    config.instagram_enabled = True
    config.instagram_caption_template = 'Heute {sendetermin}\n{mediathek}'
    config.save()
    name = f'19204_Reel_{timezone.localdate():%y%m%d}.mp4'
    (folder / 'reels' / name).write_bytes(b'0123456789')
    return reel_posts.create_draft(name)


@pytest.fixture
def publisher(db):
    user = OKUser.objects.create_user('reel@example.org', password='pw')
    user.is_staff = True
    user.save()
    user.user_permissions.add(Permission.objects.get(codename='publish_reelpost'))
    return user


def _page(kind, pk, platform):
    return reverse('beitraege:von_hand', args=[kind, pk, platform])


def _ziel(post, platform):
    return post.ziele.get(plattform=platform)


# ---------------------------------------------------------------------------
# posts
# ---------------------------------------------------------------------------

def test_by_hand_needs_no_meta_account(channel, thema):
    ToolsConfig.objects.update(instagram_access_token='', instagram_account_id='')
    channel.instagram_mode = 'hand'
    assert PLATFORM_INSTAGRAM in channel.configured_platforms()
    assert PLATFORM_FACEBOOK not in channel.configured_platforms()


def test_the_rest_goes_out_and_the_post_counts_as_published(waiting):
    assert waiting.status == Beitrag.STATUS_PUBLISHED
    assert _ziel(waiting, PLATFORM_WEBSITE).status == BeitragZiel.STATUS_PUBLISHED
    assert _ziel(waiting, PLATFORM_INSTAGRAM).status == BeitragZiel.STATUS_BY_HAND


def test_a_post_only_by_hand_waits_until_it_is_marked(hand, beitrag, freigeber):
    beitrag.ziele.filter(plattform=PLATFORM_WEBSITE).update(aktiv=False)
    assert workflow.publish(beitrag) == Beitrag.STATUS_BY_HAND
    by_hand.mark_post(_ziel(beitrag, PLATFORM_INSTAGRAM), freigeber, by_hand.SKIPPED)
    beitrag.refresh_from_db()
    assert beitrag.status == Beitrag.STATUS_BY_HAND
    by_hand.mark_post(_ziel(beitrag, PLATFORM_FACEBOOK), freigeber, by_hand.SKIPPED)
    beitrag.refresh_from_db()
    assert beitrag.status == Beitrag.STATUS_WITHDRAWN


def test_a_failed_website_does_not_repeat_what_waits(hand, beitrag):
    with mock.patch('beitraege.workflow._publish_website', side_effect=RuntimeError('down')), \
            mock.patch('beitraege.notify.tell_failed') as failed:
        assert workflow.publish(beitrag) == Beitrag.STATUS_FAILED
    assert failed.called
    by_hand.mark_post(_ziel(beitrag, PLATFORM_INSTAGRAM), beitrag.created_by, by_hand.PUBLISHED)
    beitrag.refresh_from_db()
    with mock.patch('beitraege.workflow._publish_website', return_value=('7', '')):
        assert workflow.publish(beitrag) == Beitrag.STATUS_PUBLISHED
    assert _ziel(beitrag, PLATFORM_INSTAGRAM).published_by_hand
    assert _ziel(beitrag, PLATFORM_FACEBOOK).status == BeitragZiel.STATUS_BY_HAND


def test_the_approver_marks_a_post_with_its_link(client, waiting, freigeber):
    client.force_login(freigeber)
    page = client.get(LIST).content.decode()
    assert waiting.titel in page and _page('post', waiting.pk, 'instagram') in page
    assert '<span class="count">1</span>' in page
    url = _page('post', waiting.pk, 'instagram')
    page = client.get(url).content.decode()
    assert 'foto-1.jpg' in page and 'foto-2.jpg' in page
    assert client.get(url + '?stand=1').json() == {'open': True}
    answer = client.post(url, {'aktion': 'veroeffentlicht', 'link': 'https://www.instagram.com/p/x/',
                               'text': 'Neu geschrieben'})
    assert answer.status_code == 302 and answer['Location'] == LIST
    ziel = _ziel(waiting, PLATFORM_INSTAGRAM)
    assert ziel.published_by_hand and ziel.marked_by == freigeber and ziel.text == 'Neu geschrieben'
    assert ziel.permalink == 'https://www.instagram.com/p/x/'
    assert client.get(url + '?stand=1').json() == {'open': False}
    client.post(url, {'aktion': 'zurueck'})
    ziel.refresh_from_db()
    assert ziel.status == BeitragZiel.STATUS_BY_HAND and ziel.marked_by is None and ziel.permalink == ''


def test_nobody_marks_twice(client, waiting, freigeber, autor):
    by_hand.mark_post(_ziel(waiting, PLATFORM_INSTAGRAM), autor, by_hand.PUBLISHED, 'https://a.example/1')
    with pytest.raises(ValidationError):
        by_hand.mark_post(_ziel(waiting, PLATFORM_INSTAGRAM), freigeber, by_hand.PUBLISHED)
    assert _ziel(waiting, PLATFORM_INSTAGRAM).marked_by == autor


def test_a_wrong_link_marks_nothing(client, waiting, freigeber):
    client.force_login(freigeber)
    for link in ('javascript:alert(1)', 'kein link', 'https://x.example/' + 'a' * 500):
        client.post(_page('post', waiting.pk, 'facebook'), {'aktion': 'veroeffentlicht', 'link': link})
    assert _ziel(waiting, PLATFORM_FACEBOOK).status == BeitragZiel.STATUS_BY_HAND


def test_only_approvers_publish(client, waiting, autor, publisher, reels):
    client.force_login(autor)
    assert client.get(LIST).status_code == 403
    assert LIST not in client.get(reverse('beitraege:meine')).content.decode()
    assert client.get(_page('post', waiting.pk, 'instagram')).status_code == 403
    assert client.get(reverse('beitraege:reel_datei', args=[reels.pk])).status_code == 403
    client.force_login(publisher)  # reels, but not the posts of a topic
    assert client.get(_page('post', waiting.pk, 'instagram')).status_code == 403
    assert waiting.titel not in client.get(LIST).content.decode()
    client.logout()
    assert client.get(LIST).status_code == 302
    assert client.get(reverse('beitraege:reel_datei', args=[reels.pk])).status_code == 302


def test_withdrawing_asks_to_delete_what_was_published_by_hand(client, waiting, freigeber):
    by_hand.mark_post(_ziel(waiting, PLATFORM_INSTAGRAM), freigeber, by_hand.PUBLISHED)
    client.force_login(freigeber)
    with mock.patch('beitraege.workflow._withdraw_instagram') as remove, \
            mock.patch('beitraege.workflow._withdraw_website'), \
            mock.patch('beitraege.notify.tell_author_withdrawn'):
        page = client.post(reverse('beitraege:zurueckziehen', args=[waiting.pk]),
                           {'p_instagram': '1', 'p_website': '1'}, follow=True)
    assert not remove.called and 'Instagram' in page.content.decode()
    waiting.refresh_from_db()
    assert waiting.status == Beitrag.STATUS_WITHDRAWN
    # Facebook was still open: nobody shall publish it any more.
    assert _ziel(waiting, PLATFORM_FACEBOOK).status == BeitragZiel.STATUS_SKIPPED


def test_old_posts_leave_the_list(waiting, freigeber):
    assert by_hand.due_count(freigeber) == 1
    Beitrag.objects.update(approved_at=timezone.now() - timedelta(days=9))
    assert by_hand.cards(freigeber) == []


# ---------------------------------------------------------------------------
# reels
# ---------------------------------------------------------------------------

def test_a_reel_waits_on_both_platforms(client, reels, publisher):
    client.force_login(publisher)
    assert client.get(reverse('beitraege:meine')).status_code == 302  # the app starts there
    page = client.get(LIST).content.decode()
    assert _page('reel', reels.pk, 'instagram') in page and _page('reel', reels.pk, 'facebook') in page
    url = _page('reel', reels.pk, 'instagram')
    page = client.get(url).content.decode()
    assert '{sendetermin}' not in page and f'{timezone.localdate():%d.%m.%Y}' in page
    video = client.get(reverse('beitraege:reel_datei', args=[reels.pk]))
    assert b''.join(video.streaming_content) == b'0123456789'
    assert video['Content-Type'] == 'video/mp4' and video['Cache-Control'] == 'private, no-store'
    client.post(url, {'aktion': 'veroeffentlicht'})
    client.post(_page('reel', reels.pk, 'facebook'), {'aktion': 'nicht-noetig'})
    assert dict(reels.by_hand.values_list('platform', 'state')) == {
        'instagram': 'published', 'facebook': 'skipped'}
    assert by_hand.due_count(publisher) == 0
    client.post(url, {'aktion': 'zurueck'})
    assert by_hand.due_count(publisher) == 1


def test_a_reel_is_marked_once(reels, publisher, autor):
    by_hand.mark_reel(reels, 'instagram', autor, by_hand.PUBLISHED)
    with pytest.raises(ValidationError):
        by_hand.mark_reel(reels, 'instagram', publisher, by_hand.SKIPPED)
    assert ReelByHand.objects.get().marked_by == autor


def test_the_text_of_a_reel_is_kept_only_when_changed(client, reels, publisher):
    client.force_login(publisher)
    url = _page('reel', reels.pk, 'instagram')
    client.post(url, {'aktion': 'text', 'text': reel_posts.ready_caption(reels).replace('\n', '\r\n')})
    reels.refresh_from_db()
    assert '{sendetermin}' in reels.caption
    assert client.post(url, {'aktion': 'text', 'text': 'Eigener Text'}).json() == {'open': True}
    reels.refresh_from_db()
    assert reels.caption == 'Eigener Text'


def test_automatic_publishing_keeps_its_hands_off(reels, publisher):
    config = ToolsConfig.get_config()
    assert config.instagram_enabled and not config.is_instagram_configured()
    assert not config.is_facebook_configured()
    ReelPost.objects.update(status=ReelPost.STATUS_APPROVED, scheduled_at=timezone.now())
    assert not reel_posts.due_posts().exists()
    # Back to automatic: what a person has published is not published again.
    by_hand.mark_reel(reels, 'instagram', publisher, by_hand.PUBLISHED)
    BeitragsConfig.objects.update(instagram_mode='auto', facebook_mode='auto')
    assert ToolsConfig.get_config().is_instagram_configured()
    reels.refresh_from_db()
    with pytest.raises(ValidationError):
        reel_posts.approve(reels, publisher, now=True)


def test_reels_of_other_days_stay_away(reels, publisher):
    day = timezone.localdate() - timedelta(days=9)
    ReelPost.objects.update(filename=f'19204_Reel_{day:%y%m%d}.mp4')
    assert by_hand.cards(publisher) == []


def test_switching_on_collects_the_finished_reels(reels, admin_client):
    ReelPost.objects.all().delete()
    assert by_hand.collect_reels() == 1


def test_off_means_no_tab(client, hand, freigeber):
    BeitragsConfig.objects.update(instagram_mode='off', facebook_mode='auto')
    client.force_login(freigeber)
    assert LIST not in client.get(reverse('beitraege:meine')).content.decode()
