"""Pictures and views from the films themselves: a frame and media library views.

A frame comes from the film's video file in the archive (``VideoFile`` of the
release, read with ffmpeg); without a file, from the preview picture of its
media library video. Of a few moments the sharpest is taken (most edges,
so no motion blur, black fade or flat test pattern), and the bottom of the
frame is cut off: burnt-in subtitles and lower thirds sit there and would
run into the text of the card.

Media library numbers come from a yearly export of the PeerTube database
(``manage.py rueckblick_mediathek``, see ``deployment/scripts/peertube-year-stats.sql``):
per video the views in the year, the time watched and how many watched to
the end. Without an export only the public API is read: ``views`` of the video
so far, the other numbers need a login of the channel's owner.
"""

from PIL import Image
from PIL import ImageFilter
from PIL import ImageStat
from io import BytesIO
from django.conf import settings
from pathlib import Path
from typing import Optional
import json
import logging
import os
import subprocess


logger = logging.getLogger('django')

MOMENTS = (0.2, 0.35, 0.5, 0.65)    # parts of the running time a frame is tried at
FRAME_WIDTH = 1920
KEEP_HEIGHT = 0.8                   # the top part of a frame that is used; subtitles sit below


def _video_api(url: str):
    """Return ``(base url, video id)`` of a media library link, or None."""
    from licenses.services.peertube_service import video_target

    return video_target(url)


def _video(url: str) -> Optional[dict]:
    from licenses.services.peertube_service import peertube_get_json

    target = _video_api(url)
    if target is None:
        return None
    base, video_id = target
    try:
        return peertube_get_json(base, f'/api/v1/videos/{video_id}', timeout=10)
    except Exception as exc:
        logger.info('Year in review: no media library data for %s (%s)', url, exc)
        return None


def video_uuid(url: str) -> Optional[str]:
    """Return the UUID of a media library link (``/w/<short id>`` or ``/videos/watch/<uuid>``)."""
    from licenses.services.peertube_service import video_uuid as from_link

    return from_link(url)


def peertube_views(url: str) -> Optional[dict]:
    """Return ``{'views': n}``, the views of the video so far, or None if unreadable."""
    video = _video(url)
    if video is None:
        return None
    try:
        return {'views': int(video.get('views') or 0)}
    except (TypeError, ValueError):
        return None


def export_path(year: int) -> Path:
    """Where the media library export of a year is kept, next to the pictures."""
    return Path(settings.MEDIA_ROOT) / '.rueckblick' / str(year) / 'mediathek.json'


def load_export(year: int) -> Optional[dict]:
    """Return the export of the year as ``{uuid: numbers}``, or None without one."""
    path = export_path(year)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    return {video['uuid']: video for video in data.get('videos', [])}


def library_numbers(year: int):
    """Return ``fetch(url)`` for the media library numbers of the year.

    With an export of the year the numbers are of that year: views, seconds
    watched and how many watched to the end; a video missing from it was not
    watched. Without one, the numbers OK-Tools collects every night (views to
    the end estimated), else the views so far from the public API.
    """
    videos = load_export(year)
    if videos is None:
        return collected_numbers(year) or peertube_views

    def fetch(url: str) -> Optional[dict]:
        key = video_uuid(url)
        if key is None:
            return None
        video = videos.get(key, {})
        return {'views': int(video.get('viewers') or 0),
                'watch_seconds': int(video.get('watch_seconds') or 0),
                'completed': int(video.get('completed') or 0),
                'in_year': True}
    return fetch


def _trim(image: Image.Image) -> Image.Image:
    """Return the frame without its bottom part (subtitles, lower thirds)."""
    width, height = image.size
    return image.crop((0, 0, width, int(height * KEEP_HEIGHT)))


def _score(image: Image.Image) -> float:
    """Return how sharp a frame is; nearly black, white or flat frames score nothing."""
    grey = image.convert('L').resize((480, 270))
    mean = ImageStat.Stat(grey).mean[0]
    if mean < 35 or mean > 225:
        return 0.0
    edges = grey.filter(ImageFilter.FIND_EDGES).crop((1, 1, 479, 269))   # the filter marks the border
    return ImageStat.Stat(edges).mean[0]


