"""One reel per broadcast: draft, making it, the version before, post and mail."""

from datetime import date
from datetime import timedelta
from django.apps import apps as installed
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from licenses.models import License
from licenses.models import default_category
from tools import reel_posts
from tools.models import Reel
from tools.models import ReelPost
from tools.models import ToolsConfig
from tools.services import okmq_reel
from tools.services import reels
from unittest import mock
import importlib
import os
import pytest


pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        not (installed.is_installed('media_files') and installed.is_installed('planung')),
        reason='needs media_files and planung'),
]
HOOK = {'zeile1': 'Wer singt hier?', 'zeile2': 'Am Freitag'}
OTHER = {'zeile1': 'Ganz neu', 'zeile2': 'und anders'}


@pytest.fixture(autouse=True)
def config(tmp_path, settings):
    """A working Reel Studio; nothing reaches a renderer or a queue."""
    from media_files.models import StorageLocation

    settings.TOOLS_ENABLED = settings.MEDIA_FILES_ENABLED = settings.PLANUNG_ENABLED = True
    settings.SITE_BASE_URL = 'https://portal.example.org'
    (tmp_path / 'reels').mkdir()
    cfg = ToolsConfig.get_config()
    cfg.reel_studio_enabled, cfg.reel_render_url, cfg.reel_render_api_key = True, 'http://reel.example:8011', 'key'
    cfg.reel_output_storage = StorageLocation.objects.create(
        name='Playout', storage_type='PLAYOUT', path=str(tmp_path), is_active=True)
    cfg.reel_output_subdir, cfg.reel_output_name_pattern = 'reels', '{number}_Reel_{date:%y%m%d}'
    cfg.save()
    with mock.patch('tools.tasks.render_reel_task.delay'), mock.patch('tools.tasks.reel_hooks_task.delay'), \
            mock.patch.object(okmq_reel, 'warmup'), mock.patch.object(reels, 'FILE_WAIT', 0):
        yield cfg


@pytest.fixture
def folder(config):
    """The folder with the finished reels."""
    return config.get_reel_output_dir()


@pytest.fixture
def broadcast(user):
    """A license, that is a broadcast."""
    return License.objects.create(
        profile=user.profile, category=default_category(), number=19082, title='HoMe live',
        description='Campus Talk', duration=timedelta(minutes=30), repetitions_allowed=True,
        media_authority_exchange_allowed=True, youth_protection_necessary=False, store_in_ok_media_library=True)


@pytest.fixture
def video(broadcast, config):
    """The full video of the broadcast."""
    return _file(config, '19082_HoMe.mp4', number=19082, duration=timedelta(minutes=10))


@pytest.fixture
def staff(client):
    """Somebody who may work here, logged in."""
    found = get_user_model().objects.create_user(
        email='max@example.org', password='pw', is_staff=True, first_name='Max', last_name='Mustermann')
    client.force_login(found)
    return found


def _file(config, name, number, **extra):
    from media_files.models import VideoFile
    return VideoFile.objects.create(
        number=number, filename=name, file_path=name, storage_location=config.reel_output_storage,
        is_available=True, **extra)


def _plan(day, *numbers, start='18:30:00'):
    from planung.models import TagesPlan
    return TagesPlan.objects.create(datum=day, json_plan={'items': [
        {'number': number, 'start': start, 'duration': 600} for number in numbers]})


def _post(client, name, broadcast, **data):
    return client.post(reverse(f'tools:{name}', args=[broadcast.number]), data, content_type='application/json')


def _draft(broadcast, **settings):
    return Reel.objects.create(license=broadcast, settings={'hook': HOOK, **settings})


