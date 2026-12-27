"""Parts of a broadcast that could become a reel, found in what is said and shown.

Words come as ``[start, end, text, sureness]``. A part begins and ends with a
sentence and says enough to stand for itself; the language model then chooses
among the parts found here. Concerts, dance and shows have parts without
speech: loud, with music from the begin to the end, and best with people in the
picture.
"""

from . import reel_parts
from difflib import SequenceMatcher
from django.utils.translation import gettext as _
import base64
import re
import subprocess


LONGEST, SHORTEST = 14.6, 8.0      # seconds of speech; the reel shows 15
MOST = 12                          # candidates of a broadcast
UNSURE = -.9                       # what the recogniser itself hardly believes
PAUSE = 1.5                        # seconds after which a sentence is over
BEFORE = .1                        # seconds of air before the first word

SMALL_WORDS = set('''der die das und ich du er sie es wir ihr ist sind war ein eine einen in im an auf zu mit von für nicht ja also
so da dann hier noch auch mal was wie wenn dass den dem des hat haben habe wird werden sich aber oder man bei aus nach nur schon sehr
ganz jetzt doch denn um über vor bis zum zur am mir mich uns euch dir dich sein seine ihre unser kann können'''.split())
WEAK_BEGIN = re.compile(
    r'^(und|aber|also|ja|genau|okay|ok|oder|denn|weil|dass|dann|danke|bitte|nein|gut|richtig|hm|äh|ah|na|naja|alles klar|so)\b', re.I)
FORMAL = re.compile(
    r'untertitel|guten (tag|abend|morgen)|herzlich willkommen|(vielen|herzlichen) dank|danke|tschüss|auf wiedersehen|tagesordnung|'
    r'abstimmung|enthaltung|gegenstimme|liebe zuschauer|stell dich|wie heißt du|mein name ist|ich heiße', re.I)
PERSONAL = re.compile(r'\b(ich|wir|mein|unser)', re.I)
END = re.compile(r'[.!?…]["“]?$')

DARK, STILL = 22, 1.5              # mean brightness; mean change between two seconds
LIT = 80                           # brightness of the brightest parts of a picture that shows something
PICTURE = 216, 384                 # of a card
RATE = 50                          # loudness values per second
SOUND_RATE = 11025                 # samples per second, enough to tell music from speech
MUSIC = 1.9                        # more is music, less is speech, applause or noise
TALK = 1.7                         # words per second; a song has fewer
WHOLE = 15                         # seconds of a part with music
GAP = 18                           # dB below the usual loudness: between two pieces
NEARLY = .85                       # two spellings of one name
ALIKE = .8                         # correlation of two loudness curves that belong together


# ---------------------------------------------------------------------------
# What is said
# ---------------------------------------------------------------------------

def _sentences(words) -> list[dict]:
    """Sentences; ``whole`` if both the begin and the end are known."""
    found, current, begun = [], [], True

    def close(ended: bool) -> None:
        nonlocal begun
        if current:
            found.append({
                'start': current[0][0], 'end': current[-1][1], 'text': ''.join(word[2] for word in current).strip(),
                'words': len(current), 'whole': ended and begun, 'sure': min(word[3] for word in current)})
            current.clear()
        begun = ended

    for word in words:
        if current and word[0] - current[-1][1] > PAUSE:
            close(False)
            begun = True
        current.append(word)
        if END.search(word[2]):
            close(True)
    close(False)
    return found


def _score(part: list[dict], text: str, seconds: float) -> float:
    content = {word.lower() for word in re.findall(r'[A-Za-zÄÖÜäöüß]{4,}', text)} - SMALL_WORDS
    score = len(content) / seconds * 10 + seconds / 3 - 4 * len(FORMAL.findall(text))
    if WEAK_BEGIN.match(part[0]['text']):
        score -= 4
    if '?' in part[0]['text'] and len(part) > 1 and part[0]['words'] > 3:
        score += 3
    if PERSONAL.search(text):
        score += 1.5
    if max(one['words'] for one in part) < 5:
        score -= 3
    if len({one['text'] for one in part}) < len(part):    # the recogniser repeats itself
        score -= 5
    return score


def candidates(words, length: float) -> list[dict]:
    """The best parts, spread over the broadcast, in its order."""
    sentences, found = _sentences(words), []
    low, high = min(20, length * .03), length - min(40, length * .05)
    for index, first in enumerate(sentences):
        if not first['whole'] or not first['text'][:1].isupper() or first['start'] < low:
            continue
        last = None
        for number in range(index, len(sentences)):
            one = sentences[number]
            if (one['end'] - first['start'] > LONGEST or not one['whole'] or one['sure'] < UNSURE
                    or number > index and one['start'] - sentences[number - 1]['end'] > 2.5):
                break
            # "Why?" at the very end leaves out the answer; a whole question may well end a reel.
            if one['end'] - first['start'] >= SHORTEST and not (one['text'].endswith('?') and one['words'] <= 3):
                last = number
        if last is None or sentences[last]['end'] > high:
            continue
        part = sentences[index:last + 1]
        text = ' '.join(one['text'] for one in part)
        found.append({
            'second': round(max(0, first['start'] - BEFORE), 2), 'end': round(part[-1]['end'], 2), 'text': text,
            'score': round(_score(part, text, part[-1]['end'] - first['start']), 1)})
    return _spread(found, max(15, length / (MOST * 3)))


