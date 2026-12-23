"""Library folders, shared slideshows, the mark "Keep" and unused files."""

from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from ok_tools.testing import create_user
from pathlib import Path
from tools import tasks
from tools.models import LibraryFolder
from tools.models import SlideshowAudio
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.models import ToolsConfig
from unittest import mock
import json
import pytest


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def author(db, user_dict):
    return create_user(user_dict, is_staff=True)


@pytest.fixture
def colleague(db, user_dict):
    return create_user({**user_dict, 'email': 'colleague@example.com'}, is_staff=True)


@pytest.fixture
def project(author):
    return SlideshowProject.objects.create(name='Fest', created_by=author)


@pytest.fixture
def api(client, colleague):
    """All requests come from a colleague, not from the author."""
    client.force_login(colleague)
    return client


def _file(root, name):
    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x')
    return path


def _library(name='a.jpg', **values):
    return SlideshowMedia.objects.create(
        file=f'tools/library/media/{name}', is_library=True, **values)


def _send(client, method, view, *args, **data):
    return getattr(client, method)(
        reverse(f'tools:{view}', args=args), json.dumps(data), content_type='application/json')


def test_folders_are_created_renamed_and_deleted_when_empty(api):
    response = _send(api, 'post', 'api_library_folders', 'media', name='  Stadtfest ')
    folder = LibraryFolder.objects.get()
    assert response.json()['folder'] == {'id': folder.pk, 'name': 'Stadtfest'}

    # The same name once per list, whatever the case; music has its own folders.
    assert _send(api, 'post', 'api_library_folders', 'media', name='stadtfest').status_code == 400
    assert _send(api, 'post', 'api_library_folders', 'media', name=' ').status_code == 400
    assert _send(api, 'post', 'api_library_folders', 'audio', name='Stadtfest').status_code == 200
    assert _send(api, 'post', 'api_library_folders', 'other', name='x').status_code == 404

    assert _send(api, 'put', 'api_library_folder', 'media', folder.pk, name='STADTFEST').status_code == 200
    folder.refresh_from_db()
    assert folder.name == 'STADTFEST'

    media = _library(folder=folder)
    response = _send(api, 'delete', 'api_library_folder', 'media', folder.pk)
    assert response.status_code == 400 and 'empty' in response.json()['error']
    media.delete()
    assert _send(api, 'delete', 'api_library_folder', 'media', folder.pk).status_code == 200
    assert not LibraryFolder.objects.filter(kind='media').exists()


def test_files_are_listed_with_their_folder_and_moved(api, project):
    folder = LibraryFolder.objects.create(kind='media', name='Stadtfest')
    music = LibraryFolder.objects.create(kind='audio', name='Ruhig')
    first, second = _library('a.jpg'), _library('b.jpg')
    slide = SlideshowMedia.objects.create(project=project, file='tools/library/media/a.jpg')
    url = reverse('tools:api_library_media')
    assert {item['folder'] for item in api.get(url).json()['results']} == {None}

    response = _send(api, 'post', 'api_library_move', 'media', ids=[first.pk, slide.pk], folder=folder.pk)
    assert response.json()['count'] == 1  # slides of a project are not library files
    data = api.get(url).json()
    assert data['folders'] == [{'id': folder.pk, 'name': 'Stadtfest'}]
    assert {item['id']: item['folder'] for item in data['results']} == {first.pk: folder.pk, second.pk: None}

    for wrong in (music.pk, 0, 'x'):
        assert _send(api, 'post', 'api_library_move', 'media', ids=[first.pk], folder=wrong).status_code == 400
    for ids in ([], None, ['x'], [True], [{}]):
        assert _send(api, 'post', 'api_library_move', 'media', ids=ids, folder=None).status_code == 400
    assert _send(api, 'post', 'api_library_move', 'media', ids=[first.pk], folder=None).status_code == 200
    first.refresh_from_db()
    assert first.folder is None