def _make(reel, user, folder, content=b'new', cover_ms=1200, **error):
    """Start a reel and do what the worker does."""
    def renderer(**payload):
        if error:
            raise error['fails']
        (folder / payload['output_name']).write_bytes(content)
        return {'file': payload['output_name'], 'cover_ms': cover_ms}

    reels.start_render(reel, user)
    reel.refresh_from_db()
    with mock.patch.object(okmq_reel, 'render_reel_blocking', side_effect=renderer) as call:
        try:
            reels.render(reel.pk, reel.render_token)
        except Exception:
            if not error:
                raise
    reel.refresh_from_db()
    return call.call_args.kwargs


# ----- the number belongs to the broadcast ------------------------------------

def test_a_reel_is_never_the_video_of_its_broadcast(broadcast, config, staff, client):
    _file(config, '19082_Reel_261113.mp4', number=19082, is_preview=True, duration=timedelta(seconds=15))

    assert broadcast.get_video_file() is None
    assert reels.full_videos(broadcast) == []
    found = client.get(reverse('tools:api_video_render_search'), {'number': 19082}).json()
    assert found['results'] == []
    reel = reels.reel_of(broadcast)
    reel.settings = {'hook': HOOK}
    reel.save()
    answer = _post(client, 'api_reel_render', broadcast, revision=0)
    assert answer.status_code == 400
    assert not Reel.objects.filter(render_state=Reel.RENDERING).exists()


def test_a_changed_number_keeps_the_reel(broadcast, config, video, staff, folder):
    from media_files.utils import numbers_with_reel

    _plan(timezone.localdate(), 19082)
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    License.objects.filter(pk=broadcast.pk).update(number=20000)
    broadcast.refresh_from_db()
    second = License.objects.create(
        profile=broadcast.profile, category=broadcast.category, number=19082, title='Another',
        duration=timedelta(minutes=5))

    assert reels.reel_of(broadcast).pk == reel.pk
    assert reels.reel_of(second).pk is None
    assert numbers_with_reel([19082, 20000]) == {20000}
    # Its own reel must not overwrite the file of the first one.
    assert reels._file_name(Reel(license=second), config) != reel.filename


def test_texts_follow_the_license_until_they_are_changed(broadcast):
    day = timezone.localdate() + timedelta(days=2)
    _plan(day, 19082)
    reel = _draft(broadcast, texts={'author': 'Redaktion'})
    License.objects.filter(pk=broadcast.pk).update(title='New title')
    broadcast.refresh_from_db()
    reel.license = broadcast

    texts = reels.texts_of(reel)

    assert (texts['title'], texts['author'], texts['time']) == ('New title', 'Redaktion', '18:30')
    assert texts['day'] == f'{reels.WEEKDAYS[day.weekday()]}, {day:%d.%m.}'


@pytest.mark.parametrize(('written', 'made', 'planned', 'expected'), [
    (13, 10, [13, 20], 13),      # as planned; the repeat is no new announcement
    (13, 10, [15, 20], 15),      # moved to a later day
    (13, 10, [11], 11),          # moved to an earlier day
    (13, 10, [2, 5], 13),        # only older broadcasts are left
    (13, 10, [], 13),
    (None, 10, [15], 15),
])
def test_day_of_a_reel(written, made, planned, expected):
    def day(number):
        return number and date(2026, 11, number)
    assert reels.reel_day(day(written), day(made), map(day, planned)) == day(expected)


def test_the_mail_comes_on_the_new_day_of_a_moved_broadcast(broadcast, config):
    from media_files.models import VideoFile
    from tools.tasks import build_daily_reel_reminder_context

    reel_file = _file(config, '19082_Reel_261113.mp4', number=19082, is_preview=True)
    VideoFile.objects.filter(pk=reel_file.pk).update(created_at='2026-11-10T10:00:00Z')
    _plan(date(2026, 11, 13), 1)
    _plan(date(2026, 11, 16), 19082)
    _plan(date(2026, 11, 23), 19082)

    def numbers(day):
        return [reel['number'] for reel in build_daily_reel_reminder_context(day)['reels']]

    assert numbers(date(2026, 11, 13)) == []
    assert numbers(date(2026, 11, 16)) == [19082]
    assert numbers(date(2026, 11, 23)) == []


