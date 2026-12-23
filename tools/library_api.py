"""API of the shared slideshow library: folders, moving and deleting files.

``kind`` in the URL is ``media`` (pictures and videos) or ``audio`` (music);
both have their own folders. All staff members work on the same library.
"""

from .models import LibraryFolder
from .models import SlideshowAudio
from .models import SlideshowMedia
from .models import SlideshowProject
from .models import ToolsConfig
from .services import user_pictures
from .services.uploads import allowed_audio_extensions
from .services.uploads import check_upload
from .services.video_generator import VideoGenerator
from .services.video_generator import VideoGeneratorError
from .utils import resolve_tools_file_path
from .views import check_tools_enabled
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import transaction
from django.db.models import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from pathlib import Path
from rest_framework import exceptions
from rest_framework import status
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView
import logging


logger = logging.getLogger('django')

MODELS = {'media': SlideshowMedia, 'audio': SlideshowAudio}


def folder_from(data, kind: str) -> LibraryFolder | None:
    """The folder named in a request; None stands for "no folder".

    Only pictures of users come into their folder, see LibraryMoveView.
    """
    value = data.get('folder')
    if value in (None, '', 'null'):
        return None
    try:
        return LibraryFolder.objects.get(pk=value, kind=kind)
    except (LibraryFolder.DoesNotExist, ValueError, TypeError):
        raise exceptions.ValidationError(
            {'error': _('This folder does not exist any more. Please reload the page.')})


def folder_list(kind: str) -> list[dict]:
    """The folders of one list in the order they are shown, that of the users first."""
    folders = LibraryFolder.objects.filter(kind=kind, is_for_users=False)
    users = [LibraryFolder.for_users()] if kind == 'media' and user_pictures.is_available() else []
    return [
        {'id': folder.pk, 'name': str(folder), 'fixed': folder.is_for_users}
        for folder in (*users, *folders)]


def refuse_users_folder(folder: LibraryFolder | None) -> None:
    """Keep the folder of the users as it is."""
    if folder is not None and folder.is_for_users:
        raise exceptions.ValidationError({'error': _(
            'This folder is filled with pictures of users and cannot be changed.')})


def audio_seconds(audio: SlideshowAudio) -> float | None:
    """Length of the music, or None when ffprobe cannot read it."""
    config = ToolsConfig.get_config()
    try:
        # The codec is given only to keep the generator from looking for one.
        generator = VideoGenerator(SlideshowProject(video_codec='libx264'))
        return generator.get_audio_duration(resolve_tools_file_path(audio.file, config))
    except (VideoGeneratorError, OSError) as error:
        logger.warning('Could not read the length of %s: %s', audio.file.name, error)
        return None


class LibraryAPIView(APIView):
    """Staff only, and only while the tools are switched on."""

    permission_classes = [IsAdminUser]

    def initial(self, request, *args, **kwargs):
        """Refuse unknown lists before any view code runs."""
        check_tools_enabled()
        super().initial(request, *args, **kwargs)
        if 'kind' in kwargs and kwargs['kind'] not in MODELS:
            raise Http404

    def chosen(self, request, kind: str):
        """The library files whose ids are in the request."""
        ids = request.data.get('ids')
        if not isinstance(ids, list) or not ids or not all(type(pk) is int for pk in ids):
            raise exceptions.ValidationError({'error': _('No files selected')})
        return MODELS[kind].objects.filter(is_library=True, pk__in=ids)


def _save_folder(folder: LibraryFolder, name) -> Response:
    folder.name = str(name or '').strip()
    try:
        folder.full_clean()
        with transaction.atomic():
            folder.save()
    except ValidationError as error:
        return Response({'error': ' '.join(error.messages)}, status=status.HTTP_400_BAD_REQUEST)
    except IntegrityError:
        # Somebody else created it at the same moment.
        return Response(
            {'error': _('There is already a folder with this name.')},
            status=status.HTTP_400_BAD_REQUEST)
    return Response({'status': 'success', 'folder': {'id': folder.pk, 'name': folder.name}})


class LibraryFoldersView(LibraryAPIView):
    """Create a folder."""

    def post(self, request, kind):
        """Create the folder named in the request."""
        return _save_folder(LibraryFolder(kind=kind), request.data.get('name'))


class LibraryFolderView(LibraryAPIView):
    """Rename or delete a folder."""

    def put(self, request, kind, folder_id):
        """Rename the folder."""
        folder = get_object_or_404(LibraryFolder, pk=folder_id, kind=kind)
        refuse_users_folder(folder)
        return _save_folder(folder, request.data.get('name'))

    def delete(self, request, kind, folder_id):
        """Delete the folder if it is empty."""
        folder = get_object_or_404(LibraryFolder, pk=folder_id, kind=kind)
        refuse_users_folder(folder)
        try:
            folder.delete()
        except ProtectedError:
            return Response(
                {'error': _('Only an empty folder can be deleted.')},
                status=status.HTTP_400_BAD_REQUEST)
        return Response({'status': 'success'})


class LibraryMoveView(LibraryAPIView):
    """Move files to another folder."""

    def post(self, request, kind):
        """Move the chosen files."""
        folder = folder_from(request.data, kind)
        chosen = self.chosen(request, kind)
        if kind == 'media' and chosen.filter(user_picture=None).exists():
            refuse_users_folder(folder)
        count = chosen.update(folder=folder)
        return Response({'status': 'success', 'count': count})


class LibraryBulkDeleteView(LibraryAPIView):
    """Delete files from the library; slideshows that use them keep them."""

    def post(self, request, kind):
        """Delete the chosen files."""
        count = self.chosen(request, kind).delete()[0]
        logger.info('Deleted %s %s file(s) from the slideshow library', count, kind)
        return Response({'status': 'success', 'count': count})


class LibraryAudioUploadView(LibraryAPIView):
    """Upload music to the library."""

    def post(self, request):
        """Store the files in the open folder."""
        config = ToolsConfig.get_config()
        extensions = allowed_audio_extensions(config)
        folder = folder_from(request.data, 'audio')
        uploaded, errors = [], []
        for file in request.FILES.getlist('files'):
            try:
                check_upload(file, extensions, config)
            except ValidationError as error:
                errors.append(f"{file.name}: {' '.join(error.messages)}")
                continue
            audio = SlideshowAudio.objects.create(
                file=file, name=Path(file.name).stem[:255], is_library=True, folder=folder)
            audio.duration = audio_seconds(audio)
            audio.save(update_fields=['duration'])
            uploaded.append({'id': audio.pk, 'name': audio.name})
        if not uploaded:
            return Response(
                {'error': '\n'.join(errors) or _('No files provided')},
                status=status.HTTP_400_BAD_REQUEST)
        return Response({'status': 'success', 'uploaded': uploaded, 'errors': errors or None})
