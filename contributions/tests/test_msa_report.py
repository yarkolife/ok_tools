"""Monthly report to the media authority and the filters of the list."""

from contributions.admin import ContributionAdmin
from contributions.models import Contribution
from contributions.msa_report import previous_month
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse
from io import BytesIO
from licenses.models import License
from ok_tools.admin_filters import DateTimeRangeListFilter
from ok_tools.datetime import TZ
from ok_tools.testing import create_user
from openpyxl import load_workbook
from registration.models import MediaAuthority
from registration.models import OrganizationConfig
from registration.models import Profile
import pytest


@pytest.fixture
def staff(db, user_dict):
    user = create_user(user_dict, is_staff=True)
    get_user_model().objects.filter(pk=user.pk).update(is_superuser=True)
    user.refresh_from_db()
    return user


@pytest.fixture
def channel(db):
    authority = MediaAuthority.objects.get_or_create(name='OK Demo')[0]
    config = OrganizationConfig.get_config()
    config.name = 'Offener Kanal Demo e.V.'
    config.media_authority = authority
    config.save()
    return authority


@pytest.fixture
def make(channel):
    """Create a license with its broadcasts."""
    from licenses.models import Category
    category = Category.objects.first() or Category.objects.create(name='Demo')
    numbers = iter(range(9001, 9100))

    def create(title, *starts, authority=channel, minutes=10, **values):
        profile = Profile.objects.filter(media_authority=authority, last_name='Mustermann').first() \
            or Profile.objects.create(first_name='Max', last_name='Mustermann', media_authority=authority)
        license = License.objects.create(
            number=next(numbers), title=title, profile=profile, category=category,
            duration=timedelta(minutes=minutes), **{'description': 'Text', **values})
        for start in starts:
            Contribution.objects.create(
                license=license, broadcast_date=datetime(*start, tzinfo=TZ), live=False)
        return license
    return create


@pytest.fixture
def september(make):
    other = MediaAuthority.objects.get_or_create(name='OK Andere')[0]
    make('Abend', (2026, 9, 1, 18), (2026, 9, 2, 18), subtitle='Teil 1')
    make('Programmvorschau vom 02.09.2026', (2026, 9, 1, 19, 51, 1), infoblock=True)
    make('Kurz vor Schluss', (2026, 9, 30, 23, 59))
    make('Wiederholung', (2026, 8, 31, 23, 59), (2026, 9, 3, 18))
    make('Oktober', (2026, 10, 1, 0, 0))
    make('Fremd', (2026, 9, 4, 18), authority=other)


def _export(client, **values):
    url = reverse('admin:contributions_msa_report')
    page = client.get(url, {'monat': 9, 'jahr': 2026})
    assert page.status_code == 200
    data = {
        'monat': 9, 'jahr': 2026, 'ok': page.context['form'].cleaned_data['ok'].pk,
        'sendung': [row.contribution_id for row in page.context['rows']],
        'nutzer_gesamt': 2878, 'nutzer_neu': 9, **values}
    response = client.post(url, data)
    assert response.status_code == 200
    assert 'MSA-Abfrage_2026-09.xlsx' in response['Content-Disposition']
    return page, load_workbook(BytesIO(response.content))


def test_report_fills_the_form(client, staff, september):
    client.force_login(staff)
    _page, workbook = _export(client)
    form, _legend, users = workbook.worksheets

    assert form['A1'].value == 'Offener Kanal Demo e.V.'
    assert 'September 2026' in form['E2'].value
    # Days ascending, the latest broadcast of a day first; premieres only.
    assert [form[f'E{line}'].value for line in range(6, 9)] == [
        'Programmvorschau vom 02.09.2026', 'Abend', 'Kurz vor Schluss']
    assert form['A8'].value == 3
    assert (form['B6'].value, form['C6'].value) == (datetime(2026, 9, 1), time(19, 51, 1))
    assert form['F7'].value == 'Max Mustermann'
    # A programme preview needs no manual entries, everything else does.
    assert (form['H6'].value, form['L6'].value) == (1, 'x')
    assert form['J6'].value == 'Programmvorschau für unsere Zuschauenden'
    assert [form[f'{column}7'].value for column in 'GHIKLMN'] == [None] * 7
    assert form['D9'].value == '=SUM(D6:D8)'
    assert form['D9'].number_format == '[h]:mm:ss'
    assert (users['A7'].value, users['B7'].value) == (2878, 9)
    assert (users['E3'].value, users['F3'].value) == ('9/', 2026)


