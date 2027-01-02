"""Single dates on which the rental is closed.

They come on top of the weekly working hours: closed periods entered in the
rental settings and, if a state is chosen there, its public holidays.
"""

from .public_holidays import public_holidays
from datetime import timedelta
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _


# How far ahead the booking pages know the closed dates; the server checks
# every date.
DAYS_AHEAD = 366
NOTICE_DAYS = 30


def _periods(start, end):
    from .models import ClosedPeriod

    return ClosedPeriod.objects.filter(
        start_date__lte=end, end_date__gte=start).order_by('start_date', 'pk')


def _holidays(start, end):
    from .models import RentalConfig

    state = RentalConfig.get_config().holiday_state
    return {
        day: str(name)
        for year in range(start.year, end.year + 1)
        for day, name in public_holidays(state, year).items()
        if start <= day <= end
    }


def closed_days(start, end):
    """Return {date: reason} of the closed dates from start to end."""
    days = _holidays(start, end)
    for period in _periods(start, end):
        day = max(period.start_date, start)
        while day <= min(period.end_date, end):
            days[day] = period.reason
            day += timedelta(days=1)
    return days


def _with_reason(text, reason):
    return f'{text} ({reason})' if reason else text


def day_label(day, reason):
    """Return e.g. "06.01.2027 (Epiphany)"."""
    return _with_reason(date_format(day, 'SHORT_DATE_FORMAT'), reason)


def closed_label(day):
    """Return the label of a closed date, None if the date is not closed."""
    days = closed_days(day, day)
    return day_label(day, days[day]) if day in days else None


def closed_days_for_pages():
    """Return the closed dates in the format of the working hours.

    The keys are ISO dates, so the pages look up the date before the weekday.
    """
    today = timezone.localdate()
    return {
        day.isoformat(): {
            'label': day_label(day, reason),
            'short_label': date_format(day, 'SHORT_DATE_FORMAT'),
            'enabled': False,
            'start': None,
            'end': None,
        }
        for day, reason in closed_days(
            today, today + timedelta(days=DAYS_AHEAD)).items()
    }


def upcoming_closures():
    """Return texts about the closures of the next weeks, soonest first."""
    from .models import RentalConfig

    today = timezone.localdate()
    until = today + timedelta(days=NOTICE_DAYS)
    config = RentalConfig.get_config()
    found = []
    covered = set()
    for period in _periods(today, until):
        text = date_format(period.start_date, 'SHORT_DATE_FORMAT')
        if period.end_date != period.start_date:
            text = _('{start} to {end}').format(
                start=text, end=date_format(period.end_date, 'SHORT_DATE_FORMAT'))
        found.append((period.start_date, _with_reason(text, period.reason)))
        covered.update(day for day in _holidays(today, until)
                       if period.start_date <= day <= period.end_date)
    for day, name in _holidays(today, until).items():
        # A holiday on a day that is closed anyway is no news.
        if day not in covered and config.get_weekday_hours(day.weekday())['enabled']:
            found.append((day, day_label(day, name)))
    return [text for _day, text in sorted(found)]


def bookings_on_closed_days():
    """Return open rentals that are picked up or returned on a closed date."""
    from .models import RentalRequest

    today = timezone.localdate()
    days = closed_days(today, today + timedelta(days=DAYS_AHEAD))
    open_requests = RentalRequest.objects.filter(
        status__in=('draft', 'reserved', 'issued'),
        requested_end_date__gte=timezone.now(),
    ).order_by('requested_start_date')
    return [
        request for request in open_requests
        if (request.status != 'issued'
            and timezone.localdate(request.requested_start_date) in days)
        or timezone.localdate(request.requested_end_date) in days
    ]