def _grab(path: str, second: float) -> Optional[Image.Image]:
    command = ['ffmpeg', '-v', 'error', '-ss', f'{second:.2f}', '-i', path, '-frames:v', '1',
               '-vf', f'scale={FRAME_WIDTH}:-2', '-f', 'image2', '-c:v', 'mjpeg', '-q:v', '3', 'pipe:1']
    try:
        result = subprocess.run(command, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.info('Year in review: no frame from %s (%s)', path, exc)
        return None
    if result.returncode or not result.stdout:
        return None
    try:
        return Image.open(BytesIO(result.stdout)).convert('RGB')
    except Exception:
        return None


def file_frame(license_number: int) -> Optional[Image.Image]:
    """Return the best of a few frames of the release's video file in the archive."""
    if not license_number:
        return None
    try:
        from media_files.models import VideoFile
    except Exception:
        return None
    video = (VideoFile.objects
             .filter(license__number=license_number, is_available=True)
             .select_related('storage_location')
             .first())
    if video is None:
        return None
    path = video.full_path
    if not os.path.exists(path):
        return None
    length = video.duration.total_seconds() if video.duration else 0
    if length < 2:
        return None
    best, best_score = None, 0.0
    for part in MOMENTS:
        frame = _grab(path, length * part)
        if frame is None:
            continue
        frame = _trim(frame)
        score = _score(frame)
        if score > best_score:
            best, best_score = frame, score
    return best


def preview_frame(url: str) -> Optional[Image.Image]:
    """Return the preview picture of the media library video."""
    import requests

    video = _video(url)
    target = _video_api(url)
    path = video and (video.get('previewPath') or video.get('thumbnailPath'))
    if not path or not target:
        return None
    try:
        response = requests.get(target[0] + path, timeout=10)
        response.raise_for_status()
        image = _trim(Image.open(BytesIO(response.content)).convert('RGB'))
    except Exception as exc:
        logger.info('Year in review: no preview picture for %s (%s)', url, exc)
        return None
    return image if _score(image) else None


def film_photo(license_number: int) -> Optional[Image.Image]:
    """Return a picture of the film: a frame of its file, else its library preview."""
    frame = file_frame(license_number)
    if frame is not None:
        return frame
    from licenses.models import License

    url = License.objects.filter(number=license_number).values_list('mediathek_url', flat=True).first()
    return preview_frame(url) if url else None


def collected_numbers(year: int):
    """Return ``fetch(url)`` from the nightly statistics, or None if none cover the year."""
    from datetime import date
    from django.apps import apps

    if not apps.is_installed('licenses'):
        return None
    from licenses.models import License
    from licenses.models import MediathekDay
    from licenses.models import MediathekVideo
    from licenses.services.mediathek_stats import period

    if not MediathekDay.objects.filter(date__year=year).exists():
        return None

    def fetch(url: str) -> Optional[dict]:
        key = video_uuid(url)
        if key is None:
            return None
        video = MediathekVideo.objects.filter(uuid=key).first()
        if video is None:
            return {'views': 0, 'in_year': True}
        numbers = period(License.objects.filter(pk=video.license_id), date(year, 1, 1), date(year + 1, 1, 1))
        return dict(numbers, in_year=True)
    return fetch


def _titles_by_uuid() -> dict:
    """``{video uuid: film title}`` of every release with a media library link."""
    from licenses.models import License

    titles = {}
    for url, title in (License.objects.exclude(mediathek_url__isnull=True).exclude(mediathek_url='')
                       .values_list('mediathek_url', 'title')):
        key = video_uuid(url)
        if key:
            titles[key] = title
    return titles


def _guest_uuids(skip) -> set:
    """Media library videos of the releases in ``skip``."""
    from licenses.models import License

    urls = (License.objects.filter(pk__in=skip).exclude(mediathek_url__isnull=True).exclude(mediathek_url='')
            .values_list('mediathek_url', flat=True))
    return {key for key in map(video_uuid, urls) if key}


def channel_library(year: int, skip=frozenset()) -> Optional[dict]:
    """Return the media library numbers of the whole channel in the year, or None.

    From the export of the year (every video of the channel), else from the
    numbers collected every night (no "to the end" there). Videos of the
    releases in ``skip`` (guest contributions) are left out.
    """
    videos = load_export(year)
    if videos is not None:
        guests = _guest_uuids(skip) if skip else set()
        watched = [video for video in videos.values()
                   if video.get('viewers') and video.get('uuid') not in guests]
        if not watched:
            return None
        top = max(watched, key=lambda video: int(video.get('viewers') or 0))
        return {
            'views': sum(int(video.get('viewers') or 0) for video in watched),
            'watch_seconds': sum(int(video.get('watch_seconds') or 0) for video in watched),
            'completed': sum(int(video.get('completed') or 0) for video in watched),
            'videos': len(watched),
            'top_title': _titles_by_uuid().get(top.get('uuid'), ''),
            'top_views': int(top.get('viewers') or 0),
        }
    try:
        from django.db.models import Sum
        from licenses.models import MediathekDay
    except Exception:
        return None
    days = MediathekDay.objects.filter(date__year=year).exclude(video__license__in=skip)
    totals = days.aggregate(views=Sum('viewers'), seconds=Sum('watch_seconds'))
    if not totals['views']:
        return None
    top = (days.values('video__license__title').annotate(total=Sum('viewers')).order_by('-total').first())
    return {
        'views': totals['views'],
        'watch_seconds': totals['seconds'] or 0,
        'completed': 0,
        'videos': days.filter(viewers__gt=0).values('video').distinct().count(),
        'top_title': (top['video__license__title'] or '') if top else '',
        'top_views': top['total'] if top else 0,
    }
