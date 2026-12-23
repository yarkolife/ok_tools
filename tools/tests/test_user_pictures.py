"""Pictures of users: from Nextcloud into the slideshow library."""

from PIL import Image
from django.core.management import CommandError
from django.core.management import call_command
from django.urls import reverse
from licenses.models import License
from licenses.models import LicensesConfig
from licenses.models import NextcloudVideoFile
from licenses.services.nextcloud_service import NextcloudService
from licenses.tasks import download_nextcloud_video_file_to_storage as download
from pathlib import Path
from tools.models import LibraryFolder
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.models import UserPicture
from tools.services import user_pictures
from unittest import mock
import json
import pytest


@pytest.fixture(autouse=True)
def nextcloud(db, settings, tmp_path):
    """Nextcloud is on; a "download" writes ``nextcloud['picture']``."""
    settings.NEXTCLOUD_ENABLED = True
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    config = LicensesConfig.get_config()
    config.download_storage_path = str(tmp_path / 'downloads')
    config.save()
    remote = {'picture': Image.new('RGB', (60, 40), 'red'), 'options': []}

    def fetch(self, file_id, path, resume=False):
        remote['options'].append(resume)
        if remote['picture'] is None:
            Path(path).write_bytes(b'no picture')
        else:
            remote['picture'].save(path)
        return True

    with mock.patch.object(NextcloudService, '__init__', lambda self: None), \
            mock.patch.object(NextcloudService, 'download_file', fetch):
        yield remote


def upload(license, filename='Tafel.jpg', **values):
    """Record an upload; without on_commit nothing is downloaded yet."""
    return NextcloudVideoFile.objects.create(
        license=license, nextcloud_file_id=f'Videos/{filename}', filename=filename, **values)


@pytest.fixture
def staff(client, license, user_dict):
    from ok_tools.testing import create_user
    user = create_user({**user_dict, 'email': 'staff@example.com'}, is_staff=True)
    client.force_login(user)
    return user


def library(client):
    return client.get(reverse('tools:api_library_media')).json()


def test_an_uploaded_picture_appears_by_itself(client, staff, license, django_capture_on_commit_callbacks):
    def run(pk):
        download(pk)

    with mock.patch.object(download, 'delay', side_effect=run):
        with django_capture_on_commit_callbacks(execute=True):
            upload(license)

    data = library(client)
    folder = data['folders'][0]
    assert folder['fixed'] and [one['folder'] for one in data['results']] == [folder['id']]
    assert data['results'][0]['license'] == {
        'number': license.number, 'title': str(license), 'state': 'unconfirmed',
        'author': f'{license.profile.first_name} {license.profile.last_name}'}
    assert client.get(data['results'][0]['url']).status_code == 200


def test_the_state_follows_the_license(client, staff, license):
    download(upload(license).pk)
    number, title = license.number, str(license)

    License.objects.filter(pk=license.pk).update(confirmed=True)
    assert library(client)['results'][0]['license']['state'] == 'confirmed'

    License.objects.get(pk=license.pk).delete()
    info = library(client)['results'][0]['license']
    assert info == {'number': number, 'title': title, 'author': '', 'state': 'deleted'}


def test_downloading_again_adds_no_second_copy(license):
    video = upload(license)
    download(video.pk)
    download(video.pk, force=True)
    assert SlideshowMedia.objects.filter(is_library=True).count() == 1

    # Deleted by the staff: it returns only when somebody asks for the download.
    SlideshowMedia.objects.all().delete()
    video.refresh_from_db()
    assert user_pictures.add(video, video.local_path) is None
    download(video.pk, force=True)
    assert SlideshowMedia.objects.filter(is_library=True).count() == 1


def test_the_copy_is_independent_of_nextcloud_and_of_the_download(license):
    video = upload(license)
    path = download(video.pk)
    media = SlideshowMedia.objects.get()

    Path(path).unlink()
    video.delete()

    assert Path(media.file.path).is_file() and UserPicture.objects.get().media == media


def test_webp_becomes_a_jpg(license, nextcloud):
    nextcloud['picture'] = Image.new('RGBA', (60, 40), (0, 0, 0, 0))
    download(upload(license, 'Tafel.webp').pk)

    media = SlideshowMedia.objects.get()
    with Image.open(media.file.path) as image:
        assert image.format == 'JPEG' and media.file.name.endswith('.jpg') and media.media_type == 'image'
        assert min(image.getpixel((5, 5))) > 250


def test_videos_and_broken_files_are_left_out_but_downloaded(license, nextcloud):
    nextcloud['picture'] = None
    for name in ('film.mp4', 'kaputt.jpg'):
        video = upload(license, name)
        assert Path(download(video.pk)).is_file()
        video.refresh_from_db()
        assert video.downloaded_at
    assert not SlideshowMedia.objects.exists() and not UserPicture.objects.exists()


