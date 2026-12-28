"""Suggestions for reels: parts of a broadcast with hooks, prepared at night.

Which broadcasts: the rule of the notice "Planned own production without a
reel", but premieres only, and plans that are still drafts count as well. A task looks every minute and takes the next steps
of one broadcast; every step is kept, so the next night goes on where this one
stopped. Reels and hooks somebody waits for always come first. By day only what
somebody asked for at once is prepared, with the quick model. Nothing is
rendered or published here, people choose.

The more music a broadcast has, the more of its parts are chosen by sound and
picture instead of by words; their hooks follow title and description.
"""

from ..models import Reel
from ..models import ReelPreparation
from ..models import ToolsConfig
from . import okmq_reel
from . import reel_search
from . import reels
from .reel_parts import PartError
from datetime import timedelta
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _
from itertools import zip_longest
import logging
import time


logger = logging.getLogger('django')

SECTION = 600                         # seconds of video recognised at once
SPEECH_LOST_AFTER = timedelta(hours=1)
PARTS = 5
MOST_MUSIC = 3                        # if something is said as well
SOME_MUSIC = .25                      # share of a broadcast from which on music gets parts of its own
MUCH_MOTION = 10                      # mean change between two looks at the picture, dancing people
MOST_ERRORS = 3
RETRY_AFTER, RETRY_AT_ONCE = timedelta(minutes=30), timedelta(minutes=3)
LOOK_AGAIN = 5                        # seconds, while somebody waits for the speech
WORK_SECONDS = 600                    # then the worker is free for others
LOCK, LOCK_SECONDS = 'tools.reel_suggestions.lock', 1800
COMING, COMING_SECONDS = 'tools.reel_suggestions.coming', 600
KEEP_AFTER = timedelta(days=30)       # after the broadcast
SAME_LENGTH = .5                      # seconds
FEWEST_HOOKS = 3                      # of a part with music, as many as a card shows
PLAIN_TYPES = 'emotion', 'sachlich', 'frage'
CARD_FIELDS = ('second', 'end', 'text', 'face', 'picture', 'loud', 'music')

LISTEN_AGAIN_SECONDS = 180            # wait at most so long for some seconds of speech
MARGIN = 3                            # seconds heard around a part, so that cut sentences are seen
FEWEST_WORDS = 8                      # less is no speech to write hooks about

AGAIN, WAIT = 'again', 'wait'


# ---------------------------------------------------------------------------
# When and what
# ---------------------------------------------------------------------------

def is_on(config=None) -> bool:
    """Whether suggestions are prepared here at all."""
    config = config or ToolsConfig.get_config()
    return bool(config.is_reel_configured() and config.reel_suggestions_enabled)


def is_night(config) -> bool:
    """Whether the renderer may work on suggestions now."""
    now, start, end = timezone.localtime().time(), config.reel_suggestions_from, config.reel_suggestions_until
    return start <= now < end if start <= end else now >= start or now < end


def coming() -> list[tuple]:
    """``(day, number)`` of what should get a reel: the next premiere first, then repeats if wanted."""
    repeats = ToolsConfig.get_config().reel_repeats
    key = f'{COMING}.{int(repeats)}'
    found = cache.get(key)
    if found is None:
        from media_files.utils import numbers_with_reel
        from notifications import checks
        from notifications import config as notices
        from notifications.event_types import REEL_SCOPE_PREMIERES
        from notifications.event_types import REEL_SCOPE_PREMIERES_AND_MEDIATHEK

        days = notices.get_params('media_files.missing_reel').get('horizon_days', 3)
        entries = checks._own_planned_entries(days, require_confirmed=False, drafts=True)[0]
        premieres = {entry['number'] for entry in checks._reel_relevant_entries(entries, REEL_SCOPE_PREMIERES)}
        entries = checks._reel_relevant_entries(
            entries, REEL_SCOPE_PREMIERES_AND_MEDIATHEK if repeats else REEL_SCOPE_PREMIERES)
        ready, first = numbers_with_reel({entry['number'] for entry in entries}), {}
        for entry in entries:
            if entry['number'] not in ready:
                first[entry['number']] = min(first.get(entry['number'], entry['date']), entry['date'])
        found = sorted(((day, number) for number, day in first.items()), key=lambda one: (one[1] not in premieres, one))
        cache.set(key, found, COMING_SECONDS)
    return found