# ----- the draft --------------------------------------------------------------

def test_opening_the_page_saves_nothing(broadcast, video, staff, client):
    page = client.get(reverse('tools:reel_edit', args=[19082]))

    assert page.status_code == 200
    assert page.context['state']['videos'][0]['id'] == video.pk
    assert not Reel.objects.exists()


def test_draft_is_saved_and_comes_back(broadcast, video, staff, client):
    settings = {'texts': {'title': 'Short'}, 'hook': HOOK, 'start': {'mode': 'manual', 'second': 12.5, 'length': 600.0}, 'frame': None,
                'cta': OTHER, 'badge': False, 'hook_type': 'emotion', 'video': video.pk, 'location': 'Demo'}
    saved = _post(client, 'api_reel', broadcast, settings=settings, revision=0)
    assert saved.json()['revision'] == 1

    state = client.get(reverse('tools:reel_edit', args=[19082])).context['state']
    assert state['settings'] == {**settings, 'path': ''}
    assert state['edited']['by'] == 'Max Mustermann'


def test_the_second_person_does_not_overwrite_the_first(broadcast, staff, client):
    assert _post(client, 'api_reel', broadcast, settings={'hook': HOOK}, revision=0).status_code == 200

    for name in ('api_reel', 'api_reel_render', 'api_reel_hooks', 'api_reel_discard'):
        answer = _post(client, name, broadcast, settings={'hook': OTHER}, revision=0)
        assert (answer.status_code, answer.json()['code']) == (409, 'changed')
    assert Reel.objects.get().settings['hook'] == HOOK


@pytest.mark.parametrize('data', [None, [], {'texts': 3, 'start': {'second': 'x', 'mode': 'y'}, 'hook': 'z',
                                             'video': True, 'hook_type': 'none', 'cta': {'zeile1': ' '}}])
def test_any_settings_become_usable(data):
    clean = reels.clean_settings(data)
    assert clean['texts'] == {} and clean['hook'] is None and clean['video'] is None and clean['cta'] is None
    assert clean['start'] == {'mode': 'auto', 'second': None, 'length': None} and clean['hook_type'] == 'frage' and clean['badge']


def test_only_staff_and_only_with_a_renderer(broadcast, config, client, user, staff):
    url = reverse('tools:api_reel', args=[19082])
    config.reel_studio_enabled = False
    config.save()
    assert client.get(url).status_code == 404
    assert client.get(reverse('tools:reel_edit', args=[19082])).status_code == 404
    config.reel_studio_enabled = True
    config.save()
    assert client.get(url).status_code == 200
    client.force_login(user)
    assert client.get(url).status_code == 403
    assert client.get(reverse('tools:reel_edit', args=[19082])).status_code == 403


def test_draft_can_be_deleted(broadcast, staff, client):
    _draft(broadcast)
    assert _post(client, 'api_reel_discard', broadcast, revision=0).json()['saved'] is False
    assert not Reel.objects.exists()


# ----- hooks ------------------------------------------------------------------

def test_hooks_are_kept_without_the_page(broadcast, staff, client):
    reel = _draft(broadcast, hook_type='emotion')
    assert _post(client, 'api_reel_hooks', broadcast, revision=0).json()['hooksRunning']
    assert _post(client, 'api_reel_hooks', broadcast, revision=0).status_code == 400
    reel.refresh_from_db()

    with mock.patch.object(okmq_reel, 'generate_hooks', return_value=[HOOK, OTHER, {'zeile1': ''}]) as call:
        reels.make_hooks(reel.pk, reel.hooks_token)

    assert call.call_args.kwargs['hook_type'] == 'emotion'
    state = client.get(reverse('tools:api_reel', args=[19082])).json()
    assert (state['hooks'], state['hooksRunning'], state['hooksType']) == ([HOOK, OTHER], False, 'emotion')
    assert state['settings']['hook'] == HOOK
    assert state['revision'] == 0