def test_a_new_photo_is_not_appended_to_an_old_one_of_the_same_name(license, nextcloud):
    video = upload(license)
    download(video.pk)
    download(video.pk, force=True)
    nextcloud['picture'] = None
    download(upload(license, 'film.mp4').pk)

    assert nextcloud['options'] == [False, True, True]


def test_the_folder_cannot_be_changed(client, staff, license, tmp_path):
    download(upload(license).pk)
    own = SlideshowMedia.objects.create(file='tools/library/media/a.jpg', is_library=True)
    picture = SlideshowMedia.objects.exclude(pk=own.pk).get()
    folder = LibraryFolder.for_users()
    other = LibraryFolder.objects.create(kind='media', name='Stadtfest')

    def send(method, view, *args, **values):
        return getattr(client, method)(
            reverse(f'tools:{view}', args=args), json.dumps(values), content_type='application/json').status_code

    assert send('put', 'api_library_folder', 'media', folder.pk, name='X') == 400
    assert send('delete', 'api_library_folder', 'media', folder.pk) == 400
    assert send('post', 'api_library_folders', 'media', name='von nutzern') == 400
    assert send('post', 'api_library_move', 'media', ids=[own.pk], folder=folder.pk) == 400
    # Pictures of users may be sorted elsewhere and come back.
    assert send('post', 'api_library_move', 'media', ids=[picture.pk], folder=other.pk) == 200
    assert send('post', 'api_library_move', 'media', ids=[picture.pk], folder=folder.pk) == 200
    with (tmp_path / 'b.png').open('w+b') as file:
        Image.new('RGB', (4, 4)).save(file, 'PNG')
        file.seek(0)
        assert client.post(
            reverse('tools:api_upload_library_media'), {'files': file, 'folder': folder.pk}).status_code == 400


def test_a_folder_of_that_name_is_used(license):
    folder = LibraryFolder.objects.create(kind='media', name='von Nutzern')
    LibraryFolder.objects.create(kind='audio', name='Von Nutzern')

    assert LibraryFolder.for_users() == folder and LibraryFolder.for_users().is_for_users
    assert LibraryFolder.objects.count() == 2


def test_without_nextcloud_there_is_no_folder(client, staff, settings):
    settings.NEXTCLOUD_ENABLED = False

    assert library(client)['folders'] == [] and not LibraryFolder.objects.exists()
    with pytest.raises(CommandError):
        call_command('import_user_pictures')


def test_unconfirmed_pictures_need_an_answer(client, staff, license):
    download(upload(license).pk)
    picture = SlideshowMedia.objects.get()
    project = SlideshowProject.objects.create(name='Fest', created_by=staff)
    project.claim(staff, 'first')
    title = SlideshowMedia.objects.create(project=project, media_type='title')

    def send(view, *args, **values):
        return client.post(reverse(f'tools:{view}', args=args), json.dumps(values),
                           content_type='application/json', headers={'X-Slideshow-Editor': 'first'})

    refused = send('api_add_library_media', project.pk, media_ids=[picture.pk])
    assert (refused.status_code, refused.json()['code']) == (409, 'license')
    assert str(license.number) in refused.json()['error']
    assert send('api_title_picture', project.pk, title.pk, media_id=picture.pk).status_code == 409
    assert project.media_files.count() == 1

    assert send('api_add_library_media', project.pk, media_ids=[picture.pk], accept=True).status_code == 200
    License.objects.update(confirmed=True)
    assert send('api_add_library_media', project.pk, media_ids=[picture.pk]).status_code == 200
    assert send('api_title_picture', project.pk, title.pk, media_id=picture.pk).status_code == 200


def test_earlier_downloads_are_added_with_one_command(license, tmp_path, capsys):
    here, broken = tmp_path / 'alt.png', tmp_path / 'kaputt.png'
    Image.new('RGB', (4, 4)).save(here)
    broken.write_bytes(b'')
    upload(license, 'alt.png', local_path=str(here), is_deleted=True)
    upload(license, 'weg.png', local_path=str(tmp_path / 'weg.png'))
    upload(license, 'ohne.png')
    upload(license, 'kaputt.png', local_path=str(broken))
    upload(license, 'film.mp4', local_path=str(here))

    call_command('import_user_pictures')
    assert 'Added: 1, already known: 0, no file on the server: 2, not readable: 1' in capsys.readouterr().out
    call_command('import_user_pictures')
    assert 'Added: 0, already known: 1' in capsys.readouterr().out
    assert SlideshowMedia.objects.filter(is_library=True).count() == 1
