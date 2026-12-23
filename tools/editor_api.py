"""API of the slideshow editor.

Every request that changes a slideshow answers with its complete state, so
the page always shows what is stored. Two people never work on the same
slideshow at once: the page that edits it has a random token, sends it with
every request in the header ``X-Slideshow-Editor`` and renews its claim while
it is open. A request with a token that is no longer the current one is
refused, even when nobody else is active any more: somebody may have changed
the slideshow in the meantime.
"""

from .library_api import LibraryAPIView
from .library_api import audio_seconds
from .models import SlideshowAudio
from .models import SlideshowMedia
from .models import SlideshowProject
from .models import ToolsConfig
from .models import clean_text
from .services import slideshow_design as design
from .services import user_pictures
from .services.slideshow_timeline import timeline_of
from .services.uploads import IMAGE_EXTENSIONS
from .services.uploads import allowed_audio_extensions
from .services.uploads import allowed_media_extensions
from .services.uploads import check_upload
from .signals import discard
from .utils import resolve_tools_file_path
from contextlib import contextmanager
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import transaction
from django.db.models import Min
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from pathlib import Path
from rest_framework import exceptions
from rest_framework import status
from rest_framework.response import Response
import logging


logger = logging.getLogger('django')

SETTINGS = (
    'slide_duration', 'fps', 'width', 'height', 'use_transitions', 'transition_type',
    'transition_duration', 'video_bitrate', 'audio_bitrate', 'video_codec', 'duration_mode',
    'audio_trim_mode', 'background', 'background_color', 'zoom', 'caption_style', 'caption_position',
    'logo_corner')
# What can be different on one slide, besides its duration.
SLIDE_SETTINGS = ('caption', 'background', 'background_color', 'zoom')
TITLE_SETTINGS = ('title', 'subtitle', 'background_color', 'zoom')
TITLE_SECONDS = 5.0
SHORTEST_SLIDE, LONGEST_SLIDE = 0.5, 3600


class Refused(exceptions.APIException):
    """The slideshow cannot be changed now; ``code`` tells the page why."""

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, message: str, code: str, editor: str = ''):
        """Keep the reason machine-readable next to the message."""
        super().__init__({'error': message, 'code': code, 'editor': editor})


def bad_request(message: str) -> exceptions.ValidationError:
    """An answer in the form the pages expect."""
    return exceptions.ValidationError({'error': message})


def _token(request) -> str:
    return request.headers.get('X-Slideshow-Editor', '')[:36]


@contextmanager
def editing(request, project_id: int, while_busy: bool = False):
    """The locked project, if this page may change it now."""
    with transaction.atomic():
        project = get_object_or_404(
            SlideshowProject.objects.select_for_update(of=('self',)), pk=project_id)
        token = _token(request)
        if token != project.editor_token and (token or project.editor_name):
            editor = project.editor_name
            raise Refused(
                _('%(name)s is editing this slideshow now.') % {'name': editor} if editor
                else _('This slideshow was opened elsewhere in the meantime.'), 'locked', editor)
        if project.is_busy and not while_busy:
            raise Refused(_('Cannot modify project while processing'), 'busy')
        yield project


def _output(project: SlideshowProject) -> dict | None:
    if not project.output_file:
        return None
    stamp = int(project.completed_at.timestamp()) if project.completed_at else 0
    return {
        # The address changes with the video, so no old one is shown.
        'url': f"{reverse('tools:slideshow_output_stream', args=[project.pk])}?v={stamp}",
        'download': reverse('tools:api_download', args=[project.pk]),
        'changed': project.changed_after_render,
        'made': date_format(timezone.localtime(project.completed_at), 'DATETIME_FORMAT')
        if project.completed_at else '',
    }


def _preview(project: SlideshowProject) -> dict:
    return {
        'status': project.preview_status,
        'error': project.preview_error,
        'url': f"{reverse('tools:slideshow_preview_stream', args=[project.pk])}?v={Path(project.preview_file.name).stem}"
        if project.preview_file else None,
    }


