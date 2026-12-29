"""Who may do and see what in the rental function views."""

from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from inventory.models import AuditLog
from rental import urls as rental_urls
from rental.models import EquipmentSet
from rental.models import EquipmentTemplate
from rental.models import RentalRequest
from rental.models import RentalSigningSession
from rental.models import RentalSigningSessionStatus
from rental.models import Room
from rental.models import RoomRental
from rental.services.rental_service import RentalService
from unittest.mock import patch
import json
import pytest


pytestmark = pytest.mark.django_db

GENERIC = 'Something went wrong'


def _user(email, **kwargs):
    return get_user_model().objects.create_user(email=email, password='x', **kwargs)


@pytest.fixture
def staff():
    return _user('staff@example.com', is_staff=True)


@pytest.fixture
def superuser():
    return _user('super@example.com', is_staff=True, is_superuser=True)


@pytest.fixture
def borrower():
    return _user('borrower@example.com')


@pytest.fixture
def booking(borrower):
    """A room booked for next Monday to Friday's first open day, 12:00-15:00 local time."""
    day = timezone.localdate() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    start = timezone.make_aware(timezone.datetime(day.year, day.month, day.day, 12))
    room = Room.objects.create(name='Schnittraum', capacity=5, is_active=True)
    rental = RentalRequest.objects.create(
        user=borrower, created_by=borrower, project_name='Secret project', purpose='x',
        requested_start_date=start, requested_end_date=start + timedelta(hours=3),
        rental_type='room', status='reserved')
    RoomRental.objects.create(rental_request=rental, room=room, people_count=4)
    return rental


# --- every endpoint -------------------------------------------------------

# Everything else must turn a borrower away.
FOR_BORROWERS = {
    'access_denied', 'user_rental_detail', 'room_image', 'api_inventory_search',
    'api_filter_options_user', 'api_user_inventory_simple', 'api_equipment_sets_user',
    'api_equipment_set_details_user', 'api_rooms_user', 'api_create_rental_user',
    'api_room_schedule_user', 'api_rental_details', 'api_user_rental_details',
    'api_check_room_availability', 'save_signature', 'create_sign_session',
    # The token in the address is the key.
    'sign_session_status', 'sign_session_qr', 'sign_session_page', 'sign_session_submit',
    'email_approval_action',
    # REST viewsets, see test_api_access_control.py
    'api_equipment_sets', 'api_equipment_set_detail',
}
SAMPLE = {'token': 'x', 'action': 'approve'}


@pytest.mark.parametrize('pattern', [
    p for p in rental_urls.urlpatterns
    if getattr(p, 'name', None) and p.name not in FOR_BORROWERS
], ids=lambda p: p.name)
def test_staff_endpoints_turn_borrowers_away(client, borrower, pattern):
    kwargs = {name: SAMPLE.get(name, 1) for name in pattern.pattern.converters}
    url = reverse(f'rental:{pattern.name}', kwargs=kwargs) + '?ids=1'  # barcode_print asks for ids first
    client.force_login(borrower)
    for method in (client.get, client.post, client.delete):
        response = method(url)
        assert response.status_code == 302, response.status_code
        assert 'login' in response.url or 'access-denied' in response.url


def test_no_view_is_exempt_from_csrf():
    # DRF exempts its viewsets and checks the token itself for sessions.
    exempt = [p.name for p in rental_urls.urlpatterns
              if getattr(p, 'name', None) and getattr(p.callback, 'csrf_exempt', False)
              and not hasattr(p.callback, 'cls')]
    assert exempt == []


# --- reset ----------------------------------------------------------------

def _reset(client, action):
    return client.post(
        reverse('rental:api_reset_rental_system'),
        json.dumps({'action': action, 'confirm_code': 'RESET_ALL_DATA'}),
        content_type='application/json')


def test_reset_is_refused_for_staff(client, staff, booking):
    client.force_login(staff)
    for action in ('reset_all', 'cancel_active_rentals'):
        assert _reset(client, action).status_code == 403
    booking.refresh_from_db()
    assert booking.status == 'reserved'
    assert 'resetAction(\'reset_all\')"' not in client.get(
        reverse('rental:rental_stats')).content.decode()


@pytest.mark.parametrize('action,audit', [('reset_all', 'deleted'), ('cancel_active_rentals', 'updated')])
def test_reset_by_superuser_is_logged(client, superuser, booking, action, audit):
    client.force_login(superuser)
    assert 'resetAction(\'reset_all\')"' in client.get(
        reverse('rental:rental_stats')).content.decode()

    assert _reset(client, action).status_code == 200

    assert not RentalRequest.objects.filter(status='reserved').exists()
    entry = AuditLog.objects.get(object_id='*')
    assert (entry.user, entry.action, entry.changes) == (
        superuser, audit, {'reset': action, 'rentals': 1})


# --- deleting and duplicating -----------------------------------------------

@pytest.mark.parametrize('model,url_name,codename', [
    (EquipmentSet, 'api_delete_equipment_set', 'delete_equipmentset'),
    (EquipmentTemplate, 'api_delete_template', 'delete_equipmenttemplate'),
])
def test_deleting_needs_the_model_permission(client, staff, model, url_name, codename):
    thing = model.objects.create(name='Interview', created_by=staff)
    url = reverse(f'rental:{url_name}', args=[thing.pk])
    client.force_login(staff)
    assert client.delete(url).status_code == 403
    assert model.objects.filter(pk=thing.pk).exists()

    staff.user_permissions.add(Permission.objects.get(
        content_type__app_label='rental', codename=codename))
    assert client.delete(url).status_code == 200
    assert not model.objects.filter(pk=thing.pk).exists()


