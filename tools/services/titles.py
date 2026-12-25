"""Titles on a video: title, subtitle, responsibility, channel and year.

A design is plain JSON (see ``clean_design``). It has a part for the start
and one for the end of the video, and one for a clip before and after it
(``TitleClip``); each part has the four lines and one or more groups of lines. A group is drawn here as one transparent picture, for
the editor and for the video alike, so both always look the same. Lines of a
group stand below each other on a common plate and never overlap.

Places are given in percent of the frame, sizes in percent of its width.
"""

from .slideshow_design import FONTS
from .slideshow_design import logo_layer
from PIL import Image
from PIL import ImageChops
from PIL import ImageDraw
from PIL import ImageFilter
from PIL import ImageFont
from collections.abc import Mapping
from dataclasses import dataclass
from django.conf import settings
from django.utils.translation import gettext_lazy as _
from pathlib import Path
from types import SimpleNamespace
import copy
import math
import re


LINES = ('title', 'subtitle', 'responsibility', 'channel')
PARTS = ('start', 'end')   # of the video itself
CLIPS = {'start': 'intro', 'end': 'outro'}  # the clip next to a part
ALL_PARTS = ('intro', 'start', 'end', 'outro')
WHERE = ('video', 'clip', 'both')  # which of the two shows the texts
WINDOW = 30.0              # seconds of the video that a part can use
SHORTEST, LONGEST = 1.0, 15.0
MARGIN = 5.0               # safe area, percent
FADE = 0.5                 # seconds
BLUR = 0.016               # standard deviation as a share of the width
DARKER = 0.45              # share of black above a blurred picture

FONT_FILES = {             # bold for the title and above the bare video, else regular
    'montserrat': ('Montserrat', 'Montserrat-SemiBold.ttf', 'Montserrat-Regular.ttf'),
    'roboto': ('Roboto', 'Roboto-Bold.ttf', 'Roboto-Regular.ttf'),
    'playfair': ('Playfair Display', 'PlayfairDisplay-Regular.ttf', 'PlayfairDisplay-Regular.ttf'),
    'impact': ('Impact', 'Impact.ttf', 'Impact.ttf'),
}
STYLES = {
    'plate': _('Plate'), 'line': _('Plate with a coloured line'), 'full': _('Full width'),
    'shadow': _('Text with shadow'), 'outline': _('Text with outline'), 'plain': _('Text only'),
}
EFFECTS = {'fade': _('Fade in'), 'rise': _('Slide up'), 'side': _('Slide in from the left'),
           'none': _('No effect')}
CORNERS = ('', 'top_left', 'top_right', 'bottom_left', 'bottom_right')
ROWS = 4                   # most rows of one line before the text gets smaller
WHITE, DARK = '#ffffff', '#101820'
_COLOR = re.compile(r'#[0-9a-fA-F]{6}')


def printable(text: str) -> str:
    """The text without characters that no font can show."""
    from media_files.rendering.templates import _clean_text_for_ffmpeg

    return _clean_text_for_ffmpeg(text)


# --- designs ---

def _group(x, y, ax, ay, style, lines=LINES, **values) -> dict:
    return {
        'x': x, 'y': y, 'ax': ax, 'ay': ay, 'style': style, 'plate': DARK, 'opacity': 70, 'accent': '#e8a33a',
        'scale': 1.0, 'width': 88, 'font': 'montserrat', 'effect': 'fade', 'at': None, 'seconds': 6.0,
        'lines': list(lines), **values}


def _part(groups, sizes, color=WHITE, blur=False) -> dict:
    return {
        'blur': blur, 'logo': '', 'groups': groups,
        'lines': {key: {'on': True, 'size': size, 'color': color} for key, size in zip(LINES, sizes)}}


