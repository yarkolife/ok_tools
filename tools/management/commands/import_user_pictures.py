"""Add pictures of users that were downloaded before to the slideshow library."""

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from pathlib import Path
from tools.services import user_pictures


class Command(BaseCommand):
    """Can be run again at any time; nothing is added twice."""

    help = (
        'Copy the pictures users uploaded for screen boards into the slideshow library, '
        'if the downloaded file is still on the server.')

    def handle(self, *args, **options):
        """Add what is missing and say what was left out."""
        if not user_pictures.is_available():
            raise CommandError('The Nextcloud integration is switched off.')
        from licenses.models import NextcloudVideoFile

        added = missing = failed = known = 0
        for video in NextcloudVideoFile.objects.select_related('license').order_by('pk'):
            if not video.is_image:
                continue
            if not video.local_path or not Path(video.local_path).is_file():
                missing += 1
                continue
            try:
                if user_pictures.add(video, video.local_path):
                    added += 1
                else:
                    known += 1
            except Exception as error:
                failed += 1
                self.stderr.write(f'{video.local_path}: {error}')
        self.stdout.write(
            f'Added: {added}, already known: {known}, '
            f'no file on the server: {missing}, not readable: {failed}')
