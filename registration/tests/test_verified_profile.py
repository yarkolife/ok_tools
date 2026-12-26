"""A verified profile is locked on the server, not only in the browser."""

from django.urls import reverse
import pytest


URL = 'registration:user_data'


def _post(client, **data):
    return client.post(reverse(URL), {'submit': '1', **data})


@pytest.fixture
def verified(user, client):
    """A logged-in user with a verified profile."""
    user.profile.verified = True
    user.profile.save()
    client.force_login(user)
    return user


@pytest.mark.django_db
def test__edit_profile__verified_changes_phone_and_instagram(client, verified):
    """The browser does not send the locked fields; saving works anyway."""
    page = _post(client, phone_number='+4915112345678', mobile_number='', instagram='@demo')
    assert not page.context['form'].errors
    verified.profile.refresh_from_db()
    assert verified.profile.phone_number == '+4915112345678'
    assert verified.profile.instagram == 'demo'
    assert verified.profile.first_name == 'john'


@pytest.mark.django_db
def test__edit_profile__verified_ignores_forged_values(client, verified):
    """Locked fields keep their value even if the request contains them."""
    _post(client, email='other@example.com', first_name='Jane', last_name='Roe', gender='f',
          birthday='1990-01-01', street='X', house_number='9', zipcode='00000', city='Y',
          phone_number='', mobile_number='', instagram='',
          global_producer='on', rental_only='on', member='on')
    email = verified.email
    verified.refresh_from_db()
    profile = type(verified.profile).objects.get(pk=verified.profile.pk)
    assert verified.email == email
    assert (profile.first_name, profile.last_name, profile.street) == ('john', 'doe', 'secondary street')
    assert not (profile.global_producer or profile.rental_only or profile.member)


@pytest.mark.django_db
def test__edit_profile__open_profile_keeps_marks_of_the_staff(client, user):
    """Before the check everything but the marks can be changed."""
    user.profile.global_producer = True
    user.profile.save()
    client.force_login(user)
    _post(client, email=user.email, first_name='Jane', last_name='doe', gender='m',
          birthday='1989-09-05', street='X', house_number='9', zipcode='00000', city='Y',
          phone_number='', mobile_number='', instagram='')
    user.profile.refresh_from_db()
    assert user.profile.first_name == 'Jane'
    assert user.profile.global_producer


@pytest.mark.django_db
def test__edit_profile__several_errors_are_readable(client, user):
    """The message lists the errors; it was a row of single letters."""
    client.force_login(user)
    page = _post(client, email='', first_name='')
    text = [str(m) for m in page.context['messages']][0]
    assert text.split('\n\n')[0] == str(page.context['form'].errors['email'][0])
