"""Advice for the titles on a video: a calm place, and whether they can be read."""

from .test_titles import SIZE
from .test_titles import TEXTS
from .test_titles import film  # noqa: F401  (needed by job)
from .test_titles import job  # noqa: F401
from django.urls import reverse
from PIL import Image
from PIL import ImageDraw
from PIL import ImageFilter
from PIL import ImageFont
from tools.models import TitleClip
from tools.services import kept
from tools.services import title_frames
from tools.services import titles
from tools.services.slideshow_design import FONTS
from unittest import mock
import pytest
import subprocess
import tempfile
import time


SMALL = (640, 360)
SHORT = {**TEXTS, 'title': 'Vereinsporträt'}


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch):
    """No frames of other tests or of the installation."""
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))


def scene(shift=0, brightness=110):
    """A soft picture with film grain, like a view with little contrast."""
    picture = Image.linear_gradient('L').resize(SMALL).point(lambda value: brightness - 30 + value // 5)
    picture = Image.blend(picture, Image.effect_noise(SMALL, 20), .15)
    draw = ImageDraw.Draw(picture)
    draw.ellipse((260 + shift, 90, 380 + shift, 250), fill=brightness + 40)
    return picture.filter(ImageFilter.GaussianBlur(1.5)).convert('RGB')


def author_title(picture, box, text='Ein Film von Erika Musterfrau'):
    """Titles of the author, as large as the box is high."""
    face = ImageFont.truetype(str(FONTS / 'Roboto-Bold.ttf'), box[3] - box[1])
    draw = ImageDraw.Draw(picture)
    draw.text((box[0], box[1]), text, font=face, fill='white')
    return draw.textbbox((box[0], box[1]), text, font=face)


def save(pictures, folder):
    frames = []
    for number, picture in enumerate(pictures):
        path = folder / f'{number}.jpg'
        picture.save(path, quality=88)
        frames.append((number / title_frames.RATE, path))
    return frames


def part_of(look='plate', **group):
    part = titles.clean_design({'start': titles.looks()[look]['part']})['start']
    part['groups'][0].update({'at': 1.0, 'seconds': 5.0, **group})
    return part


def meets(found, place, box):
    """Whether an offered place touches a box in pixels of the small frame."""
    left, top = place['left'] * 6.4, place['top'] * 3.6
    return (left < box[2] and box[0] < left + found['width'] * 6.4
            and top < box[3] and box[1] < top + found['height'] * 3.6)


# --- a calm place ---

@pytest.mark.parametrize('look', ['plate', 'line', 'card', 'band'])
@pytest.mark.parametrize('where', [(40, 300, 0, 325), (300, 290, 0, 310), (40, 24, 0, 50), (150, 250, 0, 262)])
@pytest.mark.parametrize('visible', [range(14), range(6, 9)])
def test_titles_of_the_author_are_not_covered(look, where, visible, tmp_path):
    pictures, box = [scene(4 * number) for number in range(14)], None
    for number in visible:
        box = author_title(pictures[number], where)
    found = title_frames.find_places(
        part_of(look), 0, SHORT, 'start', 60, save(pictures, tmp_path), SIZE)
    assert found['places'] and not found['busy']
    for place in found['places'][:1]:
        assert not meets(found, place, box)
        assert place['top'] >= titles.MARGIN and place['top'] + found['height'] <= 100 - titles.MARGIN + .01
        if look != 'band':
            assert place['left'] >= titles.MARGIN and place['left'] + found['width'] <= 100 - titles.MARGIN + .01


def test_a_calm_place_is_left_alone(tmp_path):
    frames = save([scene()] * 14, tmp_path)
    assert title_frames.find_places(part_of(), 0, SHORT, 'start', 60, frames, SIZE)['already']
    pictures = [scene() for _number in range(14)]
    for picture in pictures:
        author_title(picture, (40, 300, 0, 325))
    assert not title_frames.find_places(
        part_of(), 0, SHORT, 'start', 60, save(pictures, tmp_path), SIZE)['already']


def test_other_texts_stay_free_only_while_they_are_visible(tmp_path):
    frames = save([scene()] * 40, tmp_path)
    part = part_of('text')
    first, second = part['groups']
    first.update(x=50, ax=.5, y=95, ay=1)
    second.update(x=50, ax=.5, y=94, ay=1, at=1.0, seconds=5.0)
    found = title_frames.find_places(part, 0, SHORT, 'start', 60, frames, SIZE)
    other = titles.draw_group(second, part['lines'], SHORT, SIZE)
    x, y = (value / 3 for value in other.place(second, SIZE))
    assert not found['already']
    assert not any(meets(found, place, (x, y, x + other.width / 3, y + other.height / 3)) for place in found['places'])
    second['at'] = 10.0
    assert title_frames.find_places(part, 0, SHORT, 'start', 60, frames, SIZE)['already']


def test_a_picture_that_is_busy_everywhere(tmp_path):
    noise = Image.effect_noise((160, 90), 120).resize(SMALL, Image.Resampling.NEAREST).convert('RGB')
    found = title_frames.find_places(part_of(), 0, SHORT, 'start', 60, save([noise] * 6, tmp_path), SIZE)
    assert found['busy'] and found['places'] and not found['already']


def test_nothing_to_place(tmp_path):
    frames = save([scene()], tmp_path)
    assert title_frames.find_places(part_of(), 0, dict.fromkeys(titles.LINES, ''), 'start', 60, frames, SIZE) is None


# --- readable or not ---

@pytest.mark.parametrize('style, color, brightness, hard', [
    ('plain', '#ffffff', 215, True), ('plain', '#ffffff', 40, False), ('plain', '#101820', 40, True),
    ('plain', '#101820', 190, False), ('shadow', '#ffffff', 120, False), ('outline', '#ffffff', 215, False),
    ('plate', '#ffffff', 215, False), ('plate', '#101820', 100, True)])
def test_hard_to_read(style, color, brightness, hard, tmp_path):
    part = part_of(style=style)
    for line in part['lines'].values():
        line['color'] = color
    frames = save([scene(brightness=brightness)] * 14, tmp_path)
    found = title_frames.hard_to_read(part, SHORT, 'start', 60, frames)
    assert bool(found) is hard
    if hard:
        assert found[0]['lines'] == list(titles.LINES) and found[0]['remedy']
        part['groups'][0].update(found[0]['remedy'])
        assert part['groups'][0]['style'] == 'plate'
        assert titles.clean_design({'start': part})['start']['groups'] == part['groups']
        assert not title_frames.hard_to_read(part, SHORT, 'start', 60, frames)


def test_only_the_time_of_the_text_counts(tmp_path):
    frames = save([scene(brightness=40)] * 14 + [scene(brightness=215)] * 14, tmp_path)
    part = part_of(style='plain')
    assert not title_frames.hard_to_read(part, SHORT, 'start', 60, frames)
    part['groups'][0]['at'] = 8.0
    assert title_frames.hard_to_read(part, SHORT, 'start', 60, frames)


def test_every_look_can_be_read_on_a_usual_picture(tmp_path):
    frames = save([scene()] * 14, tmp_path)
    for look in titles.looks():
        assert not title_frames.hard_to_read(part_of(look), SHORT, 'start', 60, frames), look


def test_no_plate_helps_a_grey_text(tmp_path):
    part = part_of(style='plain')
    part['lines']['title']['color'], part['lines']['subtitle']['color'] = '#ffffff', '#101820'
    found = title_frames.hard_to_read(part, SHORT, 'start', 60, save([scene(brightness=215)] * 14, tmp_path))
    assert found[0]['remedy'] is None


# --- requests ---

@pytest.fixture
def titled(tmp_path):
    """Ten seconds with titles of the author at the bottom left, and a light end."""
    picture = scene().resize(SIZE)
    author_title(picture, (120, 900, 0, 980))
    picture.save(tmp_path / 'a.png')
    Image.new('RGB', SIZE, '#f0f0f0').save(tmp_path / 'b.png')
    path = tmp_path / 'titled.mp4'
    subprocess.run([
        'ffmpeg', '-y', '-v', 'error', '-loop', '1', '-t', '5', '-i', str(tmp_path / 'a.png'),
        '-loop', '1', '-t', '5', '-i', str(tmp_path / 'b.png'), '-filter_complex', 'concat', '-r', '25',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(path)], check=True)
    return path


def test_the_editor_gets_advice(job, titled):  # noqa: F811
    video = job.folder / '4711.mp4'
    video.unlink()
    video.symlink_to(titled)
    design = titles.default_design()
    design['end']['groups'][0].update(style='plain', at=4.0, seconds=3.0)

    found = job.post('place', design=design, part='start', line='title').json()
    assert not found['already'] and found['places']
    assert not meets(found, found['places'][0], (40, 300, 500, 330))
    parts = job.post('readable', design=design).json()['parts']
    assert parts['start'] == [] and parts['end'][0]['remedy']['style'] == 'plate'
    # The frames are taken from the video once; in a short one both parts have the same.
    with mock.patch('media_files.rendering.ffmpeg.still_frames') as again:
        job.post('place', design=design, part='start', line='title')
        job.post('readable', design=design)
    again.assert_not_called()
    assert len(list((job.folder / title_frames.FOLDER).iterdir())) == 1


def test_requests_that_cannot_be_answered(job, client):  # noqa: F811
    design = titles.default_design()
    assert job.post('place', design=design, part='start', line='nothing').status_code == 404
    assert job.post('place', design=design, part='middle', line='title').status_code == 404
    assert job.post('place', design=design, part='intro', line='title').status_code == 404
    design['texts'] = dict.fromkeys(titles.LINES, '')
    assert job.post('place', design=design, part='start', line='title').status_code == 400
    TitleClip.objects.all().delete()
    design['clips']['intro'], design['where']['start'] = 5, 'clip'
    assert list(job.post('readable', design=design).json()['parts']) == ['end']
    (job.folder / '4711.mp4').unlink()
    assert job.post('readable', design=design).json() == {'parts': {}}
    client.logout()
    assert client.post(reverse('tools:titles_place', args=[4711])).status_code in (302, 401, 403)


def test_old_frames_are_removed(film, tmp_path):  # noqa: F811
    from media_files.rendering import ffmpeg
    from tools.rendering.presets import load_encode_preset
    import os

    old = tmp_path / title_frames.FOLDER / 'old'
    old.mkdir(parents=True)
    (old / '0001.jpg').write_bytes(b'x')
    before = time.time() - kept.KEEP - 60
    os.utime(old, (before, before))
    encode = load_encode_preset('1080p25_9000k')
    frames = title_frames.frames_of(str(film), encode, 'end', ffmpeg._picture_seconds(str(film)))
    assert 19 <= len(frames) <= 21 and frames[0][0] == 0 and not old.exists()
