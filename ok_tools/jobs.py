"""Marks on records whose work runs in the background.

A record says what is made (a file operation, a slideshow, a reel); the marks
say how the work goes: waiting, running, finished, interrupted or cancelled.
The page "Jobs" of the tools reads them, ``close_lost`` finds work whose
worker is gone.
"""

from datetime import timedelta
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _
import logging


logger = logging.getLogger(__name__)

INTERRUPTED, CANCELLED = 'interrupted', 'cancelled'

# A job that just started may be missing in the answer of the workers.
RUNNING_MARGIN = timedelta(minutes=10)
WAITING_LOST_AFTER = timedelta(hours=1)
# Work without a task id: started before 4.113.0 or outside of a worker.
UNKNOWN_LOST_AFTER = timedelta(hours=24)
# Nobody wants to be told about older failures any more.
SEEN_AFTER = timedelta(days=30)
SUSPECTS_KEY = 'ok_tools.jobs.suspects'


def current_task_id() -> str:
    """Id of the background task this code runs in; empty outside of one."""
    from celery import current_task

    task_id = getattr(getattr(current_task, 'request', None), 'id', None) if current_task else None
    return task_id if isinstance(task_id, str) else ''


def queued_marks() -> dict:
    """Values for a job that is put into the queue (again)."""
    return {
        'job_task_id': '', 'job_queued_at': timezone.now(), 'job_started_at': None,
        'job_finished_at': None, 'job_end': '', 'job_seen_by': None, 'job_seen_at': None}


class JobMarks(models.Model):
    """Fields and rules shared by everything that is made in the background."""

    # What the record itself says; the subclasses name their own fields.
    JOB_BUSY = {}
    JOB_FAILED = {}
    JOB_ERROR = 'error_message'
    JOB_SINCE = 'created_at'
    JOB_QUEUES = ('render',)

    job_task_id = models.CharField(max_length=64, blank=True, default='', editable=False)
    job_queued_at = models.DateTimeField(null=True, blank=True, editable=False)
    job_started_at = models.DateTimeField(null=True, blank=True, editable=False)
    job_finished_at = models.DateTimeField(null=True, blank=True, editable=False)
    job_end = models.CharField(max_length=12, blank=True, default='', editable=False)
    # Who cancelled it, repeated it or needs no more reminder of the failure.
    job_seen_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False,
        on_delete=models.SET_NULL, related_name='+')
    job_seen_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        """Django Meta options."""

        abstract = True

    @classmethod
    def job_sent(cls, pk: int, result) -> None:
        """Note the id of the task that was just sent."""
        task_id = getattr(result, 'id', None)
        if isinstance(task_id, str):
            cls.objects.filter(pk=pk, job_task_id='').update(job_task_id=task_id)

    @classmethod
    def job_claim(cls, pk: int) -> bool:
        """The worker begins; False if the job was cancelled or queued anew."""
        task_id = current_task_id()
        return bool(cls.objects.filter(pk=pk, job_task_id__in={'', task_id}).exclude(
            job_end=CANCELLED).update(
                job_task_id=task_id, job_started_at=timezone.now(), job_finished_at=None, job_end=''))

    @classmethod
    def job_done(cls, pk: int) -> None:
        """The worker is through, well or not."""
        cls.objects.filter(pk=pk, job_task_id__in={'', current_task_id()}).update(
            job_finished_at=timezone.now(), job_end='')


def job_models() -> list:
    """Every installed model with job marks."""
    return [model for model in apps.get_models() if issubclass(model, JobMarks)]


def _waiting_tasks(names) -> int | None:
    """How many tasks wait in these queues; None if that cannot be found out."""
    from kombu.exceptions import ChannelError
    from ok_tools.celery import app

    count = 0
    try:
        with app.connection_for_read() as connection:
            for name in names:
                try:
                    count += connection.default_channel.queue_declare(name, passive=True).message_count
                except ChannelError:  # an empty queue does not exist
                    connection.close()
                    connection.connect()
    except Exception as error:
        logger.warning('Cannot read the task queues: %s', error)
        return None
    return count


def _close(model, query) -> int:
    now = timezone.now()
    values = {
        **model.JOB_FAILED, 'job_end': INTERRUPTED, 'job_finished_at': now,
        model.JOB_ERROR: _('The server stopped while it was working on this.')}
    old = query.filter(job_queued_at=None, job_started_at=None, **{f'{model.JOB_SINCE}__lt': now - SEEN_AFTER})
    # An update sends no signals, so nobody gets a notification.
    return old.update(**values, job_seen_at=now) + query.update(**values)


def close_lost(live: set | None) -> int:
    """Close jobs no worker knows any more; ``live`` are the ids they hold.

    Nothing happens when no worker answered. A job must be missing in two
    checks in a row: one busy worker may have been too slow with its answer.
    """
    if live is None:
        return 0
    now, closed, suspects = timezone.now(), 0, set()
    before = cache.get(SUSPECTS_KEY) or set()
    for model in job_models():
        busy = model.objects.filter(**model.JOB_BUSY)
        gone = busy.exclude(job_task_id='').exclude(job_task_id__in=live)
        lost = Q(job_started_at__lt=now - RUNNING_MARGIN)
        waiting = Q(job_started_at=None, job_queued_at__lt=now - WAITING_LOST_AFTER)
        if gone.filter(waiting).exists() and _waiting_tasks(model.JOB_QUEUES) == 0:
            lost |= waiting
        found = set(gone.filter(lost).values_list('job_task_id', flat=True))
        suspects |= found
        closed += _close(model, gone.filter(lost, job_task_id__in=found & before))
        long_ago = now - UNKNOWN_LOST_AFTER
        closed += _close(model, busy.filter(
            Q(job_queued_at=None) | Q(job_queued_at__lt=long_ago),
            Q(job_started_at=None) | Q(job_started_at__lt=long_ago),
            job_task_id='', **{f'{model.JOB_SINCE}__lt': long_ago}))
    cache.set(SUSPECTS_KEY, suspects, 60 * 60)
    return closed
