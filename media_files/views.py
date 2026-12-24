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


@login_required
@require_http_methods(["POST"])
def convert_for_broadcast(request, video_id):
    """Queue the conversion of a file into the format of the channel."""
    from media_files import broadcast_check
    from media_files.convert import conversion_running, conversion_source, queue_plain_encode
    from media_files.utils import get_target_encode_preset

    def refuse(text, status=409):
        return JsonResponse({'error': str(text)}, status=status)

    if not request.user.is_staff:
        return refuse(_('Only staff members can convert videos.'), 403)
    video = get_object_or_404(VideoFile.objects.select_related('storage_location'), id=video_id)
    preset = get_target_encode_preset()
    result = broadcast_check.verdict(video, preset)
    if preset is None or not result or not result['convertible']:
        return refuse(_('This file does not need to be converted or cannot be converted.'))
    if conversion_running(video.number):
        return refuse(_('This video is already being converted.'))
    if broadcast_check.fit_version(video, preset):
        return refuse(_('There is already a suitable version of this video.'))
    source = conversion_source(video)
    if not Path(source.full_path).is_file():
        return refuse(_('The file is not on the storage at the moment.'))
    try:
        queue_plain_encode(source, request.user, preset.name)
    except Exception as error:
        logger.error('Could not queue the conversion of %s: %s', source.full_path, error)
        return refuse(_('The conversion could not be started.'), 500)
    return JsonResponse({'message': _('Being converted …')})
