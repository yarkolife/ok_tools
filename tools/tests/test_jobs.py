"""The page with all background jobs: states, buttons, lost work."""

from datetime import timedelta
from django.apps import apps as installed
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from licenses.models import License
from licenses.models import default_category
from ok_tools import jobs as marks
from pathlib import Path
from tools.models import AudioNormalizeJob
from tools.models import Reel
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.services import jobs
from types import SimpleNamespace
from unittest import mock
import pytest


pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not installed.is_installed('media_files'), reason='needs media_files'),
]
DELAYS = ('media_files.tasks.render_video_task', 'media_files.tasks.repeat_copy',
          'media_files.tasks.transcode_hevc_to_h264', 'tools.tasks.generate_slideshow_task',
          'tools.tasks.normalize_audio_task', 'tools.tasks.render_reel_task')


@pytest.fixture(autouse=True)
def sent(settings):
    """Nothing reaches a queue; every task gets an id."""
    settings.TOOLS_ENABLED = settings.MEDIA_FILES_ENABLED = True
    # The suspects are kept in the cache; other tests must not share it.
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'jobs'}}
    cache.clear()
    calls = {}
    patches = []
    for name in DELAYS:
        short = name.rsplit('.', 1)[1]
        patch = mock.patch(f'{name}.delay', side_effect=lambda *a, _n=short, **k: SimpleNamespace(id=f'task-{_n}'))
        calls[short] = patch.start()
        patches.append(patch)
    yield calls
    for patch in patches:
        patch.stop()


def _person(name):
    return get_user_model().objects.create_user(
        email=f'{name}@example.org', password='pw', is_staff=True, first_name=name.title(), last_name='Mustermann')


@pytest.fixture
def staff(client):
    """Somebody who may work here, logged in."""
    found = _person('max')
    client.force_login(found)
    return found


@pytest.fixture
def places(tmp_path):
    """Three storages."""
    from media_files.models import StorageLocation

    found = {}
    for kind in ('CUSTOM', 'ARCHIVE', 'PLAYOUT'):
        (tmp_path / kind).mkdir()
        found[kind] = StorageLocation.objects.create(
            name=kind.title(), storage_type=kind, path=str(tmp_path / kind), is_active=True)
    return found


@pytest.fixture
def film(places):
    """A video of a broadcast."""
    from media_files.models import VideoFile

    Path(places['CUSTOM'].path, '4711_film.mp4').write_bytes(b'film')
    return VideoFile.objects.create(
        number=4711, filename='4711_film.mp4', file_path='4711_film.mp4', storage_location=places['CUSTOM'],
        is_available=True, file_size=4)


@pytest.fixture
def broadcast(user):
    """The broadcast of the video."""
    return License.objects.create(
        profile=user.profile, category=default_category(), number=4711, title='Chor im Dom', description='Konzert',
        duration=timedelta(minutes=30), repetitions_allowed=True, media_authority_exchange_allowed=True,
        youth_protection_necessary=False, store_in_ok_media_library=True)


def _encode(film, user, **details):
    from media_files.convert import queue_plain_encode
    return queue_plain_encode(film, user, '1080p25_9000k', **details).operations.get()


def _failed_copy(film, places, **values):
    from media_files.models import FileOperation
    return FileOperation.objects.create(**{
        'video_file': film, 'operation_type': 'COPY', 'status': 'FAILED', 'error_message': 'Error: no space left',
        'source_location': places['CUSTOM'], 'destination_location': places['PLAYOUT'],
        'details': {'folder': '2026_KW_52'}, **values})


def _part(viewer, part, **chosen):
    return {job.key: job for job in jobs.find(part, viewer, **chosen)}


def _press(client, action, key):
    return client.post(reverse(f'tools:api_job_{action}', args=[key]))


# ----- waiting, running, finished ----------------------------------------------

