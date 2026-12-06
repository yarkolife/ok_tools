"""Load the media library numbers of a year for the review cards.

The numbers are exported from the PeerTube database with
``deployment/scripts/peertube-year-stats.sql`` and read from a file or from
standard input::

    psql ... -v year=2026 -v channel=okmq -f peertube-year-stats.sql > mediathek.json
    python manage.py rueckblick_mediathek 2026 < mediathek.json

The file holds only sums per video (views, seconds watched, views to the
end), nothing about the viewers. Build the cards again afterwards.
"""

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from rueckblick.services.media import export_path
import json
import sys


class Command(BaseCommand):
    """Keep a PeerTube export of the year next to the review pictures."""

    help = 'Load the media library numbers of a year (PeerTube export) for the review cards.'

    def add_arguments(self, parser):
        parser.add_argument('year', type=int)
        parser.add_argument('file', nargs='?', default='-', help='JSON export; "-" or nothing: standard input')

    def handle(self, year, file, **options):
        """Check the export and keep it."""
        try:
            raw = sys.stdin.read() if file == '-' else open(file, encoding='utf-8').read()
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise CommandError(f'No readable export: {exc}')
        videos = data.get('videos')
        if data.get('year') != year or not isinstance(videos, list):
            raise CommandError(f'The file is no export of {year}.')
        for video in videos:
            if not {'uuid', 'viewers', 'watch_seconds', 'completed'} <= set(video):
                raise CommandError(f'Incomplete video entry: {video}')
        path = export_path(year)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')
        self.stdout.write(
            f"{len(videos)} videos, {sum(v['viewers'] for v in videos)} views, "
            f"{sum(v['watch_seconds'] for v in videos) // 3600} hours watched, "
            f"{sum(v['completed'] for v in videos)} to the end (until {data.get('until', '?')})")
