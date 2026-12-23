"""The look of slideshows: backgrounds, zoom, captions, titles and the logo."""

from PIL import Image
from PIL import ImageChops
from PIL import ImageDraw
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from ok_tools.testing import create_user
from pathlib import Path
from registration.models import OrganizationConfig
from tools.models import SlideshowMedia
from tools.models import SlideshowProject
from tools.models import clean_text
from tools.services import slideshow_design as design
from tools.services.slideshow_timeline import build_timeline
from tools.services.slideshow_timeline import timeline_of
from tools.services.video_generator import VideoGenerator
import importlib
import io
import json
import pytest
import shutil
import subprocess


needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
RED, GREEN, WHITE = (200, 30, 30), (20, 160, 40), (255, 255, 255)
SIZE = (320, 180)


@pytest.fixture
def user(db, user_dict, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return create_user(user_dict, is_staff=True)


@pytest.fixture
def project(user):
    """A small slideshow that looks as before this version; the page "first" edits it."""
    project = SlideshowProject.objects.create(
        name='Fest', created_by=user, slide_duration=2, use_transitions=False, duration_mode='images',
        width=SIZE[0], height=SIZE[1], background='black', video_bitrate='4M')
    project.claim(user, 'first')
    return project


def picture(project, size=(300, 400), color=RED, name='portrait.png', **values):
    """Add a picture slide."""
    path = Path(project.media_files.model._meta.get_field('file').storage.location) / 'tools' / name
    path.parent.mkdir(exist_ok=True)
    Image.new('RGB', size, color).save(path)
    return SlideshowMedia.objects.create(
        project=project, file=f'tools/{name}', order=project.last_order() + 1, **values)


def frame(project, second=1.0):
    """One picture of the rendered video."""
    video = VideoGenerator(SlideshowProject.objects.get(pk=project.pk)).generate()
    raw = subprocess.run(
        ['ffmpeg', '-v', 'error', '-ss', str(second), '-i', str(video), '-frames:v', '1',
         '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    return Image.frombytes('RGB', SIZE, raw)


def near(color, other, tolerance=14):
    return all(abs(one - two) <= tolerance for one, two in zip(color, other))


def send(client, user, method, view, *args, **values):
    client.force_login(user)
    body = {} if method == 'get' else {'data': json.dumps(values), 'content_type': 'application/json'}
    return getattr(client, method)(
        reverse(f'tools:{view}', args=args), headers={'X-Slideshow-Editor': 'first'}, **body)


@pytest.fixture
def logo(project):
    """A green logo in the settings of the organization."""
    data = io.BytesIO()
    Image.new('RGB', (200, 100), GREEN).save(data, 'PNG')
    config = OrganizationConfig.get_config()
    config.logo_large.save('logo.png', SimpleUploadedFile('logo.png', data.getvalue()))
    return config


# --- render ---

@needs_ffmpeg
def test_background_of_a_portrait_picture(project):
    slide = picture(project)

    black = frame(project)
    assert near(black.getpixel((160, 90)), RED) and near(black.getpixel((10, 90)), (0, 0, 0))

    SlideshowProject.objects.update(background='blur')
    blurred = frame(project)
    assert near(blurred.getpixel((160, 90)), RED)
    assert near(blurred.getpixel((10, 90)), tuple(int(part * 0.6) for part in RED))

    SlideshowProject.objects.update(background='color', background_color='#14a028')
    assert near(frame(project).getpixel((10, 90)), GREEN)

    # The slide decides for itself.
    SlideshowMedia.objects.filter(pk=slide.pk).update(background='crop')
    assert near(frame(project).getpixel((10, 90)), RED)


@needs_ffmpeg
@pytest.mark.parametrize('background,edge', [
    ('black', (0, 0, 0)), ('blur', tuple(int(part * 0.6) for part in RED)), ('color', GREEN), ('crop', RED)])
def test_background_behind_a_video(project, tmp_path, background, edge):
    (tmp_path / 'tools').mkdir()
    subprocess.run(
        ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=0xc81e1e:s=300x400:d=1:r=25,format=yuv420p',
         '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
         str(tmp_path / 'tools/v.mp4')], check=True)
    SlideshowMedia.objects.create(project=project, file='tools/v.mp4', caption='Größe')
    SlideshowProject.objects.update(background=background, background_color='#14a028', zoom=True)

    shown = frame(project, 1.5)  # after its end the last picture stays

    assert near(shown.getpixel((160, 60)), RED, 25) and near(shown.getpixel((10, 60)), edge, 25)


@needs_ffmpeg
def test_zoom_goes_on_through_the_transitions_and_alternates(project, tmp_path):
    for number in range(2):
        slide = picture(project, SIZE, (0, 0, 0), name=f'{number}.png')
        image = Image.new('RGB', SIZE)
        ImageDraw.Draw(image).rectangle([60, 0, 259, 179], fill=WHITE)
        image.save(tmp_path / slide.file.name)
    SlideshowProject.objects.update(zoom=True, use_transitions=True, transition_duration=1, slide_duration=3)

    video = VideoGenerator(SlideshowProject.objects.get()).generate()
    raw = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', str(video), '-pix_fmt', 'gray', '-f', 'rawvideo', '-'],
        capture_output=True, check=True).stdout
    row = [raw[at + 90 * 320:at + 91 * 320] for at in range(0, len(raw), 320 * 180)]
    widths = [sum(line) / 255 for line in row]

    assert len(widths) == 5 * 25
    assert widths[0] == pytest.approx(200, abs=3)
    assert widths[49] == pytest.approx(200 * (1 + 0.1 * 49 / 75), abs=3)
    assert widths[-1] == pytest.approx(200, abs=3)
    # Smooth: no jump where one piece ends and the next begins.
    steps = [abs(two - one) for one, two in zip(widths, widths[1:])]
    assert max(steps) < 1.5


@needs_ffmpeg
def test_logo_stands_still_above_everything(project, logo):
    picture(project)
    picture(project, name='second.png')
    SlideshowProject.objects.update(logo_corner='top_right', use_transitions=True, transition_duration=1)

    for second in (0.5, 1.5, 2.5):
        assert near(frame(project, second).getpixel((295, 20)), GREEN)


@needs_ffmpeg
def test_title_on_a_colour_and_on_a_picture(project):
    picture(project)
    title = SlideshowMedia.objects.create(
        project=project, media_type='title', title='Übergrößen', background_color='#14a028')

    shown = frame(project)
    assert near(shown.getpixel((10, 10)), GREEN)
    assert max(shown.convert('L').get_flattened_data()) > 240

    title.file = 'tools/portrait.png'
    title.save()
    assert near(frame(project).getpixel((10, 10)), tuple(int(part * 0.55) for part in RED))


# --- drawing ---

LONG = ('Überraschungsgäste beim Straßenfest: Bürgermeisterin, Feuerwehr und Jugendgruppe größer als je, '
        'Ärztehaus und Öffentlichkeitsarbeit dabei – ein schöner Tag')


@pytest.mark.parametrize('style', ['box', 'shadow', 'large'])
@pytest.mark.parametrize('position', ['left', 'center'])
@pytest.mark.parametrize('text', [
    'Ä', LONG, 'Ẫgypten Übergröße\nÄÖÜ gjpqy', 'Donaudampfschifffahrtsgesellschaft' * 4, 'W' * 160])
def test_captions_are_never_cut_off(style, position, text):
    project = SlideshowProject(caption_style=style, caption_position=position)
    layer = design.text_layer(project, SlideshowMedia(caption=text[:160], media_type='image'), (1280, 720))

    left, top, right, bottom = layer.getchannel('A').getbbox()

    assert left >= 40 and top >= 20 and right <= 1240 and bottom <= 700


def test_text_has_at_most_two_lines_and_keeps_every_word():
    face, lines = design.fit_text(LONG, design.BOLD, 60, 900)

    assert len(lines) == 2 and ' '.join(lines) == LONG
    assert max(map(face.getlength, lines)) <= 900
    assert design.fit_text('Kurz', design.BOLD, 60, 900)[1] == ['Kurz']


def test_text_is_tidied():
    assert clean_text('  Fu\u0308r   alle \n\n Gäste \n heute ', 2) == 'Für alle\nGäste heute'
    assert clean_text('Eins\nzwei') == 'Eins zwei'


def test_a_caption_stands_above_a_logo_at_the_bottom(project, logo):
    slide = SlideshowMedia(caption='Unten', media_type='image')
    below = design.text_layer(project, slide, (1280, 720)).getchannel('A').getbbox()
    key = design.text_key(project, slide)
    project.logo_corner = 'bottom_left'

    above = design.text_layer(project, slide, (1280, 720)).getchannel('A').getbbox()

    assert above[3] < design.logo_layer(project, (1280, 720)).getchannel('A').getbbox()[1] < below[3]
    assert design.text_key(project, slide) != key


def test_logo_as_svg_and_a_broken_one(project, logo):
    project.logo_corner = 'bottom_right'
    logo.logo_large.save('logo.svg', SimpleUploadedFile('logo.svg', (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10">'
        b'<rect width="20" height="10" fill="#14a028"/></svg>')))
    assert near(design.logo_layer(project, SIZE).getpixel((290, 160))[:3], GREEN)

    logo.logo_large.save('logo.png', SimpleUploadedFile('logo.png', b'no picture'))
    assert design.logo_layer(project, SIZE) is None and design.logo_key(project) == ''


def test_photos_are_turned_as_the_camera_noted(tmp_path):
    exif = Image.Exif()
    exif[274] = 6
    Image.new('RGB', (400, 200), RED).save(tmp_path / 'turned.jpg', exif=exif)

    shown = design.compose(tmp_path / 'turned.jpg', design.Look('black', '#000000'), SIZE)

    assert near(shown.getpixel((160, 5)), RED) and near(shown.getpixel((100, 90)), (0, 0, 0))


def test_a_transparent_picture_shows_the_background(tmp_path):
    Image.new('RGBA', SIZE, (0, 0, 0, 0)).save(tmp_path / 'clear.png')

    shown = design.compose(tmp_path / 'clear.png', design.Look('color', '#14a028'), SIZE)

    assert ImageChops.difference(shown, Image.new('RGB', SIZE, GREEN)).getbbox() is None


# --- old slideshows ---

def test_old_slideshows_need_no_drawing(project):
    slides = [picture(project), picture(project, name='two.png')]
    generator = VideoGenerator(project)
    paths, _music = generator.prepare_inputs(slides)

    sources = generator.prepare_design(slides, paths, build_timeline([2, 2], 0), Path('/nowhere'))

    assert [(source.path, source.is_still, source.background, source.text) for source in sources] == [
        (path, False, 'black', None) for path in paths]
    assert generator.prepare_logo(Path('/nowhere')) is None


def test_only_new_slideshows_get_the_blurred_background():
    migration = importlib.import_module('tools.migrations.0025_slideshow_design').Migration
    added, altered = [
        operation.field.default for operation in migration.operations
        if operation.model_name == 'slideshowproject' and operation.name == 'background']

    assert (added, altered, SlideshowProject().background, SlideshowProject().transition_type) == (
        'black', 'blur', 'blur', 'fade')


# --- timeline ---

def test_titles_stay_at_the_beginning_and_the_end_when_the_slides_repeat():
    timeline = build_timeline([5, 10, 10, 5], 0, 50, opening=1, closing=1)
    assert [(item.index, item.start, item.seconds) for item in timeline.items] == [
        (0, 0, 5), (1, 5, 10), (2, 15, 10), (1, 25, 10), (2, 35, 10), (3, 45, 5)]

    # With transitions the video is still as long as the music.
    timeline = build_timeline([5, 10, 10, 5], 1, 47.3, opening=1, closing=1)
    assert timeline.items[-1].index == 3 and timeline.items[-1].end == pytest.approx(47.3)
    for one, two in zip(timeline.items, timeline.items[1:]):
        assert two.start == pytest.approx(one.end - two.transition)


def test_no_flash_before_the_closing_slide():
    timeline = build_timeline([5, 10, 5], 0, 20.5, opening=1, closing=1)

    assert [(item.index, item.seconds) for item in timeline.items] == [(0, 5), (1, 10.5), (2, 5)]


def test_music_too_short_for_the_titles_and_nothing_but_titles():
    assert build_timeline([5, 10, 5], 0, 8, opening=1, closing=1).seconds == 8
    slides = [SlideshowMedia(media_type='title') for _number in range(2)]
    assert [item.index for item in timeline_of(slides, 5, 0, 20).items] == [0, 1, 0, 1]


# --- API ---

def test_settings_of_one_slide(client, user, project):
    slide = picture(project)
    before = send(client, user, 'get', 'api_state', project.pk).json()['slides'][0]
    assert before['text'] is None and before['look']['background'] == 'black'

    state = send(client, user, 'put', 'api_slide', project.pk, slide.pk,
                 caption=' Fru\u0308hling \n im Park\nheute', background='color', background_color='#14a028',
                 zoom='out', title='ignored').json()['slides'][0]

    assert state['caption'] == 'Frühling\nim Park heute'
    assert state['look'] == {'background': 'color', 'color': '#14a028', 'zoom': 'out', 'dim': False}
    assert 'title' not in state
    shown = client.get(state['text'])
    assert (shown.status_code, Image.open(io.BytesIO(shown.content)).size) == (200, SIZE)
    project.refresh_from_db()
    assert project.edited_at


@pytest.mark.parametrize('values', [
    {'caption': 'x' * 161}, {'background': 'pink'}, {'background_color': 'red'}, {'zoom': 'none', 'caption': 5 * [1]},
    {'zoom': 'sideways'}])
def test_wrong_values_for_a_slide_are_refused(client, user, project, values):
    slide = picture(project)

    response = send(client, user, 'put', 'api_slide', project.pk, slide.pk, **values)

    assert response.status_code == 400 and response.json()['error']
    slide.refresh_from_db()
    assert (slide.caption, slide.background, slide.zoom) == ('', '', '')


def test_a_slide_can_only_be_changed_by_the_editor_and_in_its_slideshow(client, user, project):
    slide = picture(project)
    other = SlideshowProject.objects.create(name='B', created_by=user)
    other.claim(user, 'first')
    assert send(client, user, 'put', 'api_slide', other.pk, slide.pk, caption='x').status_code == 400

    project.claim(user, 'second', take=True)
    assert send(client, user, 'put', 'api_slide', project.pk, slide.pk, caption='x').status_code == 409


def test_title_slides_are_added_at_both_ends(client, user, project):
    slide = picture(project)
    SlideshowMedia.objects.update(order=0)  # as in slideshows from the first version
    send(client, user, 'post', 'api_title', project.pk, place='start')

    state = send(client, user, 'post', 'api_title', project.pk, place='end').json()

    first, middle, last = state['slides']
    assert (first['type'], middle['id'], last['type'], last['id']) == ('title', slide.pk, 'title', state['added'][0])
    assert first['duration'] == 5 and first['url'] == '' and first['look']['background'] == 'color'
    # A title slide is nothing for the library.
    done = send(client, user, 'post', 'api_make_library', project.pk, ids=[first['id'], slide.pk]).json()
    assert done['added'] == 1


def test_picture_behind_a_title(client, user, project, django_capture_on_commit_callbacks, tmp_path):
    title = SlideshowMedia.objects.create(project=project, media_type='title')
    data = io.BytesIO()
    Image.new('RGB', (40, 30), RED).save(data, 'PNG')
    url = reverse('tools:api_title_picture', args=[project.pk, title.pk])
    headers = {'X-Slideshow-Editor': 'first'}
    client.force_login(user)

    state = client.post(url, {'file': SimpleUploadedFile('a.png', data.getvalue())}, headers=headers).json()
    title.refresh_from_db()
    uploaded = tmp_path / title.file.name
    assert state['slides'][0]['look']['dim'] and uploaded.is_file()
    assert client.post(url, {'file': SimpleUploadedFile('a.mp4', b'x')}, headers=headers).status_code == 400

    library = SlideshowMedia.objects.create(file='tools/library/media/b.png', is_library=True)
    with django_capture_on_commit_callbacks(execute=True):
        assert send(client, user, 'post', 'api_title_picture', project.pk, title.pk,
                    media_id=library.pk).status_code == 200
    title.refresh_from_db()
    assert title.file.name == library.file.name and title.media_type == 'title' and not uploaded.exists()

    assert send(client, user, 'delete', 'api_title_picture', project.pk, title.pk).json()['slides'][0]['url'] == ''


def test_layers_are_only_for_staff_and_only_what_exists(client, user, project, user_dict, logo):
    slide = picture(project)
    assert client.get(reverse('tools:slideshow_layer', args=[project.pk, 'logo'])).status_code == 404
    client.force_login(user)
    for what in ('logo', slide.pk, 'nothing'):
        assert client.get(reverse('tools:slideshow_layer', args=[project.pk, what])).status_code == 404

    state = send(client, user, 'put', 'api_update_settings', project.pk, logo_corner='top_left').json()

    assert client.get(state['logo']).status_code == 200


def test_pages_show_the_design(client, user, project, logo):
    SlideshowMedia.objects.create(project=project, media_type='title', title='Willkommen (Demo)')
    client.force_login(user)

    assert 'Willkommen (Demo)' in client.get(reverse('tools:slideshow_detail', args=[project.pk])).content.decode()
    assert client.get(reverse('tools:slideshow_edit', args=[project.pk])).context['has_logo']


def test_a_copy_keeps_the_design(user, project):
    picture(project, caption='Text', zoom='in', background='crop')
    SlideshowProject.objects.update(background='color', zoom=True, logo_corner='top_left')

    copy = SlideshowProject.objects.get(pk=project.pk).copy_for(user)

    assert (copy.background, copy.zoom, copy.logo_corner) == ('color', True, 'top_left')
    slide = copy.media_files.get()
    assert (slide.caption, slide.zoom, slide.background) == ('Text', 'in', 'crop')


# --- deleted accounts ---

def test_slideshows_outlive_the_account_of_their_author(client, project, user, user_dict):
    colleague = create_user({**user_dict, 'email': 'colleague@example.com'}, is_staff=True)
    slide = picture(project)
    user.delete()

    project.refresh_from_db()
    assert project.created_by is None and SlideshowMedia.objects.filter(pk=slide.pk).exists()
    assert project.author_name
    client.force_login(colleague)
    for view, args in (('slideshow_list', []), ('slideshow_detail', [project.pk]), ('slideshow_edit', [project.pk])):
        assert client.get(reverse(f'tools:{view}', args=args)).status_code == 200
    # Without an author only an administrator deletes it.
    assert client.delete(reverse('tools:api_delete', args=[project.pk])).status_code == 403
    colleague.is_superuser = True
    colleague.save()
    assert client.delete(reverse('tools:api_delete', args=[project.pk])).status_code == 200