def test_waiting_and_running_are_told_apart(film, staff, broadcast):
    first, second = _encode(film, staff), _encode(film, staff, titles={'design': {}, 'texts': {}})
    assert second.job_task_id == 'task-render_video_task'
    assert type(first).job_claim(first.pk) is False  # another task has the id
    with mock.patch('ok_tools.jobs.current_task_id', return_value='task-render_video_task'):
        assert type(first).job_claim(first.pk)

    rows = list(_part(staff, jobs.OPEN).values())
    assert [(row.kind, row.state, row.can_cancel) for row in rows] == [
        ('convert', 'running', False), ('titles', 'waiting', True)]
    assert rows[0].title == 'Chor im Dom' and rows[0].by == 'max@example.org'


def test_every_way_to_end_is_noted(film, places):
    from media_files.models import FileOperation

    copy = FileOperation.objects.create(video_file=film, operation_type='COPY')
    assert copy.job_started_at and not copy.job_finished_at
    copy.status = 'SUCCESS'
    copy.save(update_fields=['status'])
    copy.refresh_from_db()
    assert copy.job_finished_at


def test_a_later_success_settles_the_failure(film, places):
    from media_files.models import FileOperation

    same, other = _failed_copy(film, places), _failed_copy(film, places, details={'folder': '2026_KW_51'})
    FileOperation.objects.create(
        video_file=film, operation_type='COPY', status='SUCCESS', destination_location=places['PLAYOUT'],
        details={'folder': '2026_KW_52'})
    same.refresh_from_db()
    other.refresh_from_db()
    assert same.job_seen_at and not other.job_seen_at


def test_a_failed_transcode_leaves_a_trace(film, staff):
    from media_files.models import FileOperation
    from media_files.models import VideoFile
    from media_files.tasks import transcode_hevc_to_h264

    VideoFile.objects.filter(pk=film.pk).update(video_codec='hevc')
    answer = mock.Mock(returncode=1, stderr='broken')
    with mock.patch('subprocess.run', return_value=answer):
        assert transcode_hevc_to_h264(film.pk)['success'] is False
    failed = FileOperation.objects.get(status='FAILED')
    assert failed.video_file == film and failed.job_kind == 'hevc'
    assert VideoFile.objects.count() == 1
    Path(film.full_path).unlink()
    transcode_hevc_to_h264(film.pk)
    assert FileOperation.objects.filter(status='FAILED').count() == 2


# ----- cancel ------------------------------------------------------------------

def test_cancel_a_waiting_video(film, staff, client):
    from media_files.models import VideoFile
    from media_files.tasks import render_video_task

    waiting = _encode(film, staff)
    assert _press(client, 'cancel', f'op-{waiting.pk}').status_code == 200
    waiting.refresh_from_db()
    assert waiting.status == 'CANCELLED' and waiting.video_file == film
    assert VideoFile.objects.count() == 1
    with mock.patch('media_files.rendering.ffmpeg.render_pieces') as work:
        render_video_task(waiting.pk)
    assert not work.called
    row = _part(staff, jobs.READY)[f'op-{waiting.pk}']
    assert row.state == 'cancelled' and row.seen_by == 'max@example.org'
    assert not _part(staff, jobs.ATTENTION)


def test_a_running_job_and_a_copy_are_not_cancelled(film, places, staff, client):
    from media_files.models import FileOperation

    running = _encode(film, staff)
    FileOperation.objects.filter(pk=running.pk).update(job_started_at=timezone.now())
    copy = FileOperation.objects.create(video_file=film, operation_type='COPY', job_queued_at=timezone.now())
    for one in (running, copy):
        answer = _press(client, 'cancel', f'op-{one.pk}')
        assert answer.status_code == 409 and answer.json()['error']
        one.refresh_from_db()
        assert one.status == 'IN_PROGRESS'


