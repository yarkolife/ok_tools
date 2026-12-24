"""The 15 seconds of a reel: small pictures to choose them, and the 9:16 frame.

A reel is upright, the video is wide: only about a third of its width fits.
Every shot (the time between two cuts) has its own position of the frame.
Faces decide where it is; without a face it stays in the middle. Measured on
twelve broadcasts, following the movement was no better than the middle.

The small copy for the page and the part for the renderer are made with the
same first filters, so frame N is the same picture in both.
"""

from .kept import folder_for
from django.conf import settings
from django.utils.translation import gettext as _
from pathlib import Path
import json
import logging
import subprocess


logger = logging.getLogger('django')

SECONDS = 15.0            # length of a reel
RESERVE = 3.0             # the renderer reads a little further than it shows
FPS = 25
MOST_SHOTS = 60
MODEL = Path(__file__).resolve().parent.parent / 'face_models' / 'face_detection_yunet_2023mar.onnx'

STRIP_FRAMES = 16         # small frames of the whole video

LOOK_HEIGHT = 360         # height of the pictures in which faces are searched
LOOK_EVERY = 5            # every fifth frame
SMALLEST_FACE = 28        # pixels
NEW_COLOURS = .1          # share of the colours that differ after a cut (real cuts: .18 and more, movement: .04)
NEW_PICTURE = 12          # mean difference (0..255) after a cut
SHORTEST_SHOT = 8         # frames

# The first steps of both files, see above.
SAME_FRAMES = f'yadif=deint=interlaced,fps={FPS},scale=trunc(iw*sar/2)*2:ih,setsar=1'


class PartError(Exception):
    """The video cannot be read."""


def _ffmpeg(*arguments, timeout=90) -> None:
    command = [settings.TOOLS_FFMPEG_PATH, '-y', '-v', 'error', '-nostdin', *map(str, arguments)]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PartError(_('The video file cannot be read.'))
    if result.returncode:
        logger.warning('ffmpeg failed: %s', result.stderr.decode(errors='replace')[-500:])
        raise PartError(_('The video file cannot be read.'))


# ---------------------------------------------------------------------------
# Choosing the part
# ---------------------------------------------------------------------------

def strip_frame(path: str, seconds: float, number: int) -> bytes:
    """One of the small frames of the whole video, as JPEG.

    Only frames that stand for themselves are read, that is much faster. The
    page asks for one after the other: the network storage gets slow when
    several places are read at once.
    """
    second = (number + .5) * seconds / STRIP_FRAMES

    def fill(folder: Path) -> None:
        _ffmpeg('-noaccurate_seek', '-ss', f'{second:.2f}', '-i', path, '-frames:v', '1', '-an',
                '-vf', 'scale=trunc(iw*sar/2)*2:ih,scale=-2:120', '-q:v', '5', folder / 'frame.jpg', timeout=30)

    try:
        return (folder_for('oktools_reel_strips', path, (f'{second:.2f}',), fill) / 'frame.jpg').read_bytes()
    except OSError as error:
        logger.warning('Could not read a frame of %s: %s', path, error)
        raise PartError(_('The video file cannot be read.'))


def part_of(path: str, second: float) -> tuple[Path, dict]:
    """The small copy of the part and what was found in it."""
    def fill(folder: Path) -> None:
        file = folder / 'part.mp4'
        _ffmpeg('-ss', f'{second:.3f}', '-i', path, '-t', SECONDS, '-map', '0:v:0', '-map', '0:a:0?',
                '-vf', f'{SAME_FRAMES},scale=-2:540,format=yuv420p',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '26', '-g', FPS, '-threads', '4',
                '-c:a', 'aac', '-b:a', '128k', '-ac', '2', '-movflags', '+faststart', file)
        (folder / 'look.json').write_text(json.dumps(look(file)))

    try:
        folder = folder_for('oktools_reel_parts', path, (f'{second:.3f}',), fill)
        return folder / 'part.mp4', json.loads((folder / 'look.json').read_text())
    except OSError as error:
        logger.warning('Could not prepare a part of %s: %s', path, error)
        raise PartError(_('The video file cannot be read.'))


# ---------------------------------------------------------------------------
# Where the frame is
# ---------------------------------------------------------------------------

