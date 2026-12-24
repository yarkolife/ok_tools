"""Shared sets of titles and the clips for start and end, for all staff."""

from .library_api import LibraryAPIView
from .models import TitleClip
from .models import TitleSet
from .models import ToolsConfig
from .models import VideoTitles
from .services import titles
from .services.title_clips import LONGEST_CLIP
from .services.title_clips import seconds_of
from .services.uploads import check_upload
from .views import _media_files_available
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext as _
from pathlib import Path
from PIL import Image
from rest_framework import exceptions
from rest_framework import status
from rest_framework.response import Response
import io
import subprocess


VIDEO_EXTENSIONS = ['mp4', 'mov', 'm4v', 'mkv', 'avi', 'webm', 'mpg', 'mpeg', 'mxf']


def clip_list() -> list[dict]:
    """The clips for the page."""
    return [
        {'id': clip.pk, 'name': clip.name, 'seconds': seconds_of(clip),
         'url': reverse('tools:media_stream', args=[clip.file.name])}
        for clip in TitleClip.objects.all()]


def set_list() -> list[dict]:
    """The sets for the page, the default one first."""
    return [
        {'id': item.pk, 'name': item.name, 'default': item.is_default, 'design': titles.clean_design(item.design),
         'picture': f"{reverse('tools:titles_set_picture', args=[item.pk])}?v={item.updated_at.timestamp():.0f}"}
        for item in TitleSet.objects.all()]


def _refuse(text: str):
    raise exceptions.ValidationError({'error': text})


def _name(given, model, own=None) -> str:
    """A name that no other record has."""
    name = ' '.join(str(given or '').split())
    if not name:
        _refuse(_('Please enter a name.'))
    if len(name) > 100:
        _refuse(_('The name is too long.'))
    if model.objects.filter(name__iexact=name).exclude(pk=own and own.pk).exists():
        _refuse(_('This name is already taken.'))
    return name


class SetsView(LibraryAPIView):
    """All sets."""

    def get(self, request):
        """List them."""
        return Response({'sets': set_list()})

    def post(self, request):
        """Keep a design under a new name."""
        name, design = _name(request.data.get('name'), TitleSet), request.data.get('design')
        if not isinstance(design, dict):
            _refuse(_('The titles are missing in the request.'))
        TitleSet.objects.create(
            name=name, design=titles.apply_set(titles.clean_design(design), None), updated_by=request.user)
        return Response({'sets': set_list()}, status=status.HTTP_201_CREATED)


class SetView(LibraryAPIView):
    """One set."""

    @transaction.atomic
    def post(self, request, pk: int):
        """Rename it, replace its design, or make it the default."""
        item = get_object_or_404(TitleSet.objects.select_for_update(), pk=pk)
        if 'name' in request.data:
            item.name = _name(request.data['name'], TitleSet, item)
        if isinstance(request.data.get('design'), dict):
            item.design = titles.apply_set(titles.clean_design(request.data['design']), None)
        if 'default' in request.data:
            item.is_default = request.data['default'] is True
            if item.is_default:
                TitleSet.objects.exclude(pk=pk).update(is_default=False)
        item.updated_by = request.user
        item.save()
        return Response({'sets': set_list()})

    def delete(self, request, pk: int):
        """Videos made with it, and their designs, stay."""
        get_object_or_404(TitleSet, pk=pk).delete()
        return Response({'sets': set_list()})


class SetPictureView(LibraryAPIView):
    """Example of a set for the gallery."""

    def get(self, request, pk: int):
        """Above the clip if the texts are there, else transparent."""
        design = titles.clean_design(get_object_or_404(TitleSet, pk=pk).design)
        which = titles.shown_parts(design)[0]
        picture = titles.example(design[which])
        clip = TitleClip.objects.filter(pk=design['clips'].get(which)).first() if which in design['clips'] else None
        if clip and _media_files_available():
            frame = _frame(clip, picture.size)
            if frame:
                picture = Image.alpha_composite(frame, picture)
        response = HttpResponse(content_type='image/png')
        picture.save(response, 'PNG')
        response['Cache-Control'] = 'private, max-age=86400'
        return response


def _frame(clip, size):
    from .titles_api import target_encode
    from media_files.rendering.ffmpeg import grab_frame

    try:
        data = grab_frame(clip.file.path, target_encode(), seconds_of(clip) / 2, width=size[0])
        return Image.open(io.BytesIO(data)).convert('RGBA').resize(size)
    except (OSError, subprocess.SubprocessError):
        return None


class ClipsView(LibraryAPIView):
    """All clips."""

    def get(self, request):
        """List them."""
        return Response({'clips': clip_list()})

    def post(self, request):
        """Upload one."""
        from media_files.codec_support import undecodable_codec
        from media_files.codec_support import undecodable_message

        if not _media_files_available():
            raise Http404
        file = request.FILES.get('file')
        if not file:
            _refuse(_('No file provided'))
        try:
            check_upload(file, VIDEO_EXTENSIONS, ToolsConfig.get_config())
        except ValidationError as error:
            _refuse(' '.join(error.messages))
        name = _name(request.data.get('name') or Path(file.name).stem[:100], TitleClip)
        clip = TitleClip(name=name, created_by=request.user)
        clip.file.save(Path(file.name).name, file, save=False)
        try:
            path = clip.file.path
            codec = undecodable_codec(path)
            if codec:
                _refuse(undecodable_message(file.name, codec))
            clip.seconds = _length(path)
            if clip.seconds <= 0:
                _refuse(_('The video file cannot be read.'))
            if clip.seconds > LONGEST_CLIP:
                _refuse(_('A clip can be at most {seconds} seconds long.').format(seconds=LONGEST_CLIP))
            clip.save()
        except Exception:
            clip.file.delete(save=False)
            raise
        return Response({'clips': clip_list(), 'id': clip.pk}, status=status.HTTP_201_CREATED)


def _length(path: str) -> float:
    """Seconds of the picture; 0 for a file without one."""
    from .titles_api import target_encode
    from media_files.rendering.ffmpeg import _picture_seconds
    from media_files.rendering.ffmpeg import grab_frame

    try:
        return _picture_seconds(path) if grab_frame(path, target_encode(), 0, width=160) else 0.0
    except (ValueError, TypeError, subprocess.SubprocessError):
        return 0.0


class ClipView(LibraryAPIView):
    """One clip."""

    def post(self, request, pk: int):
        """Rename it."""
        clip = get_object_or_404(TitleClip, pk=pk)
        clip.name = _name(request.data.get('name'), TitleClip, clip)
        clip.save(update_fields=['name'])
        return Response({'clips': clip_list()})

    def delete(self, request, pk: int):
        """Delete it unless a set needs it; videos that have chosen it are named."""
        clip = get_object_or_404(TitleClip, pk=pk)
        sets = [item.name for item in TitleSet.objects.all()
                if pk in titles.clean_design(item.design)['clips'].values()]
        if sets:
            _refuse(_('The clip is used by: {names}. Please choose another one there first.').format(
                names=', '.join(sets)))
        numbers = [str(item.number) for item in VideoTitles.objects.order_by('number')
                   if pk in titles.clean_design(item.design)['clips'].values()]
        if numbers and request.query_params.get('sure') != '1':
            return Response({'code': 'used', 'error': _(
                'The clip is chosen for the videos {numbers}. Finished videos stay as they are, but a new version '
                'needs another clip.').format(numbers=', '.join(numbers[:20]))}, status=status.HTTP_409_CONFLICT)
        clip.delete()
        clip.file.delete(save=False)
        return Response({'clips': clip_list()})
