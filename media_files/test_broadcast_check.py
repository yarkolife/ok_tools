"""Files that are not fit for broadcast: mark, conversion, copy for the plan, tasks."""

from datetime import timedelta
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from media_files import broadcast_check as check
from media_files.convert import conversion_source
from media_files.models import FileOperation
from media_files.models import MediaFilesConfig
from media_files.models import StorageLocation
from media_files.models import VideoFile
from media_files.tasks import render_video_task
from pathlib import Path
from planung.models import TagesPlan
from unittest import mock
import os
import pytest
import subprocess


FULL = {'width': 1920, 'height': 1080, 'fps': 25.0, 'video_codec': 'h264', 'audio_codec': 'aac'}


@pytest.fixture(autouse=True)
def channel(db):
    """The format of the channel: 1920x1080, 25 frames per second."""
    from tools.models import VideoEncodePreset
    cache.clear()
    VideoEncodePreset.objects.create(
        name='1080p25', display_name='1080p25', width=1920, height=1080, fps=25,
        vcodec='libx264', video_bitrate_k=2000, acodec='aac', audio_bitrate_k=128,
        audio_sample_rate=48000, audio_channels=2, x264_preset='ultrafast')
    config = MediaFilesConfig.get_config()
    config.transcode_encode_preset = '1080p25'
    config.save()


@pytest.fixture(autouse=True)
def good_sound():
    """The sound has its own tests in test_sound_check.py."""
    with mock.patch.object(check.sound_check, 'examine_sound', return_value='ok'):
        yield


@pytest.fixture
def storages(tmp_path):
    result = {}
    for kind in ('CUSTOM', 'ARCHIVE', 'PLAYOUT'):
        (tmp_path / kind).mkdir()
        result[kind] = StorageLocation.objects.create(
            name=kind, storage_type=kind, path=str(tmp_path / kind), is_active=True)
    return result


def video(storage, name='4711_film.mp4', number=4711, **values):
    path = Path(storage.path) / name
    if not path.exists():
        path.write_bytes(b'x')
    return VideoFile.objects.create(
        number=number, filename=name, file_path=name, storage_location=storage,
        **{**FULL, 'is_available': True, 'file_size': path.stat().st_size, **values})


def plan(number, days=0, **values):
    return TagesPlan.objects.create(
        datum=timezone.localdate() + timedelta(days=days),
        json_plan={'items': [{'number': number, 'start': '18:00', 'title': 'Film'}],
                   'planned': True, 'draft': False, **values})


@pytest.mark.parametrize('values, level, convertible', [
    ({}, None, None),
    ({'fps': 24.999}, None, None),
    ({'fps': 24.0}, 'bad', True),
    ({'width': 3840, 'height': 2160}, 'bad', True),
    ({'width': 1440}, 'bad', True),
    ({'has_audio': False}, 'bad', True),
    ({'width': 720, 'height': 576}, 'note', True),
    ({'width': 720, 'height': 576, 'fps': 29.97}, 'bad', True),
    ({'width': 720, 'height': 576, 'has_audio': False}, 'bad', True),
    ({'end_state': 'incomplete'}, 'bad', False),
    ({'end_state': 'unreadable', 'width': None, 'video_codec': ''}, 'bad', False),
    ({'width': None, 'height': None, 'fps': None, 'video_codec': '', 'audio_codec': ''}, None, None),
    ({'width': 1080, 'height': 1920, 'is_preview': True}, None, None),
])
def test_verdict_and_filter_agree(storages, values, level, convertible):
    file = video(storages['CUSTOM'], **values)
    result = check.verdict(file)

    assert (result and (result['level'], result['convertible'])) == (level and (level, convertible))
    for state in ('bad', 'note'):
        assert check.matching(VideoFile.objects.all(), state).exists() == (state == level)


def test_reasons_are_readable(storages):
    result = check.verdict(video(storages['CUSTOM'], fps=23.976, width=1998))
    assert result['reasons'] == ['23.976 instead of 25 frames per second', '1998×1080 instead of 1920×1080']


