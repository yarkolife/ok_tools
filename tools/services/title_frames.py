"""What is behind the titles: a calm place for them, and whether they can be read.

Both only advise. The frames of the seconds a part can use are taken from the
video once and kept for some hours in the temporary folder, because every
change in the editor asks again.
"""

from .titles import BLUR
from .titles import DARK
from .titles import DARKER
from .titles import MARGIN
from .titles import WHITE
from .titles import WINDOW
from .titles import draw_group
from .titles import draw_part
from .titles import logo_picture
from .titles import span
from PIL import Image
from PIL import ImageChops
from PIL import ImageFilter
from pathlib import Path
import hashlib
import os
import shutil
import tempfile
import time


RATE = 2                 # frames per second
KEEP = 6 * 3600          # seconds
CELLS = (96, 54)         # raster for the search
GAP = 1.5                # percent between two texts
CONTRAST = 3             # least contrast of large text (WCAG)
LOST_CELLS = .25         # share of the text that may be hard to read ...
LOST_FRAMES = .25        # ... in so many frames
BUSY = 60                # detail (0..255) that is no calm place any more
WITH_PLATE = ('plate', 'line', 'full')


def _folder() -> Path:
    return Path(tempfile.gettempdir()) / 'oktools_title_frames'


def frames_of(path: str, encode, which: str, duration: float) -> list[tuple[float, Path]]:
    """Small frames of the first or last seconds of a file, with their second."""
    from media_files.rendering.ffmpeg import still_frames

    window = min(WINDOW, duration)
    begin = duration - window if which == 'end' else 0.0
    stat = os.stat(path)
    name = hashlib.sha256(repr(
        (path, stat.st_size, stat.st_mtime, encode.width, encode.height, begin, window)).encode()).hexdigest()
    root = _folder()
    folder = root / name
    if not folder.is_dir():
        root.mkdir(exist_ok=True)
        for old in root.iterdir():
            try:
                if time.time() - old.stat().st_mtime > KEEP:
                    shutil.rmtree(old, ignore_errors=True)
            except FileNotFoundError:  # another request was faster
                continue
        made = Path(tempfile.mkdtemp(dir=root))
        try:
            still_frames(path, encode, begin, window, made, RATE)
            if any(made.iterdir()):
                made.rename(folder)
        except OSError:
            if not folder.is_dir():  # else another request has made the same frames
                raise
        finally:
            shutil.rmtree(made, ignore_errors=True)
    return [(begin + number / RATE, file) for number, file in enumerate(sorted(folder.glob('*.jpg')))]


def _during(frames, group: dict, which: str, duration: float) -> list[Image.Image]:
    """The frames while a group is shown; at least the nearest one."""
    if not frames:
        return []
    begin, seconds = span(group, which, duration)
    found = [file for second, file in frames if begin <= second < begin + seconds]
    if not found:
        found = [min(frames, key=lambda item: abs(item[0] - begin - seconds / 2))[1]]
    return [Image.open(file).convert('RGB') for file in found]


# --- a calm place ---

def _detail(pictures: list[Image.Image]) -> list[list[float]]:
    """How much there is to see in every cell of the raster, 0 to 255.

    Letters have strong edges. Half of the value is the strongest edge of all
    frames, so that a text counts that is there for a short time only.
    """
    most = mean = None
    for number, picture in enumerate(pictures, 1):
        grey = picture.convert('L')
        edges = ImageChops.lighter(*(
            ImageChops.difference(grey, grey.transform(
                grey.size, Image.Transform.AFFINE, (1, 0, dx, 0, 1, dy))) for dx, dy in ((-1, 0), (0, -1))))
        # Without the noise of the film; the first row and column have no neighbour.
        edges = edges.point(lambda value: min(255, max(0, value - 10) * 3))
        edges.paste(0, (0, 0, 1, grey.height))
        edges.paste(0, (0, 0, grey.width, 1))
        most = ImageChops.lighter(most, edges) if most else edges
        mean = Image.blend(mean, edges, 1 / number) if mean else edges
    small = Image.blend(most, mean, .5).resize(CELLS, Image.Resampling.BOX)
    data = small.tobytes()
    return [list(data[row * CELLS[0]:(row + 1) * CELLS[0]]) for row in range(CELLS[1])]