def looks() -> dict[str, dict]:
    """The ready-made looks: name and part of each."""
    brand = settings.BRAND_COLOR
    low, high = 100 - MARGIN, MARGIN
    first, second = LINES[:2], LINES[2:]
    return {
        'plate': {'name': _('Plate at the bottom'), 'part': _part(
            [_group(MARGIN, low, 0, 1, 'plate')], (3.4, 2.2, 2.2, 1.8))},
        'line': {'name': _('Coloured line'), 'part': _part(
            [_group(MARGIN, low, 0, 1, 'line', accent=brand, opacity=80)], (3.6, 2.3, 2.2, 1.8))},
        'card': {'name': _('Card at the top left'), 'part': _part(
            [_group(MARGIN, high, 0, 0, 'plate', plate=WHITE, opacity=92, width=70)], (3.0, 2.0, 1.9, 1.6), DARK)},
        'center': {'name': _('Large in the centre'), 'part': _part(
            [_group(50, 44, .5, .5, 'shadow', first), _group(50, low, .5, 1, 'plate', second)],
            (5.4, 2.8, 2.2, 1.8))},
        'band': {'name': _('Full width'), 'part': _part(
            [_group(50, low, .5, 1, 'full', plate=brand, opacity=90)], (3.4, 2.2, 2.1, 1.7))},
        'text': {'name': _('Text only'), 'part': _part(
            [_group(MARGIN, low, 0, 1, 'shadow', first, width=48),
             _group(low, low, 1, 1, 'shadow', second, width=40)], (3.2, 2.1, 1.9, 1.6))},
        'blurred': {'name': _('Blurred picture'), 'part': _part(
            [_group(50, 40, .5, .5, 'plain', first), _group(50, 82, .5, .5, 'plain', second)],
            (5.0, 2.8, 2.3, 1.9), blur=True)},
    }


def default_design() -> dict:
    """The design of a video nobody has worked on yet."""
    part = looks()['plate']['part']
    return clean_design({'start': part, 'end': copy.deepcopy(part)})


def _number(value, low, high, default) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return round(min(high, max(low, float(value))), 3)


def _choice(value, choices, default):
    return value if isinstance(value, (str, int, float)) and value in choices else default


def _color(value, default) -> str:
    return value.lower() if isinstance(value, str) and _COLOR.fullmatch(value) else default


