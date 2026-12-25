"""Titles on a video: the design, the drawing, the finished video and the editor."""

from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from licenses.models import License
from media_files.models import FileOperation
from media_files.models import MediaFilesConfig
from media_files.models import StorageLocation
from media_files.models import VideoFile
from media_files.rendering import ffmpeg
from media_files.tasks import render_video_task
from ok_tools.testing import create_license
from pathlib import Path
from PIL import Image
from PIL import ImageChops
from tools.models import TitleClip
from tools.models import TitleSet
from tools.models import VideoTitles
from tools.rendering.presets import load_encode_preset
from tools.services import titles
from unittest import mock
import copy
import importlib
import io
import json
import pytest
import subprocess


SIZE = (1920, 1080)
LONG = ('Eröffnung der großen Sonderausstellung zur Geschichte der Stadtbibliothek '
        'mit Gästen aus der ganzen Region')
TEXTS = {'title': LONG, 'subtitle': 'Ein Rundgang', 'responsibility': 'Sendeverantwortung: Max Mustermann',
         'channel': 'OK Beispielstadt, 2026'}


@pytest.fixture(scope='module')
def film(tmp_path_factory):
    """Ten grey seconds with sound."""
    path = tmp_path_factory.mktemp('film') / 'film.mp4'
    subprocess.run([
        'ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=gray:size=1920x1080:rate=25',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '10',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(path)], check=True)
    return path


@pytest.fixture
def job(film, tmp_path, settings, admin_client, user, license_dict):
    """A license with its video, and the addresses of the editor."""
    settings.TOOLS_ENABLED = True
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    TitleSet.objects.all().delete()
    TitleClip.objects.all().delete()
    config = MediaFilesConfig.get_config()
    config.overlay_rendering_enabled = True
    config.save()
    storage = StorageLocation.objects.create(name='s', path=str(tmp_path), storage_type='CUSTOM')

    def add(number):
        item = create_license(user.profile, license_dict)
        License.objects.filter(pk=item.pk).update(number=number, title=f'Sendung {number}', subtitle='')
        (tmp_path / f'{number}.mp4').symlink_to(film)
        return VideoFile.objects.create(
            number=number, filename=f'{number}.mp4', file_path=f'{number}.mp4', storage_location=storage,
            is_available=True)

    video = add(4711)

    class Job:
        add_video = staticmethod(add)
        folder = tmp_path

        @staticmethod
        def url(what):
            return reverse(f'tools:titles_{what}', args=[4711])

        @staticmethod
        def post(what, url=None, **data):
            return admin_client.post(url or Job.url(what), json.dumps(data), content_type='application/json')

    Job.video = video
    return Job


# --- design ---

@pytest.mark.parametrize('raw', [
    None, [], 'x', {}, {'start': None, 'end': 3}, {'texts': ['a'], 'start': {'groups': 'x', 'lines': []}},
    {'start': {'groups': [{'lines': ['title', 'title', 'nothing'], 'x': 'nan', 'scale': 1e9}]}},
    {'start': {'groups': [{'x': float('inf'), 'lines': None}, None, 5]}}])
def test_any_input_becomes_a_design_that_can_be_drawn(raw):
    design = titles.clean_design(raw)
    json.dumps(design, allow_nan=False)
    for which in titles.ALL_PARTS:
        assert sorted(key for group in design[which]['groups'] for key in group['lines']) == sorted(titles.LINES)
        titles.draw_part(design[which], TEXTS, (640, 360))


def test_a_design_survives_cleaning():
    for look in titles.looks().values():
        design = titles.clean_design({'start': look['part'], 'end': look['part'], 'texts': {'title': 'Neu'}})
        assert titles.clean_design(design) == design


