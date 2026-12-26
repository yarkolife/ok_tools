"""Change requests for verified profiles: users ask, the staff decide."""

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError
from django.db import transaction
from django.urls import reverse
from registration import change_requests
from registration.change_requests import ChangeRequestError
from registration.models import ChangeRequest
from registration.models import Profile
import datetime
import pytest


pytestmark = pytest.mark.django_db

User = get_user_model()
PAGE = 'registration:change_request'
LIST = 'admin:registration_changerequest_changelist'


@pytest.fixture
def member(user):
    """A user with a complete, verified profile."""
    Profile.objects.filter(okuser=user).update(
        first_name='Max', last_name='Mustermann', gender='m', birthday=datetime.date(1990, 5, 1),
        street='Alte Str.', house_number='1', zipcode='06217', city='Merseburg', verified=True)
    return User.objects.get(pk=user.pk)


@pytest.fixture
def colleague(db):
    """Staff who may change profiles."""
    staff = User.objects.create_user(email='team@example.com', password='x', is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='registration', codename__in=['change_profile', 'view_profile']))
    return User.objects.get(pk=staff.pk)


def _form(user, **changes):
    data = change_requests.HANDLERS['registration.profile'].current(user.profile)
    return {**data, 'reason': 'Umzug', **changes}


def _ask(member, **values):
    return change_requests.submit(member.profile, member.profile, values, 'Umzug')


def _accept(change, user, **ticks):
    return change_requests.accept(change, user, change_requests.fingerprint(change), **ticks)


def _profile(member):
    return Profile.objects.get(okuser=member)


def test_request_leaves_the_data_and_stores_only_changes(client, member):
    client.force_login(member)
    assert reverse(PAGE) in client.get(reverse('registration:user_data')).content.decode()
    answer = client.post(reverse(PAGE), _form(
        member, street='Neue Str.', verified='', member='on', global_producer='on'))
    assert answer.status_code == 302
    change = ChangeRequest.objects.get()
    assert change.old_values == {'street': 'Alte Str.'}
    assert change.new_values == {'street': 'Neue Str.'}
    assert _profile(member).street == 'Alte Str.'
    page = client.get(reverse('registration:user_data')).content.decode()
    assert 'Neue Str.' in page and reverse('registration:change_request_withdraw') in page


@pytest.mark.parametrize('changes', [{}, {'street': 'Neue Str.', 'reason': ' '}])
def test_nothing_is_sent_without_change_or_reason(client, member, changes):
    client.force_login(member)
    answer = client.post(reverse(PAGE), _form(member, **changes))
    assert answer.status_code == 200 and answer.context['form'].errors
    assert not ChangeRequest.objects.exists()


def test_second_request_changes_the_open_one(client, member):
    client.force_login(member)
    client.post(reverse(PAGE), _form(member, street='Neue Str.'))
    assert client.get(reverse(PAGE)).context['form'].initial['street'] == 'Neue Str.'
    client.post(reverse(PAGE), _form(member, city='Halle', reason='Tippfehler'))
    change = ChangeRequest.objects.get()
    assert change.new_values == {'city': 'Halle'} and change.reason == 'Tippfehler'
    with pytest.raises(IntegrityError), transaction.atomic():
        ChangeRequest.objects.create(
            profile=member.profile, content_type=change.content_type,
            object_id=change.object_id, reason='x')


def test_withdraw(client, member):
    change = _ask(member, city='Halle')
    client.force_login(member)
    assert client.get(reverse('registration:change_request_withdraw')).status_code == 405
    client.post(reverse('registration:change_request_withdraw'))
    change.refresh_from_db()
    assert change.status == ChangeRequest.WITHDRAWN
    client.post(reverse('registration:change_request_withdraw'))
    assert ChangeRequest.objects.count() == 1


def test_only_for_verified_profiles(client, member):
    Profile.objects.filter(okuser=member).update(verified=False)
    client.force_login(member)
    assert client.post(reverse(PAGE), _form(member, city='Halle')).status_code == 302
    assert not ChangeRequest.objects.exists()
    client.logout()
    assert '/login' in client.get(reverse(PAGE)).url


