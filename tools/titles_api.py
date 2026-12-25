"""Editor of the titles on a video: the page and its requests.

Everything belongs to the license number and not to a file: the automatic
copying for the plan moves files to the archive, where they get new records.
``revision`` counts its changes: a page that did not see the
last change is refused instead of overwriting it.
"""

from .library_api import LibraryAPIView
from .models import TitleSet
from .models import VideoTitles
from .services import titles
from .services.title_clips import ClipMissing
from .services.title_clips import clips_of
from .services.title_frames import find_places
from .services.title_frames import frames_of
from .services.title_frames import hard_to_read
from .title_sets_api import clip_list
from .title_sets_api import set_list
from .views import _media_files_available
from .views import check_tools_enabled
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.db import transaction
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from pathlib import Path
from rest_framework import exceptions
from rest_framework import status
from rest_framework.response import Response
import base64
import io
import logging
import re
import subprocess
import tempfile


logger = logging.getLogger('django')

SAMPLE_MARGIN = 1.0  # seconds before and after the titles in a sample
SOURCE = 'tools_video_render'
MOST_VIDEOS = 50     # at once


def target_encode():
    """The format of the finished videos."""
    from media_files.config import get_render_encode_preset
    from tools.rendering.presets import load_encode_preset

    return load_encode_preset(get_render_encode_preset())


LINE_NAMES = {
    'title': gettext_lazy('Title'), 'subtitle': gettext_lazy('Subtitle'),
    'responsibility': gettext_lazy('Broadcast responsibility'), 'channel': gettext_lazy('Channel and year')}


class _Job:
    """A license and the original of its video."""

    def __init__(self, number: int):
        from licenses.models import License
        from media_files.models import VideoFile

        self.license = License.objects.filter(number=number).select_related('profile').first()
        if self.license is None:
            raise Http404(_('License not found for this video'))
        self.source = VideoFile.render_source_for(number, fallback=self.license.video_file)

    @property
    def path(self) -> str:
        if self.source is None:
            raise exceptions.ValidationError({'error': _(
                'Source video file not found. Please ensure there is an original (non-rendered) '
                'video file available.')})
        path = self.source.full_path
        if not Path(path).is_file():
            raise exceptions.ValidationError({'error': _('The video file cannot be reached at the moment.')})
        return path

    @property
    def encode(self):
        return target_encode()

    @property
    def texts(self) -> dict:
        return titles.license_texts(self.license)


def _seconds(job: _Job) -> float:
    from media_files.rendering.ffmpeg import _picture_seconds

    seconds = _picture_seconds(job.path)
    if seconds <= 0:
        raise exceptions.ValidationError({'error': _('The video file cannot be read.')})
    return seconds


def _running(job: _Job):
    from media_files.convert import render_running

    return job.source is not None and render_running(job.source, plain_encode=True, preview=False)


def _result(pk: int, state: str, error: str, video) -> dict:
    url = reverse('admin:media_files_videofile_player', args=[video.pk]) if video and state == 'SUCCESS' else ''
    return {'id': pk, 'status': state, 'error': error or '', 'name': video.filename if video else '', 'url': url}


def _state(job: _Job) -> dict:
    """What the page shows about the rendering."""
    from media_files.models import FileOperation
    from media_files.models import VideoFile

    last = FileOperation.objects.filter(
        operation_type='RENDER', details__source=SOURCE, details__license_number=job.license.number,
        details__has_key='titles').exclude(status='CANCELLED').select_related('video_file').order_by('-performed_at', '-pk').first()
    result = {'running': _running(job), 'last': None}
    if last:
        result['last'] = _result(last.pk, last.status, last.error_message, last.video_file)
    ready = VideoTitles.objects.filter(number=job.license.number).values_list('rendered_at', flat=True).first()
    if ready and (last is None or last.status != 'IN_PROGRESS' and last.performed_at < ready):
        versions = VideoFile.objects.filter(
            number=job.license.number, is_available=True, is_preview=False).order_by('-created_at', '-pk')
        video = next((version for version in versions if version.has_version_suffix()), None)
        result['last'] = _result(0, 'SUCCESS', '', video)
    return result


