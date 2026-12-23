"""Monthly report to the media authority (MSA): premieres of one channel.

The workbook is the authority's own form (``vorlagen/msa_abfrage.xlsx``: query
form, legend, user development). Everything OK-Tools knows is filled in; the
people involved, the kind of production and the remarks are added by hand.
"""

from copy import copy
from dataclasses import dataclass
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.db.models import Exists
from django.db.models import OuterRef
from django.utils.formats import date_format
from django.utils.translation import override
from io import BytesIO
from ok_tools.datetime import TZ
from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from pathlib import Path


TEMPLATE = Path(__file__).parent / 'vorlagen' / 'msa_abfrage.xlsx'
FIRST_ROW = 6
PREVIEW_TITLE = 'Programmvorschau'
PREVIEW_DESCRIPTION = 'Programmvorschau für unsere Zuschauenden'


@dataclass
class ReportRow:
    """One premiere as it appears in the form."""

    contribution_id: int
    number: int
    start: datetime
    duration: timedelta
    title: str
    responsible: str
    description: str
    category: str
    persons: str
    infoblock: bool
    global_producer: bool


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    """Return the first moment of the month and of the following month."""
    start = datetime(year, month, 1, tzinfo=TZ)
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=TZ)
    return start, end


def previous_month(today: date) -> tuple[int, int]:
    """Return (year, month) of the month before ``today``."""
    last = today.replace(day=1) - timedelta(days=1)
    return last.year, last.month


def first_broadcasts(queryset):
    """Limit contributions to the first broadcast ever of their license."""
    from .models import Contribution
    earlier = Contribution.objects.filter(
        license=OuterRef('license'), broadcast_date__lt=OuterRef('broadcast_date'))
    return queryset.filter(~Exists(earlier))


def collect_rows(year: int, month: int, media_authority, with_subtitle: bool = False) -> list[ReportRow]:
    """Return the premieres of the month, days ascending, latest time first."""
    from .models import Contribution
    start, end = month_bounds(year, month)
    contributions = first_broadcasts(Contribution.objects.filter(
        broadcast_date__gte=start,
        broadcast_date__lt=end,
        license__profile__media_authority=media_authority,
    )).select_related('license__profile', 'license__category')

    rows = {}
    for item in contributions:
        lic = item.license
        title = lic.title or ''
        description = lic.description or ''
        if lic.infoblock and title.startswith(PREVIEW_TITLE):
            description = PREVIEW_DESCRIPTION
        if with_subtitle and lic.subtitle:
            title = f'{title} – {lic.subtitle}'
        # The same start entered twice is still one premiere.
        rows.setdefault(lic.pk, ReportRow(
            contribution_id=item.pk,
            number=lic.number,
            start=item.broadcast_date.astimezone(TZ).replace(microsecond=0, tzinfo=None),
            duration=timedelta(seconds=round(lic.duration.total_seconds())),
            title=title,
            responsible=f'{lic.profile.first_name or ""} {lic.profile.last_name or ""}'.strip(),
            description=description,
            category=str(lic.category or ''),
            persons=lic.further_persons or '',
            infoblock=lic.infoblock,
            global_producer=lic.profile.global_producer,
        ))
    return sorted(rows.values(), key=lambda row: (
        row.start.date(), -(row.start - datetime.combine(row.start.date(), datetime.min.time())).total_seconds()))


def user_counts(year: int, month: int, media_authority) -> tuple[int, int]:
    """Return (profiles of the channel at the end of the month, new in it)."""
    from registration.models import Profile
    start, end = month_bounds(year, month)
    profiles = Profile.objects.filter(media_authority=media_authority, created_at__lt=end)
    return profiles.count(), profiles.filter(created_at__gte=start).count()


def _set(cell, value):
    """Write a value; text always as text, never as a formula."""
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub('', value)
        cell.data_type = 's'
    else:
        cell.value = value


def build_workbook(rows, year: int, month: int, organization: str, users_total, users_new) -> bytes:
    """Fill the form and return it as an XLSX file."""
    workbook = load_workbook(TEMPLATE)
    form, _legend, users = workbook.worksheets

    with override('de'):
        month_name = date_format(date(year, month, 1), 'F')
    _set(form['A1'], organization)
    _set(form['E2'], f'Abfrage der im OK für den Zeitraum {month_name} {year} produzierten Sendungen')

    columns = range(1, 15)
    row_styles = [copy(form.cell(FIRST_ROW, column)._style) for column in columns]
    total_styles = [copy(form.cell(FIRST_ROW + 1, column)._style) for column in columns]

    for index, row in enumerate(rows):
        line = FIRST_ROW + index
        for column, style in zip(columns, row_styles):
            form.cell(line, column)._style = copy(style)
        values = {
            'A': index + 1,
            'B': datetime.combine(row.start.date(), datetime.min.time()),
            'C': row.start.time(),
            'D': row.duration,
            'E': row.title,
            'F': row.responsible,
            'J': row.description,
        }
        if row.infoblock:
            # Made by the channel's own staff, so nothing is left to enter.
            values.update(H=1, L='x')
        for column, value in values.items():
            _set(form[f'{column}{line}'], value)
        form[f'B{line}'].number_format = 'dd.mm.yyyy'
        form[f'C{line}'].number_format = 'hh:mm:ss'
        form[f'D{line}'].number_format = '[h]:mm:ss'

    last = FIRST_ROW + len(rows) - 1
    total = last + 1
    for column, style in zip(columns, total_styles):
        cell = form.cell(total, column)
        cell.value = None
        cell._style = copy(style)
    if rows:
        for column in 'DGHI':
            form[f'{column}{total}'] = f'=SUM({column}{FIRST_ROW}:{column}{last})'
        # More than 24 hours in a month must not start again at zero.
        form[f'D{total}'].number_format = '[h]:mm:ss'

    _set(users['E3'], f'{month}/')
    _set(users['F3'], year)
    _set(users['A7'], users_total)
    _set(users['B7'], users_new)

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