def test_without_a_preset_only_damage_is_reported(storages):
    from tools.models import VideoEncodePreset
    VideoEncodePreset.objects.all().delete()
    assert check.verdict(video(storages['CUSTOM'], fps=24.0)) is None
    assert check.matching(VideoFile.objects.all(), 'bad').count() == 0


def test_the_file_of_the_playout_is_judged(storages):
    first = video(storages['CUSTOM'], fps=24.0)
    assert check.broadcast_files([4711]) == {4711: first}
    fixed = video(storages['CUSTOM'], '4711_film_v1.mp4', is_manual_primary=True)
    video(storages['PLAYOUT'], fps=24.0)
    video(storages['CUSTOM'], '4711_reel.mp4', is_preview=True)
    assert check.broadcast_files([4711, None]) == {4711: fixed}


# --- the end of a file ------------------------------------------------------

def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *args], check=True)


@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """A film of 20 seconds, with the index at the start and at the end."""
    folder = tmp_path_factory.mktemp('film')
    for name, flags in (('start.mp4', ['-movflags', '+faststart']), ('end.mp4', [])):
        ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=24:d=20', '-f', 'lavfi', '-i', 'sine=d=23',
               '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'aac', *flags, str(folder / name))
    return folder


def test_the_end_of_a_file(film, tmp_path):
    cut = tmp_path / 'cut.mp4'
    for name, expected in (('start.mp4', 'incomplete'), ('end.mp4', 'incomplete')):
        assert check.examine_end(film / name) == 'ok'  # the sound is longer than the picture
        data = (film / name).read_bytes()
        for percent in (50, 97):
            cut.write_bytes(data[:len(data) * percent // 100])
            assert check.examine_end(cut) == expected
    data = (film / 'start.mp4').read_bytes()
    cut.write_bytes(data[:len(data) * 6 // 10].ljust(len(data), b'\0'))
    assert check.examine_end(cut) == 'incomplete'
    for broken in (b'', b'no film at all' * 100):
        cut.write_bytes(broken)
        assert check.examine_end(cut) == 'unreadable'
    with pytest.raises(OSError):
        check.examine_end(tmp_path / 'gone.mp4')


def test_healthy_files_of_other_kinds(tmp_path):
    """Short films, a last picture that stands still, and other containers."""
    picture = ['-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=25:d=12']
    files = {
        'short.mp4': ['-t', '1', '-c:v', 'libx264'],
        'film.mpg': ['-c:v', 'mpeg2video'],
        'film.mov': ['-c:v', 'prores_ks'],
        'film.mkv': ['-c:v', 'libx264'],
        'film.webm': ['-c:v', 'libvpx', '-deadline', 'realtime'],
        'still.mp4': ['-vf', "setpts='if(gte(N,250),PTS+60/TB,PTS)'", '-fps_mode', 'vfr', '-c:v', 'libx264'],
    }
    for name, args in files.items():
        ffmpeg(*picture, *args, str(tmp_path / name))
        assert check.examine_end(tmp_path / name) == 'ok', name


def _age(file, minutes=30):
    then = timezone.now().timestamp() - minutes * 60
    os.utime(file.full_path, (then, then))


def test_new_and_planned_files_are_read_once(storages):
    new = video(storages['CUSTOM'])
    old, planned = (video(storages['ARCHIVE'], f'{n}_x.mp4', number=n) for n in (1, 2))
    VideoFile.objects.filter(pk__in=[old.pk, planned.pk]).update(
        created_at=timezone.now() - timedelta(days=90))
    plan(2, days=20)
    video(storages['CUSTOM'], '4711_reel.mp4', is_preview=True)
    for file in (new, planned):
        _age(file)

    with mock.patch.object(check, 'examine_end', return_value='ok') as read:
        assert check.examine_new_files()['later'] == 2  # is it still being copied?
        assert not read.called
        assert check.examine_new_files()['ok'] == 2
        assert check.examine_new_files() == {'ok': 0, 'incomplete': 0, 'unreadable': 0, 'later': 0}
        VideoFile.objects.filter(pk=new.pk).update(file_size=5)
        assert check.examine_new_files()['ok'] == 1
        assert read.call_count == 3


def test_a_file_that_is_still_written_waits(storages):
    file = video(storages['CUSTOM'])
    with mock.patch.object(check, 'examine_end', return_value='incomplete'):
        check.examine_new_files()
        assert check.examine_new_files()['later'] == 1  # changed a moment ago
        _age(file)
        assert check.examine_new_files()['incomplete'] == 1
    file.refresh_from_db()
    assert file.end_state == 'incomplete'

    cache.clear()  # hours later the copy is complete
    with mock.patch.object(check, 'examine_end', return_value='ok'):
        check.examine_new_files()
        assert check.examine_new_files()['ok'] == 1
    file.refresh_from_db()
    assert file.end_state == 'ok' and check.verdict(file) is None


def test_an_unreachable_storage_is_no_broken_file(storages):
    file = video(storages['CUSTOM'])
    Path(file.full_path).unlink()
    assert check.examine_new_files()['later'] == 1
    file.refresh_from_db()
    assert file.end_state == '' and file.end_checked_size is None


# --- converting -------------------------------------------------------------

def convert(client, file):
    return client.post(reverse('media_files:convert_for_broadcast', args=[file.pk]))


def test_converting_makes_a_new_version_and_copies_it_for_the_plan(client, admin_user, storages, film):
    client.force_login(admin_user)
    path = Path(storages['CUSTOM'].path) / '4711_film.mp4'
    path.write_bytes((film / 'end.mp4').read_bytes())
    source = video(storages['CUSTOM'], fps=24.0, width=320, height=180)
    plan(4711)
    plan(4711, days=14)
    plan(4711, days=21, draft=True)
    plan(4711, days=-14)
    config = MediaFilesConfig.get_config()
    config.auto_copy_on_schedule = True
    config.save()

    with mock.patch('media_files.tasks.render_video_task.delay') as queued:
        assert convert(client, source).status_code == 200
        assert 'Being converted' in check.mark(source)
        assert convert(client, source).status_code == 409
    assert queued.call_count == 1
    with mock.patch('media_files.tasks.copy_videos_for_plan.delay') as copied:
        render_video_task(queued.call_args.args[0])

    new = VideoFile.objects.get(filename='4711_film_v1.mp4')
    assert FileOperation.objects.get(operation_type='RENDER').status == 'SUCCESS'
    assert (new.fps, new.width, new.height, new.is_manual_primary) == (25.0, 1920, 1080, True)
    assert check.broadcast_files([4711]) == {4711: new} and check.mark(new) == ''
    assert abs(new.duration.total_seconds() - 20) < 0.2  # as long as the picture
    assert path.exists()
    assert [call.args for call in copied.call_args_list] == [
        ([4711], timezone.localdate()), ([4711], timezone.localdate() + timedelta(days=14))]
    assert '4711_film_v1.mp4' in check.mark(source)
    assert convert(client, source).status_code == 409


def test_what_cannot_be_converted_is_refused(client, admin_user, storages):
    broken = video(storages['CUSTOM'], end_state='incomplete')
    gone = video(storages['CUSTOM'], '2_x.mp4', number=2, fps=24.0)
    Path(gone.full_path).unlink()
    fine = video(storages['CUSTOM'], '3_x.mp4', number=3)
    assert 'data-url' not in check.mark(broken)
    client.force_login(admin_user)
    assert [convert(client, one).status_code for one in (broken, gone, fine)] == [409] * 3
    assert not FileOperation.objects.filter(operation_type='RENDER').exists()


def test_only_staff_may_convert(client, user, storages):
    file = video(storages['CUSTOM'], fps=24.0)
    assert convert(client, file).status_code == 302
    client.force_login(user)
    assert convert(client, file).status_code == 403


def test_the_copy_outside_the_playout_is_the_source(storages):
    copy = video(storages['PLAYOUT'], fps=24.0)
    assert conversion_source(copy) == copy
    original = video(storages['ARCHIVE'], fps=24.0)
    assert conversion_source(copy) == original


# --- where it is shown ------------------------------------------------------

def test_plan_license_and_lists_show_the_mark(client, admin_user, license, storages):
    client.force_login(admin_user)
    file = video(storages['CUSTOM'], '1_<b>.mp4', number=license.number, fps=24.0)
    plan(license.number)
    texts = [
        client.get(f'/api/day-plan/{timezone.localdate():%Y-%m-%d}/').json()['items'][0]['broadcast_mark'],
        client.get(f'/api/license/{license.number}/').json()['broadcast_mark'],
        client.get(reverse('admin:licenses_license_change', args=[license.pk])).content.decode(),
        client.get(reverse('admin:media_files_videofile_change', args=[file.pk])).content.decode(),
        client.get(reverse('admin:media_files_videofile_changelist') + '?broadcast=bad').content.decode(),
    ]
    for text in texts:
        assert 'ok-broadcast--bad' in text and f'/convert/{file.pk}/' in text
    texts.append(client.get(reverse('admin:calendar_weeks_view')).content.decode())
    for text in texts[2:]:  # the button needs its script on every page
        assert 'ok_tools/js/broadcast_check' in text
    text = client.get(reverse('admin:licenses_license_changelist')).content.decode()
    assert 'ok-broadcast--bad' in text and '/convert/' not in text
    text = client.get(reverse('admin:media_files_videofile_changelist') + '?broadcast=note').content.decode()
    assert 'ok-broadcast--' not in text


# --- notifications ----------------------------------------------------------

@pytest.fixture
def findings(license):
    from notifications import config
    from notifications import registry
    config.sync_event_type_configs()
    return lambda code: registry.get_check(code)(config.get_params(code))


def test_unfit_files_of_the_next_days_are_reported(storages, license, findings):
    from notifications.models import NotificationEvent
    from notifications.process_state import inactive_event_ids
    from notifications.process_state import refresh_missing_asset_events

    file = video(storages['CUSTOM'], number=license.number, fps=24.0)
    day = plan(license.number, days=4)
    assert findings('media_files.planned_unfit') == []
    TagesPlan.objects.filter(pk=day.pk).update(datum=timezone.localdate() + timedelta(days=2))
    plan(license.number, days=3)
    found = findings('media_files.planned_unfit')
    assert [one.obj for one in found] == [file] and '24 instead of 25' in found[0].payload['reasons']

    refresh_missing_asset_events()
    event = NotificationEvent.objects.get(event_type='media_files.planned_unfit')
    assert inactive_event_ids([event]) == set()
    video(storages['CUSTOM'], 'x_v1.mp4', number=license.number, is_manual_primary=True)
    assert inactive_event_ids([event]) == {event.pk}


def test_sd_live_and_drafts_are_no_task(storages, license, findings):
    from licenses.models import License
    file = video(storages['CUSTOM'], number=license.number, width=720, height=576)
    day = plan(license.number)
    assert findings('media_files.planned_unfit') == findings('media_files.format_mismatch') == []

    VideoFile.objects.filter(pk=file.pk).update(fps=24.0)
    assert len(findings('media_files.planned_unfit')) == len(findings('media_files.format_mismatch')) == 1
    day.json_plan['draft'] = True
    day.save()
    assert findings('media_files.planned_unfit') == []
    day.json_plan['draft'] = False
    day.save()
    License.objects.filter(pk=license.pk).update(is_live=True)
    assert findings('media_files.planned_unfit') == []


def test_a_film_with_shorter_sound_is_not_cut(tmp_path):
    from media_files.rendering.ffmpeg import render_plain_encode
    from tools.rendering.presets import EncodePreset
    from media_files.utils import extract_video_metadata_fast
    source, output = tmp_path / 'a.mp4', tmp_path / 'b.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=24:d=9', '-f', 'lavfi', '-i', 'sine=d=4',
           '-c:v', 'libx264', '-c:a', 'aac', str(source))
    render_plain_encode(main_video=str(source), output_mp4=str(output),
                        encode=EncodePreset(name='test', width=320, height=180, fps=25))
    assert abs(extract_video_metadata_fast(str(output))['duration'].total_seconds() - 9) < 0.2