class _Page(LoginRequiredMixin, UserPassesTestMixin, TemplateView):

    def test_func(self):
        """Staff only."""
        return self.request.user.is_staff

    def dispatch(self, request, *args, **kwargs):
        """Without media files there is nothing to work on."""
        check_tools_enabled()
        if not _media_files_available():
            raise Http404(_('Media files module is not available'))
        return super().dispatch(request, *args, **kwargs)


class SelectView(_Page):
    """Choose videos by their numbers, or upload one."""

    template_name = 'tools/titles_select.html'

    def get(self, request, *args, **kwargs):
        """Lead to the editor when the numbers are known."""
        given = request.GET.get('numbers', '').strip()
        numbers = [job.license.number for job in chosen_jobs(','.join(re.split(r'[\s,;]+', given)))]
        if numbers:
            return redirect(editor_url(numbers))
        return self.render_to_response(self.get_context_data(
            numbers=given, tools_enabled=True, error=_('No license with this number.') if given else ''))


class TitlesView(_Page):
    """The editor page."""

    template_name = 'tools/titles_editor.html'

    def get(self, request, *args, **kwargs):
        """The address with a video file leads to that of its number."""
        if 'video_id' not in kwargs:
            return super().get(request, *args, **kwargs)
        from media_files.models import VideoFile

        video = get_object_or_404(VideoFile, pk=kwargs['video_id'])
        license_obj = video.get_license()
        if license_obj is None:
            raise Http404(_('License not found for this video'))
        return redirect('tools:titles_editor', number=license_obj.number)

    def get_context_data(self, **kwargs):
        """Everything the script needs, so that it starts without a request."""
        job = _Job(self.kwargs['number'])
        encode, problem, seconds = job.encode, '', 0.0
        try:
            seconds = _seconds(job)
        except exceptions.ValidationError as error:
            problem = str(error.detail['error'])
        saved = VideoTitles.objects.filter(number=job.license.number).first()
        base = reverse('tools:titles_editor', args=[job.license.number])
        many = [_entry(entry) for entry in chosen_jobs(self.request.GET.get('numbers'))]
        logo = titles.logo_picture('top_left', (encode.width, encode.height)) is not None
        start = {
            'design': _own_design(job.license.number) or _first_design(),
            'revision': saved.revision if saved else 0,
            'empty': {which: titles.clean_design({})[which] for which in titles.CLIPS.values()},
            'texts': job.texts,
            'seconds': seconds,
            'window': titles.WINDOW,
            'shortest': titles.SHORTEST,
            'longest': titles.LONGEST,
            'margin': titles.MARGIN,
            'blur': titles.BLUR,
            'darker': titles.DARKER,
            'width': encode.width,
            'height': encode.height,
            # Browsers keep the frames; another file needs other addresses.
            'version': f'{job.source.pk}-{job.source.file_size or 0}' if job.source else '',
            'looks': [
                {'id': key, 'name': str(look['name']),
                 'part': titles.clean_design({'start': look['part'], 'end': look['part']})['start'],
                 'picture': reverse('tools:titles_look', args=[key])}
                for key, look in titles.looks().items()],
            'fonts': [[key, files[0]] for key, files in titles.FONT_FILES.items()],
            'styles': [[key, str(name)] for key, name in titles.STYLES.items()],
            'effects': [[key, str(name)] for key, name in titles.EFFECTS.items()],
            'lines': {key: str(name) for key, name in LINE_NAMES.items()},
            'logo': logo,
            'clips': clip_list(),
            'sets': set_list(),
            'setsUrl': reverse('tools:titles_sets'),
            'clipsUrl': reverse('tools:titles_clips'),
            'state': _state(job),
            'number': job.license.number,
            'many': many if len(many) > 1 else [],
            'manyUrl': reverse('tools:titles_many'),
            'editorUrl': reverse('tools:titles_editor', args=[0]),
            'urls': {name: f'{base}{name}/' for name in ('draw', 'save', 'frame', 'strip', 'sample', 'render', 'state', 'place', 'readable')},
        }
        return super().get_context_data(
            **kwargs, license=job.license, source=job.source, problem=problem, start=start,
            tools_enabled=True)


