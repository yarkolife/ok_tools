"""Faults of the sound: measuring, the note, the repair and "it is meant to be like this"."""

from django.core.cache import cache
from django.urls import reverse
from media_files import broadcast_check as check
from media_files import sound_check as sound
from media_files.models import FileOperation
from media_files.models import VideoFile
from media_files.tasks import render_video_task
from media_files.test_broadcast_check import _age
from media_files.test_broadcast_check import channel  # noqa: F401
from media_files.test_broadcast_check import ffmpeg
from media_files.test_broadcast_check import findings  # noqa: F401
from media_files.test_broadcast_check import plan
from media_files.test_broadcast_check import storages  # noqa: F401
from media_files.test_broadcast_check import video
from pathlib import Path
from unittest import mock
import pytest


# Speech changes its level all the time; two tones and noise do for a test.
SOUND = "aevalsrc='0.2*sin(440*2*PI*t)*(1+sin(t))+0.05*random(0)|0.2*sin(440*2*PI*t)*(1+sin(t))+0.05*random(1)'"
KINDS = {
    'fine': ('anull', 'ok'),
    'mono': ('pan=mono|c0=c0', 'ok'),
    'left': ('pan=stereo|c0=c0|c1=0.01*c1', 'left'),
    'right': ('pan=stereo|c0=0*c0|c1=c1', 'right'),
    'opposite': ('pan=stereo|c0=c0|c1=-1*c0', 'opposite'),
    'clipped': ('volume=22dB:precision=fixed', 'clipped'),
    'clipped_mono': ('pan=mono|c0=c0,volume=22dB:precision=fixed', 'clipped'),
    'silent': ('volume=0', 'silent'),
    'hum': ('volume=-60dB', 'silent'),
    'quiet_start': ("volume='if(lt(t,60),0,1)':eval=frame", 'ok'),
    'left_with_pauses': ("pan=stereo|c0=c0|c1=0*c1,volume='lt(mod(t,40),20)':eval=frame", 'left'),
    'one_loud_moment': ("volume='if(lt(t,15),12,1)':eval=frame:precision=fixed", 'ok'),
}


@pytest.fixture(scope='module')
def films(tmp_path_factory):
    """A film of 100 seconds with every kind of sound."""
    folder = tmp_path_factory.mktemp('sound')
    picture = folder / 'picture.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'color=s=320x180:r=25:d=100', '-c:v', 'libx264', '-preset', 'ultrafast', str(picture))
    for name, (filters, _state) in KINDS.items():
        ffmpeg('-i', str(picture), '-f', 'lavfi', '-i', f'{SOUND}:d=100:s=48000:c=stereo', '-map', '0:v', '-map', '1:a',
               '-c:v', 'copy', '-af', filters, '-c:a', 'aac', '-b:a', '192k', str(folder / f'{name}.mp4'))
    return folder


@pytest.mark.parametrize('name', KINDS)
def test_faults_are_recognised(films, name):
    assert sound.examine_sound(films / f'{name}.mp4') == KINDS[name][1]


def test_unusual_files(films, tmp_path):
    short = tmp_path / 'short.mp4'
    ffmpeg('-i', str(films / 'left.mp4'), '-t', '5', '-c', 'copy', str(short))
    assert sound.examine_sound(short) == 'left'
    ends_early = tmp_path / 'early.mp4'
    ffmpeg('-i', str(films / 'fine.mp4'), '-t', '15', '-i', str(films / 'fine.mp4'), '-map', '0:v', '-map', '1:a',
           '-c', 'copy', str(ends_early))
    assert sound.examine_sound(ends_early) == 'ok'
    six = tmp_path / 'six.mov'
    ffmpeg('-i', str(films / 'fine.mp4'), '-ac', '6', '-c:v', 'copy', '-c:a', 'pcm_s24le', str(six))
    assert sound.examine_sound(six) == 'ok'
    assert sound.examine_sound(films / 'picture.mp4') == 'ok'  # "No sound" comes from the metadata
    broken = tmp_path / 'broken.mp4'
    broken.write_bytes(b'x' * 100)
    assert sound.examine_sound(broken) is None


