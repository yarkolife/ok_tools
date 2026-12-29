"""Who may look at the broadcast plans and who may change them."""
from django.contrib.admin.views.decorators import staff_member_required
from django.http import JsonResponse
from django.utils.translation import gettext as _
from functools import wraps


# The calendar has its own menu entry (CalendarWeeksProxy) over the day plans:
# a right on either of the two counts.
_MODELS = ('calendarweeksproxy', 'tagesplan')


def can_write_plans(user) -> bool:
    """Change, delete and copy plans and send them to the playout."""
    return any(user.has_perm(f'planung.change_{model}') for model in _MODELS)


def can_read_plans(user) -> bool:
    """See the calendar, the plans and their state."""
    return can_write_plans(user) or any(
        user.has_perm(f'planung.view_{model}') for model in _MODELS)


def planner_view(view=None, *, write=False):
    """Staff with the right to the plans; DELETE always needs the right to change."""
    def decorate(func):
        @wraps(func)
        def wrapped(request, *args, **kwargs):
            allowed = can_write_plans if write or request.method == 'DELETE' else can_read_plans
            if not allowed(request.user):
                message = _('You do not have permission to do this.')
                # The calendar shows the entries of "errors".
                return JsonResponse(
                    {'error': message, 'errors': [{'message': message}]}, status=403)
            return func(request, *args, **kwargs)
        return staff_member_required(wrapped)
    return decorate(view) if view else decorate
