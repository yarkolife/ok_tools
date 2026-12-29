"""What anonymous visitors reach and leave behind."""

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.urls import reverse
from ok_tools import accessibility_views
from ok_tools import rate_limit
from registration.models import OrganizationConfig
import pytest


pytestmark = pytest.mark.django_db

FEEDBACK = {'url': 'https://example.com/', 'barrier_type': 'contrast', 'description': 'x'}


@pytest.mark.parametrize('name', ['schema', 'swagger-ui', 'redoc'])
def test_api_schema_is_for_the_staff(client, name):
    User = get_user_model()
    url = reverse(name)
    assert client.get(url).status_code in (401, 403)
    client.force_login(User.objects.create_user('member@example.com', password='x'))
    assert client.get(url).status_code == 403
    client.force_login(User.objects.create_user('team@example.com', password='x', is_staff=True))
    # Only the access: building the schema fails on some of our views.
    client.raise_request_exception = False
    assert client.get(url).status_code not in (401, 403)


def test_visitors_get_no_session(client):
    response = client.get(reverse('login'), HTTP_ACCEPT_LANGUAGE='de')
    assert response.status_code == 200 and response.headers['Content-Language'] == 'de'
    assert not Session.objects.exists() and 'sessionid' not in response.cookies


def test_language_is_kept_in_a_session(client, user):
    client.force_login(user)
    client.get(reverse('login'), HTTP_ACCEPT_LANGUAGE='de')
    assert client.session['django_language'] == 'de'


def _organization(email):
    config = OrganizationConfig.get_config()
    config.email = email
    config.save()


def test_barriers_are_reported_to_the_office(client, mailoutbox, settings):
    _organization('office@example.org')
    client.post(reverse('accessibility_feedback'), FEEDBACK)
    _organization('')
    settings.OK_EMAIL = 'fallback@example.org'
    client.post(reverse('accessibility_feedback'), FEEDBACK)
    assert [mail.to for mail in mailoutbox] == [['office@example.org'], ['fallback@example.org']]


def test_without_an_office_address_nothing_is_promised(client, mailoutbox, settings):
    _organization('')
    settings.OK_EMAIL = settings.EMAIL_HOST_USER = ''
    page = client.post(reverse('accessibility_feedback'), FEEDBACK)
    assert page.status_code == 200 and 'error sending' in page.content.decode()
    assert not mailoutbox


def test_reports_are_limited(client, mailoutbox, monkeypatch):
    _organization('office@example.org')
    monkeypatch.setattr(accessibility_views, 'MESSAGES_PER_IP', 1)
    codes = [client.post(reverse('accessibility_feedback'), FEEDBACK).status_code for _n in range(2)]
    assert codes == [302, 429] and len(mailoutbox) == 1


def test_a_broken_cache_does_not_close_the_forms(monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError
    monkeypatch.setattr(rate_limit.cache, 'add', broken)
    assert not any(rate_limit.exceeded('x', 'y', 1) for _n in range(3))


def test_dashboard_prints_nothing_about_users(client, user, capsys):
    client.force_login(user)
    assert client.get(reverse('dashboard')).status_code == 200
    assert 'activities' not in capsys.readouterr().out