def premieres_without_reel(day) -> list[dict]:
    """Entries of the plan of this day, drafts too, whose reel is neither made nor in work."""
    from media_files.utils import numbers_with_reel
    from notifications import checks
    from notifications.event_types import REEL_SCOPE_PREMIERES

    entries = checks._own_planned_entries((day - timezone.localdate()).days, require_confirmed=False, drafts=True)[0]
    entries = checks._reel_relevant_entries([entry for entry in entries if entry['date'] == day], REEL_SCOPE_PREMIERES)
    numbers = {entry['number'] for entry in entries}
    served = set(numbers_with_reel(numbers)) | set(Reel.objects.filter(
        license__number__in=numbers, render_state=Reel.RENDERING).values_list('license__number', flat=True))
    first = {}
    for entry in entries:
        if entry['number'] not in served:
            first.setdefault(entry['number'], entry)
    return list(first.values())


def _next(night: bool = True) -> ReelPreparation | None:
    """The broadcast to work on: wanted at once, begun, asked for, then the next one coming."""
    from licenses.models import License

    now = timezone.now()
    known = ReelPreparation.objects.select_related('license').order_by(
        '-at_once', F('day').asc(nulls_last=True), 'pk')
    ready = known.filter(Q(retry_at=None) | Q(retry_at__lte=now))
    working, waiting = ready.filter(status=ReelPreparation.WORKING), ready.filter(status=ReelPreparation.WAITING)
    found = working.filter(at_once=True).first() or waiting.filter(at_once=True).first()
    if not found and night:
        found = working.first() or waiting.first()
    if not found:
        if not night:
            return None
        numbers = coming()
        taken = set(ReelPreparation.objects.filter(
            license__number__in=[number for _day, number in numbers]).values_list('license__number', flat=True))
        for day, number in numbers:
            license = None if number in taken else License.objects.filter(number=number).first()
            if license:
                found = ReelPreparation.objects.create(license=license, day=day)
                break
        else:
            return None
    if found.status == ReelPreparation.WAITING:
        found.status, found.started_at = ReelPreparation.WORKING, now
        found.save(update_fields=['status', 'started_at'])
    return found


def ask_for(license, at_once: bool = False, made: str = '') -> None:
    """Prepare this broadcast (again) in the next night or at once, whenever it is on air.

    ``made`` is when the suggestions the page shows were finished. If there are
    others by now they stay, the page gets them instead.
    """
    from licenses.models import License

    if not reels.full_videos(license):
        raise reels.ReelError(_('There is no video for this broadcast yet.'))
    with transaction.atomic():
        License.objects.select_for_update().get(pk=license.pk)       # two people may click at the same time
        old = ReelPreparation.objects.filter(license=license).defer('words', 'sound', 'candidates', 'parts').first()
        running = old and old.status in (ReelPreparation.WAITING, ReelPreparation.WORKING)
        if old and not running and _made(old) != made:
            return
        if running:
            if at_once:       # what the night has done already is kept
                ReelPreparation.objects.filter(pk=old.pk).update(at_once=True, retry_at=None)
            elif old.status == ReelPreparation.WORKING:
                raise reels.ReelError(_('The suggestions are being prepared right now.'))
        else:
            if old:
                old.delete()
            ReelPreparation.objects.create(
                license=license, at_once=at_once,
                day=reels.coming_broadcast(reels.broadcasts([license])[license.pk])[0])
    if at_once:
        _start()


def _made(one: ReelPreparation) -> str:
    return one.finished_at.isoformat() if one.finished_at else ''


def _start() -> None:
    """Begin now instead of at the next full minute."""
    from ..tasks import prepare_reel_suggestions

    try:
        prepare_reel_suggestions.delay()
    except Exception:         # the task of the next minute does it
        logger.exception('Could not start the suggestions at once')


def _wanted_at_once():
    return ReelPreparation.objects.filter(
        at_once=True, status__in=(ReelPreparation.WAITING, ReelPreparation.WORKING))


