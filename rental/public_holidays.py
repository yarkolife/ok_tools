"""Public holidays of the German states, calculated without a network.

Only holidays that are valid in the whole state: Assumption Day in Bavaria or
Corpus Christi in parts of Saxony and Thuringia have to be entered as closed
dates.
"""

from datetime import date
from datetime import timedelta
from dateutil.easter import easter
from django.utils.translation import gettext_lazy as _
from functools import lru_cache


STATES = [
    ('BW', _('Baden-Württemberg')),
    ('BY', _('Bavaria')),
    ('BE', _('Berlin')),
    ('BB', _('Brandenburg')),
    ('HB', _('Bremen')),
    ('HH', _('Hamburg')),
    ('HE', _('Hesse')),
    ('MV', _('Mecklenburg-Western Pomerania')),
    ('NI', _('Lower Saxony')),
    ('NW', _('North Rhine-Westphalia')),
    ('RP', _('Rhineland-Palatinate')),
    ('SL', _('Saarland')),
    ('SN', _('Saxony')),
    ('ST', _('Saxony-Anhalt')),
    ('SH', _('Schleswig-Holstein')),
    ('TH', _('Thuringia')),
]


@lru_cache(maxsize=64)
def public_holidays(state, year):
    """Return {date: name} of the public holidays of a state in a year."""
    if not state:
        return {}

    sunday = easter(year)

    def from_easter(days):
        return sunday + timedelta(days=days)

    days = {
        date(year, 1, 1): _("New Year's Day"),
        from_easter(-2): _('Good Friday'),
        from_easter(1): _('Easter Monday'),
        date(year, 5, 1): _('Labour Day'),
        from_easter(39): _('Ascension Day'),
        from_easter(50): _('Whit Monday'),
        date(year, 10, 3): _('German Unity Day'),
        date(year, 12, 25): _('Christmas Day'),
        date(year, 12, 26): _('Boxing Day'),
    }

    def add(day, name, *states):
        if state in states:
            # Two holidays may meet, e.g. Ascension Day on 1 May.
            days.setdefault(day, name)

    add(date(year, 1, 6), _('Epiphany'), 'BW', 'BY', 'ST')
    add(date(year, 3, 8), _("International Women's Day"), 'BE', 'MV')
    add(sunday, _('Easter Sunday'), 'BB')
    add(from_easter(49), _('Whit Sunday'), 'BB')
    add(from_easter(60), _('Corpus Christi'), 'BW', 'BY', 'HE', 'NW', 'RP', 'SL')
    add(date(year, 8, 15), _('Assumption Day'), 'SL')
    add(date(year, 9, 20), _("World Children's Day"), 'TH')
    add(date(year, 10, 31), _('Reformation Day'),
        'BB', 'HB', 'HH', 'MV', 'NI', 'SH', 'SN', 'ST', 'TH')
    add(date(year, 11, 1), _("All Saints' Day"), 'BW', 'BY', 'NW', 'RP', 'SL')
    # The Wednesday before 23 November.
    before = date(year, 11, 22)
    add(before - timedelta(days=(before.weekday() - 2) % 7),
        _('Day of Repentance and Prayer'), 'SN')
    if year == 2028:
        add(date(year, 6, 17), _('75 years of the uprising of 17 June 1953'), 'BE')
    return days
