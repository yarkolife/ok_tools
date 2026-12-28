"""The reel of a broadcast: its draft, making it, and the version before.

The number belongs to the license, that is to the broadcast itself. A reel
hangs on the license record; its file only carries the number in its name.
Whatever looks for the video of a broadcast must leave reels out.
"""

from ..models import Reel
from ..models import ReelPost
from ..models import ToolsConfig
from . import okmq_reel
from . import reel_parts
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.apps import apps
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _
from ok_tools.jobs import queued_marks
from pathlib import Path
import logging
import os
import re
import time
import uuid


logger = logging.getLogger('django')

WEEKDAYS = ('Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag')
# Longer than the renderer, its queue and ours need: the worker was restarted.
RENDER_LOST_AFTER = timedelta(minutes=45)
HOOKS_LOST_AFTER = timedelta(minutes=15)
KEEP_PREVIOUS = timedelta(days=30)
# Seconds until a file written by the renderer shows up on the network share.
FILE_WAIT = 20

TEXT_LIMITS = {'title': 300, 'author': 200, 'show': 200, 'description': 5000, 'day': 60, 'time': 20}


class ReelError(Exception):
    """A reason the staff can read."""


# ---------------------------------------------------------------------------
# The broadcast
# ---------------------------------------------------------------------------

def broadcasts(licenses, since: date | None = None) -> dict[int, list]:
    """``{license pk: [(day, "HH:MM"), ...]}`` from the day plans, in order."""
    found = {license.pk: [] for license in licenses}
    if not found or not apps.is_installed('planung'):
        return found
    from planung.models import TagesPlan
    from planung.selectors import plan_items

    by_number = {license.number: license.pk for license in licenses}
    plans = TagesPlan.objects.all()
    if since:
        plans = plans.filter(datum__gte=since)
    if len(by_number) == 1:
        (number, pk), = by_number.items()
        wanted = Q()
        for item in ({'number': number}, {'number': str(number)}, {'license_id': pk}):
            wanted |= Q(json_plan__items__contains=[item])
        plans = plans.filter(wanted)
    for plan in plans.order_by('datum'):
        for item in plan_items(plan):
            if not isinstance(item, dict):
                continue
            pk = item.get('license_id')
            if pk not in found:
                try:
                    pk = by_number.get(int(item.get('number')))
                except (TypeError, ValueError):
                    continue
            if pk in found:
                found[pk].append((plan.datum, str(item.get('start') or '')[:5]))
    return {pk: sorted(times) for pk, times in found.items()}


def coming_broadcast(times) -> tuple:
    """The next broadcast, or the last one if there is none to come."""
    today = timezone.localdate()
    return next((one for one in times if one[0] >= today), times[-1] if times else (None, ''))


def reel_day(written: date | None, made: date | None, days) -> date | None:
    """The broadcast a reel was made for.

    ``written`` is the day in the file name. It counts while the broadcast is
    planned on that day; after a move the first planned day since the reel
    was made does. Later repeats are no reason to announce the reel again.
    """
    days = sorted(set(days))
    if written in days:
        return written
    earliest = min((day for day in (written, made) if day), default=None)
    return next((day for day in days if earliest is None or day >= earliest), written)


def day_of_file(filename: str, license, made: date | None = None) -> date | None:
    """``reel_day`` for one file of a license."""
    from ..reel_posts import reel_date_from_filename

    written = reel_date_from_filename(filename)
    if license is None:
        return written
    return reel_day(written, made, [day for day, _start in broadcasts([license])[license.pk]])


def license_texts(license, times=None) -> dict:
    """What the license and the plan say; the reel may use other words."""
    if times is None:
        times = broadcasts([license])[license.pk]
    day, start = coming_broadcast(times)
    return {
        'title': license.title or '',
        'author': str(license.profile).strip() if license.profile_id else '',
        'show': str(license.category.name or '').strip() if license.category_id else '',
        'description': license.description or '',
        'day': f'{WEEKDAYS[day.weekday()]}, {day:%d.%m.}' if day else '',
        'time': start if day else '',
    }


