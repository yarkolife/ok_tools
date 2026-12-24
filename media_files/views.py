"""Views for media files app."""

import logging
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods
from django.utils.translation import gettext_lazy as _
from pathlib import Path

from .models import VideoFile


logger = logging.getLogger('django')


def _refuse(text, status=409):
    return JsonResponse({'error': str(text)}, status=status)


@login_required
@require_http_methods(["POST"])
def convert_for_broadcast(request, video_id):
    """Queue the conversion of a file into the format of the channel."""
    return _make_version(request, video_id)


@login_required
@require_http_methods(["POST"])
def repair_sound(request, video_id):
    """Queue a version with repaired sound, also in the format of the channel."""
    return _make_version(request, video_id, sound=True)


def _make_version(request, video_id, sound=False):
    from media_files import broadcast_check, sound_check
    from media_files.convert import conversion_running, conversion_source, queue_plain_encode
    from media_files.utils import get_target_encode_preset

    if not request.user.is_staff:
        return _refuse(_('Only staff members can convert videos.'), 403)
    video = get_object_or_404(VideoFile.objects.select_related('storage_location'), id=video_id)
    preset = get_target_encode_preset()
    result = broadcast_check.verdict(video, preset)
    if sound:
        if not broadcast_check.can_repair_sound(video, preset, result):
            return _refuse(_('The sound of this file does not need to be corrected or cannot be corrected.'))
    elif preset is None or not result or not result['convertible']:
        return _refuse(_('This file does not need to be converted or cannot be converted.'))
    if conversion_running(video.number):
        return _refuse(_('This video is already being converted.'))
    if broadcast_check.fit_version(video, preset, sound=sound):
        return _refuse(_('There is already a suitable version of this video.'))
    source = conversion_source(video)
    if not Path(source.full_path).is_file():
        return _refuse(_('The file is not on the storage at the moment.'))
    details = {'sound': sound_check.fault(video)} if sound else {}
    try:
        queue_plain_encode(source, request.user, preset.name, **details)
    except Exception as error:
        logger.error('Could not queue the conversion of %s: %s', source.full_path, error)
        return _refuse(_('The conversion could not be started.'), 500)
    return JsonResponse({'message': _('Being converted …')})


@login_required
@require_http_methods(["POST"])
def sound_intended(request, video_id, intended=True):
    """Remove the note on the sound of a file, or show it again."""
    from media_files import sound_check

    if not request.user.is_staff:
        return _refuse(_('Only staff members can do this.'), 403)
    video = get_object_or_404(VideoFile, id=video_id)
    if not sound_check.known_fault(video):
        return _refuse(_('There is no note on the sound of this file any more.'))
    sound_check.accept(video, intended)
    return JsonResponse({'message': _('The note is removed.') if intended else _('The note is shown again.')})