def test_cancel_a_slideshow_and_a_sound_job(staff, client):
    from tools.tasks import generate_slideshow_task
    from tools.tasks import normalize_audio_task

    project = SlideshowProject.objects.create(name='Stadtfest', created_by=staff, output_file='alt.mp4')
    jobs.mark_slideshow(project, staff)
    jobs.send_slideshow(project, 'completed')
    sound = AudioNormalizeJob.objects.create(created_by=staff, input_file='ton.mp3')
    assert jobs.start_sound(sound, staff) and jobs.start_sound(sound, staff) is None
    assert _press(client, 'cancel', f'slideshow-{project.pk}').status_code == 200
    assert _press(client, 'cancel', f'sound-{sound.pk}').status_code == 200
    project.refresh_from_db()
    sound.refresh_from_db()
    assert (project.status, sound.status) == ('completed', 'pending')
    assert generate_slideshow_task(project.pk)['status'] == 'gone'
    assert normalize_audio_task(sound.pk)['status'] == 'gone'


# ----- repeat ------------------------------------------------------------------

def test_repeat_titles_with_the_same_texts(film, staff, client, sent):
    from media_files.models import FileOperation

    titles = {'design': {'x': 1}, 'texts': {'title': 'Chor'}}
    failed = _encode(film, staff, titles=titles, source='tools_video_render', license_number=4711)
    FileOperation.objects.filter(pk=failed.pk).update(status='FAILED', error_message='x')
    other = _person('erika')
    client.force_login(other)

    assert _press(client, 'repeat', f'op-{failed.pk}').status_code == 200
    again = FileOperation.objects.exclude(pk=failed.pk).get()
    assert again.details['titles'] == titles and again.details['repeat_of'] == failed.pk
    assert again.details['license_number'] == 4711 and again.performed_by == other
    assert again.video_file.filename == '4711_film_v2.mp4'
    # The second click finds nothing to do.
    assert _press(client, 'repeat', f'op-{failed.pk}').status_code == 409
    assert FileOperation.objects.count() == 2


def test_repeat_a_copy_into_its_folder(film, places, staff, client):
    from media_files.models import FileOperation
    from media_files.tasks import repeat_copy

    failed = _failed_copy(film, places)
    assert _press(client, 'repeat', f'op-{failed.pk}').status_code == 200
    again = FileOperation.objects.get(status='IN_PROGRESS')
    assert _part(staff, jobs.OPEN)[f'op-{again.pk}'].state == 'waiting'
    FileOperation.objects.update(job_task_id='')
    repeat_copy(again.pk)
    again.refresh_from_db()
    assert again.status == 'SUCCESS' and again.job_finished_at
    assert Path(places['PLAYOUT'].path, '2026_KW_52', '4711_film.mp4').read_bytes() == b'film'
    assert Path(film.full_path).exists()


def test_a_repeated_copy_never_overwrites(film, places, staff, client):
    from media_files.models import FileOperation
    from media_files.models import VideoFile
    from media_files.tasks import repeat_copy

    failed = _failed_copy(film, places)
    VideoFile.objects.create(
        number=4711, filename='4711_film.mp4', file_path='2026_KW_52/4711_film.mp4',
        storage_location=places['PLAYOUT'], is_available=True, file_size=99)
    _press(client, 'repeat', f'op-{failed.pk}')
    again = FileOperation.objects.get(status='IN_PROGRESS')
    FileOperation.objects.update(job_task_id='')
    repeat_copy(again.pk)
    again.refresh_from_db()
    assert again.status == 'FAILED' and again.error_message
    assert f'op-{again.pk}' in _part(staff, jobs.ATTENTION)


def test_what_cannot_be_repeated_says_why(film, places, staff, client):
    old = _failed_copy(film, places, details=None)
    move = _failed_copy(film, places, operation_type='MOVE')
    gone = _failed_copy(film, places)
    Path(film.full_path).unlink()
    rows = _part(staff, jobs.ATTENTION)
    assert rows[f'op-{old.pk}'].why_not and rows[f'op-{move.pk}'].why_not
    for one in (old, move, gone):
        assert _press(client, 'repeat', f'op-{one.pk}').status_code == 409
        one.refresh_from_db()
        assert one.job_seen_at is None


