"""Change requests for confirmed licenses: signed anew, decided by the staff."""

from contributions.models import Contribution
from datetime import date
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.admin.models import LogEntry
from django.urls import reverse
from django.utils import timezone
from licenses.models import License
from licenses.models import SigningSession
from ok_tools.testing import create_user
from registration import change_requests
from registration.change_requests import ChangeRequestError
from registration.models import ChangeRequest
import json
import pytest


pytestmark = pytest.mark.django_db

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path d="M1 1L{} 8" /></svg>'
PNG = 'data:image/png;base64,iVBORw0KGgo='
SIGNED = {
    'signature': PNG, 'signature_svg': SVG.format(8), 'signature_method': 'touch',
    'signature_points': json.dumps([{'points': [{'x': 1, 'y': 1, 'time': 1, 'pressure': 0.5}]}]),
    'signature_metadata': '{}',
}


@pytest.fixture
def confirmed(license):
    """A confirmed license with a digital signature."""
    License.objects.filter(pk=license.pk).update(
        confirmed=True, title='Alt', description='Zeile 1\nZeile 2 ', further_persons=None,
        tags=None, suggested_date=None, repetitions_allowed=True, store_in_ok_media_library=True,
        media_authority_exchange_allowed=True, media_authority_exchange_allowed_other_states=False,
        youth_protection_necessary=False, youth_protection_category=None,
        signature_svg=SVG.format(2), signature_signed_at=timezone.now() - timedelta(days=9))
    return License.objects.get(pk=license.pk)


@pytest.fixture
def owner(confirmed):
    return confirmed.profile.okuser


@pytest.fixture
def colleague(db):
    """Staff who may change licenses but not profiles."""
    staff = get_user_model().objects.create_user(email='team@example.com', password='x', is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='licenses', codename__in=['change_license', 'view_license']))
    return get_user_model().objects.get(pk=staff.pk)


def _data(license, signed=True, **changes):
    return {
        'title': license.title, 'subtitle': license.subtitle or '',
        'description': 'Zeile 1\r\nZeile 2', 'further_persons': '', 'category': license.category_id,
        'tags': '', 'suggested_date_0': '', 'suggested_date_1': '', 'repetitions_allowed': '1',
        'store_in_ok_media_library': '1', 'media_authority_exchange_allowed': '1',
        'media_authority_exchange_allowed_other_states': '0', 'youth_protection_necessary': '0',
        'youth_protection_category': 'none', 'reason': 'Tippfehler',
        **(SIGNED if signed else {}), **changes}


def _url(license, name='change_request'):
    return reverse(f'licenses:{name}', args=[license.pk])


def _ask(client, license, **changes):
    client.force_login(license.profile.okuser)
    answer = client.post(_url(license), _data(license, **changes))
    assert answer.status_code == 302, answer.context['form'].errors
    return ChangeRequest.objects.get(status='open')


def _accept(change, user, **ticks):
    return change_requests.accept(change, user, change_requests.fingerprint(change), **ticks)


def test_request_leaves_the_license_as_it_is(client, confirmed):
    change = _ask(client, confirmed, title='Neu', number='999', duration='00:59:00', confirmed='',
                  is_live='on', internal_note='x')
    assert change.old_values == {'title': 'Alt'} and change.new_values == {'title': 'Neu'}
    assert change.signature['signature_svg'] == SIGNED['signature_svg']
    after = License.objects.get(pk=confirmed.pk)
    assert (after.title, after.signature_svg, after.number, after.duration) == (
        'Alt', confirmed.signature_svg, confirmed.number, confirmed.duration)
    page = client.get(_url(confirmed, 'details')).content.decode()
    assert _url(confirmed, 'change_request_withdraw') in page
    assert page.count('Neu') == 1
    assert client.get(_url(confirmed, 'print')).status_code == 200


@pytest.mark.parametrize('changes', [
    {}, {'title': 'Neu', 'signed': False}, {'title': 'Neu', 'reason': ''}, {'title': ''},
    {'title': 'Neu', 'signature_svg': '<svg onload="x()"/>'},
    {'title': 'Neu', 'signature_svg': '', 'signature_points': ''},
    {'title': 'Neu', 'repetitions_allowed': ''},
    {'youth_protection_necessary': '1'},
])
def test_refused(client, confirmed, owner, changes):
    """No change, no signature, no reason, incomplete or unsafe data."""
    client.force_login(owner)
    answer = client.post(_url(confirmed), _data(confirmed, **changes))
    assert answer.status_code == 200 and answer.context['form'].errors
    assert not ChangeRequest.objects.exists()