# ---------------------------------------------------------------------------
# The work
# ---------------------------------------------------------------------------

def work() -> str:
    """Called every minute by the task; says why it stopped."""
    config = ToolsConfig.get_config()
    if not is_on(config):
        return 'off'
    if not is_night(config) and not _wanted_at_once().exists():
        return 'day'
    if not cache.add(LOCK, 1, LOCK_SECONDS):
        return 'busy'
    try:
        stop = time.monotonic() + WORK_SECONDS
        while time.monotonic() < stop and (is_night(config) or _wanted_at_once().exists()):
            waiting = Reel.objects.filter(Q(render_state=Reel.RENDERING) | Q(hooks_token__gt=''))
            for reel in waiting:
                reels.forget_lost(reel)
            if waiting.all().exists():
                return 'people'
            try:
                if okmq_reel.is_busy():
                    return 'people'
            except okmq_reel.OkmqError as error:
                # Switched off or restarting: nobody's fault, it goes on later.
                logger.info('No suggestions now: %s', error)
                return 'away'
            preparation = _next(is_night(config))
            if preparation is None:
                return 'nothing'
            if _try(preparation) == WAIT:
                if not preparation.at_once:
                    return WAIT
                time.sleep(LOOK_AGAIN)
        return 'later'
    finally:
        cache.delete(LOCK)


def _try(preparation: ReelPreparation) -> str:
    """One step; an error is noted and other broadcasts go on."""
    try:
        result = _step(preparation)
    except Exception as error:
        known = isinstance(error, (okmq_reel.OkmqError, PartError, reels.ReelError, OSError))
        logger.warning('Suggestions for %s: %s', preparation.license.number, error, exc_info=not known)
        _failed(preparation, str(error))
        return AGAIN
    if preparation.errors and result == AGAIN:
        ReelPreparation.objects.filter(pk=preparation.pk).update(errors=0, error='', retry_at=None)
    return result


def _failed(preparation: ReelPreparation, error: str) -> None:
    preparation.errors += 1
    preparation.refresh_from_db(fields=['at_once'])      # may have become urgent meanwhile
    preparation.error, preparation.speech_job = error[-1000:], ''
    preparation.retry_at = timezone.now() + (RETRY_AT_ONCE if preparation.at_once else RETRY_AFTER)
    if preparation.errors >= MOST_ERRORS:
        preparation.status, preparation.finished_at = ReelPreparation.FAILED, timezone.now()
    preparation.save(update_fields=['errors', 'error', 'speech_job', 'retry_at', 'status', 'finished_at'])
    if preparation.status == ReelPreparation.FAILED:
        _tell(preparation)


def _tell(preparation: ReelPreparation) -> None:
    from django.apps import apps

    if not apps.is_installed('notifications'):
        return
    from notifications.links import reel_studio_url
    from notifications.services import emit

    try:
        emit('tools.reel_suggestions_failed', obj=preparation, payload={
            'number': preparation.license.number, 'title': preparation.license.title, 'error': preparation.error[:200],
            'url': reel_studio_url(preparation.license.number)})
    except Exception:
        logger.exception('Could not tell about the suggestions for %s', preparation.license.number)


