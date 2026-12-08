"""Whether the ffmpeg on this server can decode a video.

Editing programs keep adding codecs (DaVinci Resolve exports APV, for
example) before the ffmpeg of the Docker image can read them. ffprobe still
reports such a stream, but without ``codec_name``: there is no decoder, so
every render of the file fails before the first frame. These helpers find
that out before a render is queued and say what the user has to do.
"""

from django.utils.translation import gettext as _
from typing import Optional
import json
import logging
import subprocess


logger = logging.getLogger('django')

# Stored in VideoFile.video_codec_long when ffprobe has no decoder for the
# video stream; video_codec then holds the codec tag from the container.
UNDECODABLE = 'no decoder in ffmpeg'

# Readable names for codec tags that ffmpeg versions lack.
KNOWN_TAGS = {
    'apv1': 'APV (Advanced Professional Video)',
}


def codec_label(tag: str) -> str:
    """Name of a codec tag for messages, e.g. 'APV (...), apv1'."""
    name = KNOWN_TAGS.get((tag or '').lower())
    return f'{name}, {tag}' if name else (tag or _('unknown'))


def stream_undecodable(stream: dict) -> bool:
    """True for an ffprobe video stream that ffmpeg has no decoder for."""
    return stream.get('codec_type') == 'video' and not stream.get('codec_name')


def undecodable_codec(path: str) -> Optional[str]:
    """Codec tag of the first video stream when ffmpeg cannot decode it.

    Returns None when the stream can be decoded, or when ffprobe fails for
    another reason: that is not a codec problem and the render reports it.
    """
    cmd = [
        'ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream=codec_type,codec_name,codec_tag_string',
        '-of', 'json', str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        streams = json.loads(result.stdout or '{}').get('streams') or []
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        logger.warning('Codec check skipped for %s: %s', path, error)
        return None
    if not streams or not stream_undecodable(streams[0]):
        return None
    return streams[0].get('codec_tag_string') or 'unknown'


def video_undecodable(video) -> bool:
    """True when a VideoFile's stored metadata shows an undecodable stream."""
    return video.video_codec_long == UNDECODABLE


def undecodable_message(filename: str, tag: str) -> str:
    """What the user sees when a render is refused because of the codec."""
    return _(
        '{name}: the video codec {codec} cannot be read by ffmpeg on this '
        'server, so the file cannot be rendered. Export the film again as '
        'ProRes 422, DNxHR or H.264 and upload it again.'
    ).format(name=filename, codec=codec_label(tag))


class UndecodableVideo(Exception):
    """The source video uses a codec ffmpeg cannot decode."""
