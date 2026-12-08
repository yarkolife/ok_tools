"""A video ffmpeg cannot decode is refused with a clear message, not rendered."""

from django.urls import reverse
from media_files import codec_support
from media_files.models import FileOperation
from media_files.models import StorageLocation
from media_files.models import VideoFile
from media_files.utils import extract_video_metadata
from media_files.utils import format_deviation
from types import SimpleNamespace
from unittest import mock
import json
import pytest


APV_PROBE = {
    'streams': [
        {'index': 0, 'codec_type': 'video', 'codec_tag_string': 'apv1',
         'width': 3840, 'height': 2160, 'r_frame_rate': '24/1'},
        {'index': 1, 'codec_type': 'audio', 'codec_name': 'aac',
         'codec_long_name': 'AAC (Advanced Audio Coding)', 'codec_tag_string': 'mp4a'},
    ],
    'format': {'format_name': 'mov,mp4', 'duration': '369.47', 'size': '1000'},
}


def _probe_result(data):
    return SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr='')


@pytest.fixture
def source(db, tmp_path):
    storage = StorageLocation.objects.create(
        name='Planung', storage_type='PLAYOUT', path=str(tmp_path), is_active=True)
    (tmp_path / '19225_Demo.mp4').write_bytes(b'mp4')
    return VideoFile.objects.create(
        number=19225, filename='19225_Demo.mp4', file_path='19225_Demo.mp4',
        storage_location=storage, is_available=True, width=3840, height=2160)


def test_undecodable_codec_returns_the_tag_of_a_stream_without_decoder():
    with mock.patch('media_files.codec_support.subprocess.run',
                    return_value=_probe_result({'streams': APV_PROBE['streams'][:1]})):
        assert codec_support.undecodable_codec('/x.mp4') == 'apv1'


def test_undecodable_codec_is_none_for_h264_and_for_probe_errors():
    h264 = {'streams': [{'codec_type': 'video', 'codec_name': 'h264'}]}
    with mock.patch('media_files.codec_support.subprocess.run',
                    return_value=_probe_result(h264)):
        assert codec_support.undecodable_codec('/x.mp4') is None
    with mock.patch('media_files.codec_support.subprocess.run', side_effect=OSError):
        assert codec_support.undecodable_codec('/x.mp4') is None


def test_message_names_the_codec_and_what_to_do():
    text = codec_support.undecodable_message('19225_Demo.mp4', 'apv1')
    assert '19225_Demo.mp4' in text
    assert 'APV' in text and 'apv1' in text
    assert 'ProRes' in text


def test_metadata_keeps_the_codec_tag_and_marks_it(tmp_path):
    path = tmp_path / 'a.mp4'
    path.write_bytes(b'x')
    with mock.patch('media_files.utils.subprocess.run', return_value=_probe_result(APV_PROBE)):
        metadata = extract_video_metadata(str(path))
    assert metadata['video_codec'] == 'apv1'
    assert metadata['video_codec_long'] == codec_support.UNDECODABLE
    assert metadata['audio_codec'] == 'aac'


def test_only_the_marked_record_counts_as_undecodable():
    tagged = SimpleNamespace(video_codec='apv1', video_codec_long=codec_support.UNDECODABLE, width=3840)
    fine = SimpleNamespace(video_codec='h264', video_codec_long='H.264', width=1920)
    unscanned = SimpleNamespace(video_codec='', video_codec_long='', width=1920)
    assert codec_support.video_undecodable(tagged)
    assert not codec_support.video_undecodable(unscanned)
    assert not codec_support.video_undecodable(fine)


def test_format_check_reports_the_codec():
    preset = SimpleNamespace(width=1920, height=1080, fps=25)
    video = SimpleNamespace(video_codec='apv1', video_codec_long=codec_support.UNDECODABLE,
                            width=1920, height=1080, fps=25)
    assert format_deviation(video, preset) == {
        'codec': {'actual': 'apv1', 'expected': 'ProRes/DNxHR/H.264'}}


def test_render_action_refuses_and_creates_nothing(client, admin_user, source, settings):
    settings.TOOLS_ENABLED = True
    client.force_login(admin_user)
    url = reverse('admin:media_files_videofile_changelist')
    data = {'action': 'render_default_preset_action', '_selected_action': [source.pk]}
    with mock.patch('media_files.config.get_video_overlay_rendering_enabled', return_value=True), \
            mock.patch('media_files.admin.load_encode_preset',
                       return_value=SimpleNamespace(name='1080p25_12000k')), \
            mock.patch('media_files.admin.undecodable_codec', return_value='apv1'), \
            mock.patch('media_files.tasks.render_video_task.delay') as queued:
        response = client.post(url, data, follow=True)

    assert queued.call_count == 0
    assert VideoFile.objects.filter(number=19225).count() == 1
    assert 'apv1' in response.content.decode()


def test_render_task_fails_the_operation_with_the_message(source):
    target = VideoFile.objects.create(
        number=19225, filename='19225_Demo_v1.mp4', file_path='19225_Demo_v1.mp4',
        storage_location=source.storage_location, is_available=False)
    operation = FileOperation.objects.create(
        video_file=target, operation_type='RENDER', status='IN_PROGRESS',
        source_location=source.storage_location, destination_location=source.storage_location,
        details={'source_video_id': source.id, 'plain_encode': True})
    from media_files.tasks import render_video_task
    with mock.patch('media_files.codec_support.undecodable_codec', return_value='apv1'), \
            mock.patch('media_files.rendering.ffmpeg.render_plain_encode') as encode:
        render_video_task(operation.id)

    encode.assert_not_called()
    operation.refresh_from_db()
    assert operation.status == 'FAILED'
    assert 'apv1' in operation.error_message
