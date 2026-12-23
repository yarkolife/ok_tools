"""The slideshow editor: saving, one editor at a time, own durations, samples."""

from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from ok_tools.testing import create_user
from pathlib import Path
from tools import tasks
from tools.models import SlideshowAudio
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.services.slideshow_timeline import build_timeline
from tools.services.video_generator import VideoGenerator
from tools.services.video_generator import VideoGeneratorError
from types import SimpleNamespace
from unittest import mock
import importlib
import json
import pytest
import shutil
import subprocess


needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')


class Page:
    """An open editor page of a user."""

    def __init__(self, client, user, token):
        self.client, self.user, self.token = client, user, token

    def send(self, method, view, *args, data=None, **values):
        self.client.force_login(self.user)
        body = {} if method == 'get' else {'data': data} if data is not None else {
            'data': json.dumps(values), 'content_type': 'application/json'}
        return getattr(self.client, method)(
            reverse(f'tools:{view}', args=args), headers={'X-Slideshow-Editor': self.token}, **body)

    def post(self, view, *args, **values):
        return self.send('post', view, *args, **values)

    def ok(self, view, *args, **values):
        response = self.post(view, *args, **values)
        assert response.status_code == 200, response.content
        return response.json()


@pytest.fixture
def user(db, user_dict, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return create_user(user_dict, is_staff=True)


@pytest.fixture
def page(client, user):
    return Page(client, user, 'first')


@pytest.fixture
def other(client, user, user_dict):
    colleague = create_user({**user_dict, 'email': 'colleague@example.com'}, is_staff=True)
    return Page(client, colleague, 'second')


@pytest.fixture
def project(user):
    """Three slides; the page "first" edits it."""
    project = SlideshowProject.objects.create(
        name='Fest', created_by=user, slide_duration=5, transition_duration=1, duration_mode='images')
    for number in range(1, 4):
        SlideshowMedia.objects.create(project=project, file=f'tools/{number}.jpg', order=number)
    project.claim(user, 'first')
    return project


def _ids(state):
    return [slide['id'] for slide in state['slides']]


# --- timeline ---

def test_own_durations_and_transitions_of_at_most_half_a_slide():
    timeline = build_timeline([5, 1, 10], 2)

    assert [(item.start, item.seconds, item.transition) for item in timeline.items] == [
        (0, 5, 0), (4.5, 1, 0.5), (5.0, 10, 0.5)]
    assert timeline.seconds == 15.0


def test_music_repeats_the_slides_and_ends_the_last_one():
    timeline = build_timeline([4, 2], 0, 9)

    assert [(item.index, item.start, item.seconds) for item in timeline.items] == [
        (0, 0, 4), (1, 4, 2), (0, 6, 3)]
    assert timeline.seconds == 9
    # Music shorter than the first slide.
    assert build_timeline([4, 2], 1, 2.5).items[0].seconds == 2.5
    assert build_timeline([], 1, 9).seconds == 0


def test_a_sample_starts_with_the_slide_and_ends_in_time():
    timeline = build_timeline([5, 5, 5, 5], 1)

    sample = timeline.part(1, 6)

    assert [(item.index, item.start, item.seconds) for item in sample.items] == [(1, 0, 5), (2, 4, 2)]
    assert (sample.items[0].transition, sample.seconds) == (0, 6)
    assert timeline.part(3, 15).seconds == 5
    assert build_timeline([5, 5], 0, 4).part(1, 15) is None


# --- creating and saving ---

def test_a_slideshow_is_created_with_the_date_and_edited_by_its_page(page):
    state = page.ok('api_create')

    today = timezone.localdate().strftime('%d.%m.%Y')
    assert today in state['name']
    assert state['editing'] and state['slides'] == [] and state['seconds'] == 0
    assert page.ok('api_create', name=' Mein Fest ')['name'] == 'Mein Fest'


def test_the_new_page_and_the_edit_page_show_the_stored_state(client, page, project):
    client.force_login(page.user)
    new = client.get(reverse('tools:slideshow_create'))
    assert new.context['state']['id'] is None
    assert not SlideshowProject.objects.exclude(pk=project.pk).exists()

    page.ok('api_duration', project.pk, ids=[project.slides()[0].pk], seconds=2.5)
    state = client.get(reverse('tools:slideshow_edit', args=[project.pk])).context['state']
    assert [slide['duration'] for slide in state['slides']] == [2.5, None, None]
    assert state['seconds'] == 2.5 + 5 + 5 - 1 - 1


def test_only_the_sent_settings_change(page, project):
    state = page.send('put', 'api_update_settings', project.pk, slide_duration=8).json()
    assert state['settings']['slide_duration'] == 8
    assert state['name'] == 'Fest'
    for values in ({'transition_duration': 'x'}, {'fps': 0}, {'use_transitions': None}):
        assert page.send('put', 'api_update_settings', project.pk, **values).status_code == 400


def test_order_must_name_every_slide_once(page, project):
    ids = _ids(page.send('get', 'api_state', project.pk).json())

    assert _ids(page.ok('api_update_order', project.pk, order=ids[::-1])) == ids[::-1]
    for order in (ids[:2], [*ids[:2], ids[0]], {'1': 2}, None, [str(pk) for pk in ids]):
        assert page.post('api_update_order', project.pk, order=order).status_code == 400


def test_durations_of_the_chosen_slides(page, project):
    ids = [slide.pk for slide in project.slides()]
    state = page.ok('api_duration', project.pk, ids=ids[:2], seconds=3)
    assert [slide['duration'] for slide in state['slides']] == [3, 3, None]
    assert page.ok('api_duration', project.pk, ids=ids, seconds=None)['slides'][0]['duration'] is None
    for seconds in (0, -1, 0.4, 3601, 'x', True):
        assert page.post('api_duration', project.pk, ids=ids, seconds=seconds).status_code == 400


def test_a_removed_slide_comes_back_at_its_place(page, project):
    ids = [slide.pk for slide in project.slides()]

    state = page.ok('api_remove', project.pk, ids=[ids[1]])
    assert (_ids(state), state['removed']) == ([ids[0], ids[2]], [ids[1]])
    assert project.media_count == 2
    assert project.copy_for(page.user).media_files.count() == 2

    assert _ids(page.ok('api_restore', project.pk, ids=[ids[1]])) == ids
    assert page.post('api_restore', project.pk, ids=[ids[1]]).status_code == 400


def test_slides_of_another_slideshow_are_not_touched(page, project):
    foreign = SlideshowMedia.objects.create(
        project=SlideshowProject.objects.create(name='B', created_by=page.user), file='tools/b.jpg')
    page.post('api_remove', project.pk, ids=[foreign.pk])
    page.post('api_duration', project.pk, ids=[foreign.pk], seconds=9)
    foreign.refresh_from_db()
    assert (foreign.removed_at, foreign.duration_override) == (None, None)


def test_uploads_and_library_files_are_added_at_the_end(page, project):
    entries = [SlideshowMedia.objects.create(file=f'tools/library/media/{n}.jpg', is_library=True) for n in 'ab']
    state = page.ok('api_add_library_media', project.pk, media_ids=[entries[1].pk, entries[0].pk, 999999])
    assert [slide['name'] for slide in state['slides']][3:] == ['b', 'a']
    assert len(state['errors']) == 1

    state = page.ok('api_upload_media', project.pk, data={'files': [SimpleUploadedFile('neu.jpg', b'x')]})
    assert state['slides'][-1]['name'] == 'neu'
    # Library files that a slideshow uses are not put there twice.
    assert page.ok('api_make_library', project.pk, ids=_ids(state)[3:5])['added'] == 0
    assert page.ok('api_make_library', project.pk, ids=_ids(state)[5:])['added'] == 1


def test_music_is_added_replaced_and_removed(page, project):
    with mock.patch('tools.editor_api.audio_seconds', return_value=4.0):
        state = page.ok('api_upload_audio', project.pk, data={'file': SimpleUploadedFile('a.mp3', b'x')})
    assert (state['music']['name'], state['music']['duration']) == ('a', 4.0)
    page.send('put', 'api_update_settings', project.pk, duration_mode='music')
    assert page.send('get', 'api_state', project.pk).json()['seconds'] == 4.0

    song = SlideshowAudio.objects.create(file='tools/library/audio/b.mp3', name='b', duration=30, is_library=True)
    state = page.ok('api_add_library_audio', project.pk, audio_id=song.pk)
    assert (state['music']['name'], state['seconds']) == ('b', 30)

    state = page.send('delete', 'api_upload_audio', project.pk).json()
    # Without music the slides decide.
    assert (state['music'], state['seconds']) == (None, 13)
    assert SlideshowAudio.objects.filter(pk=song.pk).exists()


# --- one editor at a time ---

def test_only_one_page_edits(page, other, project):
    assert page.ok('api_lock', project.pk)['editing']

    seen = other.ok('api_lock', project.pk)
    assert not seen['editing'] and seen['editor']
    for view, values in (
            ('api_duration', {'ids': [1], 'seconds': 3}), ('api_remove', {'ids': [1]}),
            ('api_restore', {'ids': [1]}), ('api_update_order', {'order': []}), ('api_generate', {}),
            ('api_preview', {'slide': 1}), ('api_add_library_media', {'media_ids': [1]})):
        response = other.post(view, project.pk, **values)
        assert (view, response.status_code, response.json().get('code')) == (view, 409, 'locked')
    # Not even a second window of the same person.
    second = Page(page.client, page.user, 'third')
    assert second.send('put', 'api_update_settings', project.pk, name='x').status_code == 409
    # A request without a token does not get past the editor either.
    nameless = Page(page.client, page.user, '')
    assert nameless.send('put', 'api_update_settings', project.pk, name='x').status_code == 409


def test_editing_that_was_taken_over_cannot_save_any_more(page, other, project):
    page.ok('api_lock', project.pk)
    assert other.ok('api_lock', project.pk, action='take')['editing']

    response = page.send('put', 'api_update_settings', project.pk, name='Alt')
    assert response.status_code == 409 and response.json()['editor']
    assert not page.ok('api_lock', project.pk, action='keep')['editing']

    # Also after the other page is closed: something may have changed.
    other.ok('api_lock', project.pk, action='release')
    assert page.send('put', 'api_update_settings', project.pk, name='Alt').status_code == 409
    assert not page.ok('api_lock', project.pk, action='keep')['editing']
    project.refresh_from_db()
    assert project.name == 'Fest'
    assert page.ok('api_lock', project.pk)['editing']


def test_a_silent_page_loses_the_slideshow_only_to_somebody_else(page, other, project):
    page.ok('api_lock', project.pk)
    SlideshowProject.objects.update(editor_seen_at=timezone.now() - timedelta(seconds=121))
    assert page.send('get', 'api_state', project.pk).json()['editor'] == ''
    assert page.ok('api_lock', project.pk, action='keep')['editing']

    SlideshowProject.objects.update(editor_seen_at=timezone.now() - timedelta(seconds=121))
    assert other.ok('api_lock', project.pk)['editing']
    assert not page.ok('api_lock', project.pk)['editing']


def test_the_mark_keep_and_copies_do_not_need_the_editor(page, other, project):
    page.ok('api_lock', project.pk)
    assert other.send('put', 'api_update_settings', project.pk, keep=True).json()['keep'] is True
    copy = SlideshowProject.objects.get(pk=other.post('api_copy', project.pk).json()['project_id'])
    assert (copy.editor, copy.editor_token, copy.edited_at) == (None, '', None)


def test_a_slideshow_somebody_edits_is_not_deleted(page, other, project):
    SlideshowProject.objects.update(created_by=other.user)
    page.ok('api_lock', project.pk)
    assert other.send('delete', 'api_delete', project.pk).status_code == 409
    page.ok('api_lock', project.pk, action='release')
    assert other.send('delete', 'api_delete', project.pk).status_code == 200


def test_portal_users_have_no_access(client, project, user_dict):
    visitor = Page(client, create_user({**user_dict, 'email': 'visitor@example.com'}), 'x')
    assert visitor.post('api_lock', project.pk).status_code == 403
    assert visitor.send('get', 'api_state', project.pk).status_code == 403
    assert visitor.send('get', 'slideshow_preview_stream', project.pk).status_code == 404


# --- videos ---

def _picture(root, name, colour):
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=c={colour}:s=320x180',
                    '-frames:v', '1', str(path)], check=True)


