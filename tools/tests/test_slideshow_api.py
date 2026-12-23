"""Slideshow length, uploads, starting a render, cleanup and access."""

from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from notifications.signals import _tools_job_url
from ok_tools.testing import create_user
from pathlib import Path
from tools import tasks
from tools.models import AudioNormalizeJob
from tools.models import SlideshowAudio
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.models import ToolsConfig
from tools.services.video_generator import Source
from tools.services.video_generator import VideoGenerator
from types import SimpleNamespace
from unittest import mock
import json
import pytest
import shutil
import subprocess


def _generator(count=20, slide=5.0, trans=1.0, transitions=True, **values):
    generator = VideoGenerator.__new__(VideoGenerator)
    media = [SimpleNamespace(duration_override=None, media_type='image') for _ in range(count)]
    generator.project = SimpleNamespace(
        slides=lambda: media,
        audio_trim_mode=values.pop('audio_trim_mode', 'fade'))
    generator.config = SimpleNamespace(get_effective_output_path=lambda: '')
    defaults = dict(
        ffmpeg='ffmpeg', ffprobe='ffprobe', slide_sec=slide, trans_dur=trans,
        use_transitions=transitions, transition='fade', fps=25, width=1920, height=1080,
        video_bitrate='5M', audio_bitrate='256k', video_codec='libx264', gop=75)
    for name, value in {**defaults, **values}.items():
        setattr(generator, name, value)
    return generator


@pytest.mark.parametrize('count,slide,trans', [
    (20, 5.0, 1.0), (10, 20.0, 2.0), (7, 5.5, 1.1), (33, 3.5, 0.7), (4, 2.0, 5.0), (1, 5.0, 1.0)])
def test_length_by_images_shows_every_image_once(count, slide, trans):
    generator = _generator(count, slide, trans)

    timeline = generator.timeline(generator.slides(), 999, 'images')

    overlap = min(trans, slide / 2)
    assert [item.index for item in timeline.items] == list(range(count))
    assert timeline.seconds == pytest.approx(count * slide - (count - 1) * overlap)


def test_length_by_images_without_transitions():
    generator = _generator(4, 5.0, 1.0, transitions=False)
    assert generator.timeline(generator.slides(), 9, 'images').seconds == 20


@pytest.mark.parametrize('width,height,fps,level,kbit', [
    (1920, 1080, 25, '4.1', 5000), (1920, 1080, 30, '4.1', 5000), (1280, 720, 60, '4.1', 5000),
    (1920, 1080, 60, '4.2', 8000), (3840, 2160, 25, '5.1', 20000), (3840, 2160, 60, '5.2', 30000)])
def test_level_and_bitrate_fit_the_picture(width, height, fps, level, kbit):
    args = _generator(width=width, height=height, fps=fps).video_encoder_args('libx264')

    assert args[args.index('-level:v') + 1] == level
    assert args[args.index('-b:v') + 1] == f'{kbit}k'
    assert f'vbv-bufsize={2 * kbit}:vbv-maxrate={kbit}:' in args[args.index('-x264-params') + 1]


def test_own_bitrate_is_kept():
    assert _generator(width=3840, height=2160, video_bitrate='12M').video_bitrate_kbit() == 12000


def _seconds(path):
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)],
        capture_output=True, text=True, check=True)
    return float(json.loads(probe.stdout)['format']['duration'])


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
@pytest.mark.parametrize('music', [1.5, 12.0])
@pytest.mark.parametrize('mode', ['fade', 'trim'])
def test_music_is_made_as_long_as_the_images(tmp_path, music, mode):
    generator = _generator(3, 2.0, 0.5, width=320, height=180, audio_trim_mode=mode)
    images = []
    for number, colour in enumerate(['red', 'blue', 'green']):
        images.append(tmp_path / f'{number}.png')
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color=c={colour}:s=320x180',
                        '-frames:v', '1', str(images[-1])], check=True)
    audio = tmp_path / 'music.m4a'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'sine=d={music}',
                    '-c:a', 'aac', str(audio)], check=True)
    timeline = generator.timeline(generator.slides(), music, 'images')
    out = tmp_path / 'show.mp4'

    prepared = generator.prepare_audio(audio, timeline.seconds, music, tmp_path)
    generator._render([Source(image) for image in images], prepared, out, timeline, None)

    assert timeline.seconds == 5.0
    assert _seconds(out) == pytest.approx(5.0, abs=0.15)


