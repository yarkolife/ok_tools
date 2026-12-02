"""The update page in the admin (System -> Update, superusers only)."""

from . import services
from .models import UpdateRequest
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
import datetime as dt


def update_page(request, admin_site):
    """Installed and available versions, their changes, and the buttons."""
    if not request.user.is_superuser:
        raise PermissionDenied
    url = reverse('admin:updates_page')
    if request.method == 'POST':
        action = request.POST.get('action', '')
        try:
            run_at = _run_at(request.POST) if action == UpdateRequest.SCHEDULE else None
            req = services.create_request(
                request.user, action, tag=request.POST.get('tag', ''), run_at=run_at,
                restore_db=request.POST.get('restore_db') == '1')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        else:
            messages.success(request, _('"%(req)s" was handed to the server; it takes it within '
                                        'a minute.') % {'req': req})
        return HttpResponseRedirect(url)

    state = services.page_state()
    default_time = (timezone.localtime() + dt.timedelta(days=1)).replace(
        hour=3, minute=30, second=0, microsecond=0)
    context = {
        **admin_site.each_context(request),
        'title': _('Update'),
        'state': state,
        'default_date': default_time.strftime('%Y-%m-%d'),
        'default_time': default_time.strftime('%H:%M'),
        'UpdateRequest': UpdateRequest,
    }
    return TemplateResponse(request, 'updates/page.html', context)


def _run_at(post):
    raw = f"{post.get('date', '')} {post.get('time', '')}".strip()
    try:
        naive = dt.datetime.strptime(raw, '%Y-%m-%d %H:%M')
    except ValueError as exc:
        raise ValidationError(_('Enter date and time of the update.')) from exc
    return timezone.make_aware(naive)