def _probe(path):
    data = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,height,duration',
         '-of', 'json', str(path)], capture_output=True, text=True, check=True).stdout)
    return data['streams'], float(data['format']['duration'])


@pytest.fixture
def pictures(project, tmp_path):
    for number, colour in enumerate(('red', 'blue', 'green'), start=1):
        _picture(tmp_path, f'tools/{number}.jpg', colour)
    SlideshowProject.objects.update(
        slide_duration=1.3, transition_duration=0.3, width=320, height=180, transition_type='fade')
    project.refresh_from_db()
    return project


@needs_ffmpeg
@pytest.mark.parametrize('transitions', [True, False])
def test_the_video_is_as_long_as_the_editor_says_also_without_music(page, pictures, tmp_path, transitions):
    page.send('put', 'api_update_settings', pictures.pk, use_transitions=transitions)
    slides = pictures.slides()
    state = page.ok('api_duration', pictures.pk, ids=[slides[1].pk], seconds=2.1)

    assert tasks.generate_slideshow_task(pictures.pk)['status'] == 'success'

    pictures.refresh_from_db()
    streams, seconds = _probe(tmp_path / pictures.output_file.name)
    assert seconds == pytest.approx(state['seconds'], abs=0.2)
    assert {stream['codec_type'] for stream in streams} == {'video', 'audio'}
    assert not pictures.changed_after_render