def _layer(project: SlideshowProject, what, key: str) -> str | None:
    """Address of a drawn text or of the logo; it changes with the picture."""
    return f"{reverse('tools:slideshow_layer', args=[project.pk, what])}?v={key}" if key else None


def _slide(project: SlideshowProject, slide: SlideshowMedia, index: int) -> dict:
    look = design.look_of(project, slide, index)
    is_title = slide.media_type == 'title'
    return {
        'id': slide.pk,
        'name': (slide.title or _('Title slide')) if is_title else slide.name or Path(slide.file.name).name,
        'type': slide.media_type,
        'url': slide.get_file_url(),
        'duration': slide.duration_override,
        **{name: getattr(slide, name) for name in (TITLE_SETTINGS if is_title else SLIDE_SETTINGS)},
        'text': _layer(project, slide.pk, design.text_key(project, slide)),
        'look': {'background': look.background, 'color': look.color, 'zoom': look.zoom, 'dim': look.dim},
    }


def state(project: SlideshowProject, request) -> dict:
    """Everything the editor shows; a new slideshow has no id yet."""
    slides, music = [], None
    if project.pk:
        project.refresh_from_db()
        slides = list(project.slides())
        music = project.audio_files.first()
    if music and not music.duration:
        music.duration = audio_seconds(music)
        music.save(update_fields=['duration'])
    by_music = project.duration_mode == 'music'
    timeline = timeline_of(
        slides, project.slide_duration,
        project.transition_duration if project.use_transitions else 0.0,
        music.duration if by_music and music and music.duration else None)
    token = _token(request)
    return {
        'status': 'success',
        'id': project.pk,
        'name': project.name,
        'keep': project.keep,
        'settings': {name: getattr(project, name) for name in SETTINGS},
        'slides': [_slide(project, slide, index) for index, slide in enumerate(slides)],
        'logo': _layer(project, 'logo', design.logo_key(project)) if project.pk else None,
        'music': {
            'id': music.pk, 'name': music.name, 'duration': music.duration, 'url': music.get_file_url(),
        } if music else None,
        'seconds': round(timeline.seconds, 3),
        'timeline': [
            [item.index, round(item.start, 3), round(item.seconds, 3), round(item.transition, 3)]
            for item in timeline.items],
        'render': 'processing' if project.is_busy else project.status,
        'error': project.error_message if project.status == 'failed' else '',
        'output': _output(project),
        'preview': _preview(project),
        'editing': bool(token) and token == project.editor_token,
        'editor': project.editor_name,
    }


def assign(instance, data, names) -> list[str]:
    """Set the given values after checking them; return the names that were given."""
    changed = [name for name in names if name in data]
    for name in changed:
        value = data[name]
        setattr(instance, name, value.strip() if isinstance(value, str) else value)
    try:
        instance.clean_fields(exclude=[
            field.name for field in instance._meta.fields if field.name not in changed])
    except ValidationError as error:
        raise bad_request(' '.join(
            f"{instance._meta.get_field(name).verbose_name}: {' '.join(messages)}"
            for name, messages in error.message_dict.items()))
    return changed


class EditorAPIView(LibraryAPIView):
    """Base of the views that change one slideshow."""

    def answer(self, project, request, **extra) -> Response:
        """The state after the change, with extra information."""
        return Response({**state(project, request), **extra})

    def slides_in(self, project, ids, **filters):
        """The slides of the project with these ids."""
        if not isinstance(ids, list) or not ids or not all(type(pk) is int for pk in ids):
            raise bad_request(_('No media IDs provided'))
        return project.media_files.filter(pk__in=ids, **filters)


