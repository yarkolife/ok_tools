"""Cards as PNG pictures in the dark look of okmq.de.

Two formats: ``story`` (1080x1920, Instagram/Facebook stories and reels) and
``wide`` (1920x1080, 16:9 for YouTube, presentations and the screen board).
Colours and the Archivo typeface follow the dark theme of the website.
A card may carry a frame of one of the person's films: on top in 9:16, on
the right in 16:9, fading into the background so the text stays readable.
"""

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFilter
from PIL import ImageFont
from PIL import ImageOps
from functools import lru_cache
from pathlib import Path
from typing import List
from typing import Tuple
import io


FONT = Path(__file__).resolve().parent.parent / 'fonts' / 'Archivo.ttf'

BACKGROUND = (0, 34, 45)          # #00222D, page background of the dark look
GLOW_PETROL = (8, 66, 84)         # a dimmed #0B5368, the light from the top
GLOW_WARM = (48, 45, 34)          # a hint of the orange from below
ACCENT = (207, 154, 94)           # #CF9A5E, orange of the dark look
TEXT = (255, 255, 255)
BODY = (207, 221, 225)            # #CFDDE1
MUTED = (169, 194, 201)           # #A9C2C9
BAR = (27, 73, 87)                # #1B4957, lines and quiet bars

FORMATS = {
    'story': (1080, 1920),
    'wide': (1920, 1080),
}

REGULAR, MEDIUM, BOLD, BLACK = 400, 500, 700, 900

PHOTO_STORY_HEIGHT = 940         # the frame on top of a 9:16 card
PHOTO_WIDE_WIDTH = 1100           # the frame on the right of a 16:9 card
PHOTO_BRIGHTNESS = 0.78


@lru_cache(maxsize=64)
def font(size: int, weight: int = REGULAR) -> ImageFont.FreeTypeFont:
    """Archivo at the given size and weight (a variable font, one file)."""
    face = ImageFont.truetype(str(FONT), size)
    face.set_variation_by_axes([weight])
    return face


def _width(draw, text, face, tracking=0) -> int:
    if not text:
        return 0
    return int(draw.textlength(text, font=face) + tracking * (len(text) - 1))


def _tracked(draw, xy, text, face, fill, tracking=0):
    """Text with extra space between the letters (small caps look of the kicker)."""
    if not tracking:
        draw.text(xy, text, font=face, fill=fill)
        return
    x, y = xy
    for char in text:
        draw.text((x, y), char, font=face, fill=fill)
        x += draw.textlength(char, font=face) + tracking


def _wrap(draw, text, face, width) -> List[str]:
    """Break text into lines that fit; a single long word is kept whole."""
    lines, line = [], ''
    for word in text.split():
        trial = f'{line} {word}'.strip()
        if line and draw.textlength(trial, font=face) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def _fit(draw, text, width, start, weight, minimum=40) -> ImageFont.FreeTypeFont:
    """Return the largest font up to ``start`` at which text fits in width."""
    size = start
    while size > minimum and draw.textlength(text, font=font(size, weight)) > width:
        size -= 4
    return font(size, weight)


def _fit_block(draw, text, width, max_lines, start, weight, minimum=48) -> Tuple[ImageFont.FreeTypeFont, List[str]]:
    """Return the largest font at which text wraps into at most max_lines lines."""
    size = start
    while True:
        face = font(size, weight)
        lines = _wrap(draw, text, face, width)
        widest = max((draw.textlength(line, font=face) for line in lines), default=0)
        if (len(lines) <= max_lines and widest <= width) or size <= minimum:
            return face, lines
        size -= 4