def _step(one: ReelPreparation) -> str:
    """Do what is missing next."""
    if not one.heard:
        return _listen(one)
    if one.candidates is None and len(one.sound) < int(one.length):
        path, start = _file(one).full_path, len(one.sound)
        seconds = min(SECTION, int(one.length) - start)
        # A sound that cannot be read must not cost the parts with words.
        sound = reel_search.sound_of(path, start, seconds, strict=one.errors < MOST_ERRORS - 1)[:seconds]
        # Without a sound track, or where it ends early, the rest is silent.
        one.sound = [*one.sound, *sound, *([[0, 0]] * (seconds - len(sound)))]
        one.save(update_fields=['sound'])
        return AGAIN
    if one.candidates is None:
        one.candidates = _candidates(one)
        if not one.candidates:
            return _finish(one, ReelPreparation.EMPTY)
        one.save(update_fields=['candidates'])
        return AGAIN
    if one.parts is None:
        unseen = next((part for part in one.candidates if 'face' not in part), None)
        if unseen:
            if unseen.get('music'):
                place = reel_search.begin(_file(one).full_path, unseen['second'])
                unseen.update(second=place, end=place + reel_search.WHOLE)
            unseen.update(reel_search.seen(_file(one).full_path, unseen['second']))
            one.save(update_fields=['candidates'])
        else:
            one.parts = _choose(one)
            one.save(update_fields=['parts'])
        return AGAIN
    unsure = next((part for part in one.parts if 'doubt' not in part and not part.get('music')), None)
    if unsure:
        texts = reels.license_texts(one.license, [])
        unsure['again'] = _listen_again(one, unsure)
        unsure['doubt'] = reel_search.doubtful(
            unsure['text'], unsure['again'], f"{texts['title']} {texts['description']}")
        one.save(update_fields=['parts'])
        return AGAIN
    for turn, part in enumerate(one.parts):
        if 'hooks' not in part:
            part['hooks'] = _hooks(one, part, turn) if not part.get('music') else _hooks_about(one)
            one.save(update_fields=['parts'])
            return AGAIN
    return _finish(one, ReelPreparation.DONE)


def _candidates(one: ReelPreparation) -> list[dict]:
    """Parts with something said, and parts with music if there is enough of it."""
    share, plays = reel_search.music(one.sound, one.words, one.length)
    spoken = [{**part, 'music': False} for part in reel_search.candidates(one.words, one.length)
              if not reel_search.is_sung(part, one.sound, one.words)]
    return [*spoken, *(plays if share >= SOME_MUSIC or not spoken else [])]


def _finish(one: ReelPreparation, status: str) -> str:
    one.status, one.finished_at, one.error, one.retry_at = status, timezone.now(), '', None
    one.candidates, one.sound = None, []
    one.save(update_fields=['status', 'finished_at', 'candidates', 'sound', 'error', 'retry_at'])
    return AGAIN


def _file(one: ReelPreparation):
    """The video of the broadcast the work was begun with, or the one instead of it."""
    videos = reels.full_videos(one.license)
    if not videos:
        raise reels.ReelError(_('There is no video for this broadcast yet.'))
    video = next((video for video in videos if video.pk == one.video), videos[0])
    length = reels.seconds_of(video)
    if one.length and abs(length - one.length) > SAME_LENGTH:
        # Replaced in the middle of the work: the seconds do not fit any more.
        ReelPreparation.objects.filter(pk=one.pk).update(
            words=[], until=0, heard=False, sound=[], candidates=None, parts=None, video=video.pk, length=length)
        raise reels.ReelError(_('The video has been replaced, it is listened to again.'))
    if one.video != video.pk or not one.length:
        one.video, one.length = video.pk, length
        one.save(update_fields=['video', 'length'])
    return video


def _listen(one: ReelPreparation) -> str:
    """The next section of what is said."""
    if one.speech_job:
        try:
            answer = okmq_reel.get_speech(one.speech_job)
        except okmq_reel.OkmqUnknown:   # the renderer was restarted
            answer = {'status': 'unknown'}
        if answer['status'] in ('queued', 'working'):
            if one.speech_since and timezone.now() - one.speech_since > SPEECH_LOST_AFTER:
                raise okmq_reel.OkmqTimeout(_('The speech recognition does not finish.'))
            return WAIT
        one.speech_job = ''
        if answer['status'] == 'unknown':
            # Once is a restart; a renderer that never knows its jobs must not hold up the others.
            one.errors += 1
            one.save(update_fields=['speech_job', 'errors'])
            if one.errors >= MOST_ERRORS:
                raise okmq_reel.OkmqTimeout(_('The speech recognition does not finish.'))
            return _listen(one)
        if answer['status'] == 'error':
            raise okmq_reel.OkmqJobError(answer.get('error') or 'speech recognition failed')
        if answer['status'] == 'done':
            one.words = [*one.words, *(answer.get('words') or [])]
            one.heard = bool(answer.get('last')) or answer['until'] <= one.until
            one.until = answer['until']
        one.save(update_fields=['speech_job', 'words', 'heard', 'until'])
        return AGAIN
    video = _file(one)
    if one.length and one.until >= one.length - 1:
        one.heard = True
        one.save(update_fields=['heard'])
        return AGAIN
    one.speech_job = okmq_reel.start_speech(
        okmq_reel.share_relative_path(video.file_path, video.storage_location), one.until, SECTION)
    one.speech_since = timezone.now()
    one.save(update_fields=['speech_job', 'speech_since'])
    return WAIT