class CreateView(EditorAPIView):
    """Create a slideshow; the page that asks starts editing it."""

    def post(self, request):
        """Create a slideshow, named after the day unless a name is given."""
        today = date_format(timezone.localdate(), 'd.m.Y', use_l10n=False)
        name = str(request.data.get('name') or '').strip() or _('Slideshow %(date)s') % {'date': today}
        project = SlideshowProject.objects.create(name=name[:255], created_by=request.user)
        project.claim(request.user, _token(request))
        return self.answer(project, request, project_id=project.pk)


class StateView(EditorAPIView):
    """The stored state, also for people who only look."""

    def get(self, request, project_id):
        """Return the state."""
        return self.answer(get_object_or_404(SlideshowProject, pk=project_id), request)


class LockView(EditorAPIView):
    """Start, keep up, take over and end editing."""

    def post(self, request, project_id):
        """Claim the slideshow for this page or tell who has it."""
        token = _token(request)
        if not token:
            raise bad_request(_('Please reload the page.'))
        project = get_object_or_404(SlideshowProject, pk=project_id)
        action = request.data.get('action')
        if action == 'release':
            project.release(token)
            return Response({'status': 'success'})
        if action == 'keep':
            # Renew only: a page that lost the slideshow must not get it back
            # without loading what was changed meanwhile.
            editing_now = project.renew(token)
            project.refresh_from_db()
            return Response({
                'status': 'success', 'editing': editing_now, 'editor': project.editor_name})
        project.claim(request.user, token, take=action == 'take')
        return self.answer(project, request)


class SettingsView(EditorAPIView):
    """Name, settings and the mark "Keep"."""

    def put(self, request, project_id):
        """Store the given values."""
        data = request.data
        if set(data) == {'keep'}:
            # The mark concerns neither the render nor whoever edits the slideshow.
            project = get_object_or_404(SlideshowProject, pk=project_id)
            if not isinstance(data['keep'], bool):
                raise bad_request(_('Invalid value.'))
            SlideshowProject.objects.filter(pk=project.pk).update(
                keep=data['keep'], updated_at=timezone.now())
            return self.answer(project, request)
        with editing(request, project_id) as project:
            before = {name: getattr(project, name) for name in SETTINGS}
            changed = assign(project, data, ('name', *SETTINGS))
            for name in ('slide_duration', 'transition_duration', 'fps', 'width', 'height'):
                # "not > 0" also refuses NaN.
                if name in changed and not 0 < getattr(project, name) < 100000:
                    raise bad_request(_('%(field)s must be greater than 0.') % {
                        'field': project._meta.get_field(name).verbose_name})
            # Only these fields: the claim is renewed independently.
            project.save(update_fields=[*changed, 'updated_at'])
            if any(before[name] != getattr(project, name) for name in SETTINGS):
                project.touch()
        return self.answer(project, request)


def _store(file, folder: str, config) -> str:
    """Save an uploaded file below the configured storage; return its name."""
    storage_path = config.get_effective_storage_path()
    storage = FileSystemStorage(location=storage_path) if storage_path else \
        SlideshowMedia._meta.get_field('file').storage
    return storage.save(f'{folder}/{Path(file.name).name}', file)


class UploadMediaView(EditorAPIView):
    """Upload slides."""

    def post(self, request, project_id):
        """Add the uploaded files at the end."""
        files = request.FILES.getlist('files')
        if not files:
            raise bad_request(_('No files provided'))
        config = ToolsConfig.get_config()
        extensions = allowed_media_extensions(config)
        uploaded, errors = [], []
        with editing(request, project_id) as project:
            order = project.last_order()
            for file in files:
                try:
                    check_upload(file, extensions, config)
                    slide = SlideshowMedia(project=project, order=order + 1, name=Path(file.name).stem[:255])
                    slide.file.name = _store(file, f'tools/slideshow/{project.pk}/media', config)
                    slide.save()
                except ValidationError as error:
                    errors.append(f"{file.name}: {' '.join(error.messages)}")
                except OSError as error:
                    logger.error('Failed to upload a slide: %s', error, exc_info=True)
                    errors.append(f'{file.name}: {error}')
                else:
                    order += 1
                    uploaded.append(slide.pk)
            if not uploaded:
                raise bad_request('\n'.join(errors))
            project.touch()
        return self.answer(project, request, uploaded=uploaded, errors=errors or None)


