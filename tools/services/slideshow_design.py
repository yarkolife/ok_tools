"""What a slide looks like: background, zoom, texts and the logo.

Texts and the logo are drawn here for the video and for the player in the
browser alike, as transparent pictures in the size of the frame. A picture
with a new kind of background is put together once per slide; that is much
faster than letting ffmpeg scale a large photo again for every frame.
"""

from PIL import Image
from PIL import ImageChops
from PIL import ImageDraw
from PIL import ImageFilter
from PIL import ImageFont
from PIL import ImageOps
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib
import io
import json
import logging


logger = logging.getLogger('django')

FONTS = Path(__file__).resolve().parents[2] / 'media_files/video_presets/assets/fonts'
BOLD, REGULAR = 'Montserrat-SemiBold.ttf', 'Montserrat-Regular.ttf'

# The player uses the same values, see slideshow_editor.css and .js.
ZOOM = 0.1             # a picture grows by this share while it is shown
BLUR = 0.025           # standard deviation as a share of the width
BLUR_BRIGHTNESS = 0.6
TITLE_BRIGHTNESS = 0.55  # a picture behind a title

MARGIN = 0.05          # free edge, as a share of the width
LOGO_BOX = (0.16, 0.12)  # largest logo, as a share of the frame
# Raise it when texts or the logo are drawn differently: browsers keep them.
_DRAWING = 1


@dataclass(frozen=True)
class Look:
    """How one slide is shown, with the settings of the slideshow applied."""

    background: str  # blur, black, color or crop
    color: str
    zoom: str = ''   # '', in or out
    dim: bool = False


def look_of(project, slide, index: int) -> Look:
    """The look of the slide at place ``index``."""
    color = slide.background_color or project.background_color
    zoom = slide.zoom or (('in', 'out')[index % 2] if project.zoom else 'none')
    if zoom == 'none' or slide.media_type == 'video' or not slide.file:
        zoom = ''
    if slide.media_type == 'title':
        return Look('crop' if slide.file else 'color', color, zoom, dim=bool(slide.file))
    background = slide.background or project.background
    return Look(background, color if background == 'color' else '#000000', zoom)


def zoom_expression(zoom: str, start: float, seconds: float, fps: int) -> str:
    """Size of the picture for ffmpeg, ``start`` seconds after the slide began."""
    progress = f'min(1,({start:.4f}+on/{fps})/{seconds:.4f})'
    return f'(1+{ZOOM}*{progress})' if zoom == 'in' else f'(1+{ZOOM}*(1-{progress}))'


# --- pictures ---

def _cover(image: Image.Image, size) -> Image.Image:
    return ImageOps.fit(image, size, Image.Resampling.LANCZOS)


def _darker(image: Image.Image, factor: float) -> Image.Image:
    return image.point(lambda value: int(value * factor + 0.5))


def compose(path: Path | None, look: Look, size: tuple[int, int]) -> Image.Image:
    """The frame of a picture slide without its text."""
    frame = Image.new('RGB', size, look.color)
    if path is None:
        return frame
    with Image.open(path) as source:
        # Reads large photos faster; twice the frame keeps them sharp.
        source.draft('RGB', (2 * max(size), 2 * max(size)))
        picture = ImageOps.exif_transpose(source)
        picture = picture.convert('RGBA' if picture.has_transparency_data else 'RGB')
    if look.background == 'crop':
        fitted = _cover(picture, size)
    else:
        if look.background == 'blur':
            small = _cover(picture.convert('RGB'), (max(2, size[0] // 8), max(2, size[1] // 8)))
            small = small.filter(ImageFilter.GaussianBlur(BLUR * size[0] / 8))
            frame = _darker(small.resize(size, Image.Resampling.BICUBIC), BLUR_BRIGHTNESS)
        fitted = ImageOps.contain(picture, size, Image.Resampling.LANCZOS)
    place = ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2)
    frame.paste(fitted, place, fitted if fitted.mode == 'RGBA' else None)
    return _darker(frame, TITLE_BRIGHTNESS) if look.dim else frame


# --- texts ---

def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), max(1, size))