def test_all_kinds_of_values(client, confirmed, colleague):
    """Date with time, yes and no, tags and choices arrive as they were written."""
    change = _ask(
        client, confirmed, tags='Stadt, Fest', suggested_date_0='2027-07-01', suggested_date_1='18:30',
        repetitions_allowed='0', youth_protection_necessary='1', youth_protection_category='from_16'
        if 'from_16' in dict(License._meta.get_field('youth_protection_category').flatchoices) else
        list(dict(License._meta.get_field('youth_protection_category').flatchoices))[1])
    shown = {row.name: row.new for row in change_requests.rows(change)}
    assert shown['suggested_date'] == '01.07.2027 18:30' and shown['tags'] == 'Stadt, Fest'
    form = client.get(_url(confirmed)).content.decode()
    assert 'value="2027-07-01"' in form and 'value="18:30"' in form and 'value="Stadt, Fest"' in form
    _accept(change, colleague)
    after = License.objects.get(pk=confirmed.pk)
    assert timezone.localtime(after.suggested_date).strftime('%d.%m.%Y %H:%M') == '01.07.2027 18:30'
    assert after.tags == ['Stadt', 'Fest'] and after.repetitions_allowed is False
    assert after.youth_protection_necessary is True


def test_accept_keeps_the_old_signature(
        client, confirmed, colleague, mailoutbox, django_capture_on_commit_callbacks):
    change = _ask(client, confirmed, title='Neu')
    License.objects.filter(pk=confirmed.pk).update(internal_note='Notiz')
    url = reverse('admin:registration_changerequest_change', args=[change.pk])
    client.force_login(colleague)
    page = client.get(url)
    assert page.content.decode().count('data:image/svg+xml;base64,') == 2
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, {'action': 'accept', 'seen': page.context['seen']}).status_code == 302
    after = License.objects.get(pk=confirmed.pk)
    assert (after.title, after.confirmed, after.number, after.internal_note, after.duration) == (
        'Neu', True, confirmed.number, 'Notiz', confirmed.duration)
    assert after.signature_svg == SIGNED['signature_svg'] and after.signature == PNG
    assert after.signature_signed_at.isoformat() == change.signature['signature_signed_at']
    change.refresh_from_db()
    assert change.old_signature['signature_svg'] == confirmed.signature_svg
    assert change.old_values == {'title': 'Alt'}
    assert client.get(url).content.decode().count('data:image/svg+xml;base64,') == 2
    assert LogEntry.objects.filter(object_id=confirmed.pk, user=colleague).count() == 1
    assert 'Neu' in mailoutbox[0].subject and _url(confirmed, 'details') in mailoutbox[0].body
    assert url in client.get(
        reverse('admin:licenses_license_change', args=[confirmed.pk])).content.decode()


def test_paper_signature_is_noted(client, confirmed, colleague):
    License.objects.filter(pk=confirmed.pk).update(signature_svg=None)
    change = _accept(_ask(client, confirmed, title='Neu'), colleague)
    assert change.old_signature is None
    client.force_login(colleague)
    page = client.get(reverse('admin:registration_changerequest_change', args=[change.pk]))
    assert 'There was no digital signature.' in page.content.decode()


def test_edited_request_needs_a_new_signature(client, confirmed, colleague):
    change = _ask(client, confirmed, title='Neu')
    shown = change_requests.fingerprint(change)
    page = client.get(_url(confirmed))
    assert page.context['form'].initial['title'] == 'Neu' and not any(page.context['signature'].values())
    client.post(_url(confirmed), _data(confirmed, title='Neuer', signed=False))
    assert ChangeRequest.objects.get().new_values == {'title': 'Neu'}
    client.post(_url(confirmed), _data(confirmed, title='Neu', signature_svg=SVG.format(5)))
    with pytest.raises(ChangeRequestError):
        change_requests.accept(ChangeRequest.objects.get(), colleague, shown)


def test_foreign_and_unconfirmed_license(client, confirmed, user_dict):
    client.force_login(create_user({**user_dict, 'email': 'stranger@example.com'}, verified=True))
    assert client.get(_url(confirmed)).status_code == 404
    assert client.post(_url(confirmed), _data(confirmed, title='Neu')).status_code == 404
    assert client.post(_url(confirmed, 'change_request_withdraw')).status_code == 404
    License.objects.filter(pk=confirmed.pk).update(confirmed=False)
    client.force_login(confirmed.profile.okuser)
    assert client.post(_url(confirmed), _data(confirmed, title='Neu')).url == _url(confirmed, 'update')
    assert not ChangeRequest.objects.exists()


