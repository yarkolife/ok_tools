from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta

import pytest

from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from rental.closed_days import upcoming_closures
from rental.config import get_rental_working_hours
from rental.models import ClosedPeriod
from rental.models import RentalConfig
from rental.models import RentalRequest
from rental.public_holidays import STATES
from rental.public_holidays import public_holidays
from rental.working_hours import get_day_working_window
from rental.working_hours import validate_working_hours_period
from registration.models import OKUser


def _at(day, hour):
    return timezone.make_aware(datetime.combine(day, time(hour)))


def _close(start, end, reason='Company holidays'):
    RentalConfig.get_config()
    return ClosedPeriod.objects.create(start_date=start, end_date=end, reason=reason)


def _holiday_state(state):
    config = RentalConfig.get_config()
    config.holiday_state = state
    config.save()


def test__rental__public_holidays__saxony_anhalt_2027():
    assert sorted(public_holidays('ST', 2027)) == [
        date(2027, 1, 1), date(2027, 1, 6), date(2027, 3, 26), date(2027, 3, 29),
        date(2027, 5, 1), date(2027, 5, 6), date(2027, 5, 17), date(2027, 10, 3),
        date(2027, 10, 31), date(2027, 12, 25), date(2027, 12, 26),
    ]


@pytest.mark.parametrize('state, expected', [
    ('BW', 12), ('BY', 12), ('BE', 10), ('BB', 12), ('HB', 10), ('HH', 10),
    ('HE', 10), ('MV', 11), ('NI', 10), ('NW', 11), ('RP', 11), ('SL', 12),
    ('SN', 11), ('ST', 11), ('SH', 10), ('TH', 11),
])
def test__rental__public_holidays__number_per_state(state, expected):
    assert len(public_holidays(state, 2027)) == expected


def test__rental__public_holidays__repentance_day_and_no_state():
    assert date(2026, 11, 18) in public_holidays('SN', 2026)
    assert date(2027, 11, 17) in public_holidays('SN', 2027)
    assert date(2028, 11, 22) in public_holidays('SN', 2028)
    assert public_holidays('', 2027) == {}
    assert len(STATES) == 16


@pytest.mark.django_db
def test__rental__closed_days__first_and_last_day_are_closed():
    _close(date(2027, 1, 4), date(2027, 1, 6))

    for day in (4, 5, 6):
        start = date(2027, 1, day)
        assert get_day_working_window(start) == (None, None)
        is_valid, message = validate_working_hours_period(_at(start, 11), _at(start, 12))
        assert is_valid is False
        assert 'Company holidays' in message
    # Free again the day after, also for a return in a later week.
    assert validate_working_hours_period(
        _at(date(2027, 1, 7), 11), _at(date(2027, 1, 12), 11)) == (True, None)
    # The return must not fall on a closed date, but a rental may span it.
    assert validate_working_hours_period(
        _at(date(2026, 12, 30), 11), _at(date(2027, 1, 5), 11))[0] is False
    assert validate_working_hours_period(
        _at(date(2026, 12, 30), 11), _at(date(2027, 1, 7), 11)) == (True, None)


@pytest.mark.django_db
def test__rental__closed_days__staff_may_still_book():
    staff = OKUser.objects.create_user(
        email='staff@example.com', password='testpass123', is_staff=True)
    _close(date(2027, 1, 4), date(2027, 1, 6))

    assert validate_working_hours_period(
        _at(date(2027, 1, 5), 11), _at(date(2027, 1, 5), 12), staff) == (True, None)


@pytest.mark.django_db
def test__rental__closed_days__holidays_only_with_a_state():
    epiphany = date(2027, 1, 6)
    period = _at(epiphany, 11), _at(epiphany, 12)
    assert validate_working_hours_period(*period) == (True, None)

    _holiday_state('ST')
    is_valid, message = validate_working_hours_period(*period)
    assert is_valid is False
    assert 'Epiphany' in message

    _holiday_state('BE')
    assert validate_working_hours_period(*period) == (True, None)