def test_unverifying_closes_the_open_request(member):
    change = _ask(member, city='Halle')
    profile = _profile(member)
    profile.verified = False
    profile.save()
    change.refresh_from_db()
    assert change.status == ChangeRequest.UNNEEDED


def test_accept_changes_only_the_wanted_fields(
        client, member, colleague, mailoutbox, django_capture_on_commit_callbacks):
    change = _ask(member, street='Neue Str.')
    Profile.objects.filter(okuser=member).update(comment='Notiz')
    client.force_login(colleague)
    url = reverse('admin:registration_changerequest_change', args=[change.pk])
    page = client.get(url)
    assert 'Alte Str.' in page.content.decode() and 'Neue Str.' in page.content.decode()
    data = {'action': 'accept', 'seen': page.context['seen']}
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, data).status_code == 302
        assert client.post(url, data).status_code == 200
    profile = _profile(member)
    assert (profile.street, profile.comment, profile.verified) == ('Neue Str.', 'Notiz', True)
    change.refresh_from_db()
    assert change.status == ChangeRequest.ACCEPTED and change.decided_by == colleague
    assert LogEntry.objects.filter(object_id=profile.pk, user=colleague).count() == 1
    assert [mail.to for mail in mailoutbox] == [[member.email]]
    assert 'Neue Str.' not in mailoutbox[0].body


def test_name_needs_the_id_document(member, colleague):
    change = _ask(member, last_name='Neumann', birthday=datetime.date(1991, 5, 1))
    with pytest.raises(ChangeRequestError):
        _accept(change, colleague)
    _accept(change, colleague, id_seen=True)
    assert _profile(member).last_name == 'Neumann'
    assert _profile(member).birthday == datetime.date(1991, 5, 1)


def test_changed_data_need_a_second_confirmation(member, colleague):
    change = _ask(member, city='Halle')
    shown = change_requests.fingerprint(change)
    Profile.objects.filter(okuser=member).update(city='Leuna')
    change = ChangeRequest.objects.get()
    with pytest.raises(ChangeRequestError):
        change_requests.accept(change, colleague, shown, moved_ok=True)
    with pytest.raises(ChangeRequestError):
        _accept(change, colleague)
    assert change_requests.rows(change)[0].moved
    assert _accept(change, colleague, moved_ok=True).old_values == {'city': 'Leuna'}
    assert _profile(member).city == 'Halle'


def test_request_edited_while_the_staff_look_at_it(member, colleague):
    change = _ask(member, city='Halle')
    shown = change_requests.fingerprint(change)
    _ask(member, city='Leuna')
    with pytest.raises(ChangeRequestError):
        change_requests.accept(change, colleague, shown)
    assert _profile(member).city == 'Merseburg'


def test_email_is_changed_for_the_login(
        member, colleague, mailoutbox, django_capture_on_commit_callbacks):
    old = member.email
    change = _ask(member, email='neu@example.com')
    with django_capture_on_commit_callbacks(execute=True):
        _accept(change, colleague)
    member.refresh_from_db()
    assert member.email == 'neu@example.com' and member.has_usable_password()
    assert sorted(mail.to[0] for mail in mailoutbox) == sorted([old, 'neu@example.com'])


def test_taken_email_is_refused_twice(member, colleague):
    with pytest.raises(ChangeRequestError):
        _ask(member, email='TEAM@example.com')
    change = _ask(member, email='neu@example.com')
    User.objects.create_user(email='neu@example.com', password='x')
    with pytest.raises(ChangeRequestError):
        _accept(change, colleague)
    change.refresh_from_db()
    assert change.is_open


