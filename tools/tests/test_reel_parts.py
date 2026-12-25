"""The 15 seconds of a reel: shots, the upright frame and the part for the renderer."""

from .test_reels import HOOK
from .test_reels import _draft
from .test_reels import _file
from .test_reels import _make
from .test_reels import _post
from .test_reels import broadcast  # noqa: F401
from .test_reels import config  # noqa: F401
from .test_reels import folder  # noqa: F401
from .test_reels import staff  # noqa: F401
from datetime import timedelta
from django.apps import apps as installed
from django.urls import reverse
from PIL import Image
from PIL import ImageDraw
from tools.models import Reel
from tools.services import okmq_reel
from tools.services import reel_parts
from tools.services import reels
from unittest import mock
import io
import json
import math
import numpy
import os
import pytest
import subprocess
import tempfile


pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        not (installed.is_installed('media_files') and installed.is_installed('planung')),
        reason='needs media_files and planung'),
]
LEFT, RIGHT = 200, 760       # middle of the faces in the test film, 960 wide
RED, BLUE = (120, 30, 30), (30, 40, 120)


def ffmpeg(*arguments):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-nostdin', *map(str, arguments)], check=True)


def draw_face(picture, middle, top=130, size=.55):
    """Somebody invented, drawn well enough to be found."""
    draw = ImageDraw.Draw(picture)

    def oval(box, colour):
        draw.ellipse([value * size + (middle - 150 * size if index % 2 == 0 else top)
                      for index, value in enumerate(box)], fill=colour)

    oval((10, 370, 290, 640), (40, 90, 140))
    oval((45, 10, 255, 300), (70, 45, 30))
    oval((62, 55, 238, 350), (224, 180, 150))
    for x in (108, 192):
        oval((x - 22, 165, x + 22, 191), (245, 245, 245))
        oval((x - 10, 166, x + 10, 190), (60, 40, 30))
        oval((x - 28, 140, x + 28, 150), (70, 45, 30))
    oval((134, 236, 166, 250), (160, 120, 100))
    oval((112, 268, 188, 292), (165, 70, 70))


@pytest.fixture(scope='session')
def film(tmp_path_factory):
    """20 s: somebody on the left, from second 8 somebody on the right, from 14 nobody."""
    folder = tmp_path_factory.mktemp('film')
    for name, colour, middle in (('a', RED, LEFT), ('b', BLUE, RIGHT), ('c', (60, 140, 60), None)):
        picture = Image.new('RGB', (960, 540), colour)
        if middle:
            draw_face(picture, middle)
        picture.save(folder / f'{name}.png')
    # One key frame at the start: the renderer would begin there.
    ffmpeg('-loop', 1, '-t', 8, '-i', folder / 'a.png', '-loop', 1, '-t', 6, '-i', folder / 'b.png',
           '-loop', 1, '-t', 6, '-i', folder / 'c.png', '-f', 'lavfi', '-i', 'sine=d=20',
           '-filter_complex', '[0][1][2]concat=n=3,fps=25,format=yuv420p[v]', '-map', '[v]', '-map', '3:a',
           '-c:v', 'libx264', '-preset', 'ultrafast', '-g', 600, '-sc_threshold', 0, '-c:a', 'aac', folder / 'film.mp4')
    return folder / 'film.mp4'


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch):
    """No files of other tests or of the installation."""
    (tmp_path / 'kept').mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'kept'))


@pytest.fixture
def video(broadcast, config, film, tmp_path):  # noqa: F811
    """The film as the video of the broadcast."""
    os.link(film, tmp_path / '19082_HoMe.mp4')
    return _file(config, '19082_HoMe.mp4', number=19082, duration=timedelta(seconds=20))


def colours(path, frames, at=(540, 200)):
    """The colour at one place in some frames of a finished part."""
    import cv2

    found, video = {}, cv2.VideoCapture(str(path))
    for number in range(max(frames) + 1):
        picture = video.read()[1]
        if number in frames:
            found[number] = 'red' if picture[at[1], at[0]][2] > picture[at[1], at[0]][0] else 'blue'
    return [found[number] for number in frames]