class _TitlesAPIView(LibraryAPIView):

    def initial(self, request, *args, **kwargs):
        """Load the video before any view code runs."""
        super().initial(request, *args, **kwargs)
        if not _media_files_available():
            raise Http404
        self.job = _Job(kwargs['number'])

    def design(self) -> dict:
        """The design in the request."""
        design = self.request.data.get('design')
        if not isinstance(design, dict):
            raise exceptions.ValidationError({'error': _('The titles are missing in the request.')})
        return titles.clean_design(design)

    def part(self, given) -> str:
        """The part of the video the request is about."""
        if given not in titles.ALL_PARTS:
            raise Http404
        return given

    def file(self, which: str, clip=None) -> tuple[str, float]:
        """The file a part belongs to, and its length."""
        if which in titles.PARTS:
            return self.job.path, _seconds(self.job)
        try:
            found = clips_of({'clips': {which: int(clip)}})[which]
        except (TypeError, ValueError):
            raise Http404
        except ClipMissing as error:
            raise exceptions.ValidationError({'error': str(error)})
        return found.file.path, found.seconds


def _refusal(job: _Job, design: dict) -> tuple[str, int] | None:
    """Why no video can be made now, with the status of the answer."""
    from media_files.codec_support import undecodable_codec
    from media_files.codec_support import undecodable_message

    try:
        path = job.path
    except exceptions.ValidationError as error:
        return str(error.detail['error']), status.HTTP_400_BAD_REQUEST
    if not titles.has_text(design, job.texts):
        return _('No line is switched on.'), status.HTTP_400_BAD_REQUEST
    try:
        clips_of(design)
    except ClipMissing as error:
        return str(error), status.HTTP_400_BAD_REQUEST
    codec = undecodable_codec(path)
    if codec:
        return undecodable_message(job.source.filename, codec), status.HTTP_400_BAD_REQUEST
    if _running(job):
        return (_('This video is already being encoded. Please wait until it is finished.'),
                status.HTTP_409_CONFLICT)
    return None


def _queue(job: _Job, design: dict, user) -> None:
    """The design is stored with the operation: later changes do not touch this version."""
    from media_files.convert import queue_plain_encode

    queue_plain_encode(
        job.source, user, job.encode.name, source=SOURCE, style=_('Titles'),
        license_number=job.license.number, titles={'design': design, 'texts': job.texts})


class DrawView(_TitlesAPIView):
    """The groups of one part as pictures, exactly as in the video."""

    def post(self, request, number):
        """Draw at the size of the page, at most that of the video."""
        encode, design = self.job.encode, self.design()
        which = self.part(request.data.get('part'))
        width = min(1280, encode.width)
        size = width, 2 * round(width * encode.height / encode.width / 2)
        texts = {**self.job.texts, **design['texts']}

        def percent(value, whole):
            return round(value / whole * 100, 3)

        found = []
        for drawing in titles.draw_part(design[which], texts, size):
            if drawing is None:
                found.append(None)
                continue
            stream = io.BytesIO()
            drawing.picture.save(stream, 'PNG', compress_level=1)
            found.append({
                'picture': 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode(),
                'width': percent(drawing.width, size[0]), 'height': percent(drawing.height, size[1]),
                'bleedX': percent(drawing.bleed, size[0]), 'bleedY': percent(drawing.bleed, size[1]),
                'rows': [[key, round(top / drawing.height * 100, 2), round((bottom - top) / drawing.height * 100, 2)]
                         for key, top, bottom in drawing.rows]})
        logo = titles.logo_picture(design[which]['logo'], size)
        if logo:
            stream = io.BytesIO()
            logo[0].save(stream, 'PNG')
            logo = {'picture': 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode(),
                    'left': percent(logo[1], size[0]), 'top': percent(logo[2], size[1]),
                    'width': percent(logo[0].width, size[0])}
        return Response({'groups': found, 'logo': logo or None})


