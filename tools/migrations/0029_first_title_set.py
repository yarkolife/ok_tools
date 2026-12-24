"""The clips of the former action "intro/outro and full overlays" and its look as a set."""

from django.conf import settings
from django.db import migrations
from pathlib import Path


NAME = 'Vor- und Abspann (wie bisher)'
FILES = {'intro': ('Vorspann', 'intro_outro/intro.mp4'), 'outro': ('Abspann', 'intro_outro/outro.mp4')}
SIZES = {'title': 3.333, 'subtitle': 2.5, 'responsibility': 2.604, 'channel': 1.979}


def _part(title_top: float, subtitle_top: float) -> dict:
    """The places are those of the former overlays, in percent instead of pixels."""
    def group(line, x, ax, top, effect, at):
        return {'lines': [line], 'x': x, 'ax': ax, 'y': round(top / 10.8, 3), 'ay': 0, 'style': 'plain',
                'font': 'roboto', 'effect': effect, 'at': at, 'seconds': 5.0 - at, 'width': 88}

    return {
        'lines': {key: {'on': True, 'size': size, 'color': '#ffffff'} for key, size in SIZES.items()},
        'groups': [
            group('title', 50, .5, title_top, 'fade', 0.0),
            group('subtitle', 50, .5, subtitle_top, 'fade', .2),
            group('responsibility', 93.75, 1, 871, 'rise', .2),
            group('channel', 93.75, 1, 940, 'side', .2)]}


def create(apps, schema_editor):
    """Only where the former action could work at all: with both files."""
    clips, sets = apps.get_model('tools', 'TitleClip'), apps.get_model('tools', 'TitleSet')
    root = Path(settings.MEDIA_ROOT)
    if not all((root / path).is_file() for _name, path in FILES.values()):
        return
    chosen = {
        which: clips.objects.get_or_create(file=path, defaults={'name': name})[0].pk
        for which, (name, path) in FILES.items()}
    sets.objects.get_or_create(name=NAME, defaults={'design': {
        'clips': chosen, 'where': {'start': 'clip', 'end': 'clip'},
        'intro': _part(611, 766), 'outro': _part(521, 686)}})


class Migration(migrations.Migration):

    dependencies = [('tools', '0028_title_sets')]

    operations = [migrations.RunPython(create, migrations.RunPython.noop)]