def test_adopting_a_look_keeps_texts_and_switched_off_lines():
    own = titles.default_design()
    own['texts'], own['start']['lines']['title']['on'] = {'title': 'Eigener'}, False
    look = titles.clean_design({'start': titles.looks()['band']['part'], 'texts': {'title': 'Fremder'}})
    result = titles.adopt(look, own)
    assert result['texts'] == {'title': 'Eigener'}
    assert not result['start']['lines']['title']['on'] and result['end']['lines']['title']['on']
    assert result['start']['groups'] == look['start']['groups']
    assert look['start']['lines']['title']['on']


# --- drawing ---

@pytest.mark.parametrize('look', titles.looks())
def test_a_long_title_is_complete_and_inside_the_frame(look):
    part, found = titles.looks()[look]['part'], []
    part = titles.clean_design({'start': part})['start']
    wrap = titles._wrap

    def noting(text, face, width):
        rows = wrap(text, face, width)
        found.append((text, rows, max(map(face.getlength, rows)), width))
        return rows

    with mock.patch.object(titles, '_wrap', noting):
        drawings = titles.draw_part(part, TEXTS, SIZE)
    # The last attempt is the drawn one.
    _text, rows, widest, width = [item for item in found if item[0] == LONG][-1]
    assert ' '.join(rows) == LONG and widest <= width
    for group, drawing in zip(part['groups'], drawings):
        x, y = drawing.place(group, SIZE)
        assert x >= 0 and y >= 0 and x + drawing.width <= SIZE[0] and y + drawing.height <= SIZE[1]


def test_a_line_that_is_off_or_empty_closes_the_gap():
    part = titles.default_design()['start']
    whole = titles.draw_part(part, TEXTS, SIZE)[0]
    less = copy.deepcopy(part)
    less['lines']['subtitle']['on'] = False
    off = titles.draw_part(less, TEXTS, SIZE)[0]
    empty = titles.draw_part(part, {**TEXTS, 'subtitle': ' '}, SIZE)[0]
    assert [key for key, *_edges in off.rows] == ['title', 'responsibility', 'channel']
    assert off.height == empty.height < whole.height


def test_nothing_is_drawn_without_text():
    design = titles.default_design()
    assert not titles.has_text(design, dict.fromkeys(titles.LINES, ''))
    assert titles.has_text(design, TEXTS)


@pytest.mark.parametrize('duration', [2, 8, 3600])
def test_start_and_end_do_not_meet(duration):
    group = titles.default_design()['start']['groups'][0]
    late = titles.default_design()['end']['groups'][0]
    begin, seconds = titles.span(group, 'start', duration)
    assert begin >= 0 and begin + seconds <= duration / 2 + .001 or duration > 100
    begin, seconds = titles.span(late, 'end', duration)
    assert begin >= duration / 2 - .001 and begin + seconds <= duration + .001


# --- the finished video ---

def _frame(path, second) -> Image.Image:
    data = subprocess.run(
        ['ffmpeg', '-v', 'error', '-ss', str(second), '-i', str(path), '-frames:v', '1', '-f', 'image2pipe',
         '-c:v', 'png', '-'], check=True, capture_output=True).stdout
    return Image.open(io.BytesIO(data)).convert('L')


def _changed(path, second):
    """Box of what differs from the grey picture."""
    frame = _frame(path, second)
    plain = Image.new('L', frame.size, frame.getpixel((5, 5)))
    return ImageChops.difference(frame, plain).point(lambda value: 255 * (value > 40)).getbbox()


