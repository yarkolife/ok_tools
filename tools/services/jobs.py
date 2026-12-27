"""All background jobs of the staff in one list, and what can be done with them.

There is no table of its own: every row comes from the record that is made
(file operation, slideshow, sound job, reel) and its marks, see ``ok_tools.jobs``.
"""

from ..models import AudioNormalizeJob
from ..models import Reel
from ..models import ReelPreparation
from ..models import SlideshowProject
from ..models import staff_name
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timedelta
from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import NoReverseMatch
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from licenses.models import License
from ok_tools.jobs import CANCELLED
from ok_tools.jobs import INTERRUPTED
from ok_tools.jobs import queued_marks
from pathlib import Path
import logging


logger = logging.getLogger('django')

DONE_DAYS = 7
PER_PAGE = 30
MOST_OPEN = 100
PEOPLE = ('started_by__profile', 'created_by__profile', 'job_seen_by__profile')

# Groups of the filter.
GROUPS = {
    'video': gettext_lazy('Video'), 'slideshow': gettext_lazy('Slideshow'), 'sound': gettext_lazy('Sound'),
    'reel': gettext_lazy('Reel'), 'copy': gettext_lazy('Copy and move')}
KINDS = {
    'titles': gettext_lazy('Video titles'), 'convert': gettext_lazy('Conversion'),
    'hevc': gettext_lazy('HEVC to H.264'), 'slideshow': gettext_lazy('Slideshow'),
    'sound': gettext_lazy('Loudness'), 'reel': gettext_lazy('Reel'),
    'suggestions': gettext_lazy('Suggestions for a reel'),
    'copy': gettext_lazy('Copy'), 'move': gettext_lazy('Move')}
RUNNING, WAITING, FAILED, DONE = 'running', 'waiting', 'failed', 'done'
STATES = {
    RUNNING: gettext_lazy('running'), WAITING: gettext_lazy('waiting'), DONE: gettext_lazy('finished'),
    FAILED: gettext_lazy('failed'), INTERRUPTED: gettext_lazy('interrupted'), CANCELLED: gettext_lazy('cancelled')}


class JobError(Exception):
    """The action is not possible; the text is for the user."""


@dataclass
class Job:
    """One row of the page."""

    key: str
    kind: str
    state: str
    name: str = ''
    number: int | None = None
    title: str = ''
    license_url: str = ''
    where: str = ''
    by: str = ''
    queued: datetime | None = None
    started: datetime | None = None
    finished: datetime | None = None
    percent: int = 0
    url: str = ''
    error: str = ''
    technical: str = ''
    can_repeat: bool = False
    why_not: str = ''
    plan_url: str = ''
    can_cancel: bool = False
    needs_attention: bool = False
    seen_by: str = ''
    group: str = field(init=False)

    def __post_init__(self):
        """The group of the filter follows from the kind."""
        self.group = {'titles': 'video', 'convert': 'video', 'hevc': 'video', 'move': 'copy',
                      'suggestions': 'reel'}.get(
            self.kind, self.kind)

    @property
    def kind_name(self) -> str:
        """The kind as shown."""
        return KINDS[self.kind]

    @property
    def state_name(self) -> str:
        """The state as shown."""
        return STATES[self.state]

    @property
    def since(self) -> datetime | None:
        """The time the row is sorted by."""
        return self.finished or self.started or self.queued

    @property
    def took(self) -> str:
        """How long it runs, waits or took."""
        start = self.queued if self.state == WAITING else self.started
        if self.state == RUNNING:  # copies from before 4.113.0 have no start
            start = start or self.queued
        end = timezone.now() if self.state in (RUNNING, WAITING) else self.finished
        return duration(end - start) if start and end and end >= start else ''


