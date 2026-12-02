"""What the update agent reported, and what the operator asked it to do.

The web application never runs an update itself and has no access to Docker:
it only stores the operator's decision (:class:`UpdateRequest`). The agent on
the host (``deployment/update/oktools-update.py``) fetches it every minute
through ``/internal/update/host-sync/``, runs it and reports back.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class UpdateHostReport(models.Model):
    """The agent's last status (one row, pk=1): installed, available, last run."""

    report = models.JSONField(default=dict, blank=True, verbose_name=_('Report'))
    reported_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Reported at'))

    class Meta:
        verbose_name = _('Update agent report')
        verbose_name_plural = _('Update agent reports')

    def __str__(self):
        return str(self.reported_at or '-')

    @classmethod
    def get(cls) -> 'UpdateHostReport':
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class UpdateRequest(models.Model):
    """One decision of the operator, carried out by the agent."""

    APPLY = 'apply'
    SCHEDULE = 'schedule'
    CANCEL = 'cancel'
    ROLLBACK = 'rollback'
    CHECK = 'check'
    ACTION_CHOICES = (
        (APPLY, _('Update now')),
        (SCHEDULE, _('Plan update')),
        (CANCEL, _('Cancel planned update')),
        (ROLLBACK, _('Go back')),
        (CHECK, _('Look for updates')),
    )

    PENDING = 'pending'
    SENT = 'sent'
    SCHEDULED = 'scheduled'
    RUNNING = 'running'
    OK = 'ok'
    REFUSED = 'refused'
    ROLLED_BACK = 'rolled_back'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    STATE_CHOICES = (
        (PENDING, _('Waiting for the server')),
        (SENT, _('Taken by the server')),
        (SCHEDULED, _('Planned')),
        (RUNNING, _('Running')),
        (OK, _('Done')),
        (REFUSED, _('Not started')),
        (ROLLED_BACK, _('Failed, rolled back')),
        (FAILED, _('Failed')),
        (CANCELLED, _('Cancelled')),
    )
    OPEN_STATES = (PENDING, SENT, SCHEDULED, RUNNING)

    action = models.CharField(max_length=16, choices=ACTION_CHOICES, verbose_name=_('Action'))
    tag = models.CharField(max_length=64, blank=True, verbose_name=_('Version'))
    run_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Planned for'))
    restore_db = models.BooleanField(default=False, verbose_name=_('Restore the database'))
    state = models.CharField(max_length=16, choices=STATE_CHOICES, default=PENDING,
                             db_index=True, verbose_name=_('State'))
    message = models.TextField(blank=True, verbose_name=_('Message'))
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='+',
                                     verbose_name=_('Requested by'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Requested at'))
    sent_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Taken at'))
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Finished at'))

    class Meta:
        verbose_name = _('Update request')
        verbose_name_plural = _('Update requests')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.get_action_display()} {self.tag}'.strip()

    @property
    def is_open(self) -> bool:
        return self.state in self.OPEN_STATES