def full_videos(license) -> list:
    """The videos of the broadcast itself, the best source for a reel first."""
    if not apps.is_installed('media_files'):
        return []
    from media_files.models import VideoFile
    from media_files.utils import is_reel_filename

    videos = [
        video for video in VideoFile.objects.filter(
            number=license.number, is_available=True, is_preview=False).select_related('storage_location')
        if not is_reel_filename(video.filename) and not is_reel_filename(video.file_path)]
    rank = {'playout': 0, 'archive': 1}
    return sorted(videos, key=lambda video: (
        rank.get(okmq_reel.share_prefix_for(video.storage_location), 2), -video.pk))


# ---------------------------------------------------------------------------
# The draft
# ---------------------------------------------------------------------------

def _number(value, low: float, high: float) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return max(low, min(value, high)) if value == value else None


def _frame(value) -> dict | None:
    """Positions of the frame set by hand, for one part of one video."""
    if not isinstance(value, dict) or not isinstance(value.get('shots'), list) or type(value.get('video')) is not int:
        return None
    second, shots = _number(value.get('second'), 0, 86400), []
    for one in value['shots'][:reel_parts.MOST_SHOTS]:
        one = one if isinstance(one, dict) else {}
        at, x = _number(one.get('at'), 0, reel_parts.SECONDS), _number(one.get('x'), 0, 1)
        if at is None or x is None or (at <= shots[-1]['at'] if shots else at):
            return None
        shots.append({'at': round(at, 2), 'x': round(x, 4),
                      'by': one.get('by') if one.get('by') in ('face', 'hand') else 'middle'})
        way = one.get('path')
        if shots[-1]['by'] == 'face' and isinstance(way, list) and 1 < len(way) <= reel_parts.LONGEST_PATH:
            way = [_number(point, 0, 1) for point in way]
            if None not in way:
                shots[-1]['path'] = [round(point, 4) for point in way]
    if second is None or not shots:
        return None
    return {'video': value['video'], 'second': round(second, 2), 'shots': shots}