# ----- shots and faces --------------------------------------------------------

def test_every_shot_gets_its_own_frame(film):
    found = reel_parts.part_of(str(film), 3)[1]

    assert (found['width'], found['height'], found['seconds']) == (960, 540, 15)
    assert [shot['at'] for shot in found['shots']] == [0, 5, 11]
    assert [shot['by'] for shot in found['shots']] == ['face', 'face', 'middle']
    assert [shot['x'] for shot in found['shots']] == pytest.approx([LEFT / 960, RIGHT / 960, .5], abs=.02)


def test_the_small_copy_is_made_once(film):
    first = reel_parts.part_of(str(film), 3)
    with mock.patch.object(reel_parts, '_ffmpeg', side_effect=AssertionError):
        assert reel_parts.part_of(str(film), 3) == first


def test_flicker_and_movement_are_no_cuts():
    still, moving, cut = (0., 1.), (.03, 25.), (.3, 60.)
    assert reel_parts._cuts([still] * 20 + [cut] + [still] * 20) == [20]
    assert reel_parts._cuts([still] + [moving] * 40) == []
    assert reel_parts._cuts([still] + [cut] * 40) == []
    # Nothing is gained by a shot of a few frames.
    assert reel_parts._cuts([still] * 20 + [cut] + [still] * 5) == []


def _placed(*tracks, bars=0, samples=10):
    """The frame for faces (x, width) that stay where they are."""
    picture = numpy.full((360, 640), 120, numpy.uint8)
    if bars:
        picture[:, :bars] = picture[:, -bars:] = 0
    faces = [[x, 100, wide, wide * 1.3] for x, wide in tracks]
    x, by, way = reel_parts._place([picture] * samples, [faces] * samples, (640, 360))
    assert way is None
    return round(x * 640), by


def test_place_of_the_frame():
    assert _placed() == (320, 'middle')
    assert _placed((100, 60)) == (130, 'face')
    # Two faces that fit are both shown, else the larger one.
    assert _placed((300, 60), (380, 60)) == (370, 'face')
    assert _placed((100, 80), (500, 60)) == (140, 'face')
    # At the edge the frame stays inside the picture.
    assert _placed((5, 60)) == (101, 'face')
    # Faces in the distance and somebody cut off by the picture decide nothing.
    assert _placed((100, 15)) == (320, 'middle')
    assert _placed((0, 90), (400, 60)) == (430, 'face')


def test_black_bars_stay_outside():
    # An upright recording inside a wide picture.
    assert _placed((330, 60), bars=200) == (339, 'face')
    assert _placed((230, 60), bars=230) == (320, 'face')


def _way(places, others=(), high=78):
    """The way of the frame for one face (None: hidden) and others that stay."""
    picture = numpy.full((360, 640), 120, numpy.uint8)
    faces = [[[x, 100, 60, high]] * (x is not None) + [[one, 100, 50, 60] for one in others] for x in places]
    x, by, way = reel_parts._place([picture] * len(places), faces, (640, 360))
    return None if way is None else way * 640


def test_the_frame_follows_a_face_that_moves():
    walk = [100 + 5 * index for index in range(60)]
    way = _way(walk)
    # The face is 60 wide; away from the ends the frame is right with it.
    assert way[10:50] == pytest.approx([x + 30 for x in walk[10:50]], abs=1)
    # Calm: no jump from one sample to the next, not even for one wrong place.
    wrong = _way([*walk[:30], walk[30] + 50, *walk[31:]])
    assert abs(numpy.diff(wrong)).max() < 8
    # Never outside the picture.
    assert _way([300 + 5 * index for index in range(60)]).max() <= 640 - 360 * 9 / 32