def _spread(found: list[dict], apart: float) -> list[dict]:
    """The best ones that are not too close to each other, in the order of the broadcast."""
    chosen = []
    for one in sorted(found, key=lambda one: -one['score']):
        if len(chosen) < MOST and all(abs(one['second'] - other['second']) >= apart for other in chosen):
            chosen.append(one)
    return sorted(chosen, key=lambda one: one['second'])


def _joined(text: str) -> str:
    return re.sub(r'[\W_]+', '', text.lower())


def _long_words(text: str) -> list[str]:
    return re.findall(r'[^\W\d_]{4,}', text.lower())


def _short_nouns(text: str) -> list[str]:
    """Words of three letters with a capital inside a sentence: "Ohr", "Tor"."""
    return [word.lower() for word in re.findall(r'(?<![.!?…:] )(?<!^)\b([A-ZÄÖÜ][a-zäöüß]{2})\b', text)
            if word.lower() not in SMALL_WORDS]


def _misspelt(text: str, about: str) -> list[str]:
    """Names that are written a little differently in the title or the description."""
    def names(source):
        return dict.fromkeys(word.lower() for word in re.findall(r'\b[A-ZÄÖÜ][^\W\d_]{5,}', source))

    right = names(about)
    return [word for word in names(text) if word not in right and any(
        word[0] == name[0] and word[-2:] == name[-2:] and SequenceMatcher(None, word, name).ratio() >= NEARLY
        for name in right)]


def doubtful(text: str, again: str, about: str = '') -> list[str]:
    """Words that were understood differently when listened to again, or differ from a name in ``about``.

    How sure the recogniser says it is does not show its mistakes; that it
    hears a wrong word differently the second time does.
    """
    second, heard, found = _joined(again), re.findall(r'[^\W\d_]+', again.lower()), []
    if second:
        found += [word for word in _long_words(text) if word not in second]
        found += [word for word in _short_nouns(text) if word not in heard]
    return list(dict.fromkeys(found + _misspelt(text, about)))


def leans_on_doubt(line: str, doubt: list[str], again: str, about: str) -> bool:
    """Whether a hook uses a word that may be wrong; title and description are right."""
    if line.startswith('„') and again and _joined(line[1:].partition('“')[0]) not in _joined(again):
        return True             # a quotation has to be heard twice as it stands
    second, right = _joined(again), _joined(about)
    if {word for word in doubt if len(word) == 3} & set(re.findall(r'[^\W\d_]+', line.lower())):
        return True
    return any(word not in right and (word in doubt or word not in second and any(
        word in one or one in word for one in doubt if len(one) > 3)) for word in _long_words(line))


# ---------------------------------------------------------------------------
# What sounds without words
# ---------------------------------------------------------------------------

