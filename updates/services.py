"""Reports of the update agent and the operator's requests."""

from .models import UpdateHostReport
from .models import UpdateRequest
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
import html
import logging


logger = logging.getLogger(__name__)

# The agent syncs every minute; an older report means its timer (or the
# server) is not running and nothing asked for here would be carried out.
AGENT_STALE_AFTER = timedelta(minutes=3)

FINAL_STATES = {UpdateRequest.OK, UpdateRequest.REFUSED, UpdateRequest.ROLLED_BACK,
                UpdateRequest.FAILED, UpdateRequest.CANCELLED}
KNOWN_STATES = FINAL_STATES | {UpdateRequest.SCHEDULED, UpdateRequest.RUNNING}

DONE = 'system.update_done'
FAILED = 'system.update_failed'
AVAILABLE = 'system.update_available'


# ---------------------------------------------------------------- agent side

def apply_report(status: dict, results: list) -> None:
    """Store the agent's status and the outcome of requests it carried out."""
    host = UpdateHostReport.get()
    before = host.report or {}
    host.report = status if isinstance(status, dict) else {}
    host.reported_at = timezone.now()
    host.save()
    for item in results if isinstance(results, list) else []:
        if isinstance(item, dict):
            _store_result(item)
    _note_new_release(before, host.report)


def _store_result(item: dict) -> None:
    try:
        pk = int(item.get('request_id'))
    except (TypeError, ValueError):
        return
    state = str(item.get('result') or '')
    if state not in KNOWN_STATES:
        return
    req = UpdateRequest.objects.filter(pk=pk).first()
    if req is None or (req.state in FINAL_STATES and req.state == state):
        return  # unknown, or a result the agent reports again
    req.state = state
    req.message = str(item.get('message') or '')[:4000]
    if state in FINAL_STATES:
        req.finished_at = timezone.now()
    req.save(update_fields=['state', 'message', 'finished_at'])
    if state in FINAL_STATES and req.action in (UpdateRequest.APPLY, UpdateRequest.SCHEDULE,
                                                UpdateRequest.ROLLBACK):
        transaction.on_commit(lambda: _notify_result(req.pk))


def next_request() -> dict | None:
    """The oldest request the agent has not taken yet (marked as taken)."""
    with transaction.atomic():
        req = (UpdateRequest.objects.select_for_update()
               .filter(state=UpdateRequest.PENDING).order_by('created_at').first())
        if req is None:
            return None
        req.state = UpdateRequest.SENT
        req.sent_at = timezone.now()
        req.save(update_fields=['state', 'sent_at'])
    return {
        'id': req.pk,
        'action': req.action,
        'tag': req.tag,
        'run_at': req.run_at.isoformat() if req.run_at else None,
        'restore_db': req.restore_db,
    }


# ---------------------------------------------------------------- notifications

def _emit(code, payload, dedup_key):
    try:
        from notifications.services import emit
    except ImportError:  # notifications module not installed
        return
    emit(code, obj=None, payload=payload, dedup_key=dedup_key)


def _notify_result(pk: int) -> None:
    req = UpdateRequest.objects.filter(pk=pk).first()
    if req is None:
        return
    payload = {'version': req.tag.removeprefix('stable-').removeprefix('v'),
               'action': req.get_action_display(), 'state': req.get_state_display(),
               'message': req.message}
    code = DONE if req.state == UpdateRequest.OK else FAILED
    if req.state == UpdateRequest.CANCELLED:
        return
    _emit(code, payload, f'{code}|{req.pk}')


def _note_new_release(before: dict, after: dict) -> None:
    newest = _newest_signed(after)
    if newest and newest != _newest_signed(before):
        _emit(AVAILABLE, {'version': newest['version']}, f'{AVAILABLE}|{newest["tag"]}')


def _newest_signed(report: dict):
    """The newest version that can be installed: signed, and not failed before."""
    failed = set((report or {}).get('failed') or [])
    return next((a for a in (report or {}).get('available') or []
                 if isinstance(a, dict) and a.get('signed') and a.get('tag') not in failed), None)


# ---------------------------------------------------------------- page side

RUN_LABELS = {'apply': gettext_lazy('Update'), 'rollback': gettext_lazy('Go back')}


def notes_html(text: str) -> str:
    """The change log of a release (Markdown) as HTML, with any HTML in it escaped."""
    import markdown

    return markdown.markdown(html.escape(text, quote=False), tab_length=2)


