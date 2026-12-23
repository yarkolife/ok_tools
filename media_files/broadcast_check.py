"""Whether a video file can go on air as it is.

The norm is the encoding preset of the channel (``get_target_encode_preset``).
Everything is read from the stored metadata; only the last seconds of new and
planned files are opened once, to notice files that were not copied completely.
Nothing here forbids anything: the staff see a mark and decide.
"""

from datetime import timedelta
from django.apps import apps
from django.core.cache import cache
from django.db.models import F
from django.db.models import Q
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext as _
from fractions import Fraction
from media_files.codec_support import video_undecodable
from media_files.convert import conversion_running
from media_files.models import VideoFile
from media_files.utils import format_deviation
from media_files.utils import get_target_encode_preset
from pathlib import Path
import json
import logging
import subprocess
import time


logger = logging.getLogger('django')

BAD, NOTE = 'bad', 'note'
FPS_TOLERANCE = 0.05
# Standard definition (PAL, also with square pixels) is shown with black bars.
SD_WIDTH, SD_HEIGHT = 768, 576

OK, INCOMPLETE, UNREADABLE = 'ok', 'incomplete', 'unreadable'


def is_sd(video) -> bool:
    """Whether the picture is standard definition or smaller."""
    return bool(video.width and video.height
                and video.width <= SD_WIDTH and video.height <= SD_HEIGHT)


def verdict(video, preset=None) -> dict | None:
    """What is wrong with a file: level, reasons and whether converting helps.

    None if there is nothing to say, also for clips and unchecked files.
    """
    if video is None or video.is_preview:
        return None
    if video.end_state == UNREADABLE:
        return {'level': BAD, 'convertible': False, 'reasons': [_('The file cannot be read')]}
    if video.end_state == INCOMPLETE:
        return {'level': BAD, 'convertible': False, 'reasons': [_('The file breaks off, the end is missing')]}
    if video_undecodable(video):
        return {'level': BAD, 'convertible': False, 'reasons': [_('The server cannot read the video codec')]}
    if not video.width and not video.video_codec:
        # Not analysed yet, or there is only sound.
        if video.has_audio and video.audio_codec:
            return {'level': BAD, 'convertible': False, 'reasons': [_('No picture')]}
        return None

    preset = preset or get_target_encode_preset()
    deviation = format_deviation(video, preset, FPS_TOLERANCE)
    reasons = []
    level = BAD
    if 'fps' in deviation:
        reasons.append(_('%(actual)s instead of %(expected)s frames per second') % {
            'actual': f"{deviation['fps']['actual']:g}", 'expected': deviation['fps']['expected']})
    if not video.has_audio:
        reasons.append(_('No sound'))
    if 'resolution' in deviation:
        size = {key: value.replace('x', '×') for key, value in deviation['resolution'].items()}
        if not reasons and is_sd(video):
            level = NOTE
        reasons.append(_('%(actual)s instead of %(expected)s') % size)
    return {'level': level, 'convertible': True, 'reasons': reasons} if reasons else None


def matching(queryset, state: str):
    """The files of a queryset that are not fit ('bad') or only small ('note')."""
    preset = get_target_encode_preset()
    clips = Q(is_preview=True)
    broken = Q(end_state__in=(INCOMPLETE, UNREADABLE))
    known = Q(width__isnull=False, height__isnull=False)
    silent = known & Q(has_audio=False)
    size = fps = Q(pk__in=[])
    if preset is not None:
        size = known & ~Q(width=preset.width, height=preset.height)
        fps = Q(fps__isnull=False) & ~Q(
            fps__range=(preset.fps - FPS_TOLERANCE, preset.fps + FPS_TOLERANCE))
    small = Q(width__lte=SD_WIDTH, height__lte=SD_HEIGHT)
    if state == NOTE:
        return queryset.filter(size & small).exclude(clips | broken | silent | fps)
    return queryset.filter(broken | silent | fps | (size & ~small)).exclude(clips)


def broadcast_files(numbers) -> dict[int, VideoFile]:
    """The file the playout gets for each number, as in the playout schedule.

    The version marked as primary by hand wins, otherwise the newest one.
    """
    chosen = {}
    videos = VideoFile.objects.filter(
        number__in=[number for number in numbers if number], is_preview=False, is_available=True,
    ).select_related('storage_location').order_by('-is_manual_primary', '-created_at', '-id')
    for video in videos:
        chosen.setdefault(video.number, video)
    return chosen


def fit_version(video, preset=None):
    """Another version of the same number that has the right format."""
    versions = VideoFile.objects.filter(
        number=video.number, is_preview=False, is_available=True, width__isnull=False,
    ).exclude(pk=video.pk)
    return next((one for one in versions if verdict(one, preset) is None), None)


def mark(video, button: bool = True) -> str:
    """The mark of a file as HTML, with the button to convert it; '' if it is fine."""
    preset = get_target_encode_preset()
    result = verdict(video, preset)
    if not result:
        return ''
    label = _('Not fit for broadcast') if result['level'] == BAD else _('Format note')
    text = format_html('<span class="ok-broadcast ok-broadcast--{}"><b>{}:</b> {}</span>',
                       result['level'], label, ', '.join(result['reasons']))
    if not button:
        return text
    if not result['convertible']:
        return text + format_html('<span class="ok-broadcast-hint">{}</span>',
                                  _('Converting does not help. Please export and upload the file again.'))
    if conversion_running(video.number):
        return text + format_html('<span class="ok-broadcast-hint">{}</span>', _('Being converted …'))
    other = fit_version(video, preset)
    if other:
        return text + format_html('<span class="ok-broadcast-hint">{}</span>',
                                  _('There is already a suitable version: %(name)s') % {'name': other.filename})
    return text + format_html(
        '<button type="button" class="ok-broadcast-convert" data-url="{}">{}</button>',
        reverse('media_files:convert_for_broadcast', args=[video.pk]), _('Convert for broadcast'))


