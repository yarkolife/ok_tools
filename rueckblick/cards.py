"""The cards of a year in review: what each one says, built from the numbers.

A card holds text only; ``services/render.py`` lays it out as a picture. A card
whose number is zero is not built, so everybody gets only cards with something
on them. New films and time on air come first; the number of broadcasts is
only a side note, repeats get no card of their own.
"""

from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from django.utils.dates import MONTHS
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.utils.translation import pgettext
from typing import List
from typing import Optional


MAX_TITLES = 3

@dataclass
class Card:
    """One card: a kicker, then a big value or a title, then a few lines."""

    key: str
    kicker: str
    value: str = ''
    label: str = ''
    title: str = ''
    lines: List[str] = field(default_factory=list)
    bars: Optional[List[int]] = None
    highlight: Optional[int] = None
    pictures: bool = False           # shows the film pictures of the review


def format_airtime(value) -> str:
    """'18 Std. 40 Min.', '45 Min.' or '3 Std.'; seconds are dropped."""
    if not isinstance(value, timedelta):
        value = timedelta(seconds=value or 0)
    minutes = int(value.total_seconds() // 60)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return _('%(h)s h %(m)s min') % {'h': hours, 'm': minutes}
    if hours:
        return _('%(h)s h') % {'h': hours}
    return _('%(m)s min') % {'m': minutes}


def _quoted(title: str) -> str:
    return _('“%(title)s”') % {'title': title}


def build_cards(stats, name: str, photos: int = 0) -> List[Card]:
    """All cards with something to show, in the order they are told.

    ``photos`` is the number of film pictures (at most two) taken from
    ``stats.photo_licenses``: the new films if there are any, they go on the
    new-films card; otherwise the programmes longest on air, on the airtime card.
    """
    year = stats.year
    cards = [Card(
        key='cover',
        kicker=pgettext('year in review', 'Year in review'),
        title=_('%(name)s, your year %(year)s') % {'name': name, 'year': year},
        lines=[_('This is what you made happen with us this year.')],
    )]

    if stats.premieres or stats.waiting:
        shown = photos if stats.premieres else 0
        if shown:
            lines = []             # the pictures carry the titles
            more = stats.premieres - shown
        else:
            lines = [_quoted(title) for title in stats.premiere_titles[:MAX_TITLES]]
            more = len(stats.premiere_titles) - MAX_TITLES
        if more > 0:
            lines.append(ngettext('and %(n)s more', 'and %(n)s more', more) % {'n': more})
        if stats.premiere_runtime:
            lines.append(_('%(time)s of new programme') % {'time': format_airtime(stats.premiere_runtime)})
        if stats.waiting:
            lines.append(ngettext(
                '+%(n)s is still waiting for its premiere',
                '+%(n)s are still waiting for their premiere',
                stats.waiting) % {'n': stats.waiting})
        cards.append(Card(
            key='premieres',
            kicker=pgettext('year in review', 'New on air'),
            value=str(stats.premieres),
            label=ngettext('new film', 'new films', stats.premieres),
            lines=lines,
            pictures=bool(shown),
        ))

    if stats.airings:
        cards.append(Card(
            key='airtime',
            kicker=pgettext('year in review', 'On air'),
            value=format_airtime(stats.airtime),
            label=_('of your programmes on air'),
            lines=[ngettext('%(n)s programme', '%(n)s different programmes', stats.shows) % {'n': stats.shows}
                   + ' · ' + ngettext('%(n)s broadcast', '%(n)s broadcasts', stats.airings) % {'n': stats.airings}],
            pictures=bool(photos) and not stats.premieres,
        ))

    if stats.views:
        lines = []
        if stats.watch_seconds:
            lines.append(_('%(time)s watched') % {'time': format_airtime(stats.watch_seconds)})
        if stats.completed:
            lines.append(ngettext('%(n)s time watched to the end', '%(n)s times watched to the end',
                                  stats.completed) % {'n': stats.completed})
        if not lines:
            lines.append(ngettext('of %(n)s film in the media library', 'of %(n)s films in the media library',
                                  stats.viewed_films) % {'n': stats.viewed_films})
        if stats.top_viewed and stats.viewed_films > 1:
            lines.append(_('Most watched: %(title)s') % {'title': _quoted(stats.top_viewed)})
        if stats.views_in_year:
            label = ngettext('view in %(year)s', 'views in %(year)s', stats.views) % {'year': year}
        else:
            label = ngettext('view', 'views', stats.views)
        cards.append(Card(
            key='mediathek',
            kicker=pgettext('year in review', 'Media library'),
            value=str(stats.views),
            label=label,
            lines=lines,
        ))

    if stats.top_show and stats.shows > 1 and stats.top_show_airtime:
        cards.append(Card(
            key='hit',
            kicker=pgettext('year in review', 'Longest on air'),
            title=stats.top_show,
            lines=[_('%(time)s on air') % {'time': format_airtime(stats.top_show_airtime)}],
        ))

    months = list(stats.month_airtime) if any(stats.month_airtime) else None
    if stats.airings and months:
        best = max(range(12), key=lambda i: (months[i], -i))
        cards.append(Card(
            key='month',
            kicker=pgettext('year in review', 'Your strongest month'),
            value=str(MONTHS[best + 1]),
            label=_('%(time)s on air') % {'time': format_airtime(timedelta(minutes=months[best]))},
            bars=months,
            highlight=best,
        ))

    if stats.rentals:
        lines = [ngettext('%(n)s day out with our equipment', '%(n)s days out with our equipment',
                          stats.rental_days) % {'n': stats.rental_days}]
        if stats.top_item:
            lines.append(_('Most often with you: %(item)s') % {'item': stats.top_item})
        cards.append(Card(
            key='equipment',
            kicker=pgettext('year in review', 'Equipment'),
            value=str(stats.rentals),
            label=ngettext('rental', 'rentals', stats.rentals),
            lines=lines,
        ))

    if stats.room_hours:
        cards.append(Card(
            key='rooms',
            kicker=pgettext('year in review', 'Rooms'),
            value=str(stats.room_hours),
            label=ngettext('hour in our rooms', 'hours in our rooms', stats.room_hours),
            lines=[_('Most often: %(room)s') % {'room': stats.top_room}] if stats.top_room else [],
        ))

    summary = []
    if stats.premieres:
        summary.append(ngettext('%(n)s new film', '%(n)s new films', stats.premieres) % {'n': stats.premieres})
    if stats.airings:
        summary.append(_('%(time)s on air') % {'time': format_airtime(stats.airtime)})
    if stats.views:
        summary.append(ngettext('%(n)s view in the media library', '%(n)s views in the media library',
                                stats.views) % {'n': stats.views})
    if stats.rentals:
        summary.append(ngettext('%(n)s rental', '%(n)s rentals', stats.rentals) % {'n': stats.rentals})
    cards.append(Card(
        key='thanks',
        kicker=pgettext('year in review', 'Thank you'),
        title=_('Thank you, %(name)s!') % {'name': name},
        lines=summary + [_('See you in %(year)s.') % {'year': year + 1}],
    ))
    return cards