def test_a_dead_queue_leaves_the_failure(film, places, staff, client, sent):
    from media_files.models import FileOperation

    failed = _failed_copy(film, places)
    sent['repeat_copy'].side_effect = OSError('broker')
    with pytest.raises(OSError):
        _press(client, 'repeat', f'op-{failed.pk}')
    failed.refresh_from_db()
    assert failed.job_seen_at is None and FileOperation.objects.count() == 1


def test_repeat_a_slideshow_and_a_sound_job(staff, client, sent, tmp_path):
    project = SlideshowProject.objects.create(name='Stadtfest', created_by=staff, status='failed')
    assert _press(client, 'repeat', f'slideshow-{project.pk}').status_code == 409  # nothing in it
    SlideshowMedia.objects.create(project=project, file='a.jpg', name='a')
    editor = _person('erika')
    project.claim(editor, 'page')
    assert 'erika' in _press(client, 'repeat', f'slideshow-{project.pk}').json()['error']
    project.release('page')
    assert _press(client, 'repeat', f'slideshow-{project.pk}').status_code == 200
    project.refresh_from_db()
    assert project.status == 'processing' and project.started_by == staff

    ton = tmp_path / 'ton.wav'
    sound = AudioNormalizeJob.objects.create(created_by=editor, status='failed', input_path_external=str(ton))
    assert _press(client, 'repeat', f'sound-{sound.pk}').status_code == 409
    ton.write_bytes(b'x')
    assert _press(client, 'repeat', f'sound-{sound.pk}').status_code == 200
    rows = _part(staff, jobs.OPEN)
    assert rows[f'sound-{sound.pk}'].by == 'max@example.org' and rows[f'sound-{sound.pk}'].url == ''


# ----- lost work ---------------------------------------------------------------

def _lose(film, staff, **values):
    from media_files.models import FileOperation

    lost = _encode(film, staff)
    long_ago = timezone.now() - timedelta(hours=2)
    FileOperation.objects.filter(pk=lost.pk).update(**{
        'job_task_id': 'dead', 'job_started_at': long_ago, 'performed_at': long_ago, **values})
    return lost


def test_interrupted_work_is_found_in_the_second_check(film, staff):
    lost = _lose(film, staff)
    with mock.patch('notifications.signals.emit_on_commit') as told:
        assert marks.close_lost({'other'}) == 0
        assert marks.close_lost({'other'}) == 1
    lost.refresh_from_db()
    assert lost.status == 'FAILED' and lost.job_end == 'interrupted' and not told.called
    assert _part(staff, jobs.ATTENTION)[f'op-{lost.pk}'].state == 'interrupted'


def test_long_work_and_silent_workers_change_nothing(film, staff):
    lost = _lose(film, staff)
    for _round in range(3):
        assert marks.close_lost({'dead'}) == 0  # a worker still holds it
        assert marks.close_lost(None) == 0
    lost.refresh_from_db()
    assert lost.status == 'IN_PROGRESS'


def test_a_long_queue_is_no_failure(film, staff):
    _lose(film, staff, job_started_at=None, job_queued_at=timezone.now() - timedelta(hours=3))
    with mock.patch.object(marks, '_waiting_tasks', return_value=4):
        assert marks.close_lost(set()) + marks.close_lost(set()) == 0
    with mock.patch.object(marks, '_waiting_tasks', return_value=None):
        assert marks.close_lost(set()) + marks.close_lost(set()) == 0
    with mock.patch.object(marks, '_waiting_tasks', return_value=0):
        assert marks.close_lost(set()) + marks.close_lost(set()) == 1


def test_copies_from_before_are_closed_without_a_fuss(film, places, staff):
    from media_files.models import FileOperation

    found = [_failed_copy(film, places, status='IN_PROGRESS', details=None) for _n in range(3)]
    for one, days in zip(found, (318, 21, 0)):
        FileOperation.objects.filter(pk=one.pk).update(
            performed_at=timezone.now() - timedelta(days=days), job_started_at=None)
    assert marks.close_lost(set()) == 2
    assert set(_part(staff, jobs.ATTENTION)) == {f'op-{found[1].pk}'}
    assert Path(film.full_path).exists()