def test_live_broadcast_has_no_permissions(client, confirmed):
    License.objects.filter(pk=confirmed.pk).update(
        is_live=True, repetitions_allowed=False, store_in_ok_media_library=False)
    change = _ask(client, confirmed, title='Neu', repetitions_allowed='1')
    assert change.new_values == {'title': 'Neu'}


def test_became_live_meanwhile(client, confirmed, colleague):
    change = _ask(client, confirmed, repetitions_allowed='0')
    License.objects.filter(pk=confirmed.pk).update(is_live=True)
    change = ChangeRequest.objects.get(pk=change.pk)
    with pytest.raises(ChangeRequestError):
        _accept(change, colleague, moved_ok=True)
    client.force_login(colleague)
    assert client.get(reverse(
        'admin:registration_changerequest_change', args=[change.pk])).status_code == 200


def test_withdraw_and_unconfirm(client, confirmed):
    change = _ask(client, confirmed, title='Neu')
    client.post(_url(confirmed, 'change_request_withdraw'))
    change.refresh_from_db()
    assert change.status == ChangeRequest.WITHDRAWN
    change = _ask(client, confirmed, title='Neu')
    confirmed.confirmed = False
    confirmed.save(update_fields=['confirmed'])
    change.refresh_from_db()
    assert change.status == ChangeRequest.UNNEEDED


def test_notes_about_broadcasts_and_publications(client, confirmed, colleague):
    from planung.models import TagesPlan
    now = timezone.now()
    Contribution.objects.create(license=confirmed, broadcast_date=now - timedelta(days=2), live=False)
    TagesPlan.objects.create(
        datum=date(2099, 5, 1), json_plan={'items': [{'number': confirmed.number, 'start': '18:00'}]})
    License.objects.filter(pk=confirmed.pk).update(mediathek_url='https://media.example.org/w/1')
    change = _ask(client, confirmed, title='Neu')
    notes = change_requests.handler_for(change).notes(change.target, change)
    assert len(notes) == 3 and '01.05.2099' in notes[1]
    change.new_values = {'suggested_date': ''}
    assert len(change_requests.handler_for(change).notes(change.target, change)) == 2


def test_who_sees_and_finds_what(client, confirmed, colleague):
    """Rights for licenses do not open the requests about profiles."""
    change = _ask(client, confirmed, title='Neu')
    profile = confirmed.profile
    assert profile.verified
    other = change_requests.submit(profile, {'city': 'Neustadt'}, 'Umzug')
    client.force_login(colleague)
    changes = reverse('admin:registration_changerequest_changelist')
    for query in ({}, {'q': str(confirmed.number)}, {'q': 'Alt'}):
        assert list(client.get(changes, query).context['cl'].result_list) == [change]
    assert not client.get(changes, {'q': '987654'}).context['cl'].result_list
    url = reverse('admin:registration_changerequest_change', args=[other.pk])
    client.post(url, {'action': 'reject', 'note': 'x'})
    with pytest.raises(ChangeRequestError):
        _accept(other, colleague)
    other.refresh_from_db()
    assert other.is_open


def test_notification_belongs_to_the_licenses(client, confirmed, django_capture_on_commit_callbacks):
    from notifications.models import NotificationEvent
    from notifications.process_state import exclude_inactive_events
    with django_capture_on_commit_callbacks(execute=True):
        _ask(client, confirmed, title='Neu')
    events = NotificationEvent.objects.filter(event_type='licenses.change_request')
    assert events.get().module == 'licenses' and events.get().payload['number'] == confirmed.number
    assert exclude_inactive_events(events).count() == 1
    client.post(_url(confirmed, 'change_request_withdraw'))
    assert exclude_inactive_events(events).count() == 0


def test_requests_go_with_the_license(client, confirmed, django_user_model):
    _ask(client, confirmed, title='Neu')
    client.force_login(django_user_model.objects.create_superuser(email='boss@example.com', password='x'))
    client.post(reverse('admin:licenses_license_delete', args=[confirmed.pk]), {'post': 'yes'})
    assert not License.objects.filter(pk=confirmed.pk).exists()
    assert not ChangeRequest.objects.exists()


def test_phone_session_brings_the_signature(client, confirmed, owner):
    """The page fetches it once and sends it with the form."""
    client.force_login(owner)
    token = client.post(reverse('licenses:create_prelicense_sign_session')).json()['token']
    client.post(reverse('licenses:sign_session_submit', args=[token]), json.dumps(
        {'signature_svg': SIGNED['signature_svg'], 'signature_method': 'qr_phone'}),
        content_type='application/json')
    data = client.get(reverse('licenses:sign_session_status', args=[token]), {'consume': 1}).json()
    assert data['signature_svg'] == SIGNED['signature_svg']
    assert not SigningSession.objects.exists()