def test_reject_needs_a_reason(client, member, colleague, mailoutbox, django_capture_on_commit_callbacks):
    change = _ask(member, city='Halle')
    client.force_login(colleague)
    url = reverse('admin:registration_changerequest_change', args=[change.pk])
    client.post(url, {'action': 'reject', 'note': ' '})
    change.refresh_from_db()
    assert change.is_open
    with django_capture_on_commit_callbacks(execute=True):
        client.post(url, {'action': 'reject', 'note': 'Bitte <b>Nachweis</b> & Ausweis zeigen'})
    change.refresh_from_db()
    assert change.status == ChangeRequest.REJECTED and _profile(member).city == 'Merseburg'
    assert 'Bitte <b>Nachweis</b> & Ausweis zeigen' in mailoutbox[0].body
    client.force_login(member)
    assert 'Bitte &lt;b&gt;Nachweis' in client.get(reverse('registration:user_data')).content.decode()


def test_mail_server_down_keeps_the_decision(
        member, colleague, monkeypatch, django_capture_on_commit_callbacks):
    def broken(**kwargs):
        raise OSError('down')
    monkeypatch.setattr('registration.email.send_mail', broken)
    change = _ask(member, city='Halle')
    with django_capture_on_commit_callbacks(execute=True):
        _accept(change, colleague)
    assert _profile(member).city == 'Halle'


def test_nobody_decides_about_the_own_data(member):
    member.is_staff = True
    member.save()
    member.user_permissions.add(Permission.objects.get(codename='change_profile'))
    member = User.objects.get(pk=member.pk)
    change = _ask(member, city='Halle')
    with pytest.raises(ChangeRequestError):
        _accept(change, member)
    with pytest.raises(ChangeRequestError):
        change_requests.reject(change, member, 'nein')
    member.is_superuser = True
    _accept(change, member)
    assert _profile(member).city == 'Halle'


def test_staff_without_permission_see_nothing(client, member):
    change = _ask(member, city='Halle')
    client.force_login(User.objects.create_user(email='x@example.com', password='x', is_staff=True))
    assert client.get(reverse(LIST)).status_code == 403
    url = reverse('admin:registration_changerequest_change', args=[change.pk])
    assert client.post(url, {'action': 'reject', 'note': 'x'}).status_code != 200
    change.refresh_from_db()
    assert change.is_open


def test_list_shows_open_first_and_the_profile_links_to_it(client, member, colleague):
    done = _ask(member, city='Halle')
    change_requests.withdraw(member.profile)
    waiting = _ask(member, city='Leuna')
    ChangeRequest.objects.filter(pk=waiting.pk).update(created_at=done.created_at - datetime.timedelta(1))
    client.force_login(colleague)
    page = client.get(reverse(LIST), {'q': 'Mustermann'})
    assert [change.pk for change in page.context['cl'].result_list] == [waiting.pk, done.pk]
    profile = client.get(reverse('admin:registration_profile_change', args=[member.profile.pk]))
    assert reverse('admin:registration_changerequest_change', args=[waiting.pk]) in profile.content.decode()


def test_requests_go_with_the_profile(client, member, django_user_model):
    change = _ask(member, city='Halle')
    boss = django_user_model.objects.create_superuser(email='boss@example.com', password='x')
    client.force_login(boss)
    assert client.get(
        reverse('admin:registration_changerequest_delete', args=[change.pk])).status_code == 403
    client.post(reverse('admin:registration_profile_delete', args=[member.profile.pk]), {'post': 'yes'})
    assert not Profile.objects.filter(okuser=member).exists()
    assert not ChangeRequest.objects.exists()


def test_notification_closes_itself(member, colleague, django_capture_on_commit_callbacks):
    from notifications.models import NotificationEvent
    from notifications.process_state import exclude_inactive_events
    with django_capture_on_commit_callbacks(execute=True):
        change = _ask(member, city='Halle')
        _ask(member, city='Leuna')
    events = NotificationEvent.objects.filter(event_type='registration.change_request')
    assert exclude_inactive_events(events).count() == 1
    assert events[0].payload['url'].endswith(f'/{change.pk}/change/')
    change_requests.withdraw(member.profile)
    assert exclude_inactive_events(events).count() == 0
