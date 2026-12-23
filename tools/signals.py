"""Remove slideshow files from disk once nothing refers to them any more.

Slides, library entries and copies of a project share their files, so a file
may only go with the last record that names it. Signals cover every way a
record can be deleted: the tools pages, the admin and the weekly cleanup.
"""

from .models import SlideshowAudio
from .models import SlideshowMedia
from .models import SlideshowProject
from .utils import resolve_tools_file_path
from .utils import resolve_tools_output_path
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete
from django.dispatch import receiver
import logging


logger = logging.getLogger('django')

# The storage may be a share with other material: never touch anything else.
OWN_FOLDERS = ('tools/slideshow/', 'tools/library/')


def _is_used(name: str) -> bool:
    return (
        SlideshowMedia.objects.filter(file=name).exists()
        or SlideshowAudio.objects.filter(file=name).exists()
        or SlideshowProject.objects.filter(Q(output_file=name) | Q(preview_file=name)).exists())


def discard(file, resolve) -> None:
    """Delete the file after the commit, unless a record still names it."""
    name = getattr(file, 'name', '') or ''
    if not name.startswith(OWN_FOLDERS) or '..' in name.split('/'):
        return

    def delete():
        try:
            if not _is_used(name):
                resolve(file).unlink(missing_ok=True)
        except Exception:
            # The record is gone; a file that stays behind must not break that.
            logger.warning('Could not delete the slideshow file %s', name, exc_info=True)

    transaction.on_commit(delete)


@receiver(post_delete, sender=SlideshowMedia, dispatch_uid='tools.discard_slideshow_media')
@receiver(post_delete, sender=SlideshowAudio, dispatch_uid='tools.discard_slideshow_audio')
def discard_source_file(sender, instance, **kwargs):
    """Delete the picture, video or music of a deleted record."""
    discard(instance.file, resolve_tools_file_path)


@receiver(post_delete, sender=SlideshowProject, dispatch_uid='tools.discard_slideshow_output')
def discard_output_file(sender, instance, **kwargs):
    """Delete the generated videos of a deleted project."""
    discard(instance.output_file, resolve_tools_output_path)
    discard(instance.preview_file, resolve_tools_output_path)