def _hook(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    lines = {key: str(value.get(key) or '').strip()[:200] for key in ('zeile1', 'zeile2')}
    return lines if any(lines.values()) else None


def clean_settings(data) -> dict:
    """Complete settings from anything the page or an old draft holds."""
    data = data if isinstance(data, dict) else {}
    texts = data.get('texts') if isinstance(data.get('texts'), dict) else {}
    start = data.get('start') if isinstance(data.get('start'), dict) else {}
    second, length = (_number(start.get(key), 0, 86400) for key in ('second', 'length'))
    kind = data.get('hook_type')
    video = data.get('video')
    return {
        # Only what differs from the license; everything else follows it.
        'texts': {key: str(texts[key])[:limit] for key, limit in TEXT_LIMITS.items()
                  if texts.get(key) is not None},
        'location': str(data.get('location') or '')[:200],
        'video': video if type(video) is int else None,
        'path': str(data.get('path') or '').strip()[:1000],
        'start': {'mode': start.get('mode') if start.get('mode') in ('auto', 'manual', 'zero') else 'auto',
                  'second': None if second is None else round(second, 2),
                  # Length of the video the second was chosen in.
                  'length': None if length is None else round(length, 1)},
        # Without it the server places the frame by itself.
        'frame': _frame(data.get('frame')),
        'hook_type': kind if kind in okmq_reel.HOOK_TYPES else 'frage',
        'hook': _hook(data.get('hook')),
        'cta': _hook(data.get('cta')),
        'badge': data.get('badge') is not False,
    }


def attach_existing(license) -> Reel | None:
    """A reel made before OK-Tools kept them gets its record."""
    if not apps.is_installed('media_files'):
        return None
    from media_files.models import VideoFile
    from media_files.utils import is_reel_filename

    for video in VideoFile.objects.filter(
            number=license.number, is_preview=True, is_available=True).order_by('-created_at'):
        # After a change of numbers the file may belong to another broadcast.
        if is_reel_filename(video.filename) and not Reel.objects.filter(filename=video.filename).exists():
            return Reel.objects.get_or_create(license=license, defaults={
                'filename': video.filename, 'rendered_at': video.created_at})[0]
    return None


def reel_of(license) -> Reel:
    """The reel of a broadcast; a new one is not saved yet."""
    reel = Reel.objects.filter(license=license).select_related('edited_by', 'rendered_by').first()
    if reel is None:
        reel = attach_existing(license) or Reel(license=license)
    reel.license = license
    if reel.pk:
        forget_lost(reel)
    return reel


def forget_lost(reel: Reel) -> None:
    """Work that went down with a restarted server must not run for ever."""
    now = timezone.now()
    lost = Reel.objects.filter(pk=reel.pk)
    if lost.filter(render_state=Reel.RENDERING, job_started_at__lt=now - RENDER_LOST_AFTER).update(
            render_state=Reel.FAILED, render_error=_('The server did not answer any more. Please try again.')):
        reel.refresh_from_db(fields=['render_state', 'render_error'])
    if lost.filter(hooks_token__gt='', hooks_started_at__lt=now - HOOKS_LOST_AFTER).update(
            hooks_token='', hooks_error=_('The server did not answer any more. Please try again.')):
        reel.refresh_from_db(fields=['hooks_token', 'hooks_error'])


def texts_of(reel: Reel, times=None) -> dict:
    """The texts the reel shows."""
    return {**license_texts(reel.license, times), **clean_settings(reel.settings)['texts']}


# ---------------------------------------------------------------------------
# Hooks and rendering
# ---------------------------------------------------------------------------

def start_hooks(reel: Reel) -> None:
    """Ask for new hooks; they are written into the draft when they are there."""
    from ..tasks import reel_hooks_task

    if not texts_of(reel)['title']:
        raise ReelError(_('Title required'))
    token = uuid.uuid4().hex
    if not Reel.objects.filter(pk=reel.pk, hooks_token='').update(
            hooks_token=token, hooks_started_at=timezone.now(), hooks_error=''):
        raise ReelError(_('Hooks for this reel are already being generated.'))
    try:
        reel_hooks_task.delay(reel.pk, token)
    except Exception:
        Reel.objects.filter(pk=reel.pk, hooks_token=token).update(hooks_token='')
        raise


def make_hooks(reel_id: int, token: str) -> int:
    """Called by the task."""
    reel = Reel.objects.select_related('license__profile', 'license__category').filter(
        pk=reel_id, hooks_token=token).first()
    if reel is None:
        return 0
    settings, texts = clean_settings(reel.settings), texts_of(reel)
    mine = Reel.objects.filter(pk=reel_id, hooks_token=token)
    try:
        spoken = _spoken_hooks(reel, settings, texts)
        found = [] if spoken else okmq_reel.generate_hooks(
            texts['title'], hook_type=settings['hook_type'], description=texts['description'] or None,
            location=settings['location'] or None, n=5)
    except Exception as error:
        mine.update(hooks_token='', hooks_error=str(error)[:1000])
        raise
    hooks = spoken or [hook for hook in map(_hook, found or []) if hook]
    # Hooks from what is said carry their scenario themselves.
    mine.update(hooks_token='', hooks=hooks, hooks_type='' if spoken else settings['hook_type'],
                hooks_error='' if hooks else _('No hooks were found. Please try again.'))
    return len(hooks)


def _spoken_hooks(reel: Reel, settings: dict, texts: dict) -> list[dict]:
    """Hooks from what is said in the chosen part; empty if that is not possible."""
    from . import reel_suggestions

    if not reel_suggestions.is_on():
        return []
    try:
        video, path, start = _place(reel, settings)
    except ReelError:         # no video or no start yet
        return []
    try:
        return [] if start is None else reel_suggestions.hooks_for(reel.license, texts, path, round(start, 2), video)
    except okmq_reel.OkmqError as error:
        # Title and description are left; a renderer that is off fails there as well.
        logger.info('No hooks from what is said in %s: %s', reel.license.number, error)
        return []


def can_cut(config=None) -> bool:
    """Whether OK-Tools can hand the part to the renderer itself.

    It is put into the folder of the reels for a moment. Without write access
    the renderer cuts the middle out of the picture, as it always did.
    """
    folder = (config or ToolsConfig.get_config()).get_reel_output_dir()
    return bool(folder and os.access(folder, os.W_OK))


def seconds_of(video) -> float:
    """Length of a video file, 0 if it is not known."""
    return video.duration.total_seconds() if video.duration else 0.0


def _place(reel: Reel, settings: dict) -> tuple:
    """The video or None, the path for the renderer, and the start if it is known."""
    video, path, length = None, settings['path'], 0.0
    if not path:
        videos = full_videos(reel.license)
        if not videos:
            raise ReelError(_('There is no video for this broadcast yet.'))
        video = next((one for one in videos if one.pk == settings['video']), videos[0])
        path, length = okmq_reel.share_relative_path(video.file_path, video.storage_location), seconds_of(video)
    seconds = length or (reel.license.duration.total_seconds() if reel.license.duration else 0.0)
    mode, second = settings['start']['mode'], settings['start']['second']
    if mode == 'manual':
        if second is None:
            raise ReelError(_('Please enter the start second.'))
        if length and second >= length:
            raise ReelError(_('The start lies behind the end of the video.'))
    start = {'zero': 0.0, 'manual': second, 'auto': okmq_reel.auto_start_seconds(seconds) if seconds else None}[mode]
    return video, path, start


def _payload(reel: Reel, config) -> tuple[dict, dict | None]:
    """What the renderer gets, and what has to be cut out of the video before."""
    settings, texts = clean_settings(reel.settings), texts_of(reel)
    hook = settings['hook']
    if not hook:
        raise ReelError(_('Please choose a hook first.'))
    if hook not in map(_hook, reel.hooks) and not (hook['zeile1'] and hook['zeile2']):
        raise ReelError(_('Please fill in both lines of the hook.'))
    video, path, start = _place(reel, settings)
    cut = None
    if video and start is not None and can_cut(config) and os.path.isfile(video.full_path):
        start = round(start, 2)
        cut = {'path': video.full_path, 'second': start, 'shots': None}
        frame = settings['frame']
        if frame and frame['video'] == video.pk and abs(frame['second'] - start) < .02:
            # Set by hand for exactly this part, counted from its first frame.
            cut.update(second=frame['second'], shots=frame['shots'])
    return {
        'video': path, 'hook': hook, 'hook_type': settings['hook_type'],
        'autor': texts['author'] or None, 'titel': texts['title'] or None, 'sendung': texts['show'] or None,
        'start_from_seconds': start, 'cta': settings['cta'],
        'mediathek': ({'zeile1': config.reel_default_mediathek_zeile1, 'zeile2': config.reel_default_mediathek_zeile2}
                      if settings['badge'] else None),
        'sendetermin': ({'tag': texts['day'], 'uhrzeit': texts['time']} if texts['day'] and texts['time'] else None),
    }, cut


def _file_name(reel: Reel, config) -> str:
    """The name stays for ever once there is a file; mails and posts know it."""
    if reel.filename:
        return reel.filename
    day = coming_broadcast(broadcasts([reel.license])[reel.license.pk])[0] or timezone.localdate()
    number = reel.license.number
    try:
        name = config.reel_output_name_pattern.format(number=number, date=day)
    except Exception:
        name = f'{number}_Reel_{day:%y%m%d}'
    name = Path(name.replace('\\', '/')).name
    stem = name[:-4] if name.lower().endswith('.mp4') else name
    if Reel.objects.filter(filename=f'{stem}.mp4').exclude(pk=reel.pk).exists():
        # The other broadcast had this number before; its reel must stay.
        stem = f'{stem}_{reel.pk}'
    return f'{stem}.mp4'


def post_of(reel: Reel) -> ReelPost | None:
    """The post of the finished reel."""
    return ReelPost.objects.filter(filename=reel.filename).first() if reel.filename else None


def _refuse_while_publishing(reel: Reel) -> None:
    post = post_of(reel)
    if post and ReelPost.STATUS_PUBLISHING in (post.status, post.facebook_status):
        raise ReelError(_('The reel is being published right now. Please try again in a few minutes.'))


def start_render(reel: Reel, user) -> None:
    """Queue the reel with the settings as they are now."""
    from ..tasks import render_reel_task

    config = ToolsConfig.get_config()
    _refuse_while_publishing(reel)
    (payload, cut), name = _payload(reel, config), _file_name(reel, config)
    token = uuid.uuid4().hex
    folder = config.get_reel_output_dir()
    # A finished reel stays in its place until the new one is complete. The
    # name for the time being has no number: nothing takes the file for a reel.
    safe = bool(folder and config.resolve_reel_output_file(name) and os.access(folder, os.W_OK))
    payload['output_name'] = f'neu_{reel.pk}_{token[:8]}.mp4' if safe else name
    job = {'payload': payload, 'name': name, 'settings': clean_settings(reel.settings), 'cut': cut}
    if not Reel.objects.filter(pk=reel.pk).exclude(render_state=Reel.RENDERING).update(
            render_state=Reel.RENDERING, render_token=token, render_started_at=timezone.now(),
            render_error='', render_job=job, render_by=user, **queued_marks()):
        raise ReelError(_('This reel is already being made.'))
    try:
        Reel.job_sent(reel.pk, render_reel_task.delay(reel.pk, token))
    except Exception:
        Reel.objects.filter(pk=reel.pk, render_token=token).update(
            render_state=Reel.FAILED, render_error=_('The reel could not be started. Please try again.'))
        raise


def render(reel_id: int, token: str) -> dict:
    """Called by the task: make the reel and put it in its place."""
    mine = Reel.objects.filter(pk=reel_id, render_token=token, render_state=Reel.RENDERING)
    reel = mine.first()
    if reel is None or not Reel.job_claim(reel_id):
        return {'status': 'gone'}
    job, part = reel.render_job, f'neu_{reel_id}_{token[:8]}_teil.mp4'
    try:
        payload = {**job['payload'], **_cut(job['cut'], part)} if job.get('cut') else job['payload']
        result = okmq_reel.render_reel_blocking(**payload)
        reel = _finish(reel_id, token, result)
    except Exception as error:
        if mine.update(render_state=Reel.FAILED, render_error=str(error)[-1000:]):
            _tell_maker(reel, token, failed=True)
        if job['payload']['output_name'] != job['name']:
            _remove(job['payload']['output_name'])
        raise
    finally:
        _remove(part)
        Reel.job_done(reel_id)
    if reel is None:
        return {'status': 'gone'}
    _tell_others(reel)
    _tell_maker(reel, token)
    return {'status': 'done', 'file': reel.filename}


def _tell_maker(reel: Reel, token: str, failed: bool = False) -> None:
    """On the phone, if they want to know when it is ready."""
    if apps.is_installed('beitraege'):
        from beitraege.notify import phones_about_reels

        phones_about_reels('done', reel, token, failed)


def _cut(cut: dict, name: str) -> dict:
    """Cut the part out of the video, with the frame of every shot.

    The renderer always shows the middle of the picture and starts a copied
    part at the key frame before. A file that fits exactly avoids both.
    """
    config = ToolsConfig.get_config()
    folder, location = config.get_reel_output_dir(), config.get_reel_output_location()
    if not folder:
        raise ReelError(_('The folder of the reels cannot be reached.'))
    shots = cut['shots'] or reel_parts.part_of(cut['path'], cut['second'])[1]['shots']
    reel_parts.cut(cut['path'], cut['second'], shots, folder / name)
    inside = (config.reel_output_subdir or '').strip('/\\')
    return {'video': okmq_reel.share_relative_path(f'{inside}/{name}' if inside else name, location),
            'start_from_seconds': 0.0}


def _remove(name: str) -> None:
    path = ToolsConfig.get_config().resolve_reel_output_file(name) if name else None
    try:
        if path:
            path.unlink()
    except OSError as error:
        logger.warning('Could not delete %s: %s', path, error)


def _wait_for(config, name: str) -> Path:
    stop = time.monotonic() + FILE_WAIT
    while True:
        path = config.resolve_reel_output_file(name)
        if path:
            return path
        if time.monotonic() > stop:
            raise ReelError(_('The finished file was not found in the folder of the reels.'))
        time.sleep(1)


def _finish(reel_id: int, token: str, result: dict) -> Reel | None:
    config = ToolsConfig.get_config()
    job = Reel.objects.values_list('render_job', flat=True).get(pk=reel_id)
    name, made = job['name'], job['payload']['output_name']
    if made == name:
        name = Path(str(result.get('file') or name)).name
        new = None
    else:
        new = _wait_for(config, made)
    with transaction.atomic():
        reel = Reel.objects.select_for_update().get(pk=reel_id)
        if reel.render_token != token or reel.render_state != Reel.RENDERING:
            if new:
                _remove(made)
            return None
        old_previous = reel.previous.get('filename', '')
        previous = {}
        if new:
            final = new.with_name(name)
            if final.is_file():
                previous = {
                    'filename': f'vorher_{reel.pk}_{token[:8]}.mp4', 'settings': reel.rendered_settings,
                    'at': reel.rendered_at.isoformat() if reel.rendered_at else '',
                    'by': reel.rendered_by_id, 'cover_ms': reel.cover_ms}
                aside = new.with_name(previous['filename'])
                os.replace(final, aside)
                try:
                    os.replace(new, final)
                except OSError:
                    os.replace(aside, final)
                    raise
            else:
                os.replace(new, final)
        old_hook = (reel.rendered_settings or {}).get('hook')
        reel.filename, reel.rendered_settings = name, job['settings']
        reel.rendered_at, reel.rendered_by = timezone.now(), reel.render_by
        reel.cover_ms = result.get('cover_ms') if type(result.get('cover_ms')) is int else 0
        reel.previous = previous
        reel.previous_until = timezone.now() + KEEP_PREVIOUS if previous else None
        reel.render_state, reel.render_error, reel.render_token, reel.render_job = '', '', '', {}
        reel.save()
    if old_previous:
        _remove(old_previous)
    reel.old_hook = old_hook
    return reel


def _tell_others(reel: Reel) -> None:
    """The list of video files and the post; the reel is fine without them."""
    from ..reel_posts import renew_post
    from ..tasks import _record_rendered_reel_video

    try:
        _record_rendered_reel_video(reel.filename)
        renew_post(reel, getattr(reel, 'old_hook', None))
    except Exception:
        logger.exception('Could not pass on the finished reel %s', reel.filename)


def restore_previous(reel: Reel, user) -> Reel:
    """Swap the reel with the version before it; doing it again swaps back."""
    config = ToolsConfig.get_config()
    _refuse_while_publishing(reel)
    with transaction.atomic():
        reel = Reel.objects.select_for_update().get(pk=reel.pk)
        if reel.render_state == Reel.RENDERING:
            raise ReelError(_('This reel is already being made.'))
        before = reel.previous
        old = config.resolve_reel_output_file(before.get('filename', ''))
        now = config.resolve_reel_output_file(reel.filename)
        if not old or not now:
            raise ReelError(_('The previous version does not exist any more.'))
        aside = now.with_name(f'neu_{reel.pk}_{uuid.uuid4().hex[:8]}.mp4')
        os.replace(now, aside)
        try:
            os.replace(old, now)
        except OSError:
            os.replace(aside, now)
            raise
        os.replace(aside, old)
        old_hook = (reel.rendered_settings or {}).get('hook')
        reel.previous = {
            'filename': old.name, 'settings': reel.rendered_settings,
            'at': reel.rendered_at.isoformat() if reel.rendered_at else '',
            'by': reel.rendered_by_id, 'cover_ms': reel.cover_ms}
        reel.previous_until = timezone.now() + KEEP_PREVIOUS
        reel.rendered_settings = before.get('settings')
        reel.rendered_at = datetime.fromisoformat(before['at']) if before.get('at') else None
        reel.rendered_by_id = _known_user(before.get('by'))
        reel.cover_ms = before.get('cover_ms') or 0
        if reel.rendered_settings:
            reel.settings = reel.rendered_settings
        reel.revision += 1
        reel.edited_by, reel.edited_at = user, timezone.now()
        reel.save()
    reel.old_hook = old_hook
    _tell_others(reel)
    return reel


def _known_user(pk):
    from django.contrib.auth import get_user_model

    return pk if pk and get_user_model().objects.filter(pk=pk).exists() else None


def discard_draft(reel: Reel) -> None:
    """Back to the settings of the finished reel; without one the draft goes."""
    if reel.render_state == Reel.RENDERING:
        raise ReelError(_('This reel is already being made.'))
    if not reel.filename:
        reel.delete()
        return
    Reel.objects.filter(pk=reel.pk).update(
        settings=reel.rendered_settings or {}, revision=reel.revision + 1, render_state='', render_error='')


def clean_up() -> int:
    """Delete previous versions whose time is over."""
    count = 0
    for reel in Reel.objects.filter(previous_until__lt=timezone.now()):
        # The time is checked again: the version may just have been restored.
        if Reel.objects.filter(pk=reel.pk, previous_until=reel.previous_until).update(
                previous={}, previous_until=None):
            _remove(reel.previous.get('filename', ''))
            count += 1
    # Files of attempts that went down with the server.
    folder = ToolsConfig.get_config().get_reel_output_dir()
    for path in folder.glob('neu_*.mp4') if folder else ():
        try:
            if time.time() - path.stat().st_mtime > 86400:
                path.unlink()
        except OSError as error:
            logger.warning('Could not delete %s: %s', path, error)
    return count


# ---------------------------------------------------------------------------
# The start page
# ---------------------------------------------------------------------------

def missing_numbers(repeats: bool | None = None) -> list[int]:
    """Coming broadcasts without a reel, by the rules of the notification.

    ``repeats`` replaces its own setting for repeats with a Mediathek link.
    """
    try:
        from notifications import config
        from notifications import registry
        from notifications.event_types import REEL_SCOPE_PARAM
        from notifications.event_types import REEL_SCOPE_PREMIERES
        from notifications.event_types import REEL_SCOPE_PREMIERES_AND_MEDIATHEK

        code = 'media_files.missing_reel'
        params = config.get_params(code)
        if repeats is not None:
            params = {**params, REEL_SCOPE_PARAM.name:
                      REEL_SCOPE_PREMIERES_AND_MEDIATHEK if repeats else REEL_SCOPE_PREMIERES}
        found = registry.get_check(code)(params)
    except Exception:
        logger.exception('Could not look for broadcasts without a reel')
        return []
    return list(dict.fromkeys(one.payload['number'] for one in found))


def matching_licenses(text: str):
    """Broadcasts by number or title."""
    from licenses.models import License

    text = text.strip()
    if re.fullmatch(r'\d+', text):
        return License.objects.filter(number=int(text)) if len(text) < 10 else License.objects.none()
    return License.objects.filter(Q(title__icontains=text) | Q(subtitle__icontains=text)).order_by('-number')