def fit_text(text: str, font: str, size: int, width: float) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Font and at most two lines of ``text`` that are not wider than ``width``.

    A line break in the text is kept. Text that is too long even for two
    lines gets smaller; it is never cut off.
    """
    face = _font(font, size)
    lines = text.split('\n')
    if len(lines) == 1 and face.getlength(text) > width:
        words = text.split(' ')
        halves = [(' '.join(words[:n]), ' '.join(words[n:])) for n in range(1, len(words))]
        if halves:
            lines = list(min(halves, key=lambda pair: max(map(face.getlength, pair))))
    while max(map(face.getlength, lines)) > width and size > 1:
        size = min(size - 1, int(size * width / max(map(face.getlength, lines))))
        face = _font(font, size)
    return face, lines


class _Block:
    """Lines of text of one size."""

    def __init__(self, text: str, font: str, size: float, width: float):
        self.face, self.lines = fit_text(text, font, round(size), width)
        self.ascent, self.descent = self.face.getmetrics()
        self.row = round((self.ascent + self.descent) * 1.02)
        self.height = self.row * len(self.lines)
        self.width = max(map(self.face.getlength, self.lines))

    def draw(self, draw, x: float, y: float, centred: bool, fill) -> None:
        """Draw from the upper edge ``y``; ``x`` is the left edge or the centre."""
        for number, line in enumerate(self.lines):
            draw.text((x, y + self.ascent + number * self.row), line, font=self.face, fill=fill,
                      anchor='ms' if centred else 'ls')


def _with_shadow(layer: Image.Image) -> Image.Image:
    """The layer above a soft dark shadow of itself."""
    radius = max(1.0, layer.width * 0.003)
    alpha = layer.getchannel('A').filter(ImageFilter.GaussianBlur(radius))
    alpha = alpha.point(lambda value: min(255, value * 3))
    shadow = Image.new('RGBA', layer.size, (0, 0, 0, 0))
    shadow.putalpha(ImageChops.offset(alpha, round(radius / 2)))
    return Image.alpha_composite(shadow, layer)


def _caption(text: str, style: str, position: str, above_logo: bool, size) -> Image.Image:
    width, height = size
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    margin = MARGIN * width
    if style == 'large':
        block = _Block(text, BOLD, height * 0.1, width - 2 * margin)
        block.draw(draw, width / 2, (height - block.height) / 2, True, 'white')
        return _with_shadow(layer)
    pad = height * 0.02 if style == 'box' else 0
    block = _Block(text, BOLD, height * 0.05, width - 2 * margin - 4 * pad)
    bottom = height - margin - (LOGO_BOX[1] * height + margin / 2 if above_logo else 0)
    top = bottom - pad - block.height
    centred = position == 'center'
    if style == 'box':
        # Drawn larger for smooth corners.
        left = (width - block.width) / 2 - 2 * pad if centred else margin
        plate = Image.new('L', (2 * width, 2 * height))
        ImageDraw.Draw(plate).rounded_rectangle(
            [2 * left, 2 * (top - pad), 2 * (left + block.width + 4 * pad), 2 * bottom], radius=2 * pad, fill=175)
        layer.putalpha(plate.resize(size, Image.Resampling.BOX))
        draw = ImageDraw.Draw(layer)
    block.draw(draw, width / 2 if centred else margin + 2 * pad, top, centred, 'white')
    return layer if style == 'box' else _with_shadow(layer)


def _is_light(color: str) -> bool:
    red, green, blue = (int(color[at:at + 2], 16) for at in (1, 3, 5))
    return 0.299 * red + 0.587 * green + 0.114 * blue > 150


def _title(title: str, subtitle: str, fill: str, shadow: bool, size) -> Image.Image:
    width, height = size
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    space = width * (1 - 4 * MARGIN)
    blocks = [
        _Block(text, font, height * share, space)
        for text, font, share in ((title, BOLD, 0.11), (subtitle, REGULAR, 0.055)) if text]
    gap = height * 0.03
    y = (height - sum(block.height for block in blocks) - gap * (len(blocks) - 1)) / 2
    for block in blocks:
        block.draw(draw, width / 2, y, True, fill)
        y += block.height + gap
    return _with_shadow(layer) if shadow else layer


def _text_values(project, slide) -> dict | None:
    """Everything the drawn text depends on; None if the slide has no text."""
    if slide.media_type == 'title':
        if not slide.title and not slide.subtitle:
            return None
        light = not slide.file and _is_light(slide.background_color or project.background_color)
        return {'title': slide.title, 'subtitle': slide.subtitle,
                'fill': '#16202a' if light else '#ffffff', 'shadow': bool(slide.file)}
    if not slide.caption:
        return None
    return {'text': slide.caption, 'style': project.caption_style, 'position': project.caption_position,
            'above_logo': project.logo_corner.startswith('bottom') and logo_file() is not None}


def _key(values) -> str:
    return hashlib.sha256(json.dumps([_DRAWING, values]).encode()).hexdigest()[:16]


def text_key(project, slide) -> str:
    """Changes with the drawn text; empty without text."""
    values = _text_values(project, slide)
    return _key([values, project.width, project.height]) if values else ''


def text_layer(project, slide, size) -> Image.Image | None:
    """Caption or title as a transparent picture of the given size."""
    values = _text_values(project, slide)
    if values is None:
        return None
    return (_title if slide.media_type == 'title' else _caption)(**values, size=size)


# --- logo ---

def logo_file() -> Path | None:
    """The logo in the settings of the organization."""
    from registration.models import OrganizationConfig

    config = OrganizationConfig.get_config()
    for field in (config.logo_large, config.logo_small):
        if field:
            path = Path(field.path)
            if path.is_file():
                return path
    return None


@lru_cache(maxsize=4)
def _logo(path: Path, changed: int) -> Image.Image | None:
    """The logo without empty edges; None if it cannot be read."""
    try:
        if path.suffix.lower() == '.svg':
            import cairosvg

            source = io.BytesIO(cairosvg.svg2png(bytestring=path.read_bytes(), output_width=1600))
        else:
            source = path
        with Image.open(source) as image:
            logo = image.convert('RGBA')
        return logo.crop(logo.getchannel('A').getbbox())
    except Exception:
        logger.warning('The logo %s cannot be used in slideshows', path, exc_info=True)
        return None


def _current_logo() -> tuple[Path, int, Image.Image] | None:
    path = logo_file()
    if path is None:
        return None
    changed = path.stat().st_mtime_ns
    logo = _logo(path, changed)
    return (path, changed, logo) if logo else None


def logo_key(project) -> str:
    """Changes with the logo and its place; empty if none is shown."""
    current = _current_logo() if project.logo_corner else None
    return _key([str(current[0]), current[1], project.logo_corner, project.width, project.height]) \
        if current else ''


def logo_layer(project, size) -> Image.Image | None:
    """The logo in its corner as a transparent picture of the given size."""
    current = _current_logo() if project.logo_corner else None
    if current is None:
        return None
    width, height = size
    box = max(1, round(LOGO_BOX[0] * width)), max(1, round(LOGO_BOX[1] * height))
    logo = ImageOps.contain(current[2], box, Image.Resampling.LANCZOS)
    margin = round(MARGIN * width * 0.7)
    x = margin if project.logo_corner.endswith('left') else width - margin - logo.width
    y = margin if project.logo_corner.startswith('top') else height - margin - logo.height
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    layer.paste(logo, (x, y))
    return layer