def test_duplicate_only_by_post(client, staff, booking):
    url = reverse('rental:duplicate', args=[booking.pk])
    client.force_login(staff)
    assert client.get(url).status_code == 405
    assert RentalRequest.objects.count() == 1
    page = client.get(reverse('rental:rental_detail', args=[booking.pk])).content.decode()
    assert f'<form method="post" action="{url}"' in page
    assert client.post(url).status_code == 302
    assert RentalRequest.objects.count() == 2


# --- issuing ----------------------------------------------------------------

def test_borrower_cannot_issue(client, borrower, booking):
    room = Room.objects.get()
    start = timezone.localtime(booking.requested_end_date)
    data = {
        'project_name': 'P', 'purpose': 'x', 'action': 'issued', 'items': [],
        'start_date': f'{start:%Y-%m-%dT%H:%M}',
        'end_date': f'{start + timedelta(minutes=30):%Y-%m-%dT%H:%M}',
        'rooms': [{'room_id': room.pk, 'people_count': 1}],
    }
    client.force_login(borrower)
    url = reverse('rental:api_create_rental_user')
    with patch('rental.config.get_rental_user_request_requires_approval', return_value=False):
        response = client.post(url, json.dumps(data), content_type='application/json')
        assert response.status_code == 400
        assert 'Only staff' in response.json()['error']
        assert RentalRequest.objects.count() == 1

        response = client.post(
            url, json.dumps({**data, 'action': 'reserved'}), content_type='application/json')
        assert response.status_code == 200, response.content


# --- bookings of other people -------------------------------------------------

def _schedule_info(client, booking):
    day = timezone.localtime(booking.requested_start_date).date().isoformat()
    response = client.get(
        reverse('rental:api_room_schedule_user'), {'start_date': day, 'end_date': day})
    slots = response.json()['rooms'][0]['schedule'][0]['slots']
    return response, next(s['info'] for s in slots if s['status'] == 'occupied')


def _conflicts(client, booking):
    start = timezone.localtime(booking.requested_start_date)
    return client.get(reverse('rental:api_check_room_availability'), {
        'room_id': booking.room_rentals.get().room_id,
        'start_date': start.date().isoformat(), 'start_time': '12:00',
        'end_date': start.date().isoformat(), 'end_time': '13:00',
    })


def test_other_members_see_only_occupied(client, booking):
    client.force_login(_user('other@example.com'))

    response, info = _schedule_info(client, booking)
    assert info == {
        'user_name': 'Occupied', 'project': '–', 'status': 'reserved', 'people_count': 1,
        'start_time': '12:00', 'end_time': '15:00',
    }
    conflicts = _conflicts(client, booking)
    assert conflicts.json()['is_available'] is False
    assert conflicts.json()['conflicts'][0].endswith('· Occupied')
    for answer in (response, conflicts):
        text = answer.content.decode()
        assert 'Secret project' not in text and 'borrower' not in text


@pytest.mark.parametrize('who', ['borrower', 'staff'])
def test_borrower_and_staff_see_the_booking(client, request, booking, who):
    client.force_login(request.getfixturevalue(who))
    _response, info = _schedule_info(client, booking)
    assert info['project'] == 'Secret project'
    assert info['people_count'] == 4
    assert info['user_name'] == 'borrower@example.com'
    assert 'Secret project' in _conflicts(client, booking).json()['conflicts'][0]


# --- address of the signer ----------------------------------------------------

def _session(rental, token):
    return RentalSigningSession.objects.create(
        rental_request=rental, owner=rental.user, token=token,
        status=RentalSigningSessionStatus.PENDING,
        expires_at=timezone.now() + timedelta(minutes=10))


def test_signer_address_cannot_be_forged(client, booking):
    session = _session(booking, 'tok')
    response = client.post(
        reverse('rental:sign_session_submit', args=['tok']),
        json.dumps({'signature_points': [{'points': [{'x': 1, 'y': 1}]}]}),
        content_type='application/json',
        HTTP_X_FORWARDED_FOR='1.2.3.4, 203.0.113.9', HTTP_X_REAL_IP='203.0.113.9')
    assert response.status_code == 200, response.content
    session.refresh_from_db()
    assert session.signer_ip == '203.0.113.9'


def test_rate_limit_ignores_forged_addresses(client, booking):
    from django.core.cache import cache
    cache.clear()
    _session(booking, 'tok2')
    url = reverse('rental:sign_session_submit', args=['tok2'])
    codes = [client.post(
        url, '{}', content_type='application/json',
        HTTP_X_FORWARDED_FOR=f'10.0.0.{n}, 203.0.113.9').status_code for n in range(21)]
    assert codes[0] == 400
    assert codes[-1] == 429


# --- error texts ----------------------------------------------------------------

def test_errors_do_not_show_the_insides(client, borrower):
    client.force_login(borrower)
    secret = RuntimeError('relation "rental_x" does not exist')
    with patch('rental.views.RentalService.create_rental_request', side_effect=secret):
        response = client.post(
            reverse('rental:api_create_rental_user'), '{}', content_type='application/json')
    assert response.status_code == 400
    assert response.json()['error'].startswith(GENERIC)

    with patch('rental.services.rental_service.get_object_or_404', side_effect=secret, create=True), \
            patch('django.shortcuts.get_object_or_404', side_effect=secret):
        assert RentalService.cancel_rental(1, borrower)['error'].startswith(GENERIC)

    page = client.get(reverse('rental:user_rental_detail', args=[999999])).content.decode()
    assert 'matching query' not in page
    assert 'Rental request not found.' in page
