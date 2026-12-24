"""Whether the sound of a video file has an obvious fault.

Five short samples of a file are measured once. The limits are far away from
what ordinary productions reach (measured on 40 files of a channel), so a
note means something. Loudness is not judged: the playout levels it.
"""

from django.db.models import F
from django.db.models import Q
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _
from math import ceil
import json
import re
import subprocess


OK, SILENT, LEFT, RIGHT, OPPOSITE, CLIPPED = 'ok', 'silent', 'left', 'right', 'opposite', 'clipped'
FAULTS = (SILENT, LEFT, RIGHT, OPPOSITE, CLIPPED)

SAMPLES, SAMPLE_SECONDS = 5, 20
SILENT_PEAK = -50  # dB; a sample below it has nothing to hear
ONE_SIDED = 20  # dB between the two channels; ordinary files stay below 9
CANCELLED = 15  # dB the sum of the channels is below the louder one; ordinary: 4
CLIPPED_SHARE = 0.02  # of all values within the top decibel; ordinary: 0.0015

_TWO_CHANNELS = 'aformat=channel_layouts=stereo'
# What the fix does with the sound before it is encoded.
REPAIRS = {
    LEFT: f'{_TWO_CHANNELS},pan=stereo|c0=c0|c1=c0',
    RIGHT: f'{_TWO_CHANNELS},pan=stereo|c0=c1|c1=c1',
    OPPOSITE: f'{_TWO_CHANNELS},pan=stereo|c0=c0|c1=-1*c1',
}


def _run(command, timeout=60):
    return subprocess.run(command, capture_output=True, text=True, errors='replace',
                          timeout=timeout, stdin=subprocess.DEVNULL)


def _numbers(name: str, text: str) -> list[float]:
    return [float(value) for value in re.findall(rf'{name}: (-?(?:inf|[\d.]+))', text)]


def _measure(path: str, start: float, mono: bool) -> dict | None:
    """Levels of one sample; None if it could not be read."""
    # The sum of both channels becomes a third one, so one filter measures all.
    channels = '' if mono else 'pan=3.0|c0=c0|c1=c1|c2=0.5*c0+0.5*c1,'
    chain = (f"{'' if mono else _TWO_CHANNELS + ','}volumedetect,{channels}"
             'astats=measure_overall=none:measure_perchannel=RMS_level+Peak_level')
    result = _run(['ffmpeg', '-hide_banner', '-nostats', '-nostdin', '-threads', '1', '-ss', f'{start:.2f}',
                   '-t', str(SAMPLE_SECONDS), '-i', str(path), '-map', '0:a:0', '-vn', '-af', chain,
                   '-f', 'null', '-'])
    if result.returncode or 'Input/output error' in result.stderr:
        return None
    rms, peaks = _numbers('RMS level dB', result.stderr), _numbers('Peak level dB', result.stderr)
    if not peaks:  # the sound ends before this place
        return {'peak': float('-inf')}
    # ffmpeg prints the values twice, first empty ones of a trial run.
    total = max(_numbers('n_samples', result.stderr), default=0)
    top = max(_numbers('histogram_0db', result.stderr), default=0)
    return {'peak': max(peaks[:2]), 'rms': rms, 'clipped': top / total if total else 0}


def judge(samples: list[dict], mono: bool) -> str:
    """The most important fault of the measured samples, or ``ok``."""
    audible = [one for one in samples if one['peak'] >= SILENT_PEAK]
    if not audible:
        return SILENT
    if not mono:
        levels = [one['rms'] for one in audible]
        if all(left - right >= ONE_SIDED for left, right, _sum in levels):
            return LEFT
        if all(right - left >= ONE_SIDED for left, right, _sum in levels):
            return RIGHT
        if all(max(left, right) - both >= CANCELLED for left, right, both in levels):
            return OPPOSITE
    if sum(one['clipped'] >= CLIPPED_SHARE for one in audible) >= min(2, len(samples)):
        return CLIPPED
    return OK