def _listen_again(one: ReelPreparation, part: dict) -> str:
    """What is understood in a chosen part the second time, '' if that does not work."""
    video = _file(one)
    try:
        words = _hear(okmq_reel.share_relative_path(video.file_path, video.storage_location),
                      part['second'], part['end'] - part['second'] + .3)
        return ''.join(word[2] for word in words).strip()
    except okmq_reel.OkmqError as error:
        logger.info('Part of %s not listened to again: %s', one.license.number, error)
    return ''                 # the part is usable all the same


def _hear(path: str, start: float, length: float) -> list:
    """The words of some seconds, before all other speech recognition."""
    job = okmq_reel.start_speech(path, start, length, urgent=True)
    stop = time.monotonic() + LISTEN_AGAIN_SECONDS
    while time.monotonic() < stop:
        answer = okmq_reel.get_speech(job)
        if answer['status'] == 'done':
            return answer.get('words') or []
        if answer['status'] == 'error':
            raise okmq_reel.OkmqJobError(answer.get('error') or 'speech recognition failed')
        time.sleep(2)
    raise okmq_reel.OkmqTimeout(_('The speech recognition does not finish.'))


def _choose(one: ReelPreparation) -> list[dict]:
    """The best parts, the best one first."""
    # Dark pictures and titles only if there is nothing else.
    found = [part for part in one.candidates if not part['bad']] or one.candidates
    plays, spoken = ([part for part in found if bool(part.get('music')) == music] for music in (True, False))
    share = reel_search.music(one.sound, one.words, one.length)[0]
    # Both kinds if there are both: words are easier to write hooks about.
    count = max(PARTS - len(spoken), min(MOST_MUSIC, max(1, round(PARTS * share))))
    sounding = _best_music(plays, count)
    said = _choose_spoken(one, spoken, PARTS - len(sounding)) if spoken else []
    return [{key: part.get(key) for key in CARD_FIELDS}
            for part in ([*sounding, *said] if share > .5 else [*said, *sounding])]


def _best_music(plays: list[dict], count: int) -> list[dict]:
    """People and movement in the picture count as much as the sound."""
    return sorted(plays, key=lambda part: -(
        part['score'] + 2 * part['face'] + min(part.get('motion', 0), MUCH_MOTION) / MUCH_MOTION - part['cut'] / 2))[:count]


def _choose_spoken(one: ReelPreparation, found: list[dict], count: int) -> list[dict]:
    texts = reels.license_texts(one.license, [])
    try:
        numbers = okmq_reel.choose_parts(
            texts['title'], texts['description'], [part['text'] for part in found], count,
            night=not one.at_once)
        chosen = [found[number] for number in dict.fromkeys(numbers) if 0 <= number < len(found)][:count]
    except okmq_reel.OkmqError as error:
        if one.errors < MOST_ERRORS - 1:
            raise
        logger.warning('Parts of %s chosen without the model: %s', one.license.number, error)
        chosen = []
    # Without the model the own points decide; faces and a calm begin count there.
    chosen = chosen or sorted(found, key=lambda part: -(part['score'] + 4 * part['face'] - 2 * part['cut']))[:count]
    order = sorted(range(len(chosen)), key=lambda place: place - 1.5 * chosen[place]['face'])
    return [chosen[place] for place in order]


def _hooks(one: ReelPreparation, part: dict, turn: int) -> list[dict]:
    texts = reels.license_texts(one.license, [])
    try:
        found = okmq_reel.hooks_for_part(
            texts['title'], texts['description'], part['text'], turn, night=not one.at_once)
    except okmq_reel.OkmqError:
        if one.errors < MOST_ERRORS - 1:
            raise
        return []             # the part is good without hooks as well
    return _usable(found, part.get('doubt') or [], part.get('again') or '', texts)