def test_the_video_shows_the_titles_where_the_editor_does(film, tmp_path):
    design = titles.default_design()
    group = design['start']['groups'][0]
    group.update(x=37.3, y=41.7, width=50, ax=0, ay=0, plate='#000000', opacity=100, at=1, seconds=2, effect='fade')
    design['end'] = copy.deepcopy(design['start'])
    design['end']['groups'][0].update(at=3)
    found, blurs = titles.pictures(design, TEXTS, SIZE, 10, tmp_path, titles.PARTS)
    out = tmp_path / 'out.mp4'
    ffmpeg.render_plain_encode(main_video=str(film), output_mp4=str(out), encode=load_encode_preset('1080p25_9000k'),
                               pictures=found, blurs=blurs)

    drawing = titles.draw_part(design['start'], TEXTS, SIZE)[0]
    wanted = (.373 * 1920, .417 * 1080, .373 * 1920 + drawing.width, .417 * 1080 + drawing.height)
    shown = _changed(out, 2)
    assert max(abs(is_ - should) for is_, should in zip(shown, wanted)) <= 2, (shown, wanted)
    assert _changed(out, 8) == shown
    assert [_changed(out, second) for second in (.5, 5, 9.5)] == [None, None, None]
    for stream in 'va':
        assert abs(_length(out, stream) - 10) < .05


def _length(path, stream) -> float:
    return float(subprocess.run(
        ['ffprobe', '-v', 'error', '-select_streams', stream, '-show_entries', 'stream=duration', '-of',
         'csv=p=0', str(path)], check=True, capture_output=True, text=True).stdout.strip())


def test_a_video_without_sound_keeps_its_length(film, tmp_path):
    silent, out = tmp_path / 'silent.mp4', tmp_path / 'out.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(film), '-t', '3', '-an', '-c:v', 'copy', str(silent)], check=True)
    ffmpeg.render_plain_encode(
        main_video=str(silent), output_mp4=str(out), encode=load_encode_preset('1080p25_9000k'))
    assert abs(_length(out, 'v') - 3) < .1 and abs(_length(out, 'a') - 3) < .3


# --- editor ---

def test_the_page_opens_with_the_texts_of_the_license(job, admin_client):
    response = admin_client.get(reverse('tools:video_render', args=[job.video.pk]), follow=True)
    start = response.context['start']
    assert response.redirect_chain[0][0] == job.url('editor')
    assert start['texts']['title'] == 'Sendung 4711' and start['revision'] == 0 and abs(start['seconds'] - 10) < .1
    assert start['many'] == [] and not response.context['problem']


def test_a_missing_file_is_named_on_the_page(job, admin_client):
    (job.folder / '4711.mp4').unlink()
    response = admin_client.get(job.url('editor'))
    assert response.status_code == 200 and response.context['problem']
    assert job.post('render', design=titles.default_design()).status_code == 400


def test_only_staff(job, client, user):
    client.force_login(user)
    assert client.get(job.url('editor')).status_code == 403
    assert client.get(job.url('frame')).status_code == 403
    assert client.post(reverse('tools:titles_many')).status_code == 403
    assert client.get(reverse('tools:titles_look', args=['plate'])).status_code == 403


def test_the_design_is_kept_and_an_old_page_refused(job, admin_client):
    design = titles.default_design()
    design['texts'] = {'title': 'Anders'}
    assert job.post('save', design=design, revision=0).json() == {'revision': 1}
    assert admin_client.get(job.url('editor')).context['start']['design'] == design
    answer = job.post('save', design=titles.default_design(), revision=0)
    assert answer.status_code == 409 and answer.json()['code'] == 'changed'
    assert VideoTitles.objects.get().design == design
    assert License.objects.get(number=4711).title == 'Sendung 4711'