def test_error_of_the_hooks_is_shown(broadcast):
    reel = _draft(broadcast)
    reels.start_hooks(reel)
    reel.refresh_from_db()
    with mock.patch.object(okmq_reel, 'generate_hooks', side_effect=okmq_reel.OkmqError('no model')), \
            pytest.raises(okmq_reel.OkmqError):
        reels.make_hooks(reel.pk, reel.hooks_token)
    reel.refresh_from_db()
    assert (reel.hooks_token, reel.hooks_error) == ('', 'no model')


# ----- making the reel --------------------------------------------------------

def test_first_reel(broadcast, video, staff, folder):
    from media_files.models import VideoFile

    day = timezone.localdate() + timedelta(days=1)
    _plan(day, 19082)
    reel = _draft(broadcast)
    sent = _make(reel, staff, folder)

    assert sent['output_name'] == reel.filename == f'19082_Reel_{day:%y%m%d}.mp4'
    assert sent['video'] == 'playout/19082_HoMe.mp4'
    assert sent['hook'] == HOOK and sent['titel'] == 'HoMe live'
    assert sent['start_from_seconds'] == okmq_reel.auto_start_seconds(600)
    assert sent['sendetermin']['uhrzeit'] == '18:30'
    assert (reel.render_state, reel.rendered_by, reel.previous) == ('', staff, {})
    assert VideoFile.objects.get(filename=reel.filename).is_preview


def test_a_second_click_does_not_start_a_second_reel(broadcast, video, staff, client):
    from tools.tasks import render_reel_task

    _draft(broadcast)
    assert _post(client, 'api_reel_render', broadcast, revision=0).json()['rendering']
    assert _post(client, 'api_reel_render', broadcast, revision=0).status_code == 400
    assert render_reel_task.delay.call_count == 1


def test_a_queue_that_does_not_answer_leaves_no_running_reel(broadcast, video, staff):
    from tools.tasks import render_reel_task

    reel = _draft(broadcast)
    render_reel_task.delay.side_effect = OSError('no queue')
    with pytest.raises(OSError):
        reels.start_render(reel, staff)
    reel.refresh_from_db()
    assert reel.render_state == Reel.FAILED


def test_made_again_the_old_file_stays_until_the_new_one_is_ready(broadcast, video, staff, folder):
    reel = _draft(broadcast)
    _make(reel, staff, folder, b'one')
    name = reel.filename
    reel.settings = {'hook': OTHER}
    reel.save()

    with mock.patch.object(reels, '_finish', wraps=reels._finish) as finish:
        finish.side_effect = lambda *args: (
            (folder / name).read_bytes() == b'one' and mock.DEFAULT) or pytest.fail('replaced too early')
        sent = _make(reel, staff, folder, b'two')

    assert sent['output_name'].startswith('neu_')
    assert reel.filename == name and (folder / name).read_bytes() == b'two'
    assert reel.previous['settings']['hook'] == HOOK and reel.rendered_settings['hook'] == OTHER
    assert (folder / reel.previous['filename']).read_bytes() == b'one'
    assert len(list(folder.iterdir())) == 2

    # Only one version is kept.
    _make(reel, staff, folder, b'three')
    assert (folder / reel.previous['filename']).read_bytes() == b'two'
    assert len(list(folder.iterdir())) == 2


def test_a_failure_changes_nothing(broadcast, video, staff, folder, client):
    reel = _draft(broadcast)
    _make(reel, staff, folder, b'one')
    _make(reel, staff, folder, fails=okmq_reel.OkmqError('no space'))

    assert (reel.render_state, reel.render_error) == (Reel.FAILED, 'no space')
    assert [path.read_bytes() for path in folder.iterdir()] == [b'one']
    state = client.get(reverse('tools:api_reel', args=[19082])).json()
    assert state['renderError'] == 'no space' and state['done']['hook'] == 'Wer singt hier? Am Freitag'