def test_report_leaves_out_unticked_broadcasts(client, staff, september):
    client.force_login(staff)
    keep = Contribution.objects.get(license__title='Kurz vor Schluss')
    foreign = Contribution.objects.get(license__title='Fremd')

    _page, workbook = _export(client, sendung=[keep.pk, foreign.pk], untertitel='on')

    form = workbook.worksheets[0]
    assert (form['A6'].value, form['E6'].value) == (1, 'Kurz vor Schluss')
    assert form['D7'].value == '=SUM(D6:D6)'


def test_report_does_not_tick_global_producers(client, staff, september):
    Profile.objects.filter(pk=License.objects.get(title='Abend').profile_id).update(global_producer=True)
    client.force_login(staff)
    page = client.get(reverse('admin:contributions_msa_report'), {'monat': 9, 'jahr': 2026})
    html = page.content.decode()
    assert (len(page.context['rows']), page.context['chosen']) == (3, 0)
    assert html.count('name="sendung"') == 3
    assert ' checked aria-label' not in html


def test_report_subtitles_and_formulas_are_text(client, staff, make):
    make('=1+1', (2026, 9, 5, 18), subtitle='Teil 1', description='a\x0bb')
    client.force_login(staff)
    _page, workbook = _export(client, untertitel='on')
    form = workbook.worksheets[0]
    assert (form['E6'].value, form['E6'].data_type) == ('=1+1 – Teil 1', 's')
    assert form['J6'].value == 'ab'


def test_report_counts_the_users_of_the_channel(client, staff, september, channel):
    Profile.objects.filter(media_authority=channel).delete()
    for created in ((2026, 8, 31), (2026, 9, 1), (2026, 9, 30), (2026, 10, 1)):
        profile = Profile.objects.create(first_name='A', last_name='B', media_authority=channel)
        Profile.objects.filter(pk=profile.pk).update(created_at=datetime(*created, 12, tzinfo=TZ))
    client.force_login(staff)
    page = client.get(reverse('admin:contributions_msa_report'), {'monat': 9, 'jahr': 2026})
    assert (page.context['users_total'], page.context['users_new']) == (3, 2)


def test_report_starts_with_the_previous_month(client, staff, channel):
    assert previous_month(date(2027, 1, 5)) == (2026, 12)
    client.force_login(staff)
    url = reverse('admin:contributions_msa_report')
    assert client.get(url).context['form'].cleaned_data['ok'] == channel
    assert client.get(url, {'monat': 13}).status_code == 400
    assert url in client.get(reverse('admin:contributions_contribution_changelist')).content.decode()


def test_report_needs_the_permission(client, db, user_dict):
    client.force_login(create_user(user_dict, is_staff=True))
    assert client.get(reverse('admin:contributions_msa_report')).status_code == 403


def _date_filter(**params):
    request = RequestFactory().get('/', params)
    field = Contribution._meta.get_field('broadcast_date')
    model_admin = ContributionAdmin(Contribution, admin.site)
    return DateTimeRangeListFilter(
        field, request, dict(request.GET.lists()), Contribution, model_admin, 'broadcast_date'), request


def test_two_digit_year_means_this_century(make):
    make('Alt', (2025, 9, 1, 18))
    make('Neu', (2026, 10, 1, 18))
    date_filter, request = _date_filter(broadcast_date__gte_0='0026-10-01', broadcast_date__lte_0='2026-10-31')

    found = date_filter.queryset(request, Contribution.objects.all())

    assert [item.license.title for item in found] == ['Neu']
    assert date_filter.label_from == '01.10.2026'


@pytest.mark.parametrize('one_form', [True, False])
def test_date_filter_has_no_form_inside_the_filter_form(db, one_form):
    from django.template.loader import render_to_string
    date_filter, _request = _date_filter()
    date_filter.in_form = one_form
    html = render_to_string(date_filter.template, {'spec': date_filter, 'choices': []})
    assert ('<form' in html, '</form' in html, 'type="submit"' in html) == (not one_form,) * 3
    assert 'name="broadcast_date__gte_0"' in html


def test_all_filters_work_together(client, staff, september, channel):
    client.force_login(staff)
    key = 'license__profile__media_authority__id__exact' \
        if getattr(ContributionAdmin, 'list_filter_submit', False) else 'license__profile__media_authority'
    response = client.get(reverse('admin:contributions_contribution_changelist'), {
        'broadcast_date__gte_0': '2026-09-01', 'broadcast_date__lte_0': '2026-09-30',
        'primary_contribution': 'y', 'broadcast_year': '', 'broadcast_week': '', key: channel.pk})
    assert response.context['cl'].result_count == 3
    response = client.get(reverse('admin:contributions_contribution_changelist'), {'primary_contribution': 'n'})
    assert response.context['cl'].result_count == 2