def test_pictures_for_the_page(job, admin_client):
    answer = job.post('draw', design=titles.default_design(), part='start').json()
    assert [row[0] for row in answer['groups'][0]['rows']] == ['title', 'responsibility', 'channel']
    assert answer['groups'][0]['picture'].startswith('data:image/png;base64,')
    assert job.post('draw', design=titles.default_design(), part='middle').status_code == 404
    for url in (job.url('frame') + '?t=2', job.url('frame') + '?t=99', job.url('strip') + '?part=end'):
        response = admin_client.get(url)
        assert response['Content-Type'] == 'image/jpeg' and Image.open(io.BytesIO(response.content)).width >= 1280
    strip = Image.open(io.BytesIO(response.content)).convert('L')
    assert all(strip.getpixel((x, 20)) > 60 for x in (10, strip.width // 2, strip.width - 10))
    for look in titles.looks():
        assert admin_client.get(reverse('tools:titles_look', args=[look])).status_code == 200
    assert admin_client.get(job.url('frame') + '?t=x').status_code == 404


def test_a_sample_has_the_titles_and_a_second_around_them(job, tmp_path):
    design = titles.default_design()
    design['start']['groups'][0].update(at=2, seconds=2, plate='#000000', opacity=100)
    response = job.post('sample', design=design, part='start')
    path = tmp_path / 'sample.mp4'
    path.write_bytes(response.content)
    assert response['Content-Type'] == 'video/mp4' and abs(_length(path, 'v') - 4) < .1
    assert _changed(path, 2) and not _changed(path, .5)
    for line in design['start']['lines'].values():
        line['on'] = False
    assert job.post('sample', design=design, part='start').status_code == 400


def test_the_new_version_is_made_once(job, django_capture_on_commit_callbacks):
    design = titles.default_design()
    with mock.patch.object(render_video_task, 'delay') as delay:
        assert job.post('render', design=design).json()['running']
        assert job.post('render', design=design).status_code == 409
    delay.assert_called_once()
    operation = FileOperation.objects.get(operation_type='RENDER')
    assert operation.details['titles']['texts']['title'] == 'Sendung 4711'
    render_video_task(operation.pk)
    operation.refresh_from_db()
    assert (operation.status, operation.error_message) == ('SUCCESS', '')
    made = job.folder / operation.video_file.file_path
    assert made.name == '4711_v1.mp4' and _changed(made, 3) and not _changed(made, 5)
    assert (job.folder / '4711.mp4').exists()

    # The copying for the plan moves the file, and its operation is gone.
    FileOperation.objects.all().delete()
    state = job.post('render', url=reverse('tools:titles_many'), action='nothing', numbers=[4711])
    assert state.status_code == 404
    from tools.titles_api import _Job
    from tools.titles_api import _state
    assert _state(_Job(4711))['last']['name'] == '4711_v1.mp4'


def test_nothing_to_show_is_refused(job):
    design = titles.default_design()
    for which in titles.PARTS:
        for line in design[which]['lines'].values():
            line['on'] = False
    assert job.post('render', design=design).status_code == 400
    assert not FileOperation.objects.filter(operation_type='RENDER').exists()


# --- several videos ---

def _choose(client, videos):
    return client.post(reverse('admin:media_files_videofile_changelist'), {
        'action': 'titles_action', '_selected_action': [video.pk for video in videos]})


def test_the_command_opens_the_editor_for_one_and_for_several(job, admin_client):
    second = job.add_video(4712)
    assert _choose(admin_client, [job.video]).url == '/tools/titles/4711/'
    response = _choose(admin_client, [job.video, second])
    assert 'numbers=' in response.url
    entries = admin_client.get(response.url).context['start']['many']
    assert {entry['number'] for entry in entries} == {4711, 4712}


def test_the_command_names_videos_without_a_license(job, admin_client):
    lost = VideoFile.objects.create(
        number=99, filename='99.mp4', file_path='99.mp4', storage_location=job.video.storage_location)
    response = _choose(admin_client, [lost])
    assert '99' in ' '.join(str(message) for message in get_messages(response.wsgi_request))


def test_one_look_for_all_and_all_videos_at_once(job, admin_client):
    job.add_video(4712)
    job.add_video(4713)
    (job.folder / '4713.mp4').unlink()
    own = titles.default_design()
    own['texts'], own['start']['lines']['title']['on'] = {'title': 'Eigener'}, False
    VideoTitles.objects.create(number=4712, design=own, revision=3)
    look = titles.clean_design({'start': titles.looks()['band']['part']})
    many = reverse('tools:titles_many')
    job.post('', url=many, action='adopt', numbers=[4711, 4712, 4713], design=look, **{'except': 4711})
    assert not VideoTitles.objects.filter(number=4711).exists()
    saved = VideoTitles.objects.get(number=4712)
    assert saved.revision == 4 and saved.design['texts'] == {'title': 'Eigener'}
    assert saved.design['start']['groups'][0]['style'] == 'full'
    assert not saved.design['start']['lines']['title']['on']

    with mock.patch.object(render_video_task, 'delay') as delay:
        answer = job.post('', url=many, action='render', numbers=[4711, 4712, 4713]).json()
    assert delay.call_count == 2
    assert [item['number'] for item in answer['refused']] == [4713]
    assert [item['state'] for item in answer['videos']] == ['running', 'running', '']
    stored = FileOperation.objects.get(details__license_number=4712).details['titles']
    assert stored['design'] == saved.design


def test_open_by_numbers(job, admin_client):
    job.add_video(4712)
    page = reverse('tools:video_render_select')
    assert admin_client.get(page).status_code == 200
    assert admin_client.get(page, {'numbers': '4711'}).url == '/tools/titles/4711/'
    assert admin_client.get(page, {'numbers': '4712, 4711'}).url == '/tools/titles/4712/?numbers=4712,4711'
    assert admin_client.get(page, {'numbers': '5'}).context['error']


@pytest.mark.parametrize('path', ['', 'jobs/'])
def test_the_other_pages_open(job, admin_client, path):
    with mock.patch.object(render_video_task, 'delay'):
        job.post('render', design=titles.default_design())
    assert admin_client.get('/tools/video-render/' + path, follow=True).status_code == 200


def test_script_names_only_elements_of_the_page():
    import re
    base = Path(titles.__file__).parents[1]
    script = (base / 'static/tools/titles_editor.js').read_text(encoding='utf-8')
    page = (base / 'templates/tools/titles_editor.html').read_text(encoding='utf-8')
    assert {name for name in re.findall(r"(?:byId|manage)\('(\w+)'", script) if f'id="{name}"' not in page} == {'titlesStart'}
    words = page[page.index('window.titlesWords'):]
    assert not [word for word in re.findall(r'words\.(\w+)', script) if f'{word}:' not in words]


# --- clips and sets ---

@pytest.fixture
def clip(job, admin_client, tmp_path):
    """A clip of three dark seconds, uploaded like in the browser."""
    path = tmp_path / 'vorspann.mp4'
    subprocess.run([
        'ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=0x303030:size=1280x720:rate=30', '-t', '3',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(path)], check=True)
    response = _upload(admin_client, path.read_bytes(), 'vorspann.mp4')
    assert response.status_code == 201, response.content
    assert response.json()['clips'][0]['name'] == 'vorspann'
    return TitleClip.objects.get()


def _upload(client, content, name):
    return client.post(reverse('tools:titles_clips'), {'file': SimpleUploadedFile(name, content)})


def _with_clip(clip, where='clip'):
    design = titles.default_design()
    design['clips']['intro'], design['where']['start'] = clip.pk, where
    design['intro']['groups'][0].update(at=.5, seconds=2, plate='#000000', opacity=100)
    return design


def test_which_parts_show_the_texts():
    design = titles.default_design()
    assert titles.shown_parts(design) == ['start', 'end']
    design['where'] = {'start': 'clip', 'end': 'clip'}
    assert titles.shown_parts(design) == ['start', 'end']  # nothing to put them on
    design['clips'] = {'intro': 1, 'outro': 2}
    assert titles.shown_parts(design) == ['intro', 'outro']
    design['where'] = {'start': 'both', 'end': 'video'}
    assert titles.shown_parts(design) == ['intro', 'start', 'end']


def test_a_clip_is_put_before_the_video(job, clip):
    with mock.patch.object(render_video_task, 'delay'):
        assert job.post('render', design=_with_clip(clip)).status_code == 200
    operation = FileOperation.objects.get(operation_type='RENDER')
    render_video_task(operation.pk)
    operation.refresh_from_db()
    assert (operation.status, operation.error_message) == ('SUCCESS', '')
    made = job.folder / operation.video_file.file_path
    assert abs(_length(made, 'v') - 13) < .05 and abs(_length(made, 'a') - 13) < .05
    # The titles are on the clip, the start of the video has none, its end has them.
    assert [bool(_changed(made, second)) for second in (.2, 1.5, 2.9, 5, 9)] == [False, True, False, False, True]


def test_frames_and_sample_of_a_clip(job, admin_client, clip, tmp_path):
    query = f'?part=intro&clip={clip.pk}'
    for what in ('frame', 'strip'):
        assert admin_client.get(job.url(what) + query + '&t=1')['Content-Type'] == 'image/jpeg'
        assert admin_client.get(job.url(what) + '?part=intro').status_code == 404
        assert admin_client.get(job.url(what) + '?part=intro&t=1&clip=99999').status_code == 400
    path = tmp_path / 'sample.mp4'
    path.write_bytes(job.post('sample', design=_with_clip(clip), part='intro').content)
    assert abs(_length(path, 'v') - 3) < .1 and _changed(path, 1.5)


def test_only_short_videos_become_clips(job, admin_client, film):
    assert _upload(admin_client, b'no video', 'a.mp4').status_code == 400
    assert _upload(admin_client, b'no video', 'a.exe').status_code == 400
    with mock.patch('tools.title_sets_api.LONGEST_CLIP', 5):
        assert '5' in _upload(admin_client, film.read_bytes(), 'lang.mp4').json()['error']
    assert not TitleClip.objects.exists()
    assert not [path for path in (job.folder / 'media').rglob('*') if path.is_file()]


def test_a_clip_that_is_needed_stays(job, admin_client, clip):
    url, path = reverse('tools:titles_clip', args=[clip.pk]), Path(clip.file.path)
    used = TitleSet.objects.create(name='Magazin', design=_with_clip(clip))
    assert 'Magazin' in admin_client.delete(url).json()['error']
    used.delete()
    job.post('save', design=_with_clip(clip), revision=0)
    answer = admin_client.delete(url)
    assert answer.status_code == 409 and '4711' in answer.json()['error'] and path.exists()
    assert admin_client.delete(url + '?sure=1').status_code == 200 and not path.exists()
    # The video that has chosen it cannot be made without it.
    answer = job.post('render', design=_with_clip(clip))
    assert answer.status_code == 400 and answer.json()['error']
    assert admin_client.get(job.url('editor')).status_code == 200


def test_sets_are_shared_and_have_no_texts(job, admin_client):
    design = titles.default_design()
    design['texts'] = {'title': 'Nur hier'}
    design['end']['lines']['channel']['on'] = False
    url = reverse('tools:titles_sets')
    created = job.post('', url=url, name=' Magazin ', design=design)
    assert created.status_code == 201
    entry = created.json()['sets'][0]
    assert entry['name'] == 'Magazin' and entry['design']['texts'] == {}
    assert not entry['design']['end']['lines']['channel']['on']
    assert job.post('', url=url, name='magazin', design=design).status_code == 400
    assert job.post('', url=url, name=' ', design=design).status_code == 400
    assert admin_client.get(entry['picture'])['Content-Type'] == 'image/png'

    other = TitleSet.objects.create(name='Alt', is_default=True)
    one = reverse('tools:titles_set', args=[entry['id']])
    job.post('', url=one, default=True, name='Neu')
    other.refresh_from_db()
    assert not other.is_default
    # A video nobody has worked on starts with the default set.
    assert admin_client.get(job.url('editor')).context['start']['design'] == entry['design']
    assert admin_client.delete(one).json()['sets'][0]['name'] == 'Alt'


def test_a_set_with_a_clip_has_a_picture(job, admin_client, clip):
    item = TitleSet.objects.create(name='Mit Clip', design=_with_clip(clip))
    picture = Image.open(io.BytesIO(admin_client.get(reverse('tools:titles_set_picture', args=[item.pk])).content))
    assert picture.getpixel((5, 5)) == (48, 48, 48, 255)


def test_one_command_makes_three_videos_with_a_set(job, admin_client, clip):
    videos = [job.video, job.add_video(4712), job.add_video(4713)]
    own = titles.default_design()
    own['texts'], own['intro']['lines']['title']['on'] = {'title': 'Eigener'}, False
    VideoTitles.objects.create(number=4712, design=own, revision=1)
    item = TitleSet.objects.create(name='Mit Clip', design=_with_clip(clip))

    response = admin_client.post(reverse('admin:media_files_videofile_changelist'), {
        'action': 'titles_set_action', '_selected_action': [video.pk for video in videos]})
    page = admin_client.get(response.url)
    assert page.context['choices'][0]['id'] == str(item.pk)
    assert [bool(video['off']) for video in page.context['videos']].count(True) == 1

    many = reverse('tools:titles_many')
    numbers = page.context['start']['numbers']
    assert job.post('', url=many, action='set', set='nothing', numbers=numbers).status_code == 400
    with mock.patch.object(render_video_task, 'delay') as delay:
        answer = job.post('', url=many, action='set', set=str(item.pk), numbers=numbers).json()
    assert delay.call_count == 3 and not answer['refused']
    saved = VideoTitles.objects.get(number=4712)
    assert saved.design['texts'] == {'title': 'Eigener'} and saved.design['clips']['intro'] == clip.pk
    assert not saved.design['intro']['lines']['title']['on'] and saved.design['intro']['lines']['channel']['on']


def test_the_former_action_becomes_a_set(job, clip, tmp_path):
    from django.apps import apps
    migration = importlib.import_module('tools.migrations.0029_first_title_set')
    TitleClip.objects.all().delete()
    migration.create(apps, None)
    assert not TitleSet.objects.exists()
    folder = tmp_path / 'media/intro_outro'
    folder.mkdir(parents=True)
    for name in ('intro.mp4', 'outro.mp4'):
        (folder / name).write_bytes(Path(clip.file.path).read_bytes())
    for _again in range(2):
        migration.create(apps, None)
    design = TitleSet.objects.get().design
    assert TitleClip.objects.count() == 2
    cleaned = titles.clean_design(design)
    assert titles.shown_parts(cleaned) == ['intro', 'outro']
    assert [group['lines'] for group in cleaned['outro']['groups']] == [[line] for line in titles.LINES]
    for which in ('intro', 'outro'):
        assert all(cleaned[which]['groups'][n] | group == cleaned[which]['groups'][n]
                   for n, group in enumerate(design[which]['groups']))


def test_a_render_of_the_old_kind_is_explained(job):
    operation = FileOperation.objects.create(
        video_file=job.video, operation_type='RENDER', status='IN_PROGRESS',
        details={'source_video_id': job.video.pk, 'overlay_type': 'full_intro_outro'})
    try:
        render_video_task(operation.pk)
    except Exception:
        pass
    operation.refresh_from_db()
    assert operation.status == 'FAILED' and operation.error_message


def test_a_broken_source_ends_the_operation(job):
    """It stayed in progress, so that the video could not be encoded for 12 hours."""
    with mock.patch.object(render_video_task, 'delay'):
        job.post('render', design=titles.default_design())
    operation = FileOperation.objects.get(operation_type='RENDER')
    with mock.patch.object(ffmpeg, '_run', side_effect=ffmpeg.FfmpegError('broken')):
        with pytest.raises(ffmpeg.FfmpegError):
            render_video_task(operation.pk)
    operation.refresh_from_db()
    assert (operation.status, operation.error_message) == ('FAILED', 'broken')