@needs_ffmpeg
def test_a_failed_render_leaves_the_finished_video(page, pictures, tmp_path):
    tasks.generate_slideshow_task(pictures.pk)
    pictures.refresh_from_db()
    video = tmp_path / pictures.output_file.name
    before = video.read_bytes()

    with mock.patch.object(VideoGenerator, '_render', side_effect=VideoGeneratorError('kaputt')):
        tasks.generate_slideshow_task(pictures.pk)

    state = page.send('get', 'api_state', pictures.pk).json()
    assert (state['render'], state['error']) == ('failed', 'kaputt')
    assert state['output'] and video.read_bytes() == before
    assert [path.name for path in video.parent.iterdir()] == [video.name]


@needs_ffmpeg
def test_a_renamed_slideshow_leaves_no_second_video(
        page, pictures, tmp_path, django_capture_on_commit_callbacks):
    tasks.generate_slideshow_task(pictures.pk)
    page.send('put', 'api_update_settings', pictures.pk, name='A/B neu')
    with django_capture_on_commit_callbacks(execute=True):
        tasks.generate_slideshow_task(pictures.pk)
    pictures.refresh_from_db()
    video = tmp_path / pictures.output_file.name
    assert [path.name for path in video.parent.iterdir()] == [video.name]


def test_the_finished_video_says_that_the_slideshow_was_changed(page, project):
    SlideshowProject.objects.update(
        status='completed', output_file='tools/slideshow/1/output/a.mp4', completed_at=timezone.now())
    assert page.send('put', 'api_update_settings', project.pk, name='Neu', keep=True).json()['output'][
        'changed'] is False
    assert page.ok('api_remove', project.pk, ids=[project.slides()[0].pk])['output']['changed'] is True
    page.client.force_login(page.user)
    for view, args in (('slideshow_list', []), ('slideshow_detail', [project.pk])):
        assert 'changed after' in page.client.get(reverse(f'tools:{view}', args=args)).content.decode()