def agent_online(host: UpdateHostReport = None) -> bool:
    host = host or UpdateHostReport.get()
    return bool(host.reported_at) and timezone.now() - host.reported_at < AGENT_STALE_AFTER


def page_state() -> dict:
    """What the update page shows."""
    host = UpdateHostReport.get()
    report = host.report or {}
    last_run = report.get('last_run') or {}
    scheduled = report.get('scheduled') or None
    if scheduled and scheduled.get('at'):
        scheduled = {**scheduled, 'at_dt': parse_datetime(scheduled['at'])}
    for key in ('started_at', 'finished_at'):
        if last_run.get(key):
            last_run = {**last_run, f'{key}_dt': parse_datetime(last_run[key])}
    if last_run.get('action'):
        last_run = {**last_run, 'action_label': RUN_LABELS.get(last_run['action'],
                                                                 last_run['action'])}
    installed = report.get('installed') or {}
    if installed.get('at'):
        installed = {**installed, 'at_dt': parse_datetime(installed['at'])}
    notes = [{**n, 'html': notes_html(n.get('text') or '')}
             for n in report.get('notes') or [] if isinstance(n, dict)]
    return {
        'host': host,
        'online': agent_online(host),
        'installed': installed,
        'previous': report.get('previous') or {},
        'channel': report.get('channel') or 'stable',
        'available': [a for a in report.get('available') or [] if isinstance(a, dict)],
        'newest': _newest_signed(report),
        'notes': notes,
        'summary': _summary(notes),
        'checked_at': parse_datetime(report['checked_at']) if report.get('checked_at') else None,
        'last_run': last_run,
        'scheduled': scheduled,
        'failed': report.get('failed') or [],
        'timer': report.get('timer') or '',
        'open_request': UpdateRequest.objects.filter(state__in=UpdateRequest.OPEN_STATES).first(),
        'recent': UpdateRequest.objects.select_related('requested_by')[:10],
    }


def _summary(notes: list) -> dict:
    """What the whole update brings: every interruption named, a migration if any version has one."""
    interruptions = []
    for n in notes:
        if n.get('interruption') and n['interruption'] not in interruptions:
            interruptions.append(n['interruption'])
    databases = [n.get('database') for n in notes if n.get('database')]
    database = 'Migration' if 'Migration' in databases else (databases[0] if databases else '')
    return {'interruption': ' / '.join(interruptions), 'database': database}


def create_request(user, action: str, tag: str = '', run_at=None,
                   restore_db: bool = False) -> UpdateRequest:
    """Validate the operator's decision and store it for the agent."""
    report = UpdateHostReport.get().report or {}
    open_req = UpdateRequest.objects.filter(state__in=UpdateRequest.OPEN_STATES).exclude(
        state=UpdateRequest.SCHEDULED).first()
    if action not in dict(UpdateRequest.ACTION_CHOICES):
        raise ValidationError(_('Unknown action.'))
    if action != UpdateRequest.CHECK and open_req is not None:
        raise ValidationError(_('The server has not finished "%(req)s" yet.') % {'req': open_req})

    if action in (UpdateRequest.APPLY, UpdateRequest.SCHEDULE):
        signed = {a.get('tag') for a in report.get('available') or [] if a.get('signed')}
        if tag in (report.get('failed') or []):
            raise ValidationError(_('%(tag)s failed before and was rolled back; it is not '
                                    'installed again.') % {'tag': tag})
        if tag not in signed:
            raise ValidationError(_('%(tag)s is not an available signed version.') % {'tag': tag})
    if action == UpdateRequest.SCHEDULE:
        if run_at is None or run_at <= timezone.now():
            raise ValidationError(_('Choose a time in the future.'))
    else:
        run_at = None
    if action == UpdateRequest.ROLLBACK:
        previous = (report.get('previous') or {}).get('tag')
        if not previous or tag != previous:
            raise ValidationError(_('Only the version installed before can be restored.'))
    else:
        restore_db = False
    if action in (UpdateRequest.CANCEL, UpdateRequest.CHECK):
        tag = ''

    req = UpdateRequest.objects.create(action=action, tag=tag, run_at=run_at,
                                       restore_db=bool(restore_db), requested_by=user)
    logger.info('Update request %s by %s', req, getattr(user, 'pk', None))
    return req