def _mapping(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _clean_group(raw: Mapping, which: str, lines: list[str]) -> dict:
    default = _group(MARGIN, 100 - MARGIN, 0, 1, 'plate')
    group = {
        'x': _number(raw.get('x'), 0, 100, default['x']),
        'y': _number(raw.get('y'), 0, 100, default['y']),
        'ax': _choice(raw.get('ax'), (0, .5, 1), 0),
        'ay': _choice(raw.get('ay'), (0, .5, 1), 1),
        'style': _choice(raw.get('style'), STYLES, 'plate'),
        'plate': _color(raw.get('plate'), DARK),
        'opacity': _number(raw.get('opacity'), 0, 100, 70),
        'accent': _color(raw.get('accent'), default['accent']),
        'scale': _number(raw.get('scale'), .5, 2.5, 1.0),
        'width': _number(raw.get('width'), 15, 90, 88),
        'font': _choice(raw.get('font'), FONT_FILES, 'montserrat'),
        'effect': _choice(raw.get('effect'), EFFECTS, 'fade'),
        'seconds': _number(raw.get('seconds'), SHORTEST, LONGEST, 6.0),
        'lines': lines,
    }
    # From the beginning of the video or clip; at the end of the video until that end.
    group['at'] = (_number(raw.get('at'), 0, WINDOW - SHORTEST, 1.0) if which == 'start'
                   else _number(raw.get('at'), SHORTEST, WINDOW, 7.0) if which == 'end'
                   else _number(raw.get('at'), 0, WINDOW - SHORTEST, .2))
    return group


def _clean_part(raw, which: str) -> dict:
    raw = _mapping(raw)
    lines, groups, left = {}, [], list(LINES)
    for key, size in zip(LINES, (3.4, 2.2, 2.2, 1.8)):
        line = _mapping(_mapping(raw.get('lines')).get(key))
        lines[key] = {
            'on': line.get('on', True) is not False,
            'size': _number(line.get('size'), 1, 10, size),
            'color': _color(line.get('color'), WHITE)}
    given = raw.get('groups')
    for group in given if isinstance(given, list) else []:
        group = _mapping(group)
        wanted = group.get('lines') if isinstance(group.get('lines'), list) else []
        own = [key for key in LINES if key in wanted and key in left]
        if own:
            left = [key for key in left if key not in own]
            groups.append(_clean_group(group, which, own))
    if not groups:
        groups.append(_clean_group({}, which, []))
    # Every line belongs to exactly one group.
    groups[0]['lines'] = [key for key in LINES if key in groups[0]['lines'] or key in left]
    return {'blur': raw.get('blur') is True, 'logo': _choice(raw.get('logo'), CORNERS, ''),
            'lines': lines, 'groups': groups}


def clean_design(raw) -> dict:
    """A complete design; whatever is missing or wrong gets its default."""
    raw = _mapping(raw)
    texts = {}
    for key in LINES:
        text = _mapping(raw.get('texts')).get(key)
        if isinstance(text, str):
            texts[key] = '\n'.join(printable(row) for row in text[:300].replace('\r', '').split('\n')[:ROWS])
    clips = _mapping(raw.get('clips'))
    return {
        'texts': texts,
        'clips': {which: clips.get(which) if type(clips.get(which)) is int else None for which in CLIPS.values()},
        'where': {which: _choice(_mapping(raw.get('where')).get(which), WHERE, 'video') for which in PARTS},
        **{which: _clean_part(raw.get(which), which) for which in ALL_PARTS}}


def shown_parts(design: dict) -> list[str]:
    """The parts that show their texts, in the order of the finished video."""
    shown = []
    for which, clip in CLIPS.items():
        where = design['where'][which] if design['clips'][clip] is not None else 'video'
        shown += [clip] if where != 'video' else []
        shown += [which] if where != 'clip' else []
    return [which for which in ALL_PARTS if which in shown]


def license_texts(license_obj) -> dict[str, str]:
    """The texts of the lines as they are in the license."""
    from media_files.rendering.templates import build_template_context

    context = build_template_context(license_obj)
    name = context.profile_display if license_obj.profile else ''
    return {
        'title': printable(license_obj.title),
        'subtitle': printable(license_obj.subtitle),
        'responsibility': printable(f"{context.labels['broadcast_responsibility']}: {name}") if name else '',
        'channel': printable(f'{context.media_authority_full_name}, {context.license_created_year}'),
    }


def adopt(design: dict, own: dict) -> dict:
    """``design`` for another video: its texts and the lines switched off there stay."""
    result = copy.deepcopy(design)
    result['texts'] = dict(own['texts'])
    for which in ALL_PARTS:
        for key in LINES:
            result[which]['lines'][key]['on'] = own[which]['lines'][key]['on']
    return result


def apply_set(design: dict, own: dict | None) -> dict:
    """A shared set for a video: a line is shown if neither of them has switched it off."""
    if own is None:
        return clean_design({**design, 'texts': {}})
    result = adopt(design, own)
    for which in ALL_PARTS:
        for key in LINES:
            result[which]['lines'][key]['on'] &= design[which]['lines'][key]['on']
    return result


def switched_off(design: dict) -> list[str]:
    """Lines that are switched off in any part."""
    return [key for key in LINES if any(not design[which]['lines'][key]['on'] for which in ALL_PARTS)]


def has_text(design: dict, texts: dict) -> bool:
    """Whether the design shows anything at all."""
    texts = {**texts, **design['texts']}
    return any(design[which]['lines'][key]['on'] and texts.get(key, '').strip()
               for which in shown_parts(design) for key in LINES)


# --- drawing ---

@dataclass
class Drawing:
    """A group as a picture; ``bleed`` pixels around it belong to its shadow."""

    picture: Image.Image
    width: int
    height: int
    bleed: int
    rows: list[tuple[str, float, float]]  # line, upper and lower edge
    letters: Image.Image  # where the letters are, without shadow and outline

    def place(self, group: dict, size) -> tuple[int, int]:
        """Upper left corner of the group, always inside the frame.

        Even numbers: a video in 4:2:0 has colours for every other pixel only.
        """
        left, top = (
            min(max(0.0, group[at] / 100 * whole - own * group[anchor]), max(0, whole - own))
            for at, anchor, whole, own in (
                ('x', 'ax', size[0], self.width), ('y', 'ay', size[1], self.height)))
        return 2 * round(left / 2), 2 * round(top / 2)


def _wrap(text: str, face, width: float) -> list[str]:
    """Rows not wider than ``width``, as even as possible; a single long word stays wide."""
    rows = []
    for paragraph in text.split('\n'):
        words = paragraph.split()
        if not words:
            continue

        def fill(limit):
            filled = [words[0]]
            for word in words[1:]:
                if face.getlength(f'{filled[-1]} {word}') <= limit:
                    filled[-1] += f' {word}'
                else:
                    filled.append(word)
            return filled

        best = fill(width)
        # The narrowest width with the same number of rows leaves no single last word.
        low, high = width / 2, width
        for _step in range(7):
            middle = (low + high) / 2
            if len(fill(middle)) <= len(best):
                high = middle
            else:
                low = middle
        rows += fill(high) if len(best) > 1 else best
    return rows


def _layout(group: dict, lines: dict, shown: list, size, shrink: float):
    """Rows of every line with their font, and whether all fits."""
    width, height = size
    space = width * (.9 if group['style'] == 'full' else group['width'] / 100)
    pad_x, pad_y = _padding(group, width)
    space -= 2 * pad_x
    blocks, fits = [], True
    for key, text in shown:
        pixels = lines[key]['size'] / 100 * width * group['scale'] * shrink
        name = FONT_FILES[group['font']][1 if key == 'title' or group['style'] in ('shadow', 'outline') else 2]
        face = ImageFont.truetype(str(FONTS / name), max(1, round(pixels)))
        rows = _wrap(text, face, space)
        widest = max(map(face.getlength, rows))
        fits = fits and widest <= space and len(rows) <= ROWS
        blocks.append((key, face, rows, widest, pixels))
    tall = sum(len(rows) * pixels * 1.2 for _key, _face, rows, _widest, pixels in blocks) \
        + sum(.18 * block[4] for block in blocks[1:]) + 2 * pad_y
    return blocks, fits and tall <= height * (1 - 2 * MARGIN / 100)


def _padding(group: dict, width: int) -> tuple[float, float]:
    if group['style'] in ('plate', 'line', 'full'):
        return .016 * width * group['scale'], .01 * width * group['scale']
    return 0, 0


def _rgba(color: str, opacity: float = 100) -> tuple[int, int, int, int]:
    return (*(int(color[at:at + 2], 16) for at in (1, 3, 5)), round(opacity * 2.55))


def draw_group(group: dict, lines: dict, texts: dict, size) -> Drawing | None:
    """The picture of a group in a frame of the given size; None without text.

    Long texts get up to four rows and then smaller, they are never cut off.
    """
    shown = [(key, texts.get(key, '').strip()) for key in group['lines'] if lines[key]['on']]
    shown = [(key, text) for key, text in shown if text]
    if not shown:
        return None
    width = size[0]
    shrink = 1.0
    blocks, fits = _layout(group, lines, shown, size, shrink)
    while not fits and shrink > .15:
        shrink *= .94
        blocks, fits = _layout(group, lines, shown, size, shrink)

    style = group['style']
    pad_x, pad_y = _padding(group, width)
    line_width = .006 * width * group['scale'] if style == 'line' else 0
    inner = max(block[3] for block in blocks)
    own_width = width if style == 'full' else 2 * -(-(inner + 2 * pad_x + line_width) // 2)
    y, places = pad_y, []
    for number, (key, _face, rows, _widest, pixels) in enumerate(blocks):
        y += .18 * pixels if number else 0
        places.append((key, y, y + len(rows) * pixels * 1.2))
        y = places[-1][2]
    own_height = 2 * -(-(y + pad_y) // 2)
    own_width, own_height = int(own_width), int(own_height)
    radius = max(1.0, .003 * width)
    bleed = 2 * round(3 * radius) if style in ('shadow', 'outline') else 0
    full = own_width + 2 * bleed, own_height + 2 * bleed

    picture = Image.new('RGBA', full, (0, 0, 0, 0))
    if pad_x:
        # Drawn larger for smooth corners.
        mask = Image.new('L', (2 * full[0], 2 * full[1]))
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, 2 * full[0] - 1, 2 * full[1] - 1], fill=255,
            radius=.014 * width * group['scale'] if style == 'plate' else 0)
        mask = mask.resize(full, Image.Resampling.BOX)
        picture = Image.new('RGBA', full, _rgba(group['plate']))
        picture.putalpha(mask.point(lambda value: round(value * group['opacity'] / 100)))
        if line_width:
            picture.paste(_rgba(group['accent']), (0, 0, round(line_width), full[1]))
    writing = Image.new('RGBA', full, (0, 0, 0, 0))
    letters = Image.new('L', full)
    draw, draw_letters = ImageDraw.Draw(writing), ImageDraw.Draw(letters)
    left = bleed + pad_x + line_width
    space = own_width - 2 * pad_x - line_width
    for (key, face, rows, _widest, pixels), (_key, top, _bottom) in zip(blocks, places):
        ascent, descent = face.getmetrics()
        for number, row in enumerate(rows):
            baseline = bleed + top + number * pixels * 1.2 + (pixels * 1.2 + ascent - descent) / 2
            stroke = {'stroke_width': max(1, round(pixels * .07)), 'stroke_fill': 'black'} \
                if style == 'outline' else {}
            where = {'xy': (left + space * group['ax'], baseline), 'text': row, 'font': face,
                     'anchor': {0: 'ls', .5: 'ms', 1: 'rs'}[group['ax']]}
            draw.text(fill=_rgba(lines[key]['color']), **where, **stroke)
            draw_letters.text(fill=255, **where)
    if style == 'shadow':
        alpha = writing.getchannel('A').filter(ImageFilter.GaussianBlur(radius))
        shadow = Image.new('RGBA', full, (0, 0, 0, 0))
        shadow.putalpha(ImageChops.offset(alpha.point(lambda value: min(255, value * 3)), round(radius / 2)))
        picture = shadow
    return Drawing(Image.alpha_composite(picture, writing), own_width, own_height, bleed, places, letters)


def draw_part(part: dict, texts: dict, size) -> list[Drawing | None]:
    """All groups of a part, in their order."""
    return [draw_group(group, part['lines'], texts, size) for group in part['groups']]


def logo_picture(corner: str, size) -> tuple[Image.Image, int, int] | None:
    """The logo of the organization and its place, or None."""
    layer = logo_layer(SimpleNamespace(logo_corner=corner), size) if corner else None
    box = layer.getbbox() if layer else None
    if not box:
        return None
    left, top = box[0] // 2 * 2, box[1] // 2 * 2
    return layer.crop((left, top, box[2], box[3])), left, top


def example(part: dict, size=(640, 360)) -> Image.Image:
    """A part with short texts, for the gallery."""
    part = copy.deepcopy(part)
    texts = {'title': str(_('Title')), 'subtitle': str(_('Subtitle')),
             'responsibility': str(_('Broadcast responsibility')), 'channel': str(_('Channel, year'))}
    layer = Image.new('RGBA', size, (0, 0, 0, round(255 * DARKER)) if part['blur'] else (0, 0, 0, 0))
    for group in part['groups']:
        group['scale'] = min(2.5, group['scale'] * 1.6)
        drawing = draw_group(group, part['lines'], texts, size)
        x, y = drawing.place(group, size)
        layer.alpha_composite(drawing.picture, (max(0, x - drawing.bleed), max(0, y - drawing.bleed)))
    return layer


# --- time ---

def span(group: dict, which: str, duration: float) -> tuple[float, float]:
    """Second of the video at which a group appears, and for how long.

    In a short video each part keeps to its half; a clip has one part only.
    """
    if which in CLIPS.values():
        seconds = min(group['seconds'], duration)
        return min(group['at'], duration - seconds), seconds
    half = duration / 2
    seconds = min(group['seconds'], half)
    if which == 'start':
        return min(group['at'], half - seconds), seconds
    begin = duration - max(seconds, min(group['at'], half))
    return begin, seconds


def pictures(design: dict, texts: dict, size, duration: float, folder: Path,
             parts) -> tuple[list, list]:
    """Write the pictures for ffmpeg into ``folder``; also where the video is blurred.

    ``parts`` are those of one file: the video itself, or one of the clips.
    """
    from media_files.rendering.ffmpeg import Blur
    from media_files.rendering.ffmpeg import TimedPicture

    texts = {**texts, **design['texts']}
    found, blurs = [], []

    def add(picture, x, y, begin, seconds, effect='fade'):
        path = folder / f'{"_".join(parts)}_{len(found)}.png'
        picture.save(path)
        found.append(TimedPicture(
            str(path), x, y, begin, seconds, fade=0 if effect == 'none' else min(FADE, seconds / 3),
            rise=round(size[1] * .04) if effect == 'rise' else 0,
            slide=round(size[0] * .04) if effect == 'side' else 0))

    for which in parts:
        part = design[which]
        drawn = [(group, drawing) for group, drawing in zip(part['groups'], draw_part(part, texts, size)) if drawing]
        if not drawn:
            continue
        spans = [span(group, which, duration) for group, _drawing in drawn]
        begin, end = min(at for at, _long in spans), max(at + long for at, long in spans)
        if part['blur']:
            blurs.append(Blur(begin, end - begin, BLUR * size[0]))
            add(Image.new('RGBA', size, (0, 0, 0, round(255 * DARKER))), 0, 0, begin, end - begin)
        logo = logo_picture(part['logo'], size)
        if logo:
            add(*logo, begin, end - begin)
        for (group, drawing), (at, long) in zip(drawn, spans):
            x, y = drawing.place(group, size)
            add(drawing.picture, x - drawing.bleed, y - drawing.bleed, at, long, group['effect'])
    return found, blurs
