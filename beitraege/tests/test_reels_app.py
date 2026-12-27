"""Reel Studio inside the app of the posts."""

from beitraege.tests.test_beitraege import autor  # noqa: F401 (fixtures)
from beitraege.tests.test_beitraege import beitrag  # noqa: F401
from beitraege.tests.test_beitraege import channel  # noqa: F401
from beitraege.tests.test_beitraege import freigeber  # noqa: F401
from beitraege.tests.test_beitraege import thema  # noqa: F401
from beitraege.tests.test_by_hand import hand  # noqa: F401
from beitraege.tests.test_by_hand import publisher  # noqa: F401
from beitraege.tests.test_by_hand import reels  # noqa: F401
from datetime import timedelta
from django.contrib.staticfiles import finders
from django.utils import timezone
from licenses.models import License
from licenses.models import default_category
from pathlib import Path
from registration.models import OKUser
from tools.models import Reel
from tools.models import ReelPost
from tools.models import ToolsConfig
from unittest import mock
import pytest
import re


LIST = '/beitraege/reels/'
PAGE = '/beitraege/reels/19204/'
SCRIPTS = ('tools/reel_studio.js', 'tools/reel_suggest.js')


@pytest.fixture(autouse=True)
def no_model():
    with mock.patch('tools.services.okmq_reel.warmup'):
        yield


@pytest.fixture
def staff(db):
    """Somebody without any right on posts."""
    return OKUser.objects.create_user('max@example.org', password='pw', is_staff=True)


@pytest.fixture
def broadcast(reels, user):
    """The broadcast of the finished reel."""
    found = License.objects.create(
        profile=user.profile, category=default_category(), number=19204, title='Backtag (Demo)',
        duration=timedelta(minutes=10), repetitions_allowed=True, media_authority_exchange_allowed=True,
        youth_protection_necessary=False, store_in_ok_media_library=True)
    ReelPost.objects.filter(pk=reels.pk).update(license=found)
    Reel.objects.create(
        license=found, filename=reels.filename, rendered_at=timezone.now(), rendered_settings={}, settings={})
    return found


def _tabs(content):
    return re.findall(r'class="tab" href="([^"]+)"', content)


def test_staff_without_rights_on_posts_start_with_the_reels(client, staff, broadcast):
    client.force_login(staff)
    assert client.get('/beitraege/').url == LIST
    page = client.get(LIST)
    assert page.status_code == 200
    assert _tabs(page.content.decode()) == [LIST]
    assert 'Backtag (Demo)' in page.content.decode()


def test_others_keep_their_start_page_and_get_the_tab(client, freigeber, publisher, broadcast):
    client.force_login(freigeber)
    assert _tabs(client.get('/beitraege/').content.decode()) == ['/beitraege/', LIST, '/beitraege/veroeffentlichen/']
    client.force_login(publisher)
    assert client.get('/beitraege/').url == '/beitraege/veroeffentlichen/'


def test_members_and_strangers_stay_out(client, broadcast, user):
    assert client.get(PAGE).url.startswith('/profile/login/?next=/beitraege/reels/')
    client.force_login(user)
    assert client.get(LIST).status_code == client.get(PAGE).status_code == 403
    assert client.get(f'{PAGE}veroeffentlichen/').status_code == 403


def test_without_a_renderer_there_is_nothing(client, staff, freigeber, broadcast):
    ToolsConfig.objects.update(reel_studio_enabled=False)
    client.force_login(staff)
    assert client.get(LIST).status_code == client.get(PAGE).status_code == 404
    assert client.get('/beitraege/').status_code == 403
    client.force_login(freigeber)
    assert LIST not in _tabs(client.get('/beitraege/').content.decode())


def test_search_opens_the_page_in_the_app(client, staff, broadcast):
    client.force_login(staff)
    assert client.get(LIST, {'q': '19204'}).url == PAGE
    assert PAGE in client.get(LIST, {'q': 'Backtag'}).content.decode()


@pytest.mark.parametrize('address', [LIST, LIST + '?q=Backtag', PAGE])
def test_no_link_leaves_the_app(client, publisher, broadcast, address):
    client.force_login(publisher)
    content = client.get(address).content.decode()
    links = re.findall(r'<a\b[^>]*\bhref="([^"]*)"', content)
    assert links and all(link.startswith(('/beitraege/', '?')) for link in links)
    assert 'list: "/beitraege/reels/"' in content or address != PAGE


@pytest.mark.parametrize('address, scripts', [
    (PAGE, (*SCRIPTS, 'tools/reel_part.js', 'beitraege/reel_teil.js')), ('/tools/reel-studio/19204/', (*SCRIPTS, 'tools/reel_part.js'))])
def test_both_pages_have_everything_the_scripts_ask_for(client, publisher, broadcast, address, scripts):
    client.force_login(publisher)
    content = client.get(address).content.decode()
    ids, words = set(re.findall(r'\bid="([\w-]+)"', content)), set(re.findall(r'^\s+(\w+): "', content, re.M))
    for script in scripts:
        code = Path(finders.find(script)).read_text(encoding='utf-8')
        assert script in content
        needed = set(re.findall(r"(?:byId|getElementById)\('([\w-]+)'\)", code))
        assert not needed - ids, script
        assert not set(re.findall(r'\bwords\.(\w+)', code)) - words, script


def test_from_the_finished_reel_to_publishing(client, staff, publisher, reels, broadcast, hand):
    go = f'{PAGE}veroeffentlichen/'
    client.force_login(staff)
    assert go not in client.get(PAGE).content.decode()
    assert client.get(go).status_code == 403
    client.force_login(publisher)
    assert go in client.get(PAGE).content.decode()
    assert client.get(go).url == f'/beitraege/veroeffentlichen/reel/{reels.pk}/instagram/'
    assert client.get(client.get(go).url).status_code == 200

    hand.instagram_mode = hand.facebook_mode = 'off'
    hand.save()
    assert go not in client.get(PAGE).content.decode()
    assert client.get(go).url == PAGE


def test_after_instagram_comes_facebook(client, publisher, reels, broadcast):
    from beitraege import by_hand

    by_hand.mark_reel(reels, 'instagram', publisher, by_hand.PUBLISHED, '')
    client.force_login(publisher)
    assert client.get(f'{PAGE}veroeffentlichen/').url.endswith(f'/{reels.pk}/facebook/')