def test_ordinary_differences_are_no_fault():
    """The largest differences measured in real productions."""
    real = {'peak': -14, 'rms': [-37, -46, -41], 'clipped': 0.0015}
    assert sound.judge([real] * 5, mono=False) == 'ok'
    once = {'peak': 0, 'rms': [-20, -20, -20], 'clipped': 0.06}
    assert sound.judge([once, real, real], mono=False) == 'ok'
    assert sound.judge([once, once, real], mono=False) == 'clipped'


def noted(storage, state='left', **values):
    file = video(storage, **values)
    VideoFile.objects.filter(pk=file.pk).update(sound_state=state, sound_checked_size=file.file_size)
    file.refresh_from_db()
    return file


def in_filter():
    return check.matching(VideoFile.objects.all(), 'sound').exists()


def test_sound_is_checked_once_in_the_background(storages):  # noqa: F811
    file = video(storages['CUSTOM'])
    _age(file)
    # The end is known from an earlier version of OK-Tools.
    VideoFile.objects.filter(pk=file.pk).update(end_state='ok', end_checked_size=file.file_size)
    with mock.patch.object(check, 'examine_end') as end, \
            mock.patch.object(sound, 'examine_sound', return_value=None) as listen:
        check.examine_new_files()
        check.examine_new_files()
        check.examine_new_files()  # not readable: hours later again
        assert listen.call_count == 1
        cache.clear()
        listen.return_value = 'left'
        check.examine_new_files()
        check.examine_new_files()
        check.examine_new_files()
        assert listen.call_count == 2 and not end.called
    file.refresh_from_db()
    assert sound.fault(file) == 'left' and in_filter()
    VideoFile.objects.filter(pk=file.pk).update(file_size=77)  # another file came to its place
    file.refresh_from_db()
    assert sound.fault(file) == '' and not in_filter()
    assert file in check.files_to_examine()


def test_files_without_sound_or_with_a_missing_end_are_not_listened_to(storages):  # noqa: F811
    for number, values in ((1, {'has_audio': False}), (2, {})):
        _age(video(storages['CUSTOM'], f'{number}_x.mp4', number=number, **values))
    with mock.patch.object(check, 'examine_end', side_effect=lambda path: 'incomplete' if '2_x' in path else 'ok'), \
            mock.patch.object(sound, 'examine_sound') as listen:
        check.examine_new_files()
        check.examine_new_files()
    assert not listen.called and not check.files_to_examine().filter(number=1).exists()


def test_a_note_is_no_reason_against_the_broadcast(storages, license, findings):  # noqa: F811
    file = noted(storages['CUSTOM'], number=license.number)
    plan(license.number)
    assert check.verdict(file) is None
    assert findings('media_files.planned_unfit') == findings('media_files.format_mismatch') == []
    text = check.mark(file)
    assert 'ok-broadcast--note' in text and 'Sound only on the left' in text and 'ok-broadcast--bad' not in text


@pytest.mark.parametrize('state, repair', [
    ('left', True), ('right', True), ('opposite', True), ('silent', False), ('clipped', False)])
def test_buttons(client, admin_user, storages, state, repair):  # noqa: F811
    client.force_login(admin_user)
    file = noted(storages['CUSTOM'], state)
    text = check.mark(file)
    assert ('/repair/' in text) == repair and '/intended/' in text
    assert '<button' not in check.mark(file, button=False)
    with mock.patch('media_files.tasks.render_video_task.delay') as queued:
        assert press(client, 'repair_sound', file).status_code == (200 if repair else 409)
        assert queued.called == repair
        if repair:
            assert '<button' not in check.mark(file) and check.mark(file).count('Being converted') == 1
            assert press(client, 'repair_sound', file).status_code == 409


def press(client, name, file):
    return client.post(reverse(f'media_files:{name}', args=[file.pk]))


@pytest.mark.parametrize('kind', ['left', 'right', 'opposite'])
def test_the_repaired_version_has_no_note(client, admin_user, storages, films, kind):  # noqa: F811
    client.force_login(admin_user)
    path = Path(storages['CUSTOM'].path) / '4711_film.mp4'
    ffmpeg('-i', str(films / f'{kind}.mp4'), '-t', '25', '-c', 'copy', str(path))
    source = noted(storages['CUSTOM'], kind, width=320, height=180)
    assert 'converts the format as well' in check.mark(source)
    with mock.patch('media_files.tasks.render_video_task.delay') as queued:
        assert press(client, 'repair_sound', source).status_code == 200
    render_video_task(queued.call_args.args[0])

    assert FileOperation.objects.get(operation_type='RENDER').status == 'SUCCESS'
    new = VideoFile.objects.get(filename='4711_film_v1.mp4')
    assert (new.sound_state, new.sound_checked_size, new.width) == ('ok', new.file_size, 1920)
    assert check.mark(new) == '' and check.broadcast_files([4711]) == {4711: new}
    assert path.exists() and '4711_film_v1.mp4' in check.mark(source)
    assert press(client, 'repair_sound', source).status_code == 409