@pytest.mark.django_db
@freeze_time('2027-01-02 12:00')
def test__rental__closed_days__pages_get_dates_besides_weekdays():
    _holiday_state('ST')
    _close(date(2027, 1, 4), date(2027, 1, 5))

    hours = get_rental_working_hours()

    assert hours['0']['enabled'] is True
    assert hours['2027-01-04']['enabled'] is False
    assert 'Company holidays' in hours['2027-01-05']['label']
    assert 'Epiphany' in hours['2027-01-06']['label']
    assert '2027-01-07' not in hours


@pytest.mark.django_db
@freeze_time('2027-01-02 12:00')
def test__rental__closed_days__notice_names_each_closure_once():
    _holiday_state('ST')
    _close(date(2027, 1, 4), date(2027, 1, 6))
    _close(date(2027, 1, 20), date(2027, 1, 20), reason='')
    _close(date(2027, 6, 1), date(2027, 6, 2))

    notices = upcoming_closures()

    assert len(notices) == 2
    assert 'Company holidays' in notices[0]
    assert 'Epiphany' not in ''.join(notices)
    assert '(' not in notices[1]


@pytest.mark.django_db
@freeze_time('2027-04-20 12:00')
def test__rental__closed_days__no_notice_for_a_holiday_on_a_closed_weekday():
    # 1 May 2027 is a Saturday, Ascension Day a Thursday.
    _holiday_state('ST')

    notices = upcoming_closures()

    assert len(notices) == 2
    assert 'Ascension Day' in notices[0]
    assert 'Whit Monday' in notices[1]


@pytest.mark.django_db
def test__rental__closed_days__booking_page_shows_reason_as_text(client):
    user = OKUser.objects.create_user(email='member@example.com', password='testpass123')
    day = timezone.localdate() + timedelta(days=3)
    _close(day, day, reason='</script><b>x</b>')
    client.force_login(user)

    html = client.get(reverse('rental_dashboard')).content.decode()

    assert 'rentalClosures' in html
    assert '</script><b>x' not in html
    assert day.isoformat() in html


def _config_form(client, **extra):
    url = reverse('admin:rental_rentalconfig_change', args=[1])
    form = client.get(url).context['adminform'].form
    data = {}
    for name in form.fields:
        value = form[name].value()
        if value is None or value is False:
            continue
        data[name] = value
    data.update({
        'closed_periods-TOTAL_FORMS': '1',
        'closed_periods-INITIAL_FORMS': '0',
        'closed_periods-MIN_NUM_FORMS': '0',
        'closed_periods-MAX_NUM_FORMS': '1000',
        'closed_periods-0-config': '1',
    })
    data.update(extra)
    return client.post(url, data, follow=True)


@pytest.mark.django_db
def test__rental__closed_days__admin_saves_and_points_out_bookings(admin_client):
    RentalConfig.get_config()
    user = OKUser.objects.create_user(email='member@example.com', password='testpass123')
    day = timezone.localdate() + timedelta(days=10)
    rental = RentalRequest.objects.create(
        user=user, created_by=user, project_name='P', purpose='p', status='reserved',
        requested_start_date=_at(day, 11),
        requested_end_date=_at(day + timedelta(days=5), 11),
    )

    response = _config_form(admin_client, **{
        'closed_periods-0-start_date': day.isoformat(),
        'closed_periods-0-end_date': day.isoformat(),
        'closed_periods-0-reason': 'Inventory',
    })

    assert ClosedPeriod.objects.get().reason == 'Inventory'
    assert any(f'#{rental.pk}' in str(m) for m in response.context['messages'])


@pytest.mark.django_db
def test__rental__closed_days__admin_refuses_end_before_start(admin_client):
    RentalConfig.get_config()

    _config_form(admin_client, **{
        'closed_periods-0-start_date': '2027-01-06',
        'closed_periods-0-end_date': '2027-01-04',
    })

    assert not ClosedPeriod.objects.exists()