def duration(span: timedelta) -> str:
    """A time span in words, short."""
    seconds = int(span.total_seconds())
    if seconds < 60:
        return _('%(n)s sec') % {'n': seconds}
    hours, minutes = divmod(seconds // 60, 60)
    if hours >= 48:
        return _('%(n)s days') % {'n': hours // 24}
    return _('%(h)s h %(m)s min') % {'h': hours, 'm': minutes} if hours else _('%(n)s min') % {'n': minutes}


def _url(name: str, *args) -> str:
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ''


def _media() -> bool:
    return bool(getattr(settings, 'MEDIA_FILES_ENABLED', False)) and apps.is_installed('media_files')


def _explain(text: str) -> tuple[str, str]:
    """A sentence for the staff and the technical text behind it."""
    text = (text or '').strip()
    low = text.lower()
    for sign, words in (
            ('timelimitexceeded', _('It took longer than the server allows.')),
            ('timed out', _('It took longer than the server allows.')),
            ('no space left', _('There is no space left on the storage.')),
            ('permission denied', _('OK-Tools may not write there.')),
            ('source was removed', _('The file was removed in the meantime.')),
            ('not found', _('A file was not found.')),
            ('no such file', _('A file was not found.')),
            ('different file with same number', _('There is another file with this number already.'))):
        if sign in low:
            return words, text
    if text and len(text) <= 160 and '\n' not in text and not low.startswith(('error', 'ffmpeg')):
        return text, ''
    return _('It did not work.'), text


def _state_of(record, busy: bool, failed: bool) -> str:
    if busy:
        return RUNNING if record.job_started_at else WAITING
    if record.job_end == CANCELLED:
        return CANCELLED
    if failed:
        return INTERRUPTED if record.job_end == INTERRUPTED else FAILED
    return DONE


def _common(record, state: str, person) -> dict:
    marks = {
        'state': state, 'by': staff_name(person) if person else '',
        'queued': record.job_queued_at, 'started': record.job_started_at, 'finished': record.job_finished_at,
        'can_cancel': state == WAITING,
        'needs_attention': state in (FAILED, INTERRUPTED) and record.job_seen_at is None,
        'seen_by': staff_name(record.job_seen_by) if record.job_seen_by else ''}
    if state in (FAILED, INTERRUPTED):
        marks['error'], marks['technical'] = _explain(getattr(record, record.JOB_ERROR))
    return marks


# What is shown -------------------------------------------------------------

OPEN, ATTENTION, READY = 'work', 'attention', 'done'


def _part(model, part: str, done: Q) -> Q:
    """The records of one part of the page."""
    failed = Q(**model.JOB_FAILED)
    if part == OPEN:
        return Q(**model.JOB_BUSY)
    if part == ATTENTION:
        return failed & Q(job_seen_at=None)
    since = timezone.now() - timedelta(days=DONE_DAYS)
    ended = done | Q(job_end=CANCELLED) | failed & Q(job_seen_at__isnull=False)
    old_way = Q(job_finished_at=None, **{f'{model.JOB_SINCE}__gte': since})
    return ended & ~Q(**model.JOB_BUSY) & (Q(job_finished_at__gte=since) | old_way)


def _search(query: str) -> tuple[int | None, list]:
    """The number, or the numbers of the broadcasts with this text in the title."""
    if query.isdigit() and len(query) < 10:
        return int(query), []
    return None, list(License.objects.filter(title__icontains=query).values_list('number', flat=True)[:500])


def _operations(part, user, group, words, most):
    if not _media() or group not in ('', 'video', 'copy'):
        return []
    from media_files.models import FileOperation
    from media_files.models import VideoFile

    types = {'video': ['RENDER'], 'copy': ['COPY', 'MOVE']}.get(group, ['RENDER', 'COPY', 'MOVE'])
    found = FileOperation.objects.filter(
        _part(FileOperation, part, Q(status='SUCCESS')), operation_type__in=types)
    if user:
        found = found.filter(performed_by=user)
    if words:
        number, titled = _search(words)
        found = found.filter(
            Q(video_file__number=number) if number is not None
            else Q(video_file__filename__icontains=words) | Q(video_file__number__in=titled))
    records = list(found.select_related(
        'video_file', 'source_location', 'destination_location', 'performed_by__profile', 'job_seen_by__profile',
    ).order_by('-performed_at', '-pk')[:most])
    sources = {}
    if part == ATTENTION:
        sources = VideoFile.objects.in_bulk({
            (one.details or {}).get('source_video_id') for one in records if one.operation_type == 'RENDER'} - {None})
    return [_operation(one, sources) for one in records]


def _operation(record, sources) -> Job:
    details, video = record.details or {}, record.video_file
    state = _state_of(record, record.status == 'IN_PROGRESS', record.status == 'FAILED')
    if state == WAITING and record.operation_type != 'RENDER' and not record.job_queued_at:
        state = RUNNING
    job = Job(
        key=f'op-{record.pk}', kind=record.job_kind, name=video.filename, number=video.number,
        **_common(record, state, record.performed_by))
    job.queued = job.queued or record.performed_at
    if state not in (RUNNING, WAITING):
        job.finished = job.finished or record.performed_at
    if record.operation_type == 'RENDER':
        if state == DONE and video.is_available:
            job.url = _url('admin:media_files_videofile_player', video.pk)
    else:
        job.can_cancel = False  # the broadcast would be without its file
        folder = f'/{details["folder"]}' if details.get('folder') else ''
        source, target = (place.name if place else '?' for place in (
            record.source_location, record.destination_location))
        job.where = f'{source} → {target}{folder}'
        if state == DONE:
            job.url = _url('admin:media_files_videofile_change', video.pk)
    if job.needs_attention:
        job.why_not = _why_not(record, sources.get(details.get('source_video_id')))
        job.can_repeat = not job.why_not
        if record.operation_type == 'COPY' and 'folder' not in details:
            job.plan_url = _url('admin:calendar_weeks_view')
    return job


def _why_not(record, source) -> str:
    """Why a file operation cannot be repeated; empty if it can."""
    details = record.details or {}
    if record.operation_type == 'MOVE':
        return _('Please check first where the file is now.')
    if record.operation_type == 'COPY':
        if 'folder' not in details:
            return _('The folder was not noted then. Please start the copy from the broadcast plan.')
        return '' if record.video_file.is_available else _('The source file does not exist any more.')
    if not details.get('plain_encode') and not details.get('transcode_type'):
        return _('Made with an older version. Please start it anew.')
    return '' if source and source.is_available else _('The source file does not exist any more.')


def _slideshows(part, user, group, words, most):
    if group not in ('', 'slideshow'):
        return []
    found = SlideshowProject.objects.filter(_part(SlideshowProject, part, Q(status='completed')))
    if user:
        found = found.filter(Q(started_by=user) | Q(started_by=None, created_by=user))
    if words:
        found = found.filter(name__icontains=words)
    jobs = []
    for one in found.select_related(*PEOPLE).order_by('-updated_at', '-pk')[:most]:
        state = _state_of(one, one.status == 'processing', one.status == 'failed')
        job = Job(key=f'slideshow-{one.pk}', kind='slideshow', name=one.name,
                  url=_url('tools:slideshow_detail', one.pk), **_common(one, state, one.started_by or one.created_by))
        job.can_repeat = job.needs_attention
        job.queued = job.queued or one.updated_at
        if state not in (RUNNING, WAITING):
            job.finished = job.finished or one.completed_at or one.updated_at
        jobs.append(job)
    return jobs


def _sounds(part, user, group, words, most, viewer):
    if group not in ('', 'sound'):
        return []
    found = AudioNormalizeJob.objects.filter(_part(AudioNormalizeJob, part, Q(status='completed')))
    if user:
        found = found.filter(Q(started_by=user) | Q(started_by=None, created_by=user))
    videos = {}
    if words:
        number, titled = _search(words)
        fits = Q(input_file__icontains=words) | Q(input_path_external__icontains=words)
        if _media():
            from media_files.models import VideoFile
            fits |= Q(input_media_file_id__in=VideoFile.objects.filter(
                number__in=titled if number is None else [number]).values('pk'))
        found = found.filter(fits)
    records = list(found.select_related(*PEOPLE).order_by('-created_at', '-pk')[:most])
    if _media():
        from media_files.models import VideoFile
        videos = dict(VideoFile.objects.filter(
            pk__in=[one.input_media_file_id for one in records if one.input_media_file_id]).values_list('pk', 'number'))
    jobs = []
    for one in records:
        state = _state_of(one, one.status == 'processing', one.status == 'failed')
        job = Job(key=f'sound-{one.pk}', kind='sound', name=Path(one.input_path_external or one.input_file.name or '').name,
                  number=videos.get(one.input_media_file_id), percent=one.progress if state == RUNNING else 0,
                  **_common(one, state, one.started_by or one.created_by))
        job.can_repeat = job.needs_attention
        job.queued = job.queued or one.created_at
        job.started = job.started or one.started_at
        if state not in (RUNNING, WAITING):
            job.finished = job.finished or one.completed_at or one.created_at
        # The page of a sound job is for its owner only.
        if viewer.is_superuser or one.created_by_id == viewer.pk:
            job.url = _url('tools:audio_normalize_job_detail', one.pk)
        jobs.append(job)
    return jobs


def _reels(part, user, group, words, most):
    if group not in ('', 'reel'):
        return []
    from ..views import _reel_studio_configured

    found = Reel.objects.filter(_part(Reel, part, Q(render_state='') & ~Q(filename='') & Q(rendered_at__isnull=False)))
    if part == READY:
        # Reels that only got their settings changed did nothing in the background.
        since = timezone.now() - timedelta(days=DONE_DAYS)
        found = found.filter(Q(job_finished_at__gte=since) | Q(rendered_at__gte=since))
    if user:
        found = found.filter(render_by=user)
    if words:
        number, titled = _search(words)
        found = found.filter(license__number__in=titled if number is None else [number])
    open_page, jobs = _reel_studio_configured(), []
    for one in found.select_related('license', 'render_by__profile', 'job_seen_by__profile').order_by('-render_started_at', '-pk')[:most]:
        state = _state_of(one, one.render_state == Reel.RENDERING, one.render_state == Reel.FAILED)
        job = Job(key=f'reel-{one.pk}', kind='reel', name=one.filename if state == DONE else '', number=one.license.number,
                  url=_url('tools:reel_edit', one.license.number) if open_page else '',
                  **_common(one, state, one.render_by))
        job.can_repeat = job.needs_attention and open_page
        job.queued = job.queued or one.render_started_at
        if state not in (RUNNING, WAITING):
            job.finished = job.finished or one.rendered_at or one.render_started_at
        jobs.append(job)
    return jobs


def _suggestions(part, user, group, words, most):
    """Prepared for everybody; there is nothing to click here."""
    if group not in ('', 'reel') or user or part == ATTENTION:
        return []
    from ..views import _reel_studio_configured

    # What waits for the night is no job yet, unlike what somebody wants at once.
    found = ReelPreparation.objects.filter(
        Q(status=ReelPreparation.WORKING) | Q(status=ReelPreparation.WAITING, at_once=True)) if part == OPEN \
        else ReelPreparation.objects.filter(
            finished_at__gte=timezone.now() - timedelta(days=DONE_DAYS)).exclude(status=ReelPreparation.WORKING)
    if words:
        number, titled = _search(words)
        found = found.filter(license__number__in=titled if number is None else [number])
    open_page, jobs = _reel_studio_configured(), []
    for one in found.select_related('license').defer('words', 'sound', 'candidates', 'parts').order_by('-started_at', '-pk')[:most]:
        failed = one.status == ReelPreparation.FAILED
        job = Job(
            key=f'suggestions-{one.pk}', kind='suggestions', number=one.license.number,
            state=WAITING if one.status == ReelPreparation.WAITING else RUNNING if part == OPEN else FAILED if failed else DONE,
            queued=one.created_at, started=one.started_at, finished=one.finished_at,
            percent=round(100 * min(1, one.until / one.length)) if part == OPEN and one.length else 0,
            url=_url('tools:reel_edit', one.license.number) if open_page else '')
        if failed:
            job.error, job.technical = _explain(one.error)
        jobs.append(job)
    return jobs


def find(part: str, viewer, mine: bool = False, group: str = '', words: str = '', most: int = MOST_OPEN) -> list[Job]:
    """The rows of one part, sorted; at most ``most`` of them."""
    user = viewer if mine else None
    jobs = [
        *_operations(part, user, group, words, most), *_slideshows(part, user, group, words, most),
        *_sounds(part, user, group, words, most, viewer), *_reels(part, user, group, words, most),
        *_suggestions(part, user, group, words, most)]
    if part == OPEN:
        jobs.sort(key=lambda job: (job.state == WAITING, job.since))
    else:
        jobs.sort(key=lambda job: job.since, reverse=True)
    jobs = jobs[:most]
    titles = {number: (pk, title) for number, pk, title in License.objects.filter(
        number__in={job.number for job in jobs if job.number}).values_list('number', 'pk', 'title')}
    for job in jobs:
        if job.number in titles:
            pk, job.title = titles[job.number]
            job.license_url = _url('admin:licenses_license_change', pk)
    return jobs


# Starting ------------------------------------------------------------------

def send_slideshow(project: SlideshowProject, before: str) -> None:
    """Hand a slideshow that shows as processing to the worker."""
    from ..tasks import generate_slideshow_task

    try:
        SlideshowProject.job_sent(project.pk, generate_slideshow_task.delay(project.pk))
    except Exception:
        SlideshowProject.objects.filter(pk=project.pk).update(status=before)
        raise


def mark_slideshow(project: SlideshowProject, user) -> None:
    """Show the slideshow as processing before it is queued, so nobody queues it twice."""
    SlideshowProject.objects.filter(pk=project.pk).update(
        status='processing', error_message='', updated_at=timezone.now(), started_by=user, **queued_marks())


def start_sound(job: AudioNormalizeJob, user):
    """Queue the loudness job; returns the task, None if it is already running."""
    from ..tasks import normalize_audio_task

    if not AudioNormalizeJob.objects.filter(pk=job.pk).exclude(status__in=('analyzing', 'processing')).update(
            status='processing', progress=0, error_message='', started_by=user, **queued_marks()):
        return None
    try:
        task = normalize_audio_task.delay(job.pk)
    except Exception:
        AudioNormalizeJob.objects.filter(pk=job.pk).update(status=job.status, error_message=job.error_message)
        raise
    AudioNormalizeJob.job_sent(job.pk, task)
    return task


# Buttons -------------------------------------------------------------------

def _record(key: str):
    """The record behind the key of a row."""
    kind, _dash, pk = key.partition('-')
    models = {'slideshow': SlideshowProject, 'sound': AudioNormalizeJob, 'reel': Reel}
    if _media():
        from media_files.models import FileOperation
        models['op'] = FileOperation
    record = models[kind].objects.filter(pk=int(pk)).first() if kind in models and pk.isdigit() else None
    if record is None:
        raise JobError(_('This job does not exist any more.'))
    return record


def _see(record, user) -> bool:
    """Take a failure off the list; only one of two clicks gets True."""
    model = type(record)
    return bool(model.objects.filter(pk=record.pk, job_seen_at=None, **model.JOB_FAILED).update(
        job_seen_at=timezone.now(), job_seen_by=user))


def settle(key: str, user) -> str:
    """Nobody has to look after this failure any more."""
    if not _see(_record(key), user):
        raise JobError(_('Somebody was faster: this job has changed.'))
    return _('The job is settled.')


def cancel(key: str, user) -> str:
    """Take a waiting job out of the queue; the worker skips it."""
    record = _record(key)
    model, now = type(record), timezone.now()
    if model.__name__ == 'FileOperation':
        if record.operation_type != 'RENDER':
            raise JobError(_('Copies cannot be cancelled, the broadcast could be without its file.'))
        back = {'status': 'CANCELLED'}
    elif model is Reel:
        back = {'render_state': '', 'render_token': '', 'render_job': {}}
    elif model is SlideshowProject:
        back = {'status': 'completed' if record.output_file else 'draft'}
    else:
        back = {'status': 'completed' if record.output_file or record.output_path_external else 'pending'}
    if not model.objects.filter(pk=record.pk, job_started_at=None, **model.JOB_BUSY).update(
            **back, job_end=CANCELLED, job_finished_at=now, job_seen_at=now, job_seen_by=user):
        raise JobError(_('The job is already running or finished.'))
    if model.__name__ == 'FileOperation':
        from media_files.convert import drop_placeholder
        try:
            drop_placeholder(record)
        except Exception:  # the job is cancelled all the same
            logger.exception('Could not remove the entry of the cancelled video %s', record.video_file_id)
    return _('The job is cancelled.')


def repeat(key: str, user) -> str:
    """Do a failed job once more."""
    record = _record(key)
    if not _see(record, user):
        raise JobError(_('Somebody was faster: this job has changed.'))
    try:
        if isinstance(record, SlideshowProject):
            _repeat_slideshow(record, user)
        elif isinstance(record, AudioNormalizeJob):
            _repeat_sound(record, user)
        elif isinstance(record, Reel):
            _repeat_reel(record, user)
        else:
            _repeat_operation(record, user)
    except Exception:
        # Still failed and nobody took care of it.
        type(record).objects.filter(pk=record.pk, **record.JOB_FAILED).update(job_seen_at=None, job_seen_by=None)
        raise
    return _('The job is queued again.')


def _repeat_slideshow(project, user) -> None:
    with transaction.atomic():
        project = SlideshowProject.objects.select_for_update().get(pk=project.pk)
        if project.editor_name:
            raise JobError(_('%(name)s is editing this slideshow now.') % {'name': project.editor_name})
        if project.is_busy:
            raise JobError(_('The job is already running or finished.'))
        if not project.slides().exists():
            raise JobError(_('No media files in project'))
        mark_slideshow(project, user)
    send_slideshow(project, 'failed')


def _repeat_sound(job, user) -> None:
    source = Path(job.input_path_external) if job.input_path_external else Path(job.input_file.path)
    if not source.is_file():
        raise JobError(_('The source file does not exist any more.'))
    if start_sound(job, user) is None:
        raise JobError(_('The job is already running or finished.'))


def _repeat_reel(reel, user) -> None:
    from . import reels
    from ..views import _reel_studio_configured

    if not _reel_studio_configured():
        raise JobError(_('Reel Studio is not enabled'))
    try:
        reels.start_render(reels.reel_of(reel.license), user)
    except reels.ReelError as error:
        raise JobError(str(error)) from error


def _repeat_operation(record, user) -> None:
    from media_files.convert import conversion_running
    from media_files.convert import queue_plain_encode
    from media_files.models import FileOperation
    from media_files.models import VideoFile
    from media_files.tasks import repeat_copy
    from media_files.tasks import transcode_hevc_to_h264

    details = dict(record.details or {})
    source = VideoFile.objects.filter(pk=details.get('source_video_id')).first()
    refused = _why_not(record, source)
    if refused:
        raise JobError(refused)
    read = record.video_file if record.operation_type == 'COPY' else source
    if not Path(read.full_path).is_file():
        raise JobError(_('The source file does not exist any more.'))
    if record.operation_type == 'COPY':
        copy = FileOperation.objects.create(
            video_file=read, operation_type='COPY', status='IN_PROGRESS', performed_by=user,
            source_location=record.source_location, destination_location=record.destination_location,
            details={'folder': details['folder'], 'repeat_of': record.pk}, job_queued_at=timezone.now())
        try:
            FileOperation.job_sent(copy.pk, repeat_copy.delay(copy.pk))
        except Exception:
            copy.delete()
            raise
    elif details.get('transcode_type'):
        transcode_hevc_to_h264.delay(source.pk, user.pk, details.get('encode_preset'))
    else:
        if conversion_running(source.number):
            raise JobError(_('This video is being made already.'))
        encode = details.pop('encode', '1080p25_9000k')
        details.pop('source_video_id')
        queue_plain_encode(source, user, encode, **{**details, 'repeat_of': record.pk})
