"""Checks for files uploaded to the tools, using the limits in ToolsConfig."""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from pathlib import Path
from tools.models import SlideshowAudio
from tools.models import SlideshowMedia
from tools.models import ToolsConfig


IMAGE_EXTENSIONS = ('jpg', 'jpeg', 'png')

# What the sound tool accepts: uploads land below /media/, so nothing a browser
# would show as a page.
SOUND_EXTENSIONS = (
    '3gp', 'asf', 'avi', 'dv', 'flv', 'm2ts', 'm4v', 'mkv', 'mov', 'mp4', 'mpeg', 'mpg', 'mts', 'mxf',
    'ogv', 'ts', 'vob', 'webm', 'wmv',
    'aac', 'ac3', 'aif', 'aiff', 'amr', 'caf', 'eac3', 'flac', 'm4a', 'mka', 'mp2', 'mp3', 'oga', 'ogg',
    'opus', 'w64', 'wav', 'weba', 'wma',
)


def _supported(model) -> set[str]:
    """Extensions the slideshow generator can read, from the file field."""
    return set(model._meta.get_field('file').validators[0].allowed_extensions)


def _configured(value: str) -> set[str]:
    return {part.strip().lower().lstrip('.') for part in (value or '').split(',') if part.strip()}


def allowed_media_extensions(config: ToolsConfig) -> list[str]:
    """Image and video extensions allowed for slideshows."""
    supported = _supported(SlideshowMedia)
    images = supported & set(IMAGE_EXTENSIONS)
    videos = supported - images
    # An empty setting means no restriction beyond what can be rendered.
    images &= _configured(config.allowed_image_formats) or images
    videos &= _configured(config.allowed_video_formats) or videos
    return sorted(images) + sorted(videos)


def allowed_audio_extensions(config: ToolsConfig) -> list[str]:
    """Audio extensions allowed for slideshows."""
    supported = _supported(SlideshowAudio)
    return sorted(supported & (_configured(config.allowed_audio_formats) or supported))


def check_upload_size(file, config: ToolsConfig) -> None:
    """Refuse a file above the configured maximum upload size."""
    limit = config.max_upload_size
    if limit and limit > 0 and (file.size or 0) > limit * 1024 * 1024:
        raise ValidationError(
            _('The file is larger than the allowed %(limit)s MB.') % {'limit': limit})


def check_sound_upload(file, config: ToolsConfig) -> None:
    """Refuse everything that is not a video or audio file, by name and content."""
    check_upload(file, list(SOUND_EXTENSIONS), config)
    start = file.read(512)
    file.seek(0)
    # A page or an SVG with the name of a video; no media format starts like this.
    if start.lstrip(b'\xef\xbb\xbf\xff\xfe \t\r\n\0').startswith(b'<'):
        raise ValidationError(_('The file is not a video or audio file.'))


def check_upload(file, extensions: list[str], config: ToolsConfig) -> None:
    """Refuse a file with an extension that is not allowed or that is too large."""
    extension = Path(file.name or '').suffix.lower().lstrip('.')
    if extension not in extensions:
        raise ValidationError(
            _('File type not allowed. Allowed: %(extensions)s') % {
                'extensions': ', '.join(extensions)})
    check_upload_size(file, config)