def test_a_file_that_never_arrives_is_a_failure(broadcast, video, staff, folder):
    reel = _draft(broadcast)
    _make(reel, staff, folder, b'one')
    reels.start_render(reel, staff)
    reel.refresh_from_db()
    with mock.patch.object(okmq_reel, 'render_reel_blocking', return_value={'file': 'x.mp4'}), \
            pytest.raises(reels.ReelError):
        reels.render(reel.pk, reel.render_token)
    reel.refresh_from_db()
    assert reel.render_state == Reel.FAILED
    assert (folder / reel.filename).read_bytes() == b'one'


def test_a_lost_reel_can_be_made_again(broadcast, video, staff, folder):
    reel = _draft(broadcast)
    reels.start_render(reel, staff)
    lost = Reel.objects.get()
    Reel.objects.update(job_started_at=timezone.now() - reels.RENDER_LOST_AFTER - timedelta(minutes=1))

    reel = reels.reel_of(broadcast)
    assert reel.render_state == Reel.FAILED and reel.render_error
    _make(reel, staff, folder)
    assert reel.render_state == ''
    # The lost worker comes back after all.
    assert reels.render(lost.pk, lost.render_token) == {'status': 'gone'}


@pytest.mark.parametrize('changes', [
    {'hook': None}, {'hook': {'zeile1': 'Only one', 'zeile2': ''}},
    {'start': {'mode': 'manual', 'second': None}}, {'start': {'mode': 'manual', 'second': 600}}])
def test_incomplete_settings_are_refused(broadcast, video, staff, changes):
    reel = _draft(broadcast, **changes)
    with pytest.raises(reels.ReelError):
        reels.start_render(reel, staff)
    reel.refresh_from_db()
    assert reel.render_state == ''


# ----- the version before -----------------------------------------------------

def test_previous_version_comes_back_and_goes_again(broadcast, video, staff, folder, client):
    from media_files.models import VideoFile

    reel = _draft(broadcast)
    _make(reel, staff, folder, b'one', cover_ms=100)
    Reel.objects.update(settings={'hook': OTHER})
    reel.refresh_from_db()
    _make(reel, staff, folder, b'two', cover_ms=200)

    state = _post(client, 'api_reel_restore', broadcast, revision=0).json()
    reel.refresh_from_db()
    assert (folder / reel.filename).read_bytes() == b'one'
    assert state['settings']['hook'] == HOOK and reel.cover_ms == 100
    assert VideoFile.objects.filter(is_preview=True).count() == 1

    _post(client, 'api_reel_restore', broadcast, revision=reel.revision)
    reel.refresh_from_db()
    assert (folder / reel.filename).read_bytes() == b'two' and reel.cover_ms == 200


def test_previous_version_is_deleted_after_its_time(broadcast, video, staff, folder):
    reel = _draft(broadcast)
    _make(reel, staff, folder, b'one')
    _make(reel, staff, folder, b'two')
    stale, fresh = folder / 'neu_1_aaaa.mp4', folder / 'neu_1_bbbb.mp4'
    stale.write_bytes(b'x')
    fresh.write_bytes(b'x')
    os.utime(stale, (1, 1))

    assert reels.clean_up() == 0
    assert (folder / reel.previous['filename']).exists() and fresh.exists() and not stale.exists()
    Reel.objects.update(previous_until=timezone.now() - timedelta(minutes=1))
    assert reels.clean_up() == 1
    fresh.unlink()
    assert [path.name for path in folder.iterdir()] == [reel.filename]


def test_working_names_are_never_taken_for_a_reel():
    from media_files.utils import extract_number_from_filename
    from media_files.utils import is_reel_filename

    for name in ('neu_12_ab12cd34.mp4', 'vorher_12_ab12cd34.mp4'):
        assert not extract_number_from_filename(name)
        assert not is_reel_filename(name)