def examine_sound(path: str) -> str | None:
    """Listen to samples from all over the file; None if that is not possible right now."""
    probe = _run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries',
                  'stream=channels:format=duration', '-of', 'json', str(path)])
    if probe.returncode:
        return None
    data = json.loads(probe.stdout or '{}')
    if not data.get('streams'):
        return OK  # no sound track: reported from the metadata
    mono = data['streams'][0].get('channels') == 1
    length = float(data.get('format', {}).get('duration') or 0)
    count = min(SAMPLES, max(1, ceil(length / SAMPLE_SECONDS)))
    room = max(0.0, length - SAMPLE_SECONDS)
    samples = []
    for number in range(count):
        sample = _measure(path, room * (number + 0.5) / count if room else 0, mono)
        if sample is None:
            return None
        samples.append(sample)
    return judge(samples, mono)


# ---------------------------------------------------------------------------
# What is stored with a file
# ---------------------------------------------------------------------------
# Results are only true for the size of the file they were made for.

def known_fault(video) -> str:
    """The fault found in this file, also if it is wanted; '' if there is none."""
    current = video.sound_checked_size == (video.file_size or 0)
    return video.sound_state if current and video.sound_state in FAULTS else ''


def is_accepted(video) -> bool:
    """Whether somebody said that the sound is meant to be like this."""
    return video.sound_accepted_size is not None and video.sound_accepted_size == (video.file_size or 0)


def fault(video) -> str:
    """The fault to show for this file, '' if there is nothing to say."""
    if video is None or video.is_preview or not video.has_audio or is_accepted(video):
        return ''
    return known_fault(video)


def _with_size(queryset):
    return queryset.alias(sound_size=Coalesce(F('file_size'), Value(0)))


def not_checked(queryset):
    """Files with sound that was not listened to since they last changed."""
    return _with_size(queryset).filter(has_audio=True).filter(
        Q(sound_checked_size__isnull=True) | ~Q(sound_checked_size=F('sound_size')))


def with_fault(queryset):
    """The files for which ``fault`` has something to say."""
    return _with_size(queryset).filter(
        is_preview=False, has_audio=True, sound_state__in=FAULTS, sound_checked_size=F('sound_size'),
    ).exclude(sound_accepted_size__isnull=False, sound_accepted_size=F('sound_size'))


def accept(video, accepted: bool = True) -> None:
    """Remember that the sound is wanted, for this file and its copies."""
    # Without save(): the signals of a file have nothing to do with this.
    type(video).objects.filter(
        number=video.number, filename=video.filename, file_size=video.file_size,
    ).update(sound_accepted_size=(video.file_size or 0) if accepted else None)


def after_encoding(video, source, repaired: bool) -> None:
    """Check a version that was just made and take over what is known of its source."""
    state = examine_sound(video.full_path)
    if state is None:
        return
    if state == OK and known_fault(source) == CLIPPED:
        # The levels are normal again, the distortion is still in there.
        state = CLIPPED
    size = video.file_size or 0
    video.sound_state, video.sound_checked_size = state, size
    # A silent track that was added on purpose is no news.
    wanted = not repaired and (is_accepted(source) or not source.has_audio)
    video.sound_accepted_size = size if wanted and state != OK else None
    type(video).objects.filter(pk=video.pk).update(
        sound_state=video.sound_state, sound_checked_size=size, sound_accepted_size=video.sound_accepted_size)


def description(state: str) -> str:
    """What the staff read about a fault."""
    return {
        SILENT: _('Nothing to hear'),
        LEFT: _('Sound only on the left'),
        RIGHT: _('Sound only on the right'),
        OPPOSITE: _('Sound cancels itself out in mono'),
        CLIPPED: _('Sound is distorted (too loud)'),
    }[state]


def advice(state: str) -> str:
    """What to do about a fault no button can repair."""
    return {
        SILENT: _('Please ask whether this is intended.'),
        CLIPPED: _('This cannot be repaired here. Please export the film with a lower level and upload it again.'),
    }.get(state, '')


def repair_label(state: str) -> str:
    """The button that repairs a fault, '' if there is none."""
    return {
        LEFT: _('Put sound on both channels'),
        RIGHT: _('Put sound on both channels'),
        OPPOSITE: _('Correct the sound'),
    }.get(state, '')