def _hooks_about(one: ReelPreparation) -> list[dict]:
    """Hooks for a part without words, from title and description.

    They are the same for all these parts, so they are written once; every
    part begins with others.
    """
    before = [part['hooks'] for part in one.parts if part.get('music') and 'hooks' in part]
    if before:
        return [*before[-1][1:], *before[-1][:1]]
    texts = reels.license_texts(one.license, [])
    about = '. '.join(filter(None, (texts['title'], one.license.subtitle, texts['description'])))
    found = [given for given in _hooks(one, {'text': about}, 0) if not given['zeile1'].startswith('„')]
    # Nobody says these sentences, so there are no quotations.
    return found if len(found) >= FEWEST_HOOKS else [*found, *_plain_hooks(one, texts)]


def _plain_hooks(one: ReelPreparation, texts: dict) -> list[dict]:
    """A short description gives the strict hooks too little; these ask for less."""
    try:
        found = [[{**given, 'hook_type': kind} for given in okmq_reel.generate_hooks(
            texts['title'], hook_type=kind, description=texts['description'] or None, n=3)] for kind in PLAIN_TYPES]
    except okmq_reel.OkmqError:
        if one.errors < MOST_ERRORS - 1:
            raise
        return []
    # One of every scenario first.
    return _usable([given for row in zip_longest(*found) for given in row if given], [], '', texts)


def _usable(found: list, doubt: list, again: str, texts: dict) -> list[dict]:
    """The hooks with their scenario, without those that lean on a word heard in two ways."""
    return [
        {**hook, 'type': given['hook_type'] if given.get('hook_type') in okmq_reel.HOOK_TYPES else 'sachlich'}
        for given in found for hook in [reels._hook(given)]
        if hook and not reel_search.leans_on_doubt(
            f"{hook['zeile1']} {hook['zeile2']}", doubt, again, f"{texts['title']} {texts['description']}")]


# ---------------------------------------------------------------------------
# Hooks for a part somebody chose
# ---------------------------------------------------------------------------

def _inside(words: list, second: float) -> str:
    """What is said in the part; a sentence cut at its edge is marked, so it is not quoted."""
    end = second + okmq_reel.REEL_SECONDS
    # A word may begin a little before the part and still be heard.
    places = [place for place, (start, stop, *_rest) in enumerate(words) if start >= second - .1 and stop <= end + .1]
    if len(places) < FEWEST_WORDS:
        return ''
    text = ''.join(words[place][2] for place in places).strip()
    if places[0] and words[places[0] - 1][2].strip()[-1:] not in '.!?':
        text = f'…{text}'
    return text if text[-1] in '.!?' else f'{text}…'


def hooks_for(license, texts: dict, path: str, second: float, video=None) -> list[dict]:
    """Hooks from what is said in the 15 seconds; empty if hardly anything is said."""
    begin = max(0, second - MARGIN)
    okmq_reel.warmup(spoken=True)         # it loads while the part is listened to
    # Listened to anew also where the night knows the words: some seconds alone are
    # understood better, and two hearings show the doubtful words.
    heard = _inside(_hear(path, begin, second - begin + okmq_reel.REEL_SECONDS + MARGIN), second)
    known = ''
    one = ReelPreparation.objects.filter(license=license, doubtful=False).first() if video else None
    if one and one.video == video.pk and abs(reels.seconds_of(video) - one.length) <= SAME_LENGTH \
            and (one.heard or one.until >= second + okmq_reel.REEL_SECONDS + MARGIN):
        known = _inside(one.words, second)
    if not heard:
        return []
    doubt = reel_search.doubtful(heard, known, f"{texts['title']} {texts['description']}") if known else []
    found = okmq_reel.hooks_for_part(texts['title'], texts['description'], heard, night=False)
    hooks = _usable(found, doubt, known or heard, texts)
    if not hooks:
        raise reels.ReelError(_('No hooks were found. Please try again.'))
    # The page tells when another part or another video is chosen later.
    return [{**hook, 'second': second, 'source': video.pk if video else path} for hook in hooks]


# ---------------------------------------------------------------------------
# For the page
# ---------------------------------------------------------------------------