def test_a_worker_that_was_only_slow_still_finishes(film, staff):
    lost = _lose(film, staff)
    at_work = type(lost).objects.get(pk=lost.pk)
    marks.close_lost(set())
    marks.close_lost(set())
    at_work.status = 'SUCCESS'
    at_work.save(update_fields=['status'])
    lost.refresh_from_db()
    assert lost.status == 'SUCCESS'
    assert jobs.DONE == _part(staff, jobs.READY)[f'op-{lost.pk}'].state


def test_lost_reel(broadcast, staff):
    reel = Reel.objects.create(
        license=broadcast, render_state='rendering', job_task_id='dead', render_by=staff,
        render_started_at=timezone.now(), job_started_at=timezone.now() - timedelta(hours=1))
    marks.close_lost(set())
    marks.close_lost(set())
    reel.refresh_from_db()
    assert reel.render_state == 'failed' and reel.render_error


# ----- the page ----------------------------------------------------------------

def test_page_filters_and_settled(film, places, staff, client, broadcast):
    from notifications.process_state import _media_operation_activity

    failed = _failed_copy(film, places, performed_by=_person('erika'))
    page = client.get(reverse('tools:jobs')).content.decode()
    assert f'id="op-{failed.pk}"' in page and 'Playout/2026_KW_52' in page and 'Chor im Dom' in page
    assert not _part(staff, jobs.ATTENTION, mine=True)
    assert _part(staff, jobs.ATTENTION, words='4711') and _part(staff, jobs.ATTENTION, words='chor')
    assert not _part(staff, jobs.ATTENTION, words='Fußball') and not _part(staff, jobs.ATTENTION, group='video')
    assert f'id="op-{failed.pk}"' in client.get(reverse('tools:jobs'), {'part': 1, 'kind': 'copy'}).content.decode()

    event = SimpleNamespace(pk=1, object_id=film.pk, dedup_key=f'media_files.operation_failed|{failed.pk}')
    assert _media_operation_activity([event]) == {1}
    assert _press(client, 'settle', f'op-{failed.pk}').status_code == 200
    assert _press(client, 'settle', f'op-{failed.pk}').status_code == 409
    assert not _part(staff, jobs.ATTENTION) and _media_operation_activity([event]) == set()
    assert _part(staff, jobs.READY)[f'op-{failed.pk}'].seen_by == 'max@example.org'


def test_many_rows_need_no_more_queries(film, places, staff, client):
    def count():
        with CaptureQueriesContext(connection) as found:
            assert client.get(reverse('tools:jobs')).status_code == 200
        return len(found)

    _failed_copy(film, places)
    _encode(film, staff)
    count()  # fills the caches
    few = count()
    for _n in range(20):
        _failed_copy(film, places)
        _encode(film, staff)
    assert count() == few


def test_pages_of_finished_jobs(film, places, staff, client):
    for _n in range(jobs.PER_PAGE + 3):
        _failed_copy(film, places, status='SUCCESS')
    first, second = (client.get(reverse('tools:jobs'), {'page': page, 'part': 1}).content.decode() for page in (1, 2))
    assert first.count('class="jobs-row"') == jobs.PER_PAGE and 'page=2' in first
    assert second.count('class="jobs-row"') == 3 and 'page=3' not in second


def test_old_addresses_and_strangers(staff, client, user):
    for name, kind in (('audio_normalize', 'sound'), ('video_render_jobs', 'video')):
        assert client.get(reverse(f'tools:{name}')).url == f"{reverse('tools:jobs')}?kind={kind}"
    for key in ('op-999999', 'op-x', 'nothing', 'user-1'):
        assert _press(client, 'settle', key).status_code == 409
    client.force_login(user)
    assert client.get(reverse('tools:jobs')).status_code in (302, 403)
    assert _press(client, 'settle', 'op-1').status_code == 403
