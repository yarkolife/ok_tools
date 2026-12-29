"""Scans, streams and file names in the admin of the videos."""

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.urls import reverse
from media_files.admin import VideoFileAdmin
from media_files.models import CoverOverlay
from media_files.models import StorageLocation
from media_files.models import VideoFile
from unittest.mock import patch
import pytest


@pytest.fixture
def staff(client, django_user_model):
    """Log in a staff member with exactly these rights."""
    def login(*codenames):
        user = django_user_model.objects.create_user(
            email=f'team{django_user_model.objects.count()}@example.com', password='x', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
        client.force_login(user)
        return client
    return login


@pytest.fixture
def video(db, tmp_path):
    (tmp_path / '1_a.mp4').write_bytes(b'0123456789')
    storage = StorageLocation.objects.create(
        name="NAS');alert(1);('", path=str(tmp_path), storage_type='CUSTOM', is_active=True)
    return VideoFile.objects.create(
        number=1, filename="1_a.mp4", file_path='1_a.mp4', storage_location=storage, is_available=True)


def test__media_files__scan_needs_post_and_rights(staff, video):
    url = reverse('admin:media_files_storagelocation_scan', args=[video.storage_location_id])
    with patch('media_files.tasks.run_scan_video_storage_task.delay') as scan:
        scan.return_value.id = 'abc'
        assert staff('view_storagelocation').post(url).status_code == 403
        client = staff('change_storagelocation')
        assert client.get(url + '?delete_missing=1').status_code == 405
        assert client.post(url, {'delete_missing': '1'}).status_code == 403
        assert not scan.called
        assert client.post(url, {'force': '1'}).json()['success'] is True
        scan.assert_called_once_with(storage_id=video.storage_location_id, force=True)
        client = staff('change_storagelocation', 'delete_videofile')
        assert client.post(url, {'delete_missing': '1'}).json()['success'] is True


@pytest.mark.parametrize('right, status', [
    (None, 403), ('view_videofile', 200), ('view_license', 200), ('view_slideshowproject', 200)])
def test__media_files__stream_needs_a_page_that_plays_videos(staff, video, right, status):
    client = staff(*[right] if right else [])
    response = client.get(reverse('admin:media_files_videofile_stream', args=[video.pk]))
    assert response.status_code == status
    if status == 200:
        assert b''.join(response.streaming_content) == b'0123456789'
        assert 'private' in response['Cache-Control'] and 'public' not in response['Cache-Control']
    assert client.get(reverse('admin:media_files_videofile_player', args=[video.pk])).status_code == status


def test__media_files__names_stay_out_of_the_scripts(video):
    video.filename = "1_');alert(1);('.mp4"
    model_admin = VideoFileAdmin(VideoFile, admin.site)
    storage_admin = admin.site._registry[StorageLocation]
    for html in (model_admin.player_link(video), storage_admin.video_count_display(video.storage_location)):
        onclick = html.split('onclick="', 1)[1].split('"', 1)[0]
        assert 'alert' not in onclick and 'this.dataset' in onclick
        assert 'data-' in html


def test__media_files__viewer_gets_no_changing_actions(staff, video):
    request = staff('view_videofile').get(reverse('admin:media_files_videofile_changelist')).wsgi_request
    actions = set(admin.site._registry[VideoFile].get_actions(request))
    assert not actions & {'copy_to_playout_action', 'move_to_archive_action', 'mark_as_primary_action',
                          'transcode_hevc_to_h264_action', 'update_metadata_action'}


def test__media_files__system_management_needs_rights(staff, video):
    url = reverse('admin:media_files_system_management')
    with patch('media_files.admin_commands.run_scan_video_storage_task') as scan:
        assert staff().get(url).status_code == 302
        client = staff('view_videofile')
        assert client.get(url).status_code == 200
        client.post(url, {'command': 'scan_video_storage'})
    assert not scan.delay.called


@pytest.mark.django_db
def test__media_files__svg_overlay_cannot_run_scripts(admin_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    overlay = CoverOverlay(name='Logo')
    overlay.image.save('logo.svg', ContentFile(b'<svg xmlns="http://www.w3.org/2000/svg"/>'))
    with patch('media_files.admin.CoverOverlayAdmin._enabled', return_value=True):
        response = admin_client.get(reverse('admin:media_files_coveroverlay_image', args=[overlay.pk]))
    assert response.status_code == 200
    assert response['Content-Type'] == 'image/svg+xml'
    assert 'sandbox' in response['Content-Security-Policy'] and 'script' not in response['Content-Security-Policy']
    assert response['X-Content-Type-Options'] == 'nosniff'