# ---------------------------------------------------------------------------
# The end of a file
# ---------------------------------------------------------------------------

def _run(command, timeout=120):
    return subprocess.run(command, capture_output=True, text=True, errors='replace',
                          timeout=timeout, stdin=subprocess.DEVNULL)


def _is_cut_off(file) -> bool:
    """Whether an MP4 or MOV file is shorter than its own blocks say."""
    end = file.seek(0, 2)
    position = 0
    while position + 8 <= end:
        file.seek(position)
        head = file.read(16)
        size, kind = int.from_bytes(head[:4], 'big'), head[4:8]
        if not position and kind not in (b'ftyp', b'wide', b'mdat', b'moov', b'free', b'skip'):
            return False  # another kind of file
        if size == 1:
            size = int.from_bytes(head[8:16], 'big')
        if size < 8:  # 0: the last block goes on to the end; anything else is no block
            return False
        position += size
    return position > end


def examine_end(path: str) -> str | None:
    """Read the last seconds of a file; None if that is not possible right now.

    An MPEG file does not know how long it should be, so there a missing end
    cannot be noticed.
    """
    with open(path, 'rb') as file:  # an unreachable storage is no broken file
        if not file.read(1):
            return UNREADABLE
        cut_off = _is_cut_off(file)
    if cut_off:
        return INCOMPLETE
    probe = _run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                  'stream=duration,codec_name,avg_frame_rate:format=duration', '-of', 'json', str(path)])
    if probe.returncode:
        broken = 'Invalid data' in probe.stderr or 'moov atom not found' in probe.stderr
        return UNREADABLE if broken else None
    data = json.loads(probe.stdout or '{}')
    stream = (data.get('streams') or [{}])[0]
    if not stream.get('codec_name'):
        return OK  # no picture or no decoder: reported from the metadata
    try:
        length = float(stream.get('duration') or data.get('format', {}).get('duration'))
        rate = float(Fraction(stream.get('avg_frame_rate') or 0))
    except (TypeError, ValueError, ZeroDivisionError):
        return OK
    # A copy can also have its full size already, but only zeros at the end.
    # Fewer pictures alone say nothing: the last one may stand for a while.
    seconds = min(length, 8)
    tail = _run(['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{length - seconds:.2f}',
                 '-i', str(path), '-map', '0:v:0', '-f', 'null', '-progress', '-', '-'])
    if 'Input/output error' in tail.stderr:
        return None
    frames = [int(line[6:]) for line in tail.stdout.splitlines() if line.startswith('frame=')]
    if tail.stderr.strip() and (frames or [0])[-1] < 0.9 * rate * seconds:
        return INCOMPLETE
    return OK


def _planned_numbers() -> set[int]:
    if not apps.is_installed('planung'):
        return set()
    from planung.models import TagesPlan
    from planung.selectors import planned_numbers
    today = timezone.localdate()
    return set(planned_numbers(
        TagesPlan.objects.filter(datum__gte=today).values_list('datum', flat=True)))


def files_to_examine(days: int = 30):
    """New and planned files whose end was not read since they last changed.

    Broken files are looked at again: the copy may have been completed.
    """
    return (
        VideoFile.objects
        .annotate(size_now=Coalesce(F('file_size'), Value(0)))
        .filter(is_available=True, is_preview=False)
        .filter(Q(created_at__gte=timezone.now() - timedelta(days=days)) | Q(number__in=_planned_numbers()))
        .filter(Q(end_checked_size__isnull=True) | ~Q(end_checked_size=F('size_now'))
                | Q(end_state__in=(INCOMPLETE, UNREADABLE)))
        .select_related('storage_location').order_by('-created_at')
    )


def _still_copied(video, stat) -> bool:
    """Whether the file changed since the last run or within five minutes."""
    key = f'broadcast-check:size:{video.pk}'
    before = cache.get(key)
    cache.set(key, stat.st_size, 24 * 3600)
    return before != stat.st_size or time.time() - stat.st_mtime < 300


def examine_new_files(limit: int = 40, seconds: int = 600) -> dict:
    """Read the end of the files that need it, one after the other."""
    counts = {OK: 0, INCOMPLETE: 0, UNREADABLE: 0, 'later': 0}
    stop = time.monotonic() + seconds
    for video in files_to_examine():
        if sum(counts[key] for key in (OK, INCOMPLETE, UNREADABLE)) >= limit or time.monotonic() > stop:
            break
        pause = f'broadcast-check:pause:{video.pk}'
        if cache.get(pause):
            continue
        try:
            waiting = _still_copied(video, Path(video.full_path).stat())
            state = None if waiting else examine_end(video.full_path)
        except (OSError, subprocess.TimeoutExpired, ValueError) as error:
            logger.warning('Could not read the end of %s: %s', video.full_path, error)
            state, waiting = None, False
        if state is None:
            counts['later'] += 1
            if not waiting:
                cache.set(pause, True, 6 * 3600)
            continue
        if state != OK:
            cache.set(pause, True, 6 * 3600)
        # Without save(): the signals of a file have nothing to do with this.
        VideoFile.objects.filter(pk=video.pk).update(end_state=state, end_checked_size=video.size_now)
        counts[state] += 1
    return counts