def test_uploads_go_into_the_open_folder(api):
    folder = LibraryFolder.objects.create(kind='media', name='Stadtfest')
    music = LibraryFolder.objects.create(kind='audio', name='Ruhig')

    url = reverse('tools:api_upload_library_media')
    assert api.post(url, {'files': SimpleUploadedFile('a.jpg', b'x'), 'folder': folder.pk}).status_code == 200
    assert SlideshowMedia.objects.get().folder == folder
    assert api.post(url, {'files': SimpleUploadedFile('b.jpg', b'x'), 'folder': ''}).status_code == 200
    assert api.post(url, {'files': SimpleUploadedFile('c.jpg', b'x'), 'folder': music.pk}).status_code == 400
    assert SlideshowMedia.objects.filter(folder=None).count() == 1

    url = reverse('tools:api_upload_library_audio')
    with mock.patch('tools.library_api.VideoGenerator.get_audio_duration', return_value=61.5):
        response = api.post(url, {'files': SimpleUploadedFile('a.mp3', b'x'), 'folder': music.pk})
    assert response.status_code == 200
    audio = SlideshowAudio.objects.get()
    assert (audio.name, audio.folder, audio.duration, audio.is_library) == ('a', music, 61.5, True)
    # A file ffprobe cannot read is stored without its length.
    assert api.post(url, {'files': SimpleUploadedFile('b.mp3', b'x')}).status_code == 200
    response = api.post(url, {'files': SimpleUploadedFile('b.txt', b'x')})
    assert response.status_code == 400 and 'b.txt' in response.json()['error']
    assert api.post(url).status_code == 400


def test_fifty_pictures_are_added_in_the_order_shown(api, project):
    SlideshowMedia.objects.create(project=project, file='tools/x.jpg', order=7)
    ids = [_library(f'{n}.jpg').pk for n in range(50)][::-1]

    response = _send(api, 'post', 'api_add_library_media', project.pk, media_ids=ids)

    assert len(response.json()['added']) == 50
    names = [media.name for media in project.media_files.order_by('order')]
    assert names == ['x'] + [str(n) for n in range(49, -1, -1)]


def test_a_colleague_edits_a_slideshow_but_cannot_delete_it(api, client, author, project):
    for view in ('slideshow_detail', 'slideshow_edit'):
        assert api.get(reverse(f'tools:{view}', args=[project.pk])).status_code == 200
    assert _send(api, 'put', 'api_update_settings', project.pk, name='Neu').status_code == 200
    response = _send(api, 'delete', 'api_delete', project.pk)
    assert response.status_code == 403
    project.refresh_from_db()
    assert project.name == 'Neu'

    client.force_login(author)
    assert _send(client, 'delete', 'api_delete', project.pk).status_code == 200
    assert not SlideshowProject.objects.exists()


def test_an_administrator_deletes_any_slideshow(client, colleague, project):
    colleague.is_superuser = True
    colleague.save()
    client.force_login(colleague)
    assert _send(client, 'delete', 'api_delete', project.pk).status_code == 200


def test_the_list_shows_all_slideshows_with_their_author(api, colleague, project):
    own = SlideshowProject.objects.create(name='Eigenes', created_by=colleague)
    url = reverse('tools:slideshow_list')

    page = api.get(url)
    assert set(page.context['projects']) == {project, own}
    html = page.content.decode()
    assert project.author_name in html
    assert f'deleteProject({own.pk},' in html
    assert f'deleteProject({project.pk},' not in html
    assert list(api.get(url, {'owner': 'mine'}).context['projects']) == [own]

    for number in range(20):
        SlideshowProject.objects.create(name=str(number), created_by=colleague)
    assert 'owner=mine&amp;page=2' in api.get(url, {'owner': 'mine'}).content.decode()


def test_portal_users_stay_out(client, user_dict, project):
    client.force_login(create_user({**user_dict, 'email': 'portal@example.com'}))
    assert client.get(reverse('tools:slideshow_list')).status_code == 403
    assert client.get(reverse('tools:slideshow_edit', args=[project.pk])).status_code == 403
    assert _send(client, 'post', 'api_library_folders', 'media', name='x').status_code == 403
    assert _send(client, 'post', 'api_library_bulk_delete', 'media', ids=[1]).status_code == 403
    assert client.post(reverse('tools:api_upload_library_audio')).status_code == 403


def test_a_kept_slideshow_survives_the_cleanup(api, project):
    other = SlideshowProject.objects.create(name='Alt', created_by=project.created_by)
    SlideshowProject.objects.update(status='processing')
    # Possible while the video is made; nothing else is.
    assert _send(api, 'put', 'api_update_settings', project.pk, keep=True).status_code == 200
    assert _send(api, 'put', 'api_update_settings', project.pk, keep=False, name='x').status_code == 400
    SlideshowProject.objects.update(updated_at=timezone.now() - timedelta(days=40))

    result = tasks.cleanup_old_projects_task(older_than_days=30)

    assert result['projects_deleted'] == 1
    assert list(SlideshowProject.objects.all()) == [project]
    assert not SlideshowProject.objects.filter(pk=other.pk).exists()