@pytest.fixture
def staff(db, user_dict, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return create_user(user_dict, is_staff=True)


@pytest.fixture
def project(staff):
    project = SlideshowProject.objects.create(name='Fest', created_by=staff)
    SlideshowMedia.objects.create(project=project, file='a.jpg', order=1)
    SlideshowAudio.objects.create(project=project, file='a.mp3', name='a')
    return project


@pytest.fixture
def api(client, staff):
    client.force_login(staff)
    return client


def _put(client, project, **values):
    return client.put(reverse('tools:api_update_settings', args=[project.pk]),
                      json.dumps(values), content_type='application/json')


def test_render_is_claimed_before_it_is_queued(api, project):
    url = reverse('tools:api_generate', args=[project.pk])
    with mock.patch.object(tasks.generate_slideshow_task, 'delay') as delay:
        delay.return_value = SimpleNamespace(id='1')
        assert api.post(url).status_code == 200
        project.refresh_from_db()
        assert project.status == 'processing'
        assert api.post(url).status_code == 409
        assert delay.call_count == 1

        # The render got lost: the project is not locked forever.
        SlideshowProject.objects.update(updated_at=timezone.now() - timedelta(hours=13))
        assert api.post(url).status_code == 200


def test_render_that_cannot_be_queued_leaves_the_status(api, project):
    with mock.patch.object(tasks.generate_slideshow_task, 'delay', side_effect=OSError('broker')):
        with pytest.raises(OSError):
            api.post(reverse('tools:api_generate', args=[project.pk]))
    project.refresh_from_db()
    assert project.status == 'draft'


def test_settings_are_checked(api, project):
    assert _put(api, project, slide_duration=7.5, name='Neu').status_code == 200
    project.refresh_from_db()
    assert (project.slide_duration, project.name) == (7.5, 'Neu')

    for values in ({'slide_duration': None}, {'slide_duration': 0}, {'transition_type': 'x'}, {'name': ''}):
        response = _put(api, project, **values)
        assert response.status_code == 400, values
        assert response.json()['error']


def test_uploads_follow_the_tools_settings(api, project):
    config = ToolsConfig.get_config()
    config.allowed_image_formats = 'jpg, webp'
    config.max_upload_size = 1
    config.save()
    url = reverse('tools:api_upload_media', args=[project.pk])

    def upload(*files):
        return api.post(url, {'files': [SimpleUploadedFile(name, data) for name, data in files]})

    # png is not allowed here, webp cannot be rendered.
    for name, data in (('a.png', b'x'), ('a.webp', b'x'), ('big.jpg', b'x' * (1024 * 1024 + 1))):
        response = upload((name, data))
        assert response.status_code == 400
        assert name in response.json()['error']
    response = upload(('b.JPG', b'x'), ('a.heic', b'x'))
    assert response.status_code == 200
    assert len(response.json()['uploaded']) == 1
    assert 'a.heic' in response.json()['errors'][0]

    audio = reverse('tools:api_upload_audio', args=[project.pk])
    assert api.post(audio, {'file': SimpleUploadedFile('a.txt', b'x')}).status_code == 400
    # The refused file did not replace the music.
    assert project.audio_files.count() == 1


def test_cleanup_goes_by_the_last_change(api, project):
    old = timezone.now() - timedelta(days=40)
    SlideshowProject.objects.create(name='Alt', created_by=project.created_by)
    SlideshowProject.objects.update(created_at=old, updated_at=old)
    media = project.media_files.get()
    api.post(reverse('tools:api_update_order', args=[project.pk]),
             json.dumps({'order': [media.pk]}), content_type='application/json')

    tasks.cleanup_old_projects_task(older_than_days=30)

    assert list(SlideshowProject.objects.all()) == [project]


def test_list_announces_the_cleanup_only_when_it_runs(api, project):
    from django_celery_beat.models import CrontabSchedule
    from django_celery_beat.models import PeriodicTask

    url = reverse('tools:slideshow_list')
    PeriodicTask.objects.filter(task='tools.tasks.cleanup_old_projects_task').delete()
    assert 'deleted automatically' not in api.get(url).content.decode()
    PeriodicTask.objects.create(
        name='cleanup', task='tools.tasks.cleanup_old_projects_task',
        crontab=CrontabSchedule.objects.create(), kwargs='{"older_than_days": 45}')
    assert 'not changed for 45 days' in api.get(url).content.decode()


def test_portal_users_cannot_use_the_tools_api(client, db, user_dict):
    client.force_login(create_user(user_dict))
    assert client.post(reverse('tools:api_create'), {'name': 'x'}).status_code == 403
    assert client.get(reverse('tools:api_library_media')).status_code == 403


def test_audio_page_uses_the_configured_defaults(api):
    config = ToolsConfig.get_config()
    config.audio_normalize_default_preset = 'tv_mixed'
    config.audio_normalize_default_bitrate = '320k'
    config.save()

    page = api.get(reverse('tools:audio_normalize_new')).content.decode()

    assert '<option value="tv_mixed" selected>' in page
    assert '<option value="320k" selected>' in page


def test_creator_page_offers_only_allowed_files(api, project):
    page = api.get(reverse('tools:slideshow_edit', args=[project.pk])).content.decode()
    assert 'accept=".jpeg,.jpg,.png,' in page


def test_failed_job_links_to_its_page_in_the_tools(api, project):
    job = AudioNormalizeJob.objects.create(created_by=project.created_by)
    for instance in (project, job):
        url = _tools_job_url(instance)
        assert url.startswith('/tools/')
        assert api.get(url).status_code == 200


def test_render_reports_an_element_without_a_style(api):
    from media_files.models import StorageLocation
    from media_files.models import VideoFile

    storage = StorageLocation.objects.create(name='s', path='/tmp', storage_type='CUSTOM')
    video = VideoFile.objects.create(
        number=1, filename='1.mp4', file_path='1.mp4', storage_location=storage)
    with mock.patch.object(VideoFile, 'get_license', return_value=SimpleNamespace(number=1)):
        response = api.post(reverse('tools:api_video_render_submit'), {
            'video_id': video.pk, 'show_title': 'true',
            'show_broadcast_resp': 'true', 'style_broadcast': 'x'})
    assert response.status_code == 400
    assert 'styles' in response.json()['error']