def test_what_is_known_goes_on_to_a_new_version(storages, films):  # noqa: F811
    new = video(storages['CUSTOM'], '4711_film_v1.mp4')
    path = Path(new.full_path)

    def after(kind, source):
        path.write_bytes((films / f'{kind}.mp4').read_bytes())
        sound.after_encoding(new, source, repaired=False)
        new.refresh_from_db()
        return sound.known_fault(new), sound.fault(new)

    source = noted(storages['CUSTOM'], 'clipped')
    assert after('fine', source) == ('clipped', 'clipped')  # quieter, but still distorted
    source = noted(storages['CUSTOM'], 'left', name='4711_b.mp4')
    assert after('left', source) == ('left', 'left')
    sound.accept(source)
    source.refresh_from_db()
    assert after('left', source) == ('left', '')
    source = video(storages['CUSTOM'], '4711_c.mp4', has_audio=False)
    assert after('silent', source) == ('silent', '')


def test_the_sound_is_meant_to_be_like_this(client, admin_user, storages):  # noqa: F811
    client.force_login(admin_user)
    file, copy = noted(storages['ARCHIVE']), noted(storages['PLAYOUT'])
    other = noted(storages['CUSTOM'], name='4711_other.mp4')
    assert press(client, 'sound_intended', file).status_code == 200
    for one in (file, copy, other):
        one.refresh_from_db()
    assert [sound.fault(one) for one in (file, copy, other)] == ['', '', 'left']
    assert check.mark(file) == ''
    assert list(check.matching(VideoFile.objects.all(), 'sound')) == [other]
    assert press(client, 'repair_sound', file).status_code == 409

    page = client.get(reverse('admin:media_files_videofile_change', args=[file.pk])).content.decode()
    assert '/not-intended/' in page and '&lt;span' not in page
    assert press(client, 'sound_not_intended', file).status_code == 200
    file.refresh_from_db()
    assert sound.fault(file) == 'left'
    fine = video(storages['CUSTOM'], '3_x.mp4', number=3)
    assert press(client, 'sound_intended', fine).status_code == 409


def test_a_copy_keeps_what_is_known(storages):  # noqa: F811
    from media_files.tasks import _copy_video_to_storage
    file = noted(storages['CUSTOM'])
    sound.accept(file)
    file.refresh_from_db()
    ok, message = _copy_video_to_storage(file, storages['ARCHIVE'], None)
    assert ok, message
    copy = VideoFile.objects.get(storage_location=storages['ARCHIVE'])
    assert sound.known_fault(copy) == 'left' and sound.is_accepted(copy)
    assert copy.end_checked_size is None  # whether the copy is complete has to be seen


def test_only_staff(client, user, storages):  # noqa: F811
    file = noted(storages['CUSTOM'])
    client.force_login(user)
    for name in ('repair_sound', 'sound_intended', 'sound_not_intended'):
        assert press(client, name, file).status_code == 403
    file.refresh_from_db()
    assert sound.fault(file) == 'left'


def test_pages_show_the_note(client, admin_user, license, storages):  # noqa: F811
    client.force_login(admin_user)
    noted(storages['CUSTOM'], number=license.number)
    plan(license.number)
    for address in (f'/api/license/{license.number}/',
                    reverse('admin:licenses_license_change', args=[license.pk]),
                    reverse('admin:licenses_license_changelist'),
                    reverse('admin:media_files_videofile_changelist') + '?broadcast=sound'):
        text = client.get(address).content.decode()
        assert 'Sound only on the left' in text and '&lt;span' not in text, address
    for state in ('bad', 'note'):
        page = client.get(reverse('admin:media_files_videofile_changelist') + f'?broadcast={state}')
        assert 'Sound only on the left' not in page.content.decode()