def sound_of(path: str, start: float, seconds: float, strict: bool = True) -> list[list[float]]:
    """``[loudness, music]`` of every second.

    ``music`` is high where tones are held: they stay in the same places of the
    spectrum for a while, those of a voice move all the time ("continuous
    frequency activation", Seyerlehner 2007). The short pauses between the
    syllables speak against music. Applause has neither tones nor pauses.
    ``strict`` complains if the sound cannot be read, else that is silence.
    """
    import numpy

    sound = _sound(path, start, seconds, SOUND_RATE, timeout=600, strict=strict)
    step, window, found = 512, 1024, []
    hann = numpy.hanning(window)
    for second in range(len(sound) // SOUND_RATE):
        # Three seconds around this one: a tone needs time to be one.
        first = max(0, second - 1) * SOUND_RATE
        near = sound[first:first + 3 * SOUND_RATE]
        frames = numpy.lib.stride_tricks.sliding_window_view(near, window)[::step] * hann
        levels = 10 * numpy.log10(numpy.abs(numpy.fft.rfft(frames, axis=1)) ** 2 + 1e-3)
        # What stands out of its neighbours, and how long it does.
        sums = numpy.cumsum(numpy.pad(levels, ((0, 0), (11, 10)), 'edge'), axis=1)
        held = (levels - (sums[:, 21:] - sums[:, :-21]) / 21 > 3)[:, 4:].mean(0)
        peaks = [held[at] - min(held[max(0, at - 4):at + 1].min(), held[at:at + 5].min())
                 for at in range(1, len(held) - 1) if held[at - 1] <= held[at] >= held[at + 1]]
        now = sound[second * SOUND_RATE:(second + 1) * SOUND_RATE]
        pieces = numpy.sqrt((now[:SOUND_RATE // 50 * 50].reshape(50, -1) ** 2).mean(1)) + 1
        pauses = float((pieces < pieces.mean() / 2).mean())
        found.append([round(float(20 * numpy.log10(numpy.sqrt((now ** 2).mean()) + 1)), 1),
                      round(float(sum(sorted(peaks)[-5:])) - 2 * pauses, 2)])
    return found


def _said(words, seconds: int):
    """How many words begin in every second."""
    import numpy

    said = numpy.zeros(seconds)
    for start, _end, _text, sure in words:
        if sure > UNSURE and start < seconds:
            said[int(start)] += 1
    return said


def _is_music(sound, words):
    """Whether there is music, for every second; single seconds follow their neighbours.

    Somebody who talks while music plays is speech: songs have fewer words.
    """
    import numpy

    def around(values, reach):
        width = 2 * reach + 1
        return numpy.convolve(numpy.pad(values.astype(float), reach, 'edge'), numpy.ones(width) / width, 'valid')

    return (around(sound[:, 1] > MUSIC, 4) > .5) & (around(_said(words, len(sound)), 3) < TALK)


def music(sound: list, words: list, length: float) -> tuple[float, list[dict]]:
    """Share of the broadcast that is music, and its best parts, spread, in their order."""
    import numpy

    if len(sound) < 60:
        return 0., []
    sound = numpy.array(sound, dtype=float)
    loud, steady, plays, said = sound[:, 0], sound[:, 1], _is_music(sound, words), _said(words, len(sound))
    usual = float(numpy.median(loud[plays])) if plays.any() else 0.
    low, high = int(min(20, length * .03)), int(min(length, len(sound)) - min(40, length * .05)) - WHOLE
    found = []
    for second in range(low, high + 1):
        # A little more than the part, its begin may still move.
        part = slice(second, second + WHOLE + 2)
        # Music all the time, without the gap between two pieces.
        if not plays[part].all() or loud[part].min() < usual - GAP:
            continue
        # The begin of a piece or of a louder passage is a good begin of a reel.
        rises = loud[second:second + 2].mean() - loud[max(0, second - 2):second].mean() if second else 0
        found.append({'second': float(second), 'end': float(second + WHOLE), 'text': '', 'music': True, 'score': round(float(
            steady[part].mean() + .25 * (loud[part].mean() - usual) + .1 * min(8, max(0, rises))
            # Somebody still or already talking: rather another place. In a song that is the same everywhere.
            - .1 * said[max(0, second - 3):second + WHOLE].sum()), 2)})
    return float(plays.mean()), _spread(found, max(20, length / (MOST * 3)))


def is_sung(part: dict, sound: list, words: list) -> bool:
    """Whether the words of a part belong to a song: nothing to quote."""
    import numpy

    if not sound:
        return False
    inside = _is_music(numpy.array(sound, dtype=float), words)[int(part['second']):int(part['end']) + 1]
    return bool(len(inside)) and float(inside.mean()) > .5


def begin(path: str, second: float) -> float:
    """The place close by where it gets loud at once, so that no reel begins within a tone."""
    first = max(0, second - 1)
    loud = loudness(path, first, 2.5)
    rises = [(sum(loud[at:at + 5]) - sum(loud[at - 5:at]), at) for at in range(5, len(loud) - 5)]
    rise, at = max(rises, default=(0, 0))
    return round(max(0, first + at / RATE - BEFORE), 2) if rise >= 5 * 3 else second


# ---------------------------------------------------------------------------
# What is shown
# ---------------------------------------------------------------------------

def seen(path: str, second: float) -> dict:
    """What the pictures of a part are like, one of them, and how loud it is.

    ``bad``: too dark, or a still picture without anybody, like a title.
    ``motion``: how much changes inside the upright frame, from second to second.
    """
    import cv2
    import numpy

    file, looked = reel_parts.part_of(path, second)
    shots, seconds = looked['shots'], looked['seconds']
    ends = [*(shot['at'] for shot in shots[1:]), seconds]
    face = sum(end - shot['at'] for shot, end in zip(shots, ends) if shot['by'] == 'face') / seconds
    video, light, changes, before, card, best = cv2.VideoCapture(str(file)), [], [], None, None, -1.
    lit, motion, number = [], [], 0
    while True:
        good, frame = video.read()
        if not good:
            break
        if number % reel_parts.FPS == reel_parts.FPS // 2:
            small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (96, 54), interpolation=cv2.INTER_AREA).astype(float)
            light.append(small.mean())
            lit.append(numpy.percentile(small, 95))
            shot = [one for one in shots if one['at'] <= number / reel_parts.FPS][-1]
            if before is not None:
                change = numpy.abs(small - before)
                changes.append(change.mean())
                left = int(min(96 - 30, max(0, shot['x'] * 96 - 15)))
                # On a dark stage little light changes even if everybody dances.
                motion.append(100 * change[:, left:left + 30].mean() / max(LIT / 2, lit[-1]))
            before = small
            # A face first, then a picture that is not flat.
            worth = (100 if shot['by'] == 'face' else 0) + min(small.std(), 60) - number / reel_parts.FPS
            if worth > best:
                best, card = worth, _upright(cv2, frame, shot, number)
        number += 1
    video.release()
    if card is None:
        raise reel_parts.PartError('no pictures')
    good, picture = cv2.imencode('.jpg', card, [cv2.IMWRITE_JPEG_QUALITY, 78])
    still = bool(changes) and float(numpy.median(changes)) < STILL and face < .1
    return {
        'face': round(face, 2),
        # A dark stage with people in the light is not too dark.
        'bad': float(numpy.mean(light)) < DARK and float(numpy.median(lit)) < LIT or still,
        'cut': any(0 < shot['at'] < 1 for shot in shots),
        'motion': round(float(numpy.median(motion)), 1) if motion else 0.,
        'picture': base64.b64encode(picture).decode(), 'loud': loudness(str(file), 0, reel_parts.SECONDS)}


def _upright(cv2, frame, shot: dict, number: int):
    """The frame of the reel out of one picture."""
    height, width = frame.shape[:2]
    x = shot['x']
    if shot.get('path'):
        x = shot['path'][min(len(shot['path']) - 1, (number - round(shot['at'] * reel_parts.FPS)) // reel_parts.LOOK_EVERY)]
    wide = min(width, round(height * 9 / 16))
    left = int(max(0, min(width - wide, x * width - wide / 2)))
    return cv2.resize(frame[:, left:left + wide], PICTURE, interpolation=cv2.INTER_AREA)


# ---------------------------------------------------------------------------
# The same place in another file
# ---------------------------------------------------------------------------

def _sound(path: str, second: float, seconds: float, rate: int, timeout: int = 120, strict: bool = False):
    """The samples, mixed to one channel; none if there is no sound."""
    import numpy
    from django.conf import settings

    # Sound that begins later than the picture stays in its place.
    try:
        result = subprocess.run(
            [settings.TOOLS_FFMPEG_PATH, '-v', 'error', '-nostdin', '-ss', f'{second:.3f}', '-i', path, '-t', f'{seconds:.3f}',
             '-vn', '-map', '0:a:0?', '-af', 'aresample=async=1:first_pts=0', '-ac', '1', '-ar', str(rate), '-f', 's16le', '-'],
            capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        if strict:
            raise reel_parts.PartError(_('The video file cannot be read.'))
        return numpy.zeros(0)
    if strict and result.returncode and b'does not contain any stream' not in result.stderr:
        raise reel_parts.PartError(_('The video file cannot be read.'))
    return numpy.frombuffer(result.stdout[:len(result.stdout) // 2 * 2], dtype=numpy.int16).astype(float)


def loudness(path: str, second: float, seconds: float) -> list[int]:
    """How loud it is, ``RATE`` values per second."""
    import numpy

    sound = _sound(path, second, seconds, 8000)
    size = 8000 // RATE
    sound = sound[:len(sound) // size * size].reshape(-1, size)
    return [int(value) for value in 20 * numpy.log10(numpy.sqrt((sound ** 2).mean(1)) + 1)] if len(sound) else []


def moved_by(path: str, part: dict, guesses, reach: float = 2.) -> float | None:
    """By how many seconds a part has moved in a new file, None if it is not there."""
    import numpy

    known = numpy.array(part.get('loud') or [], dtype=float)
    if len(known) < 5 * RATE or known.std() < 2:
        return None
    known = (known - known.mean()) / known.std()
    for guess in guesses:
        start = max(0, part['second'] + guess - reach)
        now = numpy.array(loudness(path, start, len(known) / RATE + 2 * reach), dtype=float)
        best, place = 0., 0
        for offset in range(len(now) - len(known) + 1):
            piece = now[offset:offset + len(known)]
            if piece.std() > 0:
                alike = float((known * (piece - piece.mean()) / piece.std()).mean())
                if alike > best:
                    best, place = alike, offset
        if best >= ALIKE:
            return round(start + place / RATE - part['second'], 2)
    return None


def picture_of(part: dict) -> bytes:
    """The picture of a card as JPEG."""
    return base64.b64decode(part.get('picture') or '')