def test_changes_after_the_reel_can_be_discarded(broadcast, video, staff, folder, client):
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    saved = _post(client, 'api_reel', broadcast, settings={'hook': OTHER}, revision=0).json()
    assert saved['changed']
    assert _post(client, 'api_reel_discard', broadcast, revision=1).json()['settings']['hook'] == HOOK


# ----- the post and the mail --------------------------------------------------

@pytest.fixture
def instagram(config):
    """Posting is switched on."""
    config.instagram_enabled, config.instagram_account_id, config.instagram_access_token = True, '1789', 'TOKEN'
    config.save()
    return config


def _again(reel, staff, folder, hook=OTHER):
    Reel.objects.filter(pk=reel.pk).update(settings={'hook': hook})
    reel.refresh_from_db()
    _make(reel, staff, folder, cover_ms=2400)
    return ReelPost.objects.get()


def test_open_post_gets_the_new_hook_and_cover(broadcast, video, staff, folder, instagram):
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    post = ReelPost.objects.get()
    assert post.caption.startswith('Wer singt hier? Am Freitag\n') and post.thumb_offset_ms == 1200
    post.caption += '\nBy hand'
    post.status, post.container_id, post.approved_by = ReelPost.STATUS_APPROVED, 'c1', staff
    post.save()

    post = _again(reel, staff, folder)

    assert post.caption.startswith('Ganz neu und anders\n') and post.caption.endswith('\nBy hand')
    assert (post.thumb_offset_ms, post.container_id) == (2400, '')
    assert (post.status, post.approved_by) == (ReelPost.STATUS_DRAFT, None)


def test_rewritten_post_keeps_its_text_with_a_note(broadcast, video, staff, folder, instagram, client):
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    ReelPost.objects.update(caption='All by hand')
    assert _again(reel, staff, folder).caption == 'All by hand'
    assert client.get(reverse('tools:api_reel', args=[19082])).json()['post']['noHook']


def test_published_post_stays(broadcast, video, staff, folder, instagram, client):
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    ReelPost.objects.update(status=ReelPost.STATUS_PUBLISHED)
    post = _again(reel, staff, folder)
    assert (post.status, post.thumb_offset_ms) == (ReelPost.STATUS_PUBLISHED, 1200)
    assert post.caption.startswith('Wer singt hier?')
    assert client.get(reverse('tools:api_reel', args=[19082])).json()['post']['published']


def test_no_new_file_while_it_is_being_published(broadcast, video, staff, folder, instagram):
    reel = _draft(broadcast)
    _make(reel, staff, folder)
    ReelPost.objects.update(status=ReelPost.STATUS_PUBLISHING)
    with pytest.raises(reels.ReelError):
        reels.start_render(reel, staff)


def test_post_of_a_faster_folder_scan_gets_the_hook(broadcast, video, staff, folder, instagram):
    day = timezone.localdate()
    _plan(day, 19082)
    reel_posts.create_draft(f'19082_Reel_{day:%y%m%d}.mp4', 19082)
    assert not ReelPost.objects.get().caption.startswith('Wer')
    _make(_draft(broadcast), staff, folder)
    assert ReelPost.objects.get().caption.startswith('Wer singt hier? Am Freitag\n')


def test_text_for_posting_by_hand_starts_with_the_hook(broadcast, video, staff, folder, config):
    from tools.tasks import build_daily_reel_reminder_context

    _plan(timezone.localdate(), 19082)
    _make(_draft(broadcast), staff, folder)
    reel, = build_daily_reel_reminder_context(timezone.localdate())['reels']
    assert reel['manual_post']['caption'].startswith('Wer singt hier? Am Freitag\n')


# ----- old reels, the start page and the links --------------------------------