class MusicView(EditorAPIView):
    """The music of a slideshow; there is at most one piece."""

    def post(self, request, project_id):
        """Upload music; it replaces what is there."""
        file = request.FILES.get('file')
        if not file:
            raise bad_request(_('No file provided'))
        config = ToolsConfig.get_config()
        try:
            check_upload(file, allowed_audio_extensions(config), config)
        except ValidationError as error:
            raise bad_request(' '.join(error.messages))
        with editing(request, project_id) as project:
            try:
                name = _store(file, f'tools/slideshow/{project.pk}/audio', config)
            except OSError as error:
                logger.error('Failed to upload music: %s', error, exc_info=True)
                raise bad_request(f'{file.name}: {error}')
            project.audio_files.all().delete()
            music = SlideshowAudio(project=project, name=Path(file.name).stem[:255])
            music.file.name = name
            music.duration = audio_seconds(music)
            music.save()
            project.touch()
        return self.answer(project, request)

    def delete(self, request, project_id):
        """Remove the music."""
        with editing(request, project_id) as project:
            project.audio_files.all().delete()
            project.touch()
        return self.answer(project, request)


class LibraryMusicView(EditorAPIView):
    """Take music from the library."""

    def post(self, request, project_id):
        """Use the chosen piece."""
        library = SlideshowAudio.objects.filter(is_library=True)
        chosen = library.filter(pk=request.data['audio_id']).first() \
            if type(request.data.get('audio_id')) is int else None
        if chosen is None:
            raise bad_request(_('This file is no longer in the library.'))
        with editing(request, project_id) as project:
            project.audio_files.all().delete()
            SlideshowAudio.objects.create(
                project=project, file=chosen.file, name=chosen.name, duration=chosen.duration)
            project.touch()
        return self.answer(project, request)


def check_licenses(request, ids) -> None:
    """Ask before a picture of a user without a confirmed license is used."""
    if request.data.get('accept') is True:
        return
    names = [
        f"{info['number']} {info['title']}" for info in user_pictures.license_info(ids).values()
        if info['state'] != user_pictures.CONFIRMED]
    if names:
        shown = ', '.join(names[:5]) + (' …' if len(names) > 5 else '')
        raise Refused(_('The license is not confirmed or was deleted: %(names)s') % {'names': shown}, 'license')


class LibraryMediaView(EditorAPIView):
    """Take pictures and videos from the library."""

    def post(self, request, project_id):
        """Add the chosen files at the end in the given order."""
        ids = request.data.get('media_ids')
        if not isinstance(ids, list) or not ids or not all(type(pk) is int for pk in ids):
            raise bad_request(_('No media IDs provided'))
        with editing(request, project_id) as project:
            check_licenses(request, ids)
            library = SlideshowMedia.objects.filter(is_library=True).in_bulk(ids)
            order = project.last_order()
            added = [
                SlideshowMedia.objects.create(
                    project=project, file=library[pk].file, name=library[pk].name,
                    media_type=library[pk].media_type, order=order + number)
                for number, pk in enumerate((pk for pk in ids if pk in library), start=1)]
            if added:
                project.touch()
        missing = len(ids) - len(added)
        return self.answer(
            project, request, added=[slide.pk for slide in added],
            errors=[_('%(count)s file(s) are no longer in the library.') % {'count': missing}] if missing else None)