def _score(detail, left: float, top: float, width: float, height: float) -> float:
    """Mean and strongest detail below a box given in percent."""
    x0, x1 = int(left * CELLS[0] / 100), -int(-(left + width) * CELLS[0] // 100)
    y0, y1 = int(top * CELLS[1] / 100), -int(-(top + height) * CELLS[1] // 100)
    rows = [row[x0:min(x1, CELLS[0])] for row in detail[y0:min(y1, CELLS[1])]]
    return .4 * sum(map(sum, rows)) / sum(map(len, rows)) + .6 * max(map(max, rows))


def _steps(size: float, cells: int) -> list[float]:
    """Places for a box between the margins: every cell, the centre and the far edge."""
    last = 100 - MARGIN - size
    if last <= MARGIN:
        return [(100 - size) / 2]
    count = int((last - MARGIN) * cells / 100)
    return sorted({MARGIN + number * 100 / cells for number in range(count + 1)} | {(100 - size) / 2, last})


def find_places(part: dict, number: int, texts: dict, which: str, duration: float, frames, size) -> dict | None:
    """Up to three calm places for a group, the best first; None if there is no text or no space.

    The other groups that are visible at the same time stay free, and the logo.
    """
    drawings = draw_part(part, texts, size)
    group, own = part['groups'][number], drawings[number]
    if own is None:
        return None

    def box(left, top, wide, high):
        return left / size[0] * 100, top / size[1] * 100, wide / size[0] * 100, high / size[1] * 100

    begin, seconds = span(group, which, duration)
    taken = []
    for other, drawing in zip(part['groups'], drawings):
        if drawing is None or other is group:
            continue
        at, long = span(other, which, duration)
        if at < begin + seconds and begin < at + long:
            taken.append(box(*drawing.place(other, size), drawing.width, drawing.height))
    logo = logo_picture(part['logo'], size)
    if logo:
        taken.append(box(logo[1], logo[2], *logo[0].size))

    detail = _detail(_during(frames, group, which, duration))
    left, top, width, height = box(*own.place(group, size), own.width, own.height)

    def is_free(x, y):
        return not any(x < a + w + GAP and a < x + width + GAP and y < b + h + GAP and b < y + height + GAP
                       for a, b, w, h in taken)

    found = []
    across, down = _steps(width, CELLS[0]), _steps(height, CELLS[1])
    for y in down:
        for x in across:
            if is_free(x, y):
                score = _score(detail, x, y, width, height)
                # Among equally calm places: at an edge, and not in the middle of the picture.
                order = score + 3 * (x not in (across[0], across[-1], (100 - width) / 2)) \
                    + 3 * (y not in (down[0], down[-1])) + 8 * max(0, 1 - abs(y + height / 2 - 50) / 25)
                found.append((order, abs(x - left) + abs(y - top), x, y, score))
    if not found:
        return None
    found.sort()
    places = []
    for order, _away, x, y, score in found:
        if len(places) == 3 or order > found[0][0] + 40:
            break
        if all(abs(x - a) >= width / 2 or abs(y - b) >= height / 2 for a, b, _score_there in places):
            places.append((x, y, score))
    calm = _score(detail, left, top, width, height) if is_free(left, top) else 255
    return {
        'places': [{'left': round(x, 3), 'top': round(y, 3)} for x, y, _score_there in places],
        'width': round(width, 3), 'height': round(height, 3),
        'busy': places[0][2] > BUSY,
        'already': calm <= min(BUSY, places[0][2] + 5)}


# --- readable or not ---

def _light(color: str) -> float:
    """Relative luminance of a colour, 0 to 1."""
    parts = [_LINEAR[int(color[at:at + 2], 16)] / 255 for at in (1, 3, 5)]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


_LINEAR = [round(255 * (value / 255 / 12.92 if value <= 10 else ((value / 255 + .055) / 1.055) ** 2.4))
           for value in range(256)]


def _lost(picture: Image.Image, near: Image.Image, light: float) -> float:
    """Share of the text whose close surroundings are too similar to its colour."""
    low, high = ((light + .05) / CONTRAST - .05) * 255, ((light + .05) * CONTRAST - .05) * 255
    behind = picture.point(_LINEAR * 3).convert('L', (.2126, .7152, .0722, 0))
    similar = ImageChops.multiply(behind.point(lambda value: 255 if low < value < high else 0), near)
    cells = max(1, picture.width // 24), max(1, picture.height // 12)
    text = near.resize(cells, Image.Resampling.BOX).tobytes()
    bad = similar.resize(cells, Image.Resampling.BOX).tobytes()
    counted = [(one, all_) for one, all_ in zip(bad, text) if all_ > 12]
    return sum(one > all_ / 2 for one, all_ in counted) / len(counted) if counted else 0


def _is_hard(group: dict, part: dict, texts: dict, pictures: list[Image.Image]) -> bool:
    """Whether a line of the group is hard to read in too many of the frames."""
    size = pictures[0].size
    drawing = draw_group(group, part['lines'], texts, size)
    x, y = drawing.place(group, size)
    x, y = x - drawing.bleed, y - drawing.bleed
    # Around the letters, not between them and far away: that is where contrast counts.
    solid = drawing.letters.point(lambda value: 255 if value > 20 else 0)
    around = ImageChops.subtract(solid.filter(ImageFilter.MaxFilter(3)), solid)
    lost = {}
    for picture in pictures:
        behind = picture.crop((x, y, x + drawing.picture.width, y + drawing.picture.height)).convert('RGBA')
        behind.alpha_composite(drawing.picture)
        behind = behind.convert('RGB')
        for key, top, bottom in drawing.rows:
            band = 0, round(top) + drawing.bleed, behind.width, round(bottom) + drawing.bleed
            share = _lost(behind.crop(band), around.crop(band), _light(part['lines'][key]['color']))
            lost[key] = lost.get(key, 0) + (share > LOST_CELLS)
    return any(count > LOST_FRAMES * len(pictures) for count in lost.values())


def _remedies(group: dict, part: dict, keys: list[str]):
    """Plates that may help, the smallest change first."""
    light = sum(_light(part['lines'][key]['color']) for key in keys) / len(keys)
    fitting = DARK if light > .3 else WHITE
    if group['style'] in WITH_PLATE:
        for plate in dict.fromkeys((group['plate'], fitting)):
            for opacity in (group['opacity'], 85, 95):
                if opacity >= group['opacity'] and (plate, opacity) != (group['plate'], group['opacity']):
                    yield {'plate': plate, 'opacity': opacity}
    else:
        for opacity in (70, 85, 95):
            yield {'style': 'plate', 'plate': fitting, 'opacity': opacity}


def hard_to_read(part: dict, texts: dict, which: str, duration: float, frames) -> list[dict]:
    """The groups that are hard to read, each with a plate that helps (or None)."""
    found = []
    for group in part['groups']:
        keys = [key for key in group['lines'] if part['lines'][key]['on'] and texts.get(key, '').strip()]
        pictures = _during(frames, group, which, duration) if keys else []
        if not pictures:
            continue
        if part['blur']:
            black = Image.new('RGB', pictures[0].size)
            pictures = [Image.blend(picture.filter(ImageFilter.GaussianBlur(BLUR * picture.width)), black, DARKER)
                        for picture in pictures]
        if _is_hard(group, part, texts, pictures):
            remedy = next((change for change in _remedies(group, part, keys)
                           if not _is_hard({**group, **change}, part, texts, pictures)), None)
            found.append({'lines': keys, 'remedy': remedy})
    return found
