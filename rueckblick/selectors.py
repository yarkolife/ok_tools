"""The numbers of a year in review, read from broadcasts, rentals and rooms.

Broadcasts count what went on air in the year (``Contribution.broadcast_date``),
whenever the release (Freistellung) was made, so older programmes that were
repeated count too. A film is new in the year when its very first broadcast
falls into the year: imported old releases carry the import date in
``created_at``, their first broadcast is older. Screen boards (text panels)
are no films and are left out.

The cards tell time on air rather than counts, so the months and the
programme of the year are measured in airtime. Media library numbers come
from PeerTube (``License.mediathek_url``, see ``services/media.py``): of the
year when its export is loaded, otherwise the views so far.
"""

from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Min
from django.utils import timezone
from typing import List
import datetime


RENTED = ('issued', 'returned', 'closed')


@dataclass
class YearStats:
    """Everything the cards of one user and year show."""

    year: int
    airings: int = 0
    airtime: timedelta = timedelta(0)
    shows: int = 0
    premieres: int = 0
    waiting: int = 0
    repeats: int = 0
    older_shows: int = 0
    top_show: str = ''
    top_show_airings: int = 0
    top_show_airtime: int = 0                  # seconds
    premiere_titles: List[str] = field(default_factory=list)
    premiere_runtime: int = 0                  # seconds, length of the new films together
    photo_licenses: List[int] = field(default_factory=list)   # license numbers to take a frame from
    photo_titles: List[str] = field(default_factory=list)     # their titles, shown under the pictures
    months: List[int] = field(default_factory=lambda: [0] * 12)
    month_airtime: List[int] = field(default_factory=lambda: [0] * 12)   # minutes
    views: int = 0
    views_in_year: bool = False                # False: views so far, not only of the year
    watch_seconds: int = 0
    completed: int = 0                         # views that went (nearly) to the end
    viewed_films: int = 0
    top_viewed: str = ''
    top_viewed_views: int = 0
    rentals: int = 0
    rental_days: int = 0
    top_item: str = ''
    room_hours: int = 0
    top_room: str = ''

    def as_dict(self) -> dict:
        """JSON-friendly numbers (airtime in seconds) for the admin."""
        data = dict(self.__dict__)
        data['airtime'] = int(self.airtime.total_seconds())
        return data


def year_bounds(year: int):
    """Start of the year and of the next one, in the local time zone."""
    tz = timezone.get_current_timezone()
    start = datetime.datetime(year, 1, 1, tzinfo=tz)
    end = datetime.datetime(year + 1, 1, 1, tzinfo=tz)
    return start, end


def _films():
    from licenses.models import License

    return License.objects.filter(is_screen_board=False)


def _airings(year: int):
    from contributions.models import Contribution

    start, end = year_bounds(year)
    # Only what has been on air: the schedule may already hold future dates.
    return Contribution.objects.filter(
        broadcast_date__gte=start, broadcast_date__lt=min(end, timezone.now()),
        license__is_screen_board=False)


def recipients(year: int):
    """Active users with at least one broadcast in the year."""
    if not apps.is_installed('contributions'):
        return get_user_model().objects.none()
    profiles = _airings(year).values('license__profile')
    return (get_user_model().objects
            .filter(is_active=True, profile__in=profiles)
            .select_related('profile')
            .order_by('pk'))


def _broadcast_stats(stats: YearStats, user) -> None:
    start, end = year_bounds(stats.year)
    airings = list(_airings(stats.year)
                   .filter(license__profile__okuser=user)
                   .select_related('license')
                   .order_by('broadcast_date'))
    if not airings:
        return
    tz = timezone.get_current_timezone()
    per_show = Counter()
    time_per_show = Counter()
    titles = {}
    numbers = {}
    month_seconds = [0.0] * 12
    for airing in airings:
        license = airing.license
        stats.airtime += license.duration or timedelta(0)
        month = airing.broadcast_date.astimezone(tz).month - 1
        stats.months[month] += 1
        month_seconds[month] += (license.duration or timedelta(0)).total_seconds()
        numbers[license.pk] = license.number
        per_show[license.pk] += 1
        time_per_show[license.pk] += (license.duration or timedelta(0)).total_seconds()
        titles[license.pk] = license.title or str(license)
    stats.airings = len(airings)
    stats.shows = len(per_show)

    first = dict(_films().filter(pk__in=per_show)
                 .annotate(first=Min('contribution__broadcast_date'))
                 .values_list('pk', 'first'))
    premieres = sorted((pk for pk in per_show if first.get(pk) and first[pk] >= start),
                       key=lambda pk: first[pk])
    stats.premieres = len(premieres)
    stats.premiere_titles = [titles[pk] for pk in premieres]
    durations = {a.license_id: a.license.duration or timedelta(0) for a in airings}
    stats.premiere_runtime = int(sum(durations[pk].total_seconds() for pk in premieres))
    stats.older_shows = stats.shows - stats.premieres
    stats.repeats = stats.airings - stats.premieres
    stats.month_airtime = [round(seconds / 60) for seconds in month_seconds]

    # The programme longest on air; on a tie the one aired more often, then the first aired.
    order = {pk: i for i, pk in enumerate(dict.fromkeys(a.license_id for a in airings))}
    best = max(per_show, key=lambda pk: (time_per_show[pk], per_show[pk], -order[pk]))
    stats.top_show = titles[best]
    stats.top_show_airings = per_show[best]
    stats.top_show_airtime = int(time_per_show[best])

    # Films for the pictures: the new ones longest on air; without new films
    # the programmes longest on air. A few more than shown, in case a frame fails.
    by_time = sorted(per_show, key=lambda pk: (-time_per_show[pk], order[pk]))
    chosen = [pk for pk in by_time if pk in premieres] if premieres else by_time
    stats.photo_licenses = [numbers[pk] for pk in chosen[:4]]
    stats.photo_titles = [titles[pk] for pk in chosen[:4]]