def look(file: Path) -> dict:
    """Size, length and shots of a small copy.

    A shot: ``at`` (second), ``x`` (middle of the frame, as a share of the
    width) and ``by``: ``face`` or ``middle``.
    """
    import cv2
    import numpy

    video = cv2.VideoCapture(str(file))
    width, height = (int(video.get(key)) for key in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
    if not width or not height:
        raise PartError(_('The video file cannot be read.'))
    size = (round(width * LOOK_HEIGHT / height), LOOK_HEIGHT)
    detector = cv2.FaceDetectorYN.create(str(MODEL), '', size, .7, .3, 50)
    changes, pictures, faces, before, colours = [], [], [], None, None
    while True:
        good, frame = video.read()
        if not good:
            break
        if len(changes) % LOOK_EVERY == 0:
            picture = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
            pictures.append(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY))
            found = detector.detect(picture)[1]
            faces.append([] if found is None else [[float(value) for value in one[:4]] for one in found])
        small = cv2.resize(frame, (96, 54), interpolation=cv2.INTER_AREA)
        now = numpy.concatenate([numpy.histogram(small[:, :, one], 16, (0, 256))[0] for one in range(3)]) / (96 * 54 * 3)
        # Half the sum: the share of the picture whose colours are others now.
        changes.append((0., 0.) if before is None else (
            float(numpy.abs(now - colours).sum() / 2),
            float(numpy.abs(small.astype(int) - before.astype(int)).mean())))
        before, colours = small, now
    video.release()
    if not changes:
        raise PartError(_('The video file cannot be read.'))
    starts = [0, *_cuts(changes)]
    shots = []
    for start, end in zip(starts, [*starts[1:], len(changes)]):
        # The samples within the shot; a very short one may have none.
        first, last = -(-start // LOOK_EVERY), -(-end // LOOK_EVERY)
        x, by = _place(pictures[first:last], faces[first:last], size)
        shots.append({'at': start / FPS, 'x': round(x, 4), 'by': by})
    return {'width': width, 'height': height, 'seconds': len(changes) / FPS, 'shots': shots}


def _cuts(changes: list) -> list[int]:
    """Frames with which a new shot begins."""
    found = []
    for index in range(1, len(changes)):
        colours, picture = changes[index]
        if colours < NEW_COLOURS or picture < NEW_PICTURE:
            continue
        # A cut stands out; a fast camera or flickering light does not.
        near = sorted(one[1] for one in changes[max(1, index - 6):index + 7])
        if picture < near[-1] or picture < 2.5 * near[len(near) // 2]:
            continue
        if index - (found[-1] if found else 0) >= SHORTEST_SHOT and len(changes) - index >= SHORTEST_SHOT:
            found.append(index)
    return found[:MOST_SHOTS - 1]


def _content(pictures, width: int) -> tuple[int, int]:
    """Left and right end of the picture without black bars beside it."""
    import numpy

    columns = numpy.flatnonzero((numpy.max(pictures, axis=0) > 32).mean(0) > .15)
    if not len(columns):
        return 0, width
    left, right = int(columns[0]), int(columns[-1]) + 1
    # Bars are on both sides; else it is only a dark place.
    return (left, right) if min(left, width - right) > .03 * width else (0, width)


def _people(pictures, faces, width: int) -> list[dict]:
    """The same face over the time, the most important one first."""
    import numpy

    tracks = []
    for index, found in enumerate(faces):
        for x, y, wide, high in found:
            if high < SMALLEST_FACE:
                continue
            middle, moves = x + wide / 2, 0.
            if index:
                # Who talks moves the lower half of the face.
                area = (slice(int(max(0, y + high * .55)), int(max(0, y + high))),
                        slice(int(max(0, x)), int(max(0, x + wide))))
                now, then = (pictures[one][area].astype(int) for one in (index, index - 1))
                moves = float(numpy.abs(now - then).mean()) if now.size else 0.
            track = next((one for one in tracks if abs(one['x'][-1] - middle) < wide and index - one['last'] < 8), None)
            if track is None:
                track = {'x': [], 'high': [], 'moves': [], 'cut': 0}
                tracks.append(track)
            track['x'].append(middle)
            track['high'].append(high)
            track['moves'].append(moves)
            track['cut'] += x < 2 or x + wide > width - 2
            track['last'] = index
    people = []
    for track in tracks:
        count = len(track['x'])
        if count < max(1, len(faces) * .3):
            continue
        high = float(numpy.mean(track['high']))
        weight = high * (1 + float(numpy.mean(track['moves'])) / 6) * count ** .5
        # A face the picture cuts off is somebody in front of the scene.
        people.append({'x': float(numpy.median(track['x'])), 'high': high,
                       'weight': weight * (.4 if track['cut'] > count / 2 else 1)})
    return sorted(people, key=lambda one: -one['weight'])


def _place(pictures, faces, size) -> tuple[float, str]:
    """Middle of the frame as a share of the width, and what decided it."""
    width, height = size
    if not pictures:
        return .5, 'middle'
    frame = min(width, height * 9 / 16)
    left, right = _content(pictures, width)
    people = _people(pictures, faces, width)
    if people:
        half = people[0]['high'] * .45
        low, high = people[0]['x'] - half, people[0]['x'] + half
        for other in people[1:]:
            # Others are taken in if there is room for whole faces.
            half = other['high'] * .45
            wider = min(low, other['x'] - half), max(high, other['x'] + half)
            if wider[1] - wider[0] < frame * .95 and other['high'] > people[0]['high'] / 2:
                low, high = wider
        x = (low + high) / 2
    else:
        x = (left + right) / 2
    if right - left <= frame:
        x = (left + right) / 2
    else:
        x = min(max(x, left + frame / 2), right - frame / 2)
    return x / width, 'face' if people else 'middle'


# ---------------------------------------------------------------------------
# The part for the renderer
# ---------------------------------------------------------------------------

def cut(path: str, second: float, shots: list[dict], target: Path) -> None:
    """Write the part in the size of a reel, with the frame of every shot."""
    x = f'{shots[-1]["x"]:.4f}'
    for shot, following in reversed(list(zip(shots, shots[1:]))):
        x = f'if(lt(n,{round(following["at"] * FPS)}),{shot["x"]:.4f},{x})'
    length = SECONDS + RESERVE
    _ffmpeg('-ss', f'{second:.3f}', '-i', path, '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', f"{SAME_FRAMES},crop=w='2*floor(min(iw,ih*9/16)/2)':h='2*floor(min(ih,iw*16/9)/2)'"
                   f":x='clip(iw*{x}-ow/2,0,iw-ow)':y='(ih-oh)/2',scale=1080:1920:flags=lanczos,setsar=1,"
                   f'tpad=stop_mode=clone:stop_duration={length},format=yuv420p',
            '-af', 'apad', '-t', length, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17',
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', target, timeout=300)