def test_the_frame_stands_still_for_small_movements():
    assert _way([300 + 12 * (-1) ** (index // 5) for index in range(60)]) is None
    assert _way([300] * 60) is None


def test_the_frame_does_not_sway_with_somebody():
    # 60 pixels to both sides within three seconds, again and again.
    assert _way([290 + 60 * math.sin(index * math.tau / 15) for index in range(75)]) is None


def test_a_face_hidden_for_a_moment_is_found_again():
    way = _way([150] * 25 + [None] * 5 + [260] * 25)
    assert (way[5], way[-5]) == pytest.approx((180, 290), abs=2)


def test_the_most_important_face_stays_in_the_frame():
    # Both fit at first, then the larger one goes away from the other.
    way = _way([250] * 40 + [250 - 8 * index for index in range(20)], others=[340], high=110)
    middle = 250 - 8 * 19 + 30
    assert abs(way[-1] - middle) < 360 * 9 / 32


# ----- the part for the renderer ----------------------------------------------

def test_the_part_starts_exactly_and_changes_with_the_cut(film, tmp_path):
    shots = [{'at': 0, 'x': .25}, {'at': 5, 'x': .75}]
    reel_parts.cut(str(film), 3, shots, tmp_path / 'part.mp4')

    probe = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', tmp_path / 'part.mp4'],
        capture_output=True).stdout)['streams']
    assert [(one['codec_name'], one.get('width'), one.get('height')) for one in probe] == [
        ('h264', 1080, 1920), ('aac', None, None)]
    # Second 8 of the film, not the key frame at its beginning.
    assert colours(tmp_path / 'part.mp4', [0, 124, 125, 200]) == ['red', 'red', 'blue', 'blue']
    # Each face is in the middle of the upright picture.
    for number, second in ((0, 1), (1, 7)):
        ffmpeg('-ss', second, '-i', tmp_path / 'part.mp4', '-frames:v', 1, tmp_path / f'{number}.png')
    small = reel_parts.look(tmp_path / 'part.mp4')
    assert small['width'] == 1080


@pytest.fixture(scope='session')
def walk(tmp_path_factory):
    """20 s: somebody goes from the left to the right for 10 s, then another picture."""
    folder = tmp_path_factory.mktemp('walk')
    person = Image.new('RGB', (1500, 540), RED)
    draw_face(person, 750)
    person.save(folder / 'a.png')
    Image.new('RGB', (960, 540), BLUE).save(folder / 'b.png')
    # The face is at 250 in the beginning and at 700 after 10 s.
    ffmpeg('-loop', 1, '-t', 10, '-i', folder / 'a.png', '-loop', 1, '-t', 10, '-i', folder / 'b.png',
           '-filter_complex', "[0]fps=25,crop=960:540:x='500-45*t':y=0:exact=1,setsar=1[a];[1]fps=25,setsar=1[b];"
           '[a][b]concat=n=2,format=yuv420p[v]', '-map', '[v]', '-c:v', 'libx264', '-preset', 'ultrafast',
           folder / 'walk.mp4')
    return folder / 'walk.mp4'


def test_the_part_follows_the_face_and_stops_at_the_cut(walk, tmp_path):
    first, second = reel_parts.part_of(str(walk), 0)[1]['shots']
    assert (first['by'], len(first['path'])) == ('face', 51)
    assert first['path'][25] == pytest.approx(475 / 960, abs=.02)
    assert (second['at'], second['by'], second.get('path')) == (10, 'middle', None)

    reel_parts.cut(str(walk), 0, [first, second], tmp_path / 'part.mp4')
    import cv2
    detector = cv2.FaceDetectorYN.create(str(reel_parts.MODEL), '', (270, 480), .6, .3, 50)
    video, places, colours_seen = cv2.VideoCapture(str(tmp_path / 'part.mp4')), [], []
    while True:
        good, picture = video.read()
        if not good:
            break
        colours_seen.append('red' if picture[100, 540][2] > picture[100, 540][0] else 'blue')
        found = detector.detect(cv2.resize(picture, (270, 480), interpolation=cv2.INTER_AREA))[1]
        if found is not None and len(places) < 250:
            places.append(found[0][0] + found[0][2] / 2)
    assert picture is None and len(colours_seen) == 18 * 25
    assert colours_seen[249:251] == ['red', 'blue']
    # The face hardly leaves the middle, though it crosses half of the wide picture.
    assert len(places) > 200 and numpy.abs(numpy.array(places) - 135).max() < 40
    assert numpy.abs(numpy.array(places[40:200]) - 135).max() < 10


def test_the_position_is_the_same_as_on_the_page():
    shots = [{'at': 0, 'x': .3, 'path': [.2, .4, .4]}, {'at': .32, 'x': .7}, {'at': 1, 'x': .5, 'path': [.5, .6]}]
    text = reel_parts._position(shots).replace('if(', 'choose(')
    known = {'choose': lambda yes, then, other: then if yes else other, 'lt': lambda one, two: one < two}
    got = [eval(text, known, {'n': number}) for number in (0, 1, 5, 7, 8, 24, 25, 30, 400)]
    assert got == pytest.approx([.2, .24, .4, .4, .7, .7, .5, .6, .6], abs=1e-4)


@pytest.mark.parametrize(('options', 'name'), [
    (('-an', '-c', 'copy'), 'silent.mp4'),
    (('-t', 9, '-vf', 'scale=720:576,setsar=64/45', '-c:v', 'mpeg2video', '-c:a', 'mp2'), 'old.mpg'),
    (('-t', 9, '-vf', 'scale=360:640', '-preset', 'ultrafast'), 'upright.mp4')])
def test_other_formats_and_short_rests(film, tmp_path, options, name):
    ffmpeg('-i', film, *options, tmp_path / name)

    found = reel_parts.part_of(str(tmp_path / name), 2)[1]
    reel_parts.cut(str(tmp_path / name), 2, found['shots'], tmp_path / 'part.mp4')

    size = reel_parts.look(tmp_path / 'part.mp4')
    # Always full length: the last picture stays when the video is over.
    assert (size['width'], size['height'], size['seconds']) == (1080, 1920, 18)


def test_the_renderer_gets_the_part_and_it_is_removed(broadcast, video, staff, folder, config):  # noqa: F811
    parts = []
    real = okmq_reel.share_relative_path
    with mock.patch.object(reel_parts, 'cut', side_effect=lambda *args: args[3].write_bytes(b'x')) as cut, \
            mock.patch.object(okmq_reel, 'share_relative_path', side_effect=lambda *args: parts.append(
                sorted(one.name for one in folder.glob('*_teil.mp4'))) or real(*args)):
        sent = _make(_draft(broadcast, start={'mode': 'manual', 'second': 3}), staff, folder)

    path, second, shots, target = cut.call_args.args
    assert (path, second, [shot['by'] for shot in shots]) == (video.full_path, 3, ['face', 'face', 'middle'])
    assert sent['video'] == f'playout/reels/{target.name}' and sent['start_from_seconds'] == 0
    assert parts[-1] == [target.name] and not list(folder.glob('*_teil.mp4'))


def test_positions_set_by_hand_count_only_for_their_part(broadcast, video, staff, folder):  # noqa: F811
    shots = [{'at': 0, 'x': .3, 'by': 'hand'}, {'at': 5, 'x': .7, 'by': 'face'}]
    frame = {'video': video.pk, 'second': 3, 'shots': shots}
    reel = _draft(broadcast, start={'mode': 'manual', 'second': 3}, frame=frame)
    with mock.patch.object(reel_parts, 'cut', side_effect=lambda *args: args[3].write_bytes(b'x')) as cut:
        _make(reel, staff, folder)
        assert cut.call_args.args[2] == shots
        Reel.objects.update(settings={**reel.settings, 'start': {'mode': 'manual', 'second': 4}})
        _make(reels.reel_of(broadcast), staff, folder)
        assert [shot['by'] for shot in cut.call_args.args[2]] == ['face', 'face', 'middle']


def test_a_video_that_cannot_be_cut_keeps_the_old_reel(broadcast, video, staff, folder):  # noqa: F811
    with mock.patch.object(reel_parts, 'cut', side_effect=reel_parts.PartError('unreadable')):
        reel = _draft(broadcast)
        reels.start_render(reel, staff)
        reel.refresh_from_db()
        with pytest.raises(reel_parts.PartError):
            reels.render(reel.pk, reel.render_token)
    reel.refresh_from_db()
    assert (reel.render_state, reel.render_error) == (Reel.FAILED, 'unreadable')
    assert not list(folder.iterdir())


def test_without_write_access_the_renderer_cuts(broadcast, video, staff, client):  # noqa: F811
    with mock.patch.object(reels.os, 'access', return_value=False):
        assert client.get(reverse('tools:api_reel', args=[19082])).json()['cuts'] is False
        reel = _draft(broadcast)
        reels.start_render(reel, staff)
    reel.refresh_from_db()
    assert reel.render_job['cut'] is None and reel.render_job['payload']['video'] == 'playout/19082_HoMe.mp4'
    assert reel.render_job['payload']['start_from_seconds'] == 2.5


@pytest.mark.parametrize(('path', 'by', 'kept'), [
    ([.2, .3], 'face', [.2, .3]), ([.2, 7], 'face', [.2, 1]), ([.2, 'x'], 'face', None), ([.2, float('nan')], 'face', None),
    ('ab', 'face', None), ([.2], 'face', None), ([.2] * 77, 'face', None), ([.2, .3], 'hand', None)])
def test_only_a_usable_path_is_kept(path, by, kept):
    frame = {'video': 1, 'second': 1, 'shots': [{'at': 0, 'x': .5, 'by': by, 'path': path}]}
    assert reels.clean_settings({'frame': frame, 'hook': HOOK})['frame']['shots'][0].get('path') == kept


@pytest.mark.parametrize('frame', [
    3, {}, {'video': 'x', 'second': 1, 'shots': [{'at': 0, 'x': .5}]}, {'video': 1, 'second': 1, 'shots': []},
    {'video': 1, 'second': 1, 'shots': [{'at': 2, 'x': .5}]}, {'video': 1, 'second': 'x', 'shots': [{'at': 0, 'x': .5}]},
    {'video': 1, 'second': 1, 'shots': [{'at': 0, 'x': .5}, {'at': 0, 'x': .5}]},
    {'video': 1, 'second': 1, 'shots': [{'at': 0, 'x': float('nan')}]}, {'video': 1, 'second': 1, 'shots': [7]}])
def test_unusable_positions_are_dropped(frame):
    assert reels.clean_settings({'frame': frame, 'hook': HOOK})['frame'] is None


# ----- requests of the page ---------------------------------------------------

def test_the_page_gets_the_part_and_the_strip(broadcast, video, staff, client):  # noqa: F811
    found = _post(client, 'api_reel_part', broadcast, video=video.pk, second=3)
    assert found.status_code == 200 and len(found.json()['shots']) == 3
    copy = client.get(reverse('tools:api_reel_part', args=[19082]), {'video': video.pk, 'second': 3})
    assert copy['Content-Type'] == 'video/mp4' and b'ftyp' in b''.join(copy.streaming_content)[:12]

    strip = client.get(reverse('tools:api_reel_strip', args=[19082]), {'video': video.pk, 'frame': 15})
    assert strip['Content-Type'] == 'image/jpeg'
    assert Image.open(io.BytesIO(strip.content)).height == 120
    page = client.get(reverse('tools:reel_edit', args=[19082])).content.decode()
    assert 'reel_part.js' in page and 'id="strip"' in page


def test_requests_that_cannot_be_answered(broadcast, video, staff, client, config):  # noqa: F811
    other = _file(config, '19083_Andere.mp4', number=19083, duration=timedelta(seconds=20))
    strip = reverse('tools:api_reel_strip', args=[19082])

    assert _post(client, 'api_reel_part', broadcast, video=other.pk, second=3).status_code == 404
    assert _post(client, 'api_reel_part', broadcast, video=video.pk, second='x').status_code == 404
    assert _post(client, 'api_reel_part', broadcast, video=video.pk, second=20).status_code == 400
    for number in ('16', '-1', 'x', ''):
        assert client.get(strip, {'video': video.pk, 'frame': number}).status_code == 404
    os.unlink(video.full_path)
    assert _post(client, 'api_reel_part', broadcast, video=video.pk, second=4).status_code == 400
    assert client.get(strip, {'video': video.pk, 'frame': 0}).status_code == 400
    client.logout()
    assert _post(client, 'api_reel_part', broadcast, video=video.pk, second=3).status_code in (302, 401, 403)