def _background(width, height, wide) -> Image.Image:
    """Dark petrol with two soft glows, drawn small and blurred for speed."""
    scale = 8
    small = Image.new('RGB', (width // scale, height // scale), BACKGROUND)
    glow = ImageDraw.Draw(small)
    w, h = small.size
    if wide:
        glow.ellipse((int(w * 0.45), int(-h * 0.45), int(w * 1.25), int(h * 0.75)), fill=GLOW_PETROL)
        glow.ellipse((int(-w * 0.25), int(h * 0.7), int(w * 0.35), int(h * 1.5)), fill=GLOW_WARM)
    else:
        glow.ellipse((int(-w * 0.4), int(-h * 0.25), int(w * 1.1), int(h * 0.45)), fill=GLOW_PETROL)
        glow.ellipse((int(w * 0.35), int(h * 0.82), int(w * 1.5), int(h * 1.25)), fill=GLOW_WARM)
    small = small.filter(ImageFilter.GaussianBlur(radius=min(w, h) * 0.22))
    return small.resize((width, height), Image.BICUBIC)


def _ramp(length, solid_from, solid_to, rising=True):
    """Return alpha values along one axis: 0 outside, 255 in the solid part, smooth between."""
    values = []
    for i in range(length):
        if rising:
            t = 1.0 if i >= solid_from else max(0.0, i / max(1, solid_from))
        else:
            t = 1.0 if i < solid_to else max(0.0, (length - i) / max(1, length - solid_to))
        values.append(int(255 * (t * t * (3 - 2 * t))))      # smoothstep
    return values


def _photo(image, photo, wide):
    """Lay the film frame into the card, dimmed and fading into the background."""
    width, height = image.size
    if wide:
        box = (PHOTO_WIDE_WIDTH, height)
        left = width - box[0]
        fitted = ImageOps.fit(photo, box, Image.LANCZOS, centering=(0.5, 0.45))
        ramp = _ramp(box[0], int(box[0] * 0.5), box[0])
        mask = Image.new('L', (box[0], 1))
        mask.putdata(ramp)
        mask = mask.resize(box)
        position = (left, 0)
    else:
        box = (width, PHOTO_STORY_HEIGHT)
        fitted = ImageOps.fit(photo, box, Image.LANCZOS, centering=(0.5, 0.4))
        ramp = _ramp(box[1], 0, int(box[1] * 0.55), rising=False)
        mask = Image.new('L', (1, box[1]))
        mask.putdata(ramp)
        mask = mask.resize(box)
        position = (0, 0)
    fitted = Image.eval(fitted, lambda v: int(v * PHOTO_BRIGHTNESS))
    # Shades on top (name, year) and, in 16:9, at the bottom (organization, website)
    # keep the text readable on a bright frame.
    bottom = 380 if wide else 0
    shade = Image.new('L', (1, box[1]))
    shade.putdata([int(max(150 * max(0.0, 1 - i / 260),
                           235 * min(1.0, 1.4 * max(0.0, 1 - (box[1] - i) / bottom)) if bottom else 0))
                   for i in range(box[1])])
    fitted = Image.composite(Image.new('RGB', box, (0, 0, 0)), fitted, shade.resize(box))
    image.paste(fitted, position, mask)


def _frame(draw, size, owner, year, organization, website, margin):
    """Name and year on top, organization and website at the bottom."""
    width, height = size
    face = font(38, MEDIUM)
    draw.text((margin, margin), owner, font=face, fill=MUTED)
    draw.text((width - margin - draw.textlength(str(year), font=face), margin), str(year),
              font=face, fill=MUTED)

    mark = font(34, BLACK)
    site = font(34, MEDIUM)
    name = organization.upper()
    if width < height:
        # Narrow: the name gets the whole line, the website goes under it.
        bottom = height - margin - 90
        while mark.size > 22 and _width(draw, name, mark, 3) > width - 2 * margin:
            mark = font(mark.size - 2, BLACK)
        draw.line((margin, bottom - 36, width - margin, bottom - 36), fill=BAR, width=2)
        _tracked(draw, (margin, bottom), name, mark, TEXT, tracking=3)
        if website:
            draw.text((margin, bottom + 54), website, font=site, fill=ACCENT)
        return

    bottom = height - margin - 40
    draw.line((margin, bottom - 36, width - margin, bottom - 36), fill=BAR, width=2)
    _tracked(draw, (margin, bottom), name, mark, TEXT, tracking=3)
    if website:
        draw.text((width - margin - draw.textlength(website, font=site), bottom), website,
                  font=site, fill=ACCENT)


def _bars(draw, box, values, highlight, labels):
    """Twelve month bars; the strongest one in the accent colour."""
    left, top, right, bottom = box
    count = len(values)
    gap = (right - left) * 0.25 / count
    bar = ((right - left) - gap * (count - 1)) / count
    peak = max(values) or 1
    label_face = font(30, MEDIUM)
    base = bottom - 50
    for i, value in enumerate(values):
        x0 = left + i * (bar + gap)
        height = max(10, (base - top) * value / peak)
        colour = ACCENT if i == highlight else BAR
        draw.rounded_rectangle((x0, base - height, x0 + bar, base), radius=min(12, bar / 3), fill=colour)
        letter = labels[i]
        draw.text((x0 + (bar - draw.textlength(letter, font=label_face)) / 2, base + 14), letter,
                  font=label_face, fill=TEXT if i == highlight else MUTED)


def _stack(draw, card, x, y, width, wide, compact=False) -> int:
    """Kicker, value or title, label and lines from top to bottom; returns the end."""
    _tracked(draw, (x, y), card.kicker.upper(), font(46 if not wide else 40, BOLD), ACCENT, tracking=5)
    y += 110 if not wide else 90

    if card.title:
        face, lines = _fit_block(draw, card.title, width, 4, 132 if not wide else 120, BLACK)
        step = int(face.size * 1.08)
        for line in lines:
            draw.text((x, y), line, font=face, fill=TEXT)
            y += step
        y += 30
    if card.value:
        start = 330 if len(card.value) < 5 else 200
        if compact:
            start = min(start, 240 if not wide else 220)
        face = _fit(draw, card.value, width, start, BLACK)
        top = face.getbbox(card.value)[1]
        draw.text((x, y - top), card.value, font=face, fill=ACCENT)
        y += face.getbbox(card.value)[3] - top + 50
    if card.label:
        face, lines = _fit_block(draw, card.label, width, 2, 84 if not wide else 76, BOLD)
        for line in lines:
            draw.text((x, y), line, font=face, fill=TEXT)
            y += int(face.size * 1.15)
        y += 30
    body = font(48 if not wide else (40 if compact else 44), REGULAR)
    for text in card.lines:
        for line in _wrap(draw, text, body, width):
            draw.text((x, y), line, font=body, fill=BODY)
            y += int(body.size * 1.35)
    return y


def render_card(card, fmt: str, owner: str, year: int, organization: str, website: str = '',
                month_letters: str = 'JFMAMJJASOND', photo=None) -> bytes:
    """Render the card as PNG bytes in the given format ('story' or 'wide')."""
    width, height = FORMATS[fmt]
    wide = fmt == 'wide'
    image = _background(width, height, wide)
    if photo is not None:
        _photo(image, photo, wide)
    draw = ImageDraw.Draw(image)
    margin = 90 if wide else 80
    _frame(draw, (width, height), owner, year, organization, website, margin)
    probe = Image.new('RGB', (width, height))

    if photo is not None:
        if wide:
            column = width - PHOTO_WIDE_WIDTH - margin + 60
            end = _stack(ImageDraw.Draw(probe), card, margin, 0, column, wide, compact=True)
            top = max(margin + 120, (height - end) // 2 - 20)
        else:
            column = width - 2 * margin
            end = _stack(ImageDraw.Draw(probe), card, margin, 0, column, wide, compact=True)
            area_top, area_bottom = 900, height - 270
            if end > area_bottom - area_top:
                top = max(area_top - 120, area_bottom - end)
            else:
                top = area_top + (area_bottom - area_top - end) // 2
        _stack(draw, card, margin, top, column, wide, compact=True)
    elif wide:
        column = 1000 if card.bars else width - 2 * margin - 200
        end = _stack(ImageDraw.Draw(probe), card, margin, 0, column, wide)
        top = max(margin + 120, (height - end) // 2 - 20)
        _stack(draw, card, margin, top, column, wide)
        if card.bars:
            _bars(draw, (1200, 260, width - margin, height - 190), card.bars, card.highlight, month_letters)
    else:
        column = width - 2 * margin
        end = _stack(ImageDraw.Draw(probe), card, margin, 0, column, wide)
        area_top, area_bottom = 260, (1250 if card.bars else height - 260)
        top = max(area_top, area_top + (area_bottom - area_top - end) // 2)
        _stack(draw, card, margin, top, column, wide)
        if card.bars:
            _bars(draw, (margin, 1320, width - margin, height - 300), card.bars, card.highlight, month_letters)

    out = io.BytesIO()
    image.save(out, 'PNG', optimize=True)
    return out.getvalue()