def test_a_copy_has_all_settings_but_not_the_mark(api, colleague, project):
    changed = dict(
        slide_duration=7.5, fps=30, width=1280, height=720, use_transitions=False,
        transition_type='radial', transition_duration=0.7, video_bitrate='9M', audio_bitrate='128k',
        video_codec='libx264', duration_mode='images', audio_trim_mode='trim')
    SlideshowProject.objects.update(
        **changed, name='N' * 255, keep=True, status='completed', output_file='tools/slideshow/1/output/a.mp4')
    SlideshowMedia.objects.create(project=project, file='tools/a.jpg', order=3, duration_override=4)
    SlideshowAudio.objects.create(project=project, file='tools/a.mp3', name='a', duration=9)

    copy = SlideshowProject.objects.get(
        pk=_send(api, 'post', 'api_copy', project.pk).json()['project_id'])

    assert {name: getattr(copy, name) for name in changed} == changed
    assert (copy.created_by, copy.keep, copy.status, bool(copy.output_file)) == (colleague, False, 'draft', False)
    slide, music = copy.media_files.get(), copy.audio_files.get()
    assert (slide.file.name, slide.order, slide.duration_override) == ('tools/a.jpg', 3, 4)
    assert (music.file.name, music.name, music.duration) == ('tools/a.mp3', 'a', 9)


def test_a_file_goes_with_its_last_use(
        api, project, media_root, django_capture_on_commit_callbacks):
    path = _file(media_root, 'tools/library/media/a.jpg')
    entry = _library()
    _send(api, 'post', 'api_add_library_media', project.pk, media_ids=[entry.pk])
    copy = project.copy_for(project.created_by)

    with django_capture_on_commit_callbacks(execute=True):
        assert _send(api, 'post', 'api_library_bulk_delete', 'media', ids=[entry.pk]).status_code == 200
    assert path.exists() and project.media_files.count() == 1
    with django_capture_on_commit_callbacks(execute=True):
        _send(api, 'delete', 'api_delete_media', project.pk, project.media_files.get().pk)
    assert path.exists()
    with django_capture_on_commit_callbacks(execute=True):
        copy.delete()
    assert not path.exists()


def test_replaced_music_and_the_video_of_a_deleted_slideshow_go(
        api, project, media_root, django_capture_on_commit_callbacks):
    old = _file(media_root, f'tools/slideshow/{project.pk}/audio/a.mp3')
    video = _file(media_root, f'tools/slideshow/{project.pk}/output/v.mp4')
    SlideshowAudio.objects.create(project=project, file=f'tools/slideshow/{project.pk}/audio/a.mp3', name='a')
    SlideshowProject.objects.update(output_file=f'tools/slideshow/{project.pk}/output/v.mp4')

    with django_capture_on_commit_callbacks(execute=True):
        api.post(reverse('tools:api_upload_audio', args=[project.pk]), {'file': SimpleUploadedFile('b.mp3', b'x')})
    assert not old.exists()
    assert Path(project.audio_files.get().file.path).exists()
    project.refresh_from_db()
    with django_capture_on_commit_callbacks(execute=True):
        project.delete()
    assert not video.exists()


def test_files_outside_the_slideshow_folders_are_never_deleted(
        project, media_root, tmp_path_factory, django_capture_on_commit_callbacks):
    share = tmp_path_factory.mktemp('share')
    config = ToolsConfig.get_config()
    config.storage_path = str(share)
    config.save()
    foreign = [_file(share, 'sendung.mp4'), _file(share, 'tools/reel.mp4')]
    own = _file(share, 'tools/slideshow/1/media/a.jpg')
    names = ('sendung.mp4', 'tools/reel.mp4', 'tools/slideshow/../../sendung.mp4', 'tools/slideshow/1/media/a.jpg')
    for name in names:
        SlideshowMedia.objects.create(project=project, file=name)

    with django_capture_on_commit_callbacks(execute=True):
        project.delete()

    assert all(path.exists() for path in foreign)
    assert not own.exists()


def test_a_missing_share_does_not_break_deleting(project, django_capture_on_commit_callbacks):
    SlideshowMedia.objects.create(project=project, file='tools/slideshow/1/media/a.jpg')
    with mock.patch('tools.signals.resolve_tools_file_path', side_effect=OSError('share')):
        with django_capture_on_commit_callbacks(execute=True):
            project.delete()
    assert not SlideshowProject.objects.exists()