@needs_ffmpeg
def test_a_sample_is_short_small_and_separate(
        page, pictures, tmp_path, django_capture_on_commit_callbacks):
    SlideshowProject.objects.update(slide_duration=20)
    slide = pictures.slides()[1]
    with mock.patch.object(tasks.preview_slideshow_task, 'delay') as delay:
        assert page.ok('api_preview', pictures.pk, slide=slide.pk)['preview']['status'] == 'processing'
        assert page.post('api_preview', pictures.pk, slide=slide.pk).status_code == 409
    tasks.preview_slideshow_task(*delay.call_args.args)

    pictures.refresh_from_db()
    assert (pictures.preview_status, pictures.output_file.name, pictures.status) == ('ready', '', 'draft')
    first = tmp_path / pictures.preview_file.name
    streams, seconds = _probe(first)
    assert seconds == pytest.approx(15, abs=0.2)
    assert {stream.get('height') for stream in streams} == {360, None}
    assert page.send('get', 'slideshow_preview_stream', pictures.pk).status_code == 200

    # The next sample replaces it, and a day later it is deleted.
    with django_capture_on_commit_callbacks(execute=True):
        tasks.preview_slideshow_task(pictures.pk, slide.pk)
    pictures.refresh_from_db()
    second = tmp_path / pictures.preview_file.name
    assert second.exists() and not first.exists()
    SlideshowProject.objects.update(preview_at=timezone.now() - timedelta(hours=25))
    with django_capture_on_commit_callbacks(execute=True):
        assert tasks.cleanup_slideshow_leftovers_task()['samples'] == 1
    assert not second.exists()
    assert page.send('get', 'api_state', pictures.pk).json()['preview'] == {
        'status': '', 'error': '', 'url': None}


def test_a_sample_that_fails_says_why(page, project):
    tasks.preview_slideshow_task(project.pk, project.slides()[0].pk)
    preview = page.send('get', 'api_state', project.pk).json()['preview']
    assert preview['status'] == 'failed' and '1.jpg' in preview['error']


def test_removed_slides_are_deleted_after_a_day(page, project, tmp_path, django_capture_on_commit_callbacks):
    name = f'tools/slideshow/{project.pk}/media/a.jpg'
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(b'x')
    slide = SlideshowMedia.objects.create(project=project, file=name, order=9)
    page.ok('api_remove', project.pk, ids=[slide.pk])

    with django_capture_on_commit_callbacks(execute=True):
        assert tasks.cleanup_slideshow_leftovers_task()['slides'] == 0
    SlideshowMedia.objects.filter(pk=slide.pk).update(removed_at=timezone.now() - timedelta(hours=25))
    with django_capture_on_commit_callbacks(execute=True):
        assert tasks.cleanup_slideshow_leftovers_task()['slides'] == 1
    assert not (tmp_path / name).exists()
    assert project.media_files.count() == 3


def test_migration_forgets_durations_that_never_had_an_effect(project):
    project.media_files.update(duration_override=7)
    migration = importlib.import_module('tools.migrations.0024_slideshow_editor')
    from django.apps import apps
    migration.forget_old_durations(apps, SimpleNamespace())
    assert not project.media_files.exclude(duration_override=None).exists()
