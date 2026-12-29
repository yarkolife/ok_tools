"""E-mail addresses as logins, and who may change which account."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from ok_tools.testing import PWD
from registration import accounts
from registration import change_requests
from registration import views
from registration.email import send_auth_mail
from registration.models import Profile
import datetime
import pytest
import re


pytestmark = pytest.mark.django_db

User = get_user_model()
LIST = reverse('admin:registration_okuser_changelist')


def _old(email, password='old-password', **values):
    """Account from before addresses were stored in lower case."""
    user = User(email=email, **values)
    user.set_password(password)
    user.save()
    return user


def _change(user):
    return reverse('admin:registration_okuser_change', args=[user.pk])


def _password(user):
    return reverse('admin:auth_user_password_change', args=[user.pk])


@pytest.fixture
def staff(db):
    """Staff without superuser rights who look after the members."""
    user = User.objects.create_user('team@example.com', password=PWD, is_staff=True)
    user.user_permissions.set(Permission.objects.filter(
        content_type__app_label='registration',
        codename__in=['add_okuser', 'change_okuser', 'delete_okuser', 'view_okuser',
                      'change_profile', 'delete_profile']))
    return user


@pytest.fixture
def boss(db):
    return User.objects.create_superuser('boss@example.com', password=PWD)


@pytest.fixture
def member(user):
    return user


def _data(user, **changes):
    """Post data of the own page."""
    data = {'submit': '1', 'email': user.email, 'first_name': 'john', 'last_name': 'doe',
            'gender': 'm', 'birthday': '1989-09-05', 'street': 'X', 'house_number': '9',
            'zipcode': '00000', 'city': 'Y'}
    return {**data, **changes}


def _registration(email):
    return {'email': email, 'first_name': 'Max', 'last_name': 'Mustermann', 'gender': 'm',
            'birthday': '1990-05-01', 'street': 'X', 'house_number': '9', 'zipcode': '06217',
            'city': 'Y', 'privacy_agreement': 'on', 'usage_agreement': 'on'}


# Addresses in upper and lower case


def test_the_best_match_comes_first():
    first, second = _old('ADA@example.com'), _old('Ada@example.com')
    assert accounts.find('ada@example.com') == first
    third = _old('ada@example.com')
    assert accounts.find('aDa@example.com') == third
    assert accounts.find('Ada@example.com') == second
    assert accounts.find('') is None and accounts.find(None) is None


def test_two_accounts_with_one_address_can_log_in(client):
    old, new = _old('Ada@example.com', 'first-pw'), _old('ada@example.com', 'second-pw')
    for password, account in (('first-pw', old), ('second-pw', new)):
        client.logout()
        client.post(reverse('login'), {'username': 'ADA@example.com', 'password': password})
        assert client.session['_auth_user_id'] == str(account.pk)
    client.logout()
    client.post(reverse('login'), {'username': 'ada@example.com', 'password': 'wrong'})
    assert '_auth_user_id' not in client.session


def test_inactive_twin_does_not_log_in(client):
    _old('Ada@example.com', 'same-pw', is_active=False)
    assert not client.login(username='ada@example.com', password='same-pw')


def test_reset_with_two_accounts_goes_to_the_stored_address(client, mailoutbox):
    _old('Ada@example.com')
    _old('ada@example.com')
    assert client.post(reverse('password_reset'), {'email': 'Ada@example.com'}).status_code == 302
    assert [mail.to for mail in mailoutbox] == [['Ada@example.com']]


def test_reset_for_an_old_address_with_capitals(client, mailoutbox):
    _old('Ada@Example.com')
    client.post(reverse('password_reset'), {'email': 'ada@example.com'})
    assert [mail.to for mail in mailoutbox] == [['Ada@Example.com']]


def test_link_for_the_password_with_two_accounts(member, mailoutbox):
    _old(member.email.upper())
    send_auth_mail(member.email, 'example.com')
    assert mailoutbox[0].to == [member.email]


def test_member_cannot_take_an_address_in_other_case(client, member, boss):
    client.force_login(member)
    client.post(reverse('registration:user_data'),
                _data(member, email='Boss@Example.com', current_password=PWD))
    member.refresh_from_db()
    assert member.email == 'user@example.com'


def test_new_own_address_is_lower_case_and_needs_the_password(client, member):
    client.force_login(member)
    url = reverse('registration:user_data')
    assert 'current_password' in client.get(url).content.decode()
    for password in ('', 'wrong'):
        page = client.post(url, _data(member, email='New@Example.com', current_password=password))
        assert page.context['form'].errors['current_password']
        member.refresh_from_db()
        assert member.email == 'user@example.com'
    client.post(url, _data(member, email='New@Example.com', current_password=PWD))
    member.refresh_from_db()
    assert member.email == 'new@example.com'


def test_own_page_keeps_an_old_address(client, member):
    """Other changes need no password and leave the capitals alone."""
    User.objects.filter(pk=member.pk).update(email='User@Example.com')
    client.force_login(member)
    client.post(reverse('registration:user_data'), _data(member, email='User@Example.com', city='Halle'))
    member = User.objects.get(pk=member.pk)
    assert (member.email, member.profile.city) == ('User@Example.com', 'Halle')


def test_verified_profile_shows_no_password_field(client, member):
    Profile.objects.filter(okuser=member).update(verified=True)
    client.force_login(member)
    assert 'current_password' not in client.get(reverse('registration:user_data')).content.decode()


def test_admin_stores_lower_case_and_refuses_twins(admin_client, member):
    add = reverse('admin:registration_okuser_add')
    data = {'password1': 'Xk3-long-enough', 'password2': 'Xk3-long-enough', 'usable_password': 'true'}
    page = admin_client.post(add, {**data, 'email': 'USER@example.com'})
    assert page.context['adminform'].form.errors['email']
    assert admin_client.post(add, {**data, 'email': 'Neu@Example.com'}).status_code == 302
    new = User.objects.get(email='neu@example.com')
    page = admin_client.post(_change(new), {'email': 'User@Example.com'})
    assert page.context['adminform'].form.errors['email']
    assert admin_client.post(_change(new), {'email': 'Other@Example.com'}).status_code == 302
    new.refresh_from_db()
    assert new.email == 'other@example.com'


def test_admin_saves_one_of_two_old_accounts(admin_client):
    """The pair stays as it is until somebody changes an address."""
    old, _new = _old('Ada@example.com'), _old('ada@example.com')
    assert admin_client.post(_change(old), {'email': 'Ada@example.com', 'is_staff': 'on'}).status_code == 302
    old.refresh_from_db()
    assert (old.email, old.is_staff) == ('Ada@example.com', True)


def _verified(user):
    Profile.objects.filter(okuser=user).update(
        verified=True, gender='m', birthday=datetime.date(1990, 5, 1))
    return Profile.objects.get(okuser=user)


def test_change_request_stores_lower_case(member, boss):
    profile = _verified(member)
    change = change_requests.submit(profile, {'email': 'Neu@Example.com'}, 'x')
    assert change.new_values == {'email': 'neu@example.com'}
    change_requests.accept(change, boss, change_requests.fingerprint(change))
    member.refresh_from_db()
    assert member.email == 'neu@example.com'


def test_change_request_ignores_the_case_of_an_old_address(member):
    User.objects.filter(pk=member.pk).update(email='User@Example.com')
    change = change_requests.submit(
        _verified(member), {'email': 'user@example.com', 'city': 'Halle'}, 'x')
    assert change.new_values == {'city': 'Halle'}


# Rights of the staff


def test_staff_edit_members(client, staff, member):
    client.force_login(staff)
    assert client.get(LIST).status_code == 200
    assert client.get(_change(member)).status_code == 200
    assert client.post(_change(member), {'email': 'neu@example.com'}).status_code == 302
    data = {'password1': 'Xk3-long-enough', 'password2': 'Xk3-long-enough', 'usable_password': 'true'}
    assert client.post(_password(member), data).status_code == 302
    member = User.objects.get(pk=member.pk)
    assert member.email == 'neu@example.com' and member.check_password('Xk3-long-enough')
    client.post(LIST, {'action': 'delete_selected', '_selected_action': [member.pk], 'post': 'yes'})
    assert not User.objects.filter(pk=member.pk).exists()


@pytest.mark.parametrize('own', [True, False])
def test_staff_give_no_rights(client, staff, member, own):
    account = staff if own else member
    before = set(account.user_permissions.all())
    client.force_login(staff)
    client.post(_change(account), {
        'email': account.email, 'is_superuser': 'on', 'is_staff': 'on',
        'user_permissions': [Permission.objects.get(codename='delete_license').pk]})
    account.refresh_from_db()
    assert not account.is_superuser and account.is_staff == own
    assert set(account.user_permissions.all()) == before


def test_staff_create_no_staff(client, staff):
    client.force_login(staff)
    client.post(reverse('admin:registration_okuser_add'), {
        'email': 'neu@example.com', 'password1': 'Xk3-long-enough', 'password2': 'Xk3-long-enough',
        'usable_password': 'true', 'is_staff': 'on'})
    assert not User.objects.get(email='neu@example.com').is_staff


@pytest.mark.parametrize('superuser', [True, False])
def test_staff_do_not_touch_other_staff(client, staff, superuser):
    other = User.objects.create_user('other@example.com', password=PWD, is_staff=True, is_superuser=superuser)
    client.force_login(staff)
    assert client.get(_change(other)).status_code == 200  # reading stays possible
    assert client.post(_change(other), {'email': 'evil@example.com'}).status_code == 403
    assert client.get(_password(other)).status_code == 403
    assert client.post(_password(other), {'password1': 'Xk3-long', 'password2': 'Xk3-long'}).status_code == 403
    assert client.post(
        reverse('admin:registration_okuser_delete', args=[other.pk]), {'post': 'yes'}).status_code == 403
    client.post(LIST, {'action': 'delete_selected', '_selected_action': [other.pk], 'post': 'yes'})
    other = User.objects.get(pk=other.pk)
    assert other.email == 'other@example.com' and other.check_password(PWD)


def test_superuser_still_manages_everybody(admin_client, staff):
    assert admin_client.get(_password(staff)).status_code == 200
    page = admin_client.post(_change(staff), {'email': staff.email, 'is_staff': 'on', 'is_superuser': 'on'})
    assert page.status_code == 302
    staff.refresh_from_db()
    assert staff.is_superuser


def test_password_hash_is_not_editable(admin_client, member):
    before = member.password
    page = admin_client.get(_change(member)).content.decode()
    assert before not in page and 'name="password"' not in page
    admin_client.post(_change(member), {'email': member.email, 'password': 'plain'})
    member.refresh_from_db()
    assert member.password == before


def test_change_request_does_not_open_staff_accounts(client, staff, member):
    """The address of a superuser is changed by superusers only."""
    User.objects.filter(pk=member.pk).update(is_superuser=True, is_staff=True)
    profile = _verified(member)
    change = change_requests.submit(profile, {'email': 'evil@example.com'}, 'x')
    with pytest.raises(change_requests.ChangeRequestError):
        change_requests.accept(change, staff, change_requests.fingerprint(change))
    client.force_login(staff)
    page = client.get(reverse('admin:registration_changerequest_change', args=[change.pk]))
    assert 'Only an administrator' in page.content.decode()
    change = change_requests.submit(profile, {'city': 'Halle'}, 'x')
    change_requests.accept(change, staff, change_requests.fingerprint(change))
    profile.refresh_from_db()
    assert profile.city == 'Halle'


# What strangers learn


def test_registration_does_not_tell_who_is_registered(client, member, mailoutbox):
    new = client.post(reverse('registration:register'), _registration('new@example.com'), follow=True)
    known = client.post(reverse('registration:register'), _registration('User@example.com'), follow=True)
    assert new.redirect_chain == known.redirect_chain
    pages = [re.sub('csrf[^>]*>', '', page.content.decode()) for page in (new, known)]
    assert pages[0].replace('new@example.com', 'user@example.com') == pages[1]
    client.post(reverse('registration:register'), _registration('user@example.com'))
    assert [mail.to for mail in mailoutbox] == [['new@example.com'], ['user@example.com']]
    assert 'password change' in mailoutbox[1].body
    assert User.objects.filter(email__iexact='user@example.com').count() == 1
    member.refresh_from_db()
    assert member.check_password(PWD)


@pytest.mark.parametrize('email', ['new@example.com', 'user@example.com'])
def test_registration_mail_uses_https(client, member, mailoutbox, email):
    client.post(reverse('registration:register'), _registration(email), secure=True)
    assert 'https://testserver/profile/reset/' in mailoutbox[0].body


def test_unknown_login_is_as_slow_as_a_known_one(client, monkeypatch, caplog):
    hashed = []
    monkeypatch.setattr(User, 'set_password', lambda self, raw: hashed.append(raw))
    client.post(reverse('login'), {'username': 'nobody@example.com', 'password': 'x'})
    assert hashed == ['x']
    assert 'nobody@example.com' not in caplog.text


def test_registrations_are_limited_per_client(client, monkeypatch):
    monkeypatch.setattr(views, 'REGISTRATIONS_PER_IP', 2)
    url = reverse('registration:register')
    codes = [client.post(url, _registration(f'u{n}@example.com')).status_code for n in range(3)]
    assert codes == [302, 302, 429]
    assert User.objects.count() == 2
    assert client.post(
        url, _registration('u9@example.com'), HTTP_X_REAL_IP='203.0.113.9').status_code == 302


def test_resets_are_limited_per_address_and_client(client, member, mailoutbox, monkeypatch):
    url = reverse('password_reset')
    for email in ('user@example.com', 'nobody@example.com'):
        codes = [client.post(url, {'email': email}).status_code for _n in range(6)]
        assert codes == [302] * 5 + [429]
    assert len(mailoutbox) == 5
    monkeypatch.setattr(views, 'RESETS_PER_IP', 1)
    page = client.post(url, {'email': 'third@example.com'})
    assert page.status_code == 429 and 'Too many attempts' in page.content.decode()
