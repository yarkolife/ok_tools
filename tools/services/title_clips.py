"""Clips before and after a video, and which files a design is made of."""

from .titles import ALL_PARTS
from .titles import CLIPS
from .titles import PARTS
from .titles import pictures
from .titles import shown_parts
from django.utils.translation import gettext as _
from pathlib import Path


LONGEST_CLIP = 60  # seconds


class ClipMissing(Exception):
    """A clip of the design cannot be used; the text is for the user."""


def seconds_of(clip) -> float:
    """Length of the clip, measured once; 0 if the file is missing."""
    from media_files.rendering.ffmpeg import _picture_seconds

    if not Path(clip.file.path).is_file():
        return 0.0
    if not clip.seconds:
        clip.seconds = _picture_seconds(clip.file.path)
        clip.save(update_fields=['seconds'])
    return clip.seconds


def clips_of(design: dict) -> dict:
    """The clips of a design by their part; raises ClipMissing."""
    from tools.models import TitleClip

    found = {}
    for which, pk in design['clips'].items():
        if pk is None:
            continue
        clip = TitleClip.objects.filter(pk=pk).first()
        if clip is None:
            raise ClipMissing(_('The chosen clip has been deleted. Please choose another one.'))
        if not seconds_of(clip):
            raise ClipMissing(_('The file of the clip "{name}" is missing.').format(name=clip.name))
        found[which] = clip
    return found


def pieces_of(design: dict, texts: dict, size, video: str, seconds: float, folder: Path) -> list:
    """The clip before, the video and the clip after it with their titles."""
    from media_files.rendering.ffmpeg import Piece

    clips, shown = clips_of(design), shown_parts(design)
    result = []
    for which in ALL_PARTS:
        if which == PARTS[1] or which in CLIPS.values() and which not in clips:
            continue
        clip = clips.get(which)
        parts = [part for part in ((which,) if clip else PARTS) if part in shown]
        found, blurs = pictures(
            design, texts, size, seconds_of(clip) if clip else seconds, folder, parts)
        result.append(Piece(clip.file.path if clip else video, tuple(found), tuple(blurs)))
    return result