class OrderView(EditorAPIView):
    """Order of the slides."""

    def post(self, request, project_id):
        """Store the order: the ids of all slides as they are shown."""
        ids = request.data.get('order')
        with editing(request, project_id) as project:
            slides = {slide.pk: slide for slide in project.slides()}
            if not isinstance(ids, list) or not all(type(pk) is int for pk in ids) \
                    or sorted(ids) != sorted(slides):
                raise bad_request(_('The slides have changed meanwhile. Please reload the page.'))
            for number, pk in enumerate(ids, start=1):
                slides[pk].order = number
            SlideshowMedia.objects.bulk_update(slides.values(), ['order'])
            project.touch()
        return self.answer(project, request)


class DurationView(EditorAPIView):
    """Own duration of slides."""

    def post(self, request, project_id):
        """Set the seconds for the chosen slides; null means the common duration."""
        seconds = request.data.get('seconds')
        if seconds is not None and (
                type(seconds) not in (int, float) or not SHORTEST_SLIDE <= seconds <= LONGEST_SLIDE):
            raise bad_request(_('A slide is shown for %(least)s to %(most)s seconds.') % {
                'least': SHORTEST_SLIDE, 'most': LONGEST_SLIDE})
        with editing(request, project_id) as project:
            self.slides_in(project, request.data.get('ids'), removed_at=None).update(duration_override=seconds)
            project.touch()
        return self.answer(project, request)


class SlideView(EditorAPIView):
    """Caption, background and zoom of one slide; the texts of a title slide."""

    def put(self, request, project_id, slide_id):
        """Store the given values; an empty one means "as in the slideshow"."""
        with editing(request, project_id) as project:
            slide = self.slides_in(project, [slide_id], removed_at=None).first()
            if slide is None:
                raise bad_request(_('This slide does not exist any more.'))
            names = TITLE_SETTINGS if slide.media_type == 'title' else SLIDE_SETTINGS
            data = {name: request.data[name] for name in names if name in request.data}
            if not all(isinstance(value, str) for value in data.values()):
                raise bad_request(_('Invalid value.'))
            for name in {'caption', 'title', 'subtitle'} & set(data):
                data[name] = clean_text(data[name], lines=2 if name == 'caption' else 1)
            changed = assign(slide, data, names)
            if changed:
                slide.save(update_fields=changed)
                project.touch()
        return self.answer(project, request)


class TitleSlideView(EditorAPIView):
    """Add a title slide at the beginning or a closing slide at the end."""

    def post(self, request, project_id):
        """Add the slide; its texts are typed afterwards."""
        with editing(request, project_id) as project:
            order = project.last_order() + 1
            if request.data.get('place') != 'end':
                order = (project.media_files.aggregate(first=Min('order'))['first'] or 0) - 1
            slide = SlideshowMedia.objects.create(
                project=project, media_type='title', order=order, duration_override=TITLE_SECONDS)
            project.touch()
        return self.answer(project, request, added=[slide.pk])


class TitlePictureView(EditorAPIView):
    """The picture behind a title."""

    def _change(self, request, project_id, slide_id, picture) -> Response:
        """Replace the picture by what ``picture(project)`` returns, the name of a file."""
        with editing(request, project_id) as project:
            slide = self.slides_in(project, [slide_id], removed_at=None, media_type='title').first()
            if slide is None:
                raise bad_request(_('This slide does not exist any more.'))
            before = slide.file.name and SlideshowMedia(file=slide.file.name).file
            slide.file = picture(project)
            slide.save(update_fields=['file'])
            if before:
                discard(before, resolve_tools_file_path)
            project.touch()
        return self.answer(project, request)

    def post(self, request, project_id, slide_id):
        """Use an uploaded file or a picture from the library."""
        file = request.FILES.get('file')
        if file:
            config = ToolsConfig.get_config()
            try:
                check_upload(
                    file, [name for name in allowed_media_extensions(config) if name in IMAGE_EXTENSIONS], config)
                return self._change(request, project_id, slide_id, lambda project: _store(
                    file, f'tools/slideshow/{project.pk}/media', config))
            except ValidationError as error:
                raise bad_request(' '.join(error.messages))
            except OSError as error:
                logger.error('Failed to upload a title picture: %s', error, exc_info=True)
                raise bad_request(f'{file.name}: {error}')
        chosen = SlideshowMedia.objects.filter(
            is_library=True, media_type='image', pk=request.data['media_id']).first() \
            if type(request.data.get('media_id')) is int else None
        if chosen is None:
            raise bad_request(_('Please choose a picture.'))
        check_licenses(request, [chosen.pk])
        return self._change(request, project_id, slide_id, lambda project: chosen.file.name)

    def delete(self, request, project_id, slide_id):
        """Show the title on a plain colour again."""
        return self._change(request, project_id, slide_id, lambda project: '')