def _waiting(stats: YearStats, user) -> None:
    start, end = year_bounds(stats.year)
    stats.waiting = (_films()
                     .filter(profile__okuser=user, confirmed=True,
                             created_at__gte=start, created_at__lt=end,
                             contribution__isnull=True)
                     .count())


def _clip(begin, finish, start, end):
    """Return the part of [begin, finish) inside [start, end), or None."""
    if begin is None:
        return None
    finish = finish or begin
    begin, finish = max(begin, start), min(finish, end)
    return (begin, finish) if finish >= begin else None


def _rental_stats(stats: YearStats, user) -> None:
    if not apps.is_installed('rental'):
        return
    from rental.models import RentalItem
    from rental.models import RentalRequest
    from rental.models import RoomRental

    start, end = year_bounds(stats.year)
    tz = timezone.get_current_timezone()
    requests = (RentalRequest.objects
                .filter(user=user, status__in=RENTED)
                .exclude(rental_type='room'))
    days = set()
    counted = 0
    for request in requests:
        span = _clip(request.actual_start_date or request.requested_start_date,
                     request.actual_end_date or request.requested_end_date, start, end)
        if span is None:
            continue
        counted += 1
        day = span[0].astimezone(tz).date()
        last = span[1].astimezone(tz).date()
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    stats.rentals = counted
    stats.rental_days = len(days)
    if counted:
        items = Counter()
        for item in (RentalItem.objects
                     .filter(rental_request__in=requests)
                     .select_related('inventory_item')):
            request_start = item.rental_request.actual_start_date or item.rental_request.requested_start_date
            if request_start and start <= request_start < end and item.inventory_item_id:
                # By description, so two cameras of the same model count together.
                items[item.inventory_item.description or str(item.inventory_item)] += 1
        if items:
            stats.top_item = items.most_common(1)[0][0]

    seconds = Counter()
    for room in (RoomRental.objects
                 .filter(rental_request__user=user, rental_request__status__in=RENTED)
                 .select_related('room', 'rental_request')):
        span = _clip(room.requested_start_date or room.rental_request.requested_start_date,
                     room.requested_end_date or room.rental_request.requested_end_date, start, end)
        if span is None:
            continue
        seconds[str(room.room)] += (span[1] - span[0]).total_seconds()
    stats.room_hours = round(sum(seconds.values()) / 3600)
    if stats.room_hours:
        stats.top_room = seconds.most_common(1)[0][0]


def _mediathek_stats(stats: YearStats, user, fetch_views) -> None:
    """Add the library numbers of the user's films on air in the year that have a link.

    ``fetch_views(url)`` returns a dict (``views``, optionally ``watch_seconds``,
    ``completed`` and ``in_year``) or None when the video cannot be read.
    """
    start, end = year_bounds(stats.year)
    films = (_films()
             .filter(profile__okuser=user,
                     contribution__broadcast_date__gte=start,
                     contribution__broadcast_date__lt=min(end, timezone.now()))
             .exclude(mediathek_url__isnull=True).exclude(mediathek_url='')
             .distinct())
    best = (0, '')
    for film in films:
        numbers = fetch_views(film.mediathek_url)
        if numbers is None:
            continue
        views = numbers.get('views') or 0
        stats.views += views
        stats.watch_seconds += numbers.get('watch_seconds') or 0
        stats.completed += numbers.get('completed') or 0
        stats.views_in_year = stats.views_in_year or bool(numbers.get('in_year'))
        stats.viewed_films += 1
        best = max(best, (views, film.title or str(film)))
    stats.top_viewed_views, stats.top_viewed = best
    if not stats.views:
        stats.viewed_films = 0


def year_stats(user, year: int, fetch_views=None) -> YearStats:
    """Count the numbers of one user's year; ``fetch_views(url)`` reads media library numbers."""
    stats = YearStats(year=year)
    if apps.is_installed('contributions'):
        _broadcast_stats(stats, user)
        _waiting(stats, user)
        if fetch_views and stats.airings:
            _mediathek_stats(stats, user, fetch_views)
    _rental_stats(stats, user)
    return stats