def _current(one: ReelPreparation):
    videos = reels.full_videos(one.license)
    return next((video for video in videos if video.pk == one.video), videos[0] if videos else None)


def _minutes(license) -> int:
    """About how long preparing at once takes: listening at 3.5 times the speed, the sound, then five parts."""
    videos = reels.full_videos(license)
    return round((reels.seconds_of(videos[0]) * (1 / 3.5 + 1 / 50) if videos else 0) / 60 + 6)


def state_of(license) -> dict | None:
    """What the page shows, None if there is nothing to show."""
    one, on = ReelPreparation.objects.filter(license=license).first(), is_on()
    if one is None:
        if not on:
            return None
        waits = any(number == license.number for _day, number in coming())
        return {'status': ReelPreparation.WAITING if waits else '', 'parts': [], 'now': False, 'minutes': _minutes(license)}
    one.license = license
    if not on and one.status != ReelPreparation.DONE:
        return None
    video = _current(one) if one.status == ReelPreparation.DONE else None
    writing = one.status == ReelPreparation.WORKING and one.parts
    return {
        'now': one.at_once, 'minutes': _minutes(license),
        'step': {'done': min(len(one.parts), 1 + sum('hooks' in part for part in one.parts)),
                 'count': len(one.parts)} if writing else None,
        'status': one.status, 'error': one.error if one.status == ReelPreparation.FAILED else '', 'on': on,
        'heard': round(100 * min(1, one.until / one.length)) if one.status == ReelPreparation.WORKING and one.length else 0,
        'video': video.pk if video else None, 'doubtful': one.doubtful,
        'moved': bool(video) and abs(reels.seconds_of(video) - one.length) > SAME_LENGTH,
        'made': _made(one),
        'parts': [{key: part.get(key) for key in ('second', 'end', 'text', 'face', 'hooks', 'doubt', 'music')} for part in one.parts or []]
        if video else []}


def fit(license) -> None:
    """The video was replaced: find the parts in the new file by their sound."""
    one = ReelPreparation.objects.filter(license=license, status=ReelPreparation.DONE).first()
    if one is None:
        return
    one.license = license
    video = _current(one)
    if video is None:
        return
    length = reels.seconds_of(video)
    if abs(length - one.length) <= SAME_LENGTH:
        return
    guesses, moves = [length - one.length, 0], []
    for part in one.parts or []:
        by = reel_search.moved_by(video.full_path, part, guesses)
        if by is not None:
            moves.append(by)
            guesses = [by]
        if len(moves) == 2:
            break
    # Two places must agree, else something was cut out between them.
    sure = bool(moves) and max(moves) - min(moves) < .2 and (len(moves) == 2 or len(one.parts) == 1)
    if sure:
        for part in one.parts:
            part['second'], part['end'] = (round(max(0, part[key] + moves[0]), 2) for key in ('second', 'end'))
        one.words = [[round(start + moves[0], 2), round(end + moves[0], 2), *rest] for start, end, *rest in one.words]
    one.video, one.length, one.doubtful = video.pk, length, one.doubtful or not sure
    one.save(update_fields=['parts', 'words', 'video', 'length', 'doubtful'])


def ready_numbers(numbers) -> set[int]:
    """The broadcasts that have finished suggestions."""
    return set(ReelPreparation.objects.filter(
        license__number__in=numbers, status=ReelPreparation.DONE).values_list('license__number', flat=True))


def ready_ahead() -> list[int]:
    """Coming broadcasts with suggestions, also those of a day that is still a draft."""
    if not is_on():
        return []
    numbers = [number for _day, number in coming()]
    ready = ready_numbers(numbers)
    return [number for number in numbers if number in ready]


def forget_old() -> int:
    """What people said is not kept longer than needed."""
    limit, count = timezone.now() - KEEP_AFTER, 0
    old = list(ReelPreparation.objects.filter(created_at__lt=limit).select_related('license'))
    days = reels.broadcasts([one.license for one in old]) if old else {}
    for one in old:
        day = reels.coming_broadcast(days[one.license.pk])[0]
        if day is None or day < limit.date():
            one.delete()
            count += 1
    return count