class RemoveView(EditorAPIView):
    """Remove slides; they can be brought back for a day."""

    def post(self, request, project_id):
        """Remove the chosen slides."""
        with editing(request, project_id) as project:
            slides = self.slides_in(project, request.data.get('ids'), removed_at=None)
            removed = list(slides.values_list('pk', flat=True))
            slides.update(removed_at=timezone.now())
            project.touch()
        return self.answer(project, request, removed=removed)


class RestoreView(EditorAPIView):
    """Bring removed slides back."""

    def post(self, request, project_id):
        """Put the slides back at their old place."""
        with editing(request, project_id) as project:
            slides = self.slides_in(project, request.data.get('ids'), removed_at__isnull=False)
            if not slides.update(removed_at=None):
                raise bad_request(_('These slides cannot be brought back any more.'))
            project.touch()
        return self.answer(project, request)


class MakeLibraryView(EditorAPIView):
    """Put slides or the music into the library."""

    def post(self, request, project_id):
        """Add library entries for the chosen files; files already there are skipped."""
        project = get_object_or_404(SlideshowProject, pk=project_id)
        if request.data.get('kind') == 'audio':
            model, files, fields = SlideshowAudio, project.audio_files.all(), ('name', 'duration')
        else:
            model, fields = SlideshowMedia, ('name', 'media_type')
            files = self.slides_in(project, request.data.get('ids'), removed_at=None).exclude(media_type='title')
        added = 0
        for entry in files:
            if not model.objects.filter(is_library=True, file=entry.file.name).exists():
                model.objects.create(
                    file=entry.file, is_library=True, **{name: getattr(entry, name) for name in fields})
                added += 1
        return self.answer(project, request, added=added)


class GenerateView(EditorAPIView):
    """Make the video."""

    def post(self, request, project_id):
        """Queue the render."""
        from .tasks import generate_slideshow_task

        # The project shows as processing before the render is queued, so a
        # second click cannot queue it again.
        with editing(request, project_id) as project:
            if not project.slides().exists():
                raise bad_request(_('No media files in project'))
            before = project.status
            SlideshowProject.objects.filter(pk=project.pk).update(
                status='processing', error_message='', updated_at=timezone.now())
        try:
            generate_slideshow_task.delay(project.pk)
        except Exception:
            SlideshowProject.objects.filter(pk=project.pk).update(status=before)
            raise
        logger.info('Slideshow generation started: project_id=%s', project.pk)
        return self.answer(project, request)


class PreviewView(EditorAPIView):
    """Make a short sample from a slide on."""

    def post(self, request, project_id):
        """Queue the sample; it does not touch the finished video."""
        from .tasks import preview_slideshow_task

        with editing(request, project_id) as project:
            if project.is_preview_busy:
                raise Refused(_('A sample is already being made.'), 'busy')
            slide = self.slides_in(project, [request.data.get('slide')], removed_at=None).first()
            if slide is None:
                raise bad_request(_('No media files in project'))
            SlideshowProject.objects.filter(pk=project.pk).update(
                preview_status='processing', preview_error='', preview_at=timezone.now())
        try:
            preview_slideshow_task.delay(project.pk, slide.pk)
        except Exception:
            SlideshowProject.objects.filter(pk=project.pk).update(preview_status='')
            raise
        return self.answer(project, request)