def test_reels_from_before_are_attached(broadcast, config, staff, client):
    from media_files.models import VideoFile

    for age, name in enumerate(['19082_Reel_261113.mp4', '19082_Reel_261001.mp4', '19082_Trailer.mp4']):
        made = _file(config, name, number=19082, is_preview=True)
        VideoFile.objects.filter(pk=made.pk).update(created_at=timezone.now() - timedelta(days=age + 1))
    _file(config, '77_Reel_261113.mp4', number=77, is_preview=True)

    importlib.import_module('tools.migrations.0031_attach_existing_reels').attach(installed, None)

    reel = Reel.objects.get()
    assert (reel.license, reel.filename, reel.rendered_settings) == (broadcast, '19082_Reel_261113.mp4', None)
    state = client.get(reverse('tools:api_reel', args=[19082])).json()
    assert state['done']['known'] is False and state['done']['changed'] is False


def test_start_page_groups(broadcast, video, staff, folder, client):
    def other(number, title):
        return License.objects.create(profile=broadcast.profile, category=broadcast.category, number=number,
                                      title=title, duration=timedelta(minutes=5))
    _make(_draft(broadcast), staff, folder)
    draft, work, missing = other(1, 'Draft one'), other(2, 'Work one'), other(3, 'Missing one')
    _draft(draft)
    Reel.objects.create(license=work, render_state=Reel.RENDERING, render_started_at=timezone.now())

    with mock.patch.object(reels, 'missing_numbers', return_value=[1, 3]):
        page = client.get(reverse('tools:reel_studio'))

    groups = {name: [row['number'] for row in page.context[name]] for name in ('missing', 'drafts', 'work', 'done')}
    assert groups == {'missing': [missing.number], 'drafts': [1], 'work': [2], 'done': [19082]}
    assert 'Max Mustermann' in page.content.decode()


def test_search_finds_the_broadcast(broadcast, video, staff, client):
    url, edit = reverse('tools:reel_studio'), reverse('tools:reel_edit', args=[19082])
    assert client.get(url, {'q': '19082'}).url == edit
    assert client.get(url, {'video_id': video.pk}).url == edit
    assert [row['number'] for row in client.get(url, {'q': 'home'}).context['found']] == [19082]
    assert client.get(url, {'q': '4711'}).context['found'] == []


def test_missing_reels_come_from_the_notification(broadcast):
    with mock.patch('notifications.registry.get_check') as check:
        check.return_value.return_value = [mock.Mock(payload={'number': 19082}), mock.Mock(payload={'number': 19082})]
        assert reels.missing_numbers() == [19082]


def test_license_says_how_far_the_reel_is(broadcast, video, staff, folder):
    from licenses import reel_prefill

    labels = [reel_prefill.button_label(broadcast)]
    reel = _draft(broadcast)
    labels.append(reel_prefill.button_label(broadcast))
    reels.start_render(reel, staff)
    labels.append(reel_prefill.button_label(broadcast))
    Reel.objects.update(render_state='')
    reel.refresh_from_db()
    _make(reel, staff, folder)
    labels.append(reel_prefill.button_label(broadcast))
    assert len(set(labels)) == 4
    assert reel_prefill.studio_url(broadcast) == '/tools/reel-studio/19082/'


def test_plan_takes_no_length_from_a_reel(broadcast, config, staff, client):
    from django.contrib.auth.models import Permission
    from planung.services.plan_service import enrich_plan_items

    staff.user_permissions.add(Permission.objects.get(codename='view_tagesplan'))
    def length():
        return client.get(reverse('get_license_by_number', args=[19082])).json()['duration_seconds']

    _file(config, '19082_Reel_261113.mp4', number=19082, is_preview=True, duration=timedelta(seconds=15))
    assert length() == 1800
    assert 15 not in enrich_plan_items([{'number': 19082, 'start': '18:30:00', 'duration': 1800}])[0].values()
    _file(config, '19082_HoMe.mp4', number=19082, duration=timedelta(minutes=10))
    assert length() == 600
