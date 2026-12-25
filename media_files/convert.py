"""Encode a video again in the format of the channel, without overlays."""

from datetime import timedelta
from django.conf import settings
from django.urls import NoReverseMatch
from django.urls import reverse
from django.utils import timezone
from media_files.models import FileOperation
from media_files.models import VideoFile
from pathlib import Path


def _running():
    """Renders in progress.

    Operations older than 12 hours are ignored: a worker that died leaves
    its operation "in progress" for good and must not block a new render.
    """
    return FileOperation.objects.filter(
        operation_type='RENDER', status='IN_PROGRESS',
        performed_at__gte=timezone.now() - timedelta(hours=12))


def render_running(source, **flags) -> bool:
    """True while a render of the same kind for this source is in progress."""
    query = _running().filter(details__source_video_id=source.id)
    for key, value in flags.items():
        query = query.filter(**{f'details__{key}': value})
    return query.exists()


def conversion_running(number) -> bool:
    """True while any version of a number is being encoded again."""
    return _running().filter(video_file__number=number, details__plain_encode=True).exists()


def conversion_source(video) -> VideoFile:
    """The file to read: a copy in the playout folder is left alone if there is another.

    The new version is written next to its source, and planning looks for
    versions outside the playout folders first.
    """
    if video.storage_location.storage_type != 'PLAYOUT':
        return video
    return VideoFile.objects.filter(
        number=video.number, filename=video.filename, is_available=True, is_preview=False,
    ).exclude(storage_location__storage_type='PLAYOUT').order_by('-created_at').first() or video


def _free_name(source) -> Path | None:
    """Path of the next free version ``_vN`` next to the source."""
    folder = Path(source.file_path).parent
    root = Path(source.storage_location.path)
    for version in range(1, 1000):
        path = folder / f'{Path(source.filename).stem}_v{version}.mp4'
        known = VideoFile.objects.filter(
            storage_location=source.storage_location, file_path=path.as_posix()).exists()
        if not known and not (root / path).exists():
            return path
    return None


def queue_plain_encode(source, user, encode_name: str, /, **details) -> VideoFile:
    """Queue the encoding; returns the new version, which is not available yet.

    ``details`` are stored with the operation; ``titles`` puts titles on the video.
    """
    from media_files.tasks import render_video_task

    path = _free_name(source)
    if path is None:
        raise RuntimeError(f'Too many versions of {source.filename}')
    (Path(source.storage_location.path) / path).parent.mkdir(parents=True, exist_ok=True)
    video = VideoFile.objects.create(
        number=source.number, filename=path.name, file_path=path.as_posix(),
        storage_location=source.storage_location, is_available=False)
    operation = FileOperation.objects.create(
        video_file=video, operation_type='RENDER', status='IN_PROGRESS', performed_by=user,
        source_location=source.storage_location, destination_location=source.storage_location,
        details={
            'source_video_id': source.id,
            'encode': encode_name,
            'use_intro_outro': False,
            'preview': False,
            'plain_encode': True,
            'elements': {},
            'styles': {},
            'overlay_texts': {},
            **details,
        })
    try:
        FileOperation.job_sent(operation.pk, render_video_task.delay(operation.id))
    except Exception as error:
        operation.status = 'FAILED'
        operation.error_message = str(error)
        operation.save(update_fields=['status', 'error_message'])
        raise
    return video


def drop_placeholder(operation) -> None:
    """Remove the entry of a video that will not be made; the operation stays.

    The operation moves to the source, otherwise it would be deleted with the
    entry. Nothing happens if there is a file after all.
    """
    video = operation.video_file
    source = VideoFile.objects.filter(pk=(operation.details or {}).get('source_video_id')).first()
    if source is None or source.pk == video.pk or video.is_available or Path(video.full_path).exists():
        return
    FileOperation.objects.filter(pk=operation.pk).update(video_file=source)
    video.delete()


def titles_url(video) -> str:
    """Address of the editor for titles on this video; empty without the tools."""
    if not getattr(settings, 'TOOLS_ENABLED', False):
        return ''
    try:
        return reverse('tools:video_render', args=[video.pk])
    except NoReverseMatch:
        return ''
