"""Reels made before OK-Tools kept them are attached to their licenses."""

from django.apps import apps as installed
from django.db import migrations
from pathlib import Path
import re


def attach(apps, schema_editor):
    """The newest reel file of every number; its settings were never stored."""
    if not installed.is_installed('media_files'):
        return
    reels = apps.get_model('tools', 'Reel')
    licenses = dict(apps.get_model('licenses', 'License').objects.values_list('number', 'pk'))
    files = apps.get_model('media_files', 'VideoFile').objects.filter(is_preview=True, is_available=True)
    for video in files.order_by('-created_at').iterator():
        if video.number in licenses and re.search(r'(^|_)reel(_|$)', Path(video.filename).stem.lower()):
            reels.objects.get_or_create(
                license_id=licenses[video.number],
                defaults={'filename': video.filename, 'rendered_at': video.created_at})


class Migration(migrations.Migration):

    dependencies = [('tools', '0030_reel')]
    if installed.is_installed('media_files'):
        dependencies.append(('media_files', '0035_videofile_sound_state'))

    operations = [migrations.RunPython(attach, migrations.RunPython.noop)]