class SaveView(_TitlesAPIView):
    """Keep the design."""

    def post(self, request, number):
        """Refuse a page that did not see the last change."""
        design = self.design()
        revision = request.data.get('revision')
        with transaction.atomic():
            saved, _created = VideoTitles.objects.get_or_create(number=self.job.license.number)
            saved = VideoTitles.objects.select_for_update().get(pk=saved.pk)
            if saved.revision != revision:
                name = str(saved.updated_by) if saved.updated_by else _('Somebody else')
                return Response({'code': 'changed', 'error': _(
                    '{name} has changed these titles in the meantime. Please reload the page.').format(name=name)},
                    status=status.HTTP_409_CONFLICT)
            saved.design, saved.revision, saved.updated_by = design, saved.revision + 1, request.user
            saved.save()
        return Response({'revision': saved.revision})


def _jpeg(data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type='image/jpeg')
    response['Cache-Control'] = 'private, max-age=86400'
    return response


def _second(value, limit: float) -> float:
    try:
        return min(max(0.0, float(value)), limit) if value == value else 0.0
    except (TypeError, ValueError):
        raise Http404


class FrameView(_TitlesAPIView):
    """One frame of the video."""

    def get(self, request, number):
        """The frame at second ``t``; near the end the last one there is."""
        from media_files.rendering.ffmpeg import grab_frame

        path, seconds = self.file(self.part(request.GET.get('part', 'start')), request.GET.get('clip'))
        encode = self.job.encode
        second = _second(request.GET.get('t'), 1e6)
        try:
            data = b''
            for earlier in (0, .2, 1):
                data = data or grab_frame(path, encode, max(0.0, second - earlier))
            data = data or grab_frame(path, encode, max(0.0, min(second, seconds) - 1))
        except subprocess.TimeoutExpired:
            data = b''
        if not data:
            return Response({'error': _('The video file cannot be read.')}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return _jpeg(data)


class StripView(_TitlesAPIView):
    """Small frames above the time line."""

    def get(self, request, number):
        """One frame per second of the start or the end."""
        from media_files.rendering.ffmpeg import film_strip

        which = self.part(request.GET.get('part'))
        path, seconds = self.file(which, request.GET.get('clip'))
        window = min(titles.WINDOW, seconds)
        start = max(0.0, seconds - window) if which == 'end' else 0.0
        try:
            data = film_strip(path, self.job.encode, start, window)
        except subprocess.TimeoutExpired:
            data = b''
        if not data:
            return Response({'error': _('The video file cannot be read.')}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return _jpeg(data)


class SampleView(_TitlesAPIView):
    """A short piece of the video with its titles."""

    def post(self, request, number):
        """Made at once, not in the queue behind long films."""
        from media_files.rendering.ffmpeg import FfmpegError
        from media_files.rendering.ffmpeg import render_sample

        which, design = self.part(request.data.get('part')), self.design()
        encode = self.job.encode
        path, seconds = self.file(which, design['clips'].get(which))
        with tempfile.TemporaryDirectory(prefix='oktools_sample_') as folder:
            found, blurs = titles.pictures(
                design, self.job.texts, (encode.width, encode.height), seconds, Path(folder), parts=[which])
            if not found:
                raise exceptions.ValidationError({'error': _('No line is switched on here.')})
            start = max(0.0, min(item.start for item in found) - SAMPLE_MARGIN)
            end = min(seconds, max(item.start + item.seconds for item in found) + SAMPLE_MARGIN)
            made = Path(folder) / 'sample.mp4'
            try:
                render_sample(path, str(made), encode, start, end - start, found, blurs)
            except FfmpegError as error:
                logger.warning('Sample of the titles of %s failed: %s', self.job.license.number, error)
                raise exceptions.ValidationError({'error': _('The sample could not be made.')})
            return HttpResponse(made.read_bytes(), content_type='video/mp4')


class PlaceView(_TitlesAPIView):
    """Calm places in the picture for one group; the page offers them, nothing moves by itself."""

    def post(self, request, number):
        """Look at the frames while the group with this line is shown."""
        which, design = self.part(request.data.get('part')), self.design()
        part = design[which]
        index = next((index for index, group in enumerate(part['groups'])
                      if request.data.get('line') in group['lines']), None)
        if index is None:
            raise Http404
        path, seconds = self.file(which, design['clips'].get(which))
        try:
            frames = frames_of(path, self.job.encode, which, seconds)
        except (OSError, subprocess.TimeoutExpired):
            frames = []
        if not frames:
            return Response({'error': _('The video file cannot be read.')}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        encode = self.job.encode
        found = find_places(
            part, index, {**self.job.texts, **design['texts']}, which, seconds, frames, (encode.width, encode.height))
        if found is None:
            raise exceptions.ValidationError({'error': _(
                'There is no free place for this text. Make it smaller or move another one.')})
        return Response(found)


class ReadableView(_TitlesAPIView):
    """Which texts are hard to read on their background."""

    def post(self, request, number):
        """All parts that show texts; one whose file cannot be read is left out."""
        design, result = self.design(), {}
        texts = {**self.job.texts, **design['texts']}
        for which in titles.shown_parts(design):
            try:
                path, seconds = self.file(which, design['clips'].get(which))
                frames = frames_of(path, self.job.encode, which, seconds)
            except (OSError, subprocess.TimeoutExpired, exceptions.ValidationError):
                continue
            result[which] = hard_to_read(design[which], texts, which, seconds, frames)
        return Response({'parts': result})


class RenderView(_TitlesAPIView):
    """Make the new version of the video."""

    def post(self, request, number):
        """Queue the encoding; a second one for the same video is refused."""
        design = self.design()
        refusal = _refusal(self.job, design)
        if refusal:
            return Response({'error': refusal[0]}, status=refusal[1])
        _queue(self.job, design, request.user)
        return Response(_state(self.job))


class StateView(_TitlesAPIView):
    """Whether the new version is finished."""

    def get(self, request, number):
        """The same as in the page."""
        return Response(_state(self.job))


def chosen_jobs(value) -> list[_Job]:
    """The license numbers in ``value`` that exist, in the given order."""
    numbers = value.split(',') if isinstance(value, str) else value if isinstance(value, list) else []
    found = []
    for number in dict.fromkeys(str(number) for number in numbers[:MOST_VIDEOS]):
        if number.isdecimal() and len(number) < 10:
            try:
                found.append(_Job(int(number)))
            except Http404:
                continue
    return found


def _own_design(number: int) -> dict | None:
    """The design kept for a video; None if nobody has worked on it yet."""
    saved = VideoTitles.objects.filter(number=number, revision__gt=0).first()
    return titles.clean_design(saved.design) if saved else None


def _first_design() -> dict:
    """What a video starts with: the default set, if there is one."""
    chosen = TitleSet.objects.filter(is_default=True).first()
    return titles.clean_design(chosen.design) if chosen else titles.default_design()


def _saved_design(number: int) -> dict:
    return _own_design(number) or _first_design()


def ready_designs() -> dict[str, tuple[str, dict]]:
    """Everything that can be chosen for several videos at once: sets, then the looks."""
    found = {str(item.pk): (item.name, titles.clean_design(item.design)) for item in TitleSet.objects.all()}
    for key, look in titles.looks().items():
        found[key] = str(look['name']), titles.clean_design({'start': look['part'], 'end': look['part']})
    return found


def _entry(job: _Job) -> dict:
    """A video in the list of the chosen ones."""
    state = _state(job)
    return {'number': job.license.number, 'title': job.license.title or '',
            'state': 'running' if state['running'] else (state['last'] or {}).get('status', '').lower()}


def editor_url(numbers: list[int]) -> str:
    """The editor with the first video, and a list to switch to the others."""
    url = reverse('tools:titles_editor', args=[numbers[0]])
    return url + '?numbers=' + ','.join(map(str, numbers)) if len(numbers) > 1 else url


@transaction.atomic
def _keep(number: int, user, change) -> None:
    """Store what ``change`` makes of the design of a video (None if it has none)."""
    VideoTitles.objects.get_or_create(number=number)
    saved = VideoTitles.objects.select_for_update().get(number=number)
    saved.design = change(titles.clean_design(saved.design) if saved.revision else None)
    saved.revision, saved.updated_by = saved.revision + 1, user
    saved.save()


class BatchView(_Page):
    """Make several videos with one set, without opening the editor."""

    template_name = 'tools/titles_batch.html'

    def get_context_data(self, **kwargs):
        """The videos of the address and everything that can be chosen."""
        jobs = chosen_jobs(self.request.GET.get('numbers'))
        if not jobs:
            raise Http404(_('No license with this number.'))
        videos = []
        for job in jobs:
            own = _own_design(job.license.number)
            videos.append({**_entry(job), 'off': [
                str(LINE_NAMES[key]) for key in titles.switched_off(own)] if own else []})
        sets = [{'id': str(item['id']), 'name': item['name'], 'picture': item['picture'],
                 'clips': any(item['design']['clips'].values())} for item in set_list()]
        looks = [{'id': key, 'name': str(look['name']), 'picture': reverse('tools:titles_look', args=[key])}
                 for key, look in titles.looks().items()]
        numbers = [job.license.number for job in jobs]
        return super().get_context_data(
            **kwargs, videos=videos, choices=sets + looks, editor_url=editor_url(numbers), tools_enabled=True,
            start={'numbers': numbers, 'url': reverse('tools:titles_many')})


class ManyView(LibraryAPIView):
    """Several videos chosen in the list of video files."""

    def initial(self, request, *args, **kwargs):
        """Without media files there are no videos."""
        super().initial(request, *args, **kwargs)
        if not _media_files_available():
            raise Http404

    def get(self, request):
        """How far the videos are."""
        return Response({'videos': [_entry(job) for job in chosen_jobs(request.GET.get('numbers'))]})

    def post(self, request):
        """Give all videos one look (``adopt``) or make all of them (``render``)."""
        jobs = chosen_jobs(request.data.get('numbers'))
        if not jobs:
            raise exceptions.ValidationError({'error': _('No files selected')})
        action, refused = request.data.get('action'), []
        if action == 'adopt':
            if not isinstance(request.data.get('design'), dict):
                raise exceptions.ValidationError({'error': _('The titles are missing in the request.')})
            design = titles.clean_design(request.data['design'])
            for job in jobs:
                if job.license.number != request.data.get('except'):  # that one is saved by the page itself
                    _keep(job.license.number, request.user, lambda own: titles.adopt(design, own or _first_design()))
        elif action in ('render', 'set'):
            chosen = None
            if action == 'set':
                chosen = ready_designs().get(str(request.data.get('set')))
                if chosen is None:
                    raise exceptions.ValidationError({'error': _('Please choose a set.')})
            for job in jobs:
                design = titles.apply_set(chosen[1], _own_design(job.license.number)) if chosen \
                    else _saved_design(job.license.number)
                refusal = _refusal(job, design)
                if refusal:
                    refused.append({'number': job.license.number, 'error': refusal[0]})
                else:
                    if chosen:
                        _keep(job.license.number, request.user, lambda own: design)
                    _queue(job, design, request.user)
        else:
            raise Http404
        return Response({'videos': [_entry(job) for job in jobs], 'refused': refused})


class LookView(LibraryAPIView):
    """Example of a look for the gallery."""

    def get(self, request, look: str):
        """A transparent picture; the page puts it above a frame."""
        if look not in titles.looks():
            raise Http404
        response = HttpResponse(content_type='image/png')
        titles.example(titles.clean_design({'start': titles.looks()[look]['part']})['start']).save(response, 'PNG')
        response['Cache-Control'] = 'private, max-age=3600'
        return response
