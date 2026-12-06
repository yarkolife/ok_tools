"""The cards of a year in review: what each one says, built from the numbers.

A card holds text only; ``services/render.py`` lays it out as a picture. A card
whose number is zero is not built, so everybody gets only cards with something
on them.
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


def format_airtime(value: timedelta) -> str:
    """'18 Std. 40 Min.', '45 Min.' or '3 Std.'; seconds are dropped."""
    minutes = int(value.total_seconds() // 60)
    hours, minutes = divmod(minutes, 60)
    if hours and minutes:
        return _('%(h)s h %(m)s min') % {'h': hours, 'm': minutes}
    if hours:
        return _('%(h)s h') % {'h': hours}
    return _('%(m)s min') % {'m': minutes}


def build_cards(stats, name: str) -> List[Card]:
    """All cards with something to show, in the order they are told."""
    year = stats.year
    cards = [Card(
        key='cover',
        kicker=pgettext('year in review', 'Year in review'),
        title=_('%(name)s, your year %(year)s') % {'name': name, 'year': year},
        lines=[_('This is what you made happen with us this year.')],
    )]

    if stats.airings:
        cards.append(Card(
            key='airings',
            kicker=pgettext('year in review', 'On air'),
            value=str(stats.airings),
            label=ngettext('broadcast', 'broadcasts', stats.airings),
            lines=[
                _('%(time)s on air') % {'time': format_airtime(stats.airtime)},
                ngettext('%(n)s programme', '%(n)s different programmes', stats.shows) % {'n': stats.shows},
            ],
        ))

    if stats.premieres or stats.waiting:
        lines = []
        if stats.premieres:
            lines.append(_('premiered in %(year)s') % {'year': year})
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
        ))

    if stats.repeats:
        lines = []
        if stats.older_shows:
            lines.append(ngettext(
                '%(n)s older programme was on again',
                '%(n)s older programmes were on again',
                stats.older_shows) % {'n': stats.older_shows})
        cards.append(Card(
            key='repeats',
            kicker=pgettext('year in review', 'Once more'),
            value=str(stats.repeats),
            label=ngettext('repeat', 'repeats', stats.repeats),
            lines=lines,
        ))

    if stats.top_show and stats.top_show_airings > 1 and stats.shows > 1:
        cards.append(Card(
            key='hit',
            kicker=pgettext('year in review', 'Your hit'),
            title=stats.top_show,
            lines=[_('on air %(n)s times') % {'n': stats.top_show_airings}],
        ))

    if stats.airings and any(stats.months):
        best = max(range(12), key=lambda i: (stats.months[i], -i))
        cards.append(Card(
            key='month',
            kicker=pgettext('year in review', 'Your strongest month'),
            value=str(MONTHS[best + 1]),
            label=ngettext('%(n)s broadcast', '%(n)s broadcasts', stats.months[best]) % {
                'n': stats.months[best]},
            bars=list(stats.months),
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
    if stats.airings:
        summary.append(ngettext('%(n)s broadcast', '%(n)s broadcasts', stats.airings) % {'n': stats.airings})
    if stats.premieres:
        summary.append(ngettext('%(n)s premiere', '%(n)s premieres', stats.premieres) % {'n': stats.premieres})
    if stats.rentals:
        summary.append(ngettext('%(n)s rental', '%(n)s rentals', stats.rentals) % {'n': stats.rentals})
    cards.append(Card(
        key='thanks',
        kicker=pgettext('year in review', 'Thank you'),
        title=_('Thank you, %(name)s!') % {'name': name},
        lines=summary + [_('See you in %(year)s.') % {'year': year + 1}],
    ))
    return cards
