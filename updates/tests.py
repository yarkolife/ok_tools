"""System -> Update: the agent endpoint, the operator's requests, the page."""

from datetime import timedelta
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from updates import services
from updates.models import UpdateHostReport
from updates.models import UpdateRequest
import json
import pytest


TOKEN = 'test-update-token-' + 'x' * 20
SYNC_URL = '/internal/update/host-sync/'

STATUS = {
    'installed': {'version': '4.88.0', 'tag': 'stable-v4.88.0', 'commit': 'abc123'},
    'previous': {'version': '4.87.2', 'tag': 'stable-v4.87.2'},
    'available': [{'tag': 'stable-v4.90.0', 'version': '4.90.0', 'signed': True},
                  {'tag': 'stable-v4.91.0', 'version': '4.91.0', 'signed': False}],
    'notes': [{'version': '4.90.0', 'date': '2026-12-10', 'interruption': 'Web-Oberfläche ~1 Min',
               'database': 'Migration', 'text': '* **rental: something new**'}],
    'channel': 'stable', 'timer': 'systemd',
}


@pytest.fixture
def superuser(django_user_model):
    return django_user_model.objects.create_superuser(
        email='admin.mustermann@example.com', password='x')


@pytest.fixture
def superuser_client(client, superuser):
    client.force_login(superuser)
    return client


def _sync(client, body=None, token=TOKEN, **headers):
    return client.post(SYNC_URL, data=json.dumps(body or {}), content_type='application/json',
                       HTTP_X_INTERNAL_TOKEN=token, **headers)


def _report(status=STATUS):
    services.apply_report(status, [])


# ---------------------------------------------------------------- endpoint

@pytest.mark.django_db
@override_settings(UPDATE_AGENT_TOKEN=TOKEN)
def test__updates__endpoint_needs_token_and_a_direct_call_from_the_server(client):
    assert _sync(client, {'status': STATUS}, token='wrong').status_code == 403
    assert _sync(client, {'status': STATUS}, HTTP_X_FORWARDED_FOR='1.2.3.4').status_code == 404
    assert _sync(client, {'status': STATUS}, REMOTE_ADDR='192.168.1.77').status_code == 404
    assert UpdateHostReport.get().reported_at is None
    assert _sync(client, {'status': STATUS}).status_code == 200
    assert UpdateHostReport.get().report['installed']['version'] == '4.88.0'


@pytest.mark.django_db
def test__updates__endpoint_off_without_token(client):
    assert _sync(client, {'status': STATUS}, token='').status_code == 403


@pytest.mark.django_db
@override_settings(UPDATE_AGENT_TOKEN=TOKEN)
def test__updates__request_goes_to_the_agent_once_and_its_result_comes_back(
        client, superuser, django_capture_on_commit_callbacks):
    _report()
    req = services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.90.0')

    answer = _sync(client, {'status': STATUS}).json()
    assert answer['request'] == {'id': req.pk, 'action': 'apply', 'tag': 'stable-v4.90.0',
                                 'run_at': None, 'restore_db': False}
    assert _sync(client, {'status': STATUS}).json()['request'] is None  # taken already
    req.refresh_from_db()
    assert req.state == UpdateRequest.SENT

    _sync(client, {'status': STATUS, 'results': [
        {'request_id': req.pk, 'result': 'running', 'message': ''}]})
    req.refresh_from_db()
    assert req.state == UpdateRequest.RUNNING and req.finished_at is None

    with django_capture_on_commit_callbacks(execute=True):
        _sync(client, {'status': STATUS, 'results': [
            {'request_id': req.pk, 'result': 'rolled_back',
             'message': '/admin/login/ antwortet 500 - zurückgesetzt'}]})
    req.refresh_from_db()
    assert req.state == UpdateRequest.ROLLED_BACK and req.finished_at is not None


@pytest.mark.django_db
def test__updates__failed_update_is_an_action_item_for_subscribed_superusers(
        superuser, django_capture_on_commit_callbacks):
    from notifications.models import NotificationEvent
    from notifications.models import Subscription
    from notifications.models import UserNotification

    Subscription.objects.create(user=superuser, module='system', event_type=Subscription.ALL_TYPES)
    _report()
    req = services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.90.0')
    with django_capture_on_commit_callbacks(execute=True):
        services.apply_report(STATUS, [{'request_id': req.pk, 'result': 'rolled_back',
                                        'message': 'Celery: 3 von 5 Workern antworten'}])
        services.apply_report(STATUS, [{'request_id': req.pk, 'result': 'rolled_back',
                                        'message': 'Celery: 3 von 5 Workern antworten'}])
    event = NotificationEvent.objects.get(event_type='system.update_failed')
    assert event.payload['version'] == '4.90.0'
    assert UserNotification.objects.filter(user=superuser, event=event).count() == 1


@pytest.mark.django_db
def test__updates__new_signed_release_is_announced_once():
    from notifications.models import NotificationEvent

    _report()
    _report()
    events = NotificationEvent.objects.filter(event_type='system.update_available')
    assert [e.payload['version'] for e in events] == ['4.90.0']


# ---------------------------------------------------------------- requests

@pytest.mark.django_db
def test__updates__only_signed_available_versions_and_one_at_a_time(superuser):
    _report()
    with pytest.raises(ValidationError):
        services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.91.0')  # unsigned
    with pytest.raises(ValidationError):
        services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v9.0.0')
    services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.90.0')
    with pytest.raises(ValidationError, match='not finished'):
        services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.90.0')
    # Looking for updates is always possible.
    services.create_request(superuser, UpdateRequest.CHECK)


@pytest.mark.django_db
def test__updates__a_version_that_failed_is_not_offered_again(superuser, superuser_client):
    _report({**STATUS, 'failed': ['stable-v4.90.0']})
    assert services.page_state()['newest'] is None
    with pytest.raises(ValidationError, match='failed before'):
        services.create_request(superuser, UpdateRequest.APPLY, tag='stable-v4.90.0')
    html = superuser_client.get(reverse('admin:updates_page')).content.decode()
    assert 'value="apply"' not in html


@pytest.mark.django_db
def test__updates__schedule_needs_future_time_and_rollback_the_previous_version(superuser):
    _report()
    with pytest.raises(ValidationError):
        services.create_request(superuser, UpdateRequest.SCHEDULE, tag='stable-v4.90.0',
                                run_at=timezone.now() - timedelta(minutes=1))
    planned = services.create_request(superuser, UpdateRequest.SCHEDULE, tag='stable-v4.90.0',
                                      run_at=timezone.now() + timedelta(hours=8))
    assert planned.run_at is not None
    planned.state = UpdateRequest.SCHEDULED
    planned.save()
    with pytest.raises(ValidationError, match='before'):
        services.create_request(superuser, UpdateRequest.ROLLBACK, tag='stable-v4.80.0')
    back = services.create_request(superuser, UpdateRequest.ROLLBACK, tag='stable-v4.87.2',
                                   restore_db=True)
    assert back.restore_db is True


# ---------------------------------------------------------------- page

@pytest.mark.django_db
def test__updates__page_for_superusers_shows_versions_notes_and_buttons(superuser_client):
    _report()
    html = superuser_client.get(reverse('admin:updates_page')).content.decode()
    assert '4.88.0' in html and '4.90.0' in html
    assert 'Web-Oberfläche ~1 Min' in html and 'Migration' in html
    assert 'value="apply"' in html and 'value="schedule"' in html
    assert 'value="rollback"' in html and 'stable-v4.87.2' in html
    assert 'stable-v4.91.0' in html  # the unsigned one is named, not offered
    # The buttons name the version they install; the notes come after them.
    assert 'Update to 4.90.0 now' in html or 'Jetzt auf 4.90.0 aktualisieren' in html
    assert html.index('value="apply"') < html.index('rental: something new')


@pytest.mark.django_db
def test__updates__page_posts_a_request(superuser_client, superuser):
    _report()
    url = reverse('admin:updates_page')
    response = superuser_client.post(url, {'action': 'schedule', 'tag': 'stable-v4.90.0',
                                           'date': (timezone.localdate() + timedelta(days=1)).isoformat(),
                                           'time': '03:30'})
    assert response.status_code == 302
    req = UpdateRequest.objects.get()
    assert req.action == UpdateRequest.SCHEDULE and req.requested_by == superuser
    assert timezone.localtime(req.run_at).strftime('%H:%M') == '03:30'


@pytest.mark.django_db
def test__updates__page_is_for_superusers_only(client, django_user_model):
    staff = django_user_model.objects.create_user(email='staff.mustermann@example.com',
                                                  password='x', is_staff=True)
    client.force_login(staff)
    assert client.get(reverse('admin:updates_page')).status_code == 403
    assert client.post(reverse('admin:updates_page'), {'action': 'check'}).status_code == 403
    assert not UpdateRequest.objects.exists()


@pytest.mark.django_db
def test__updates__page_says_when_the_agent_is_silent(superuser_client):
    html = superuser_client.get(reverse('admin:updates_page')).content.decode()
    assert 'never reported' in html or 'nie gemeldet' in html
    _report()
    UpdateHostReport.objects.filter(pk=1).update(reported_at=timezone.now() - timedelta(hours=2))
    html = superuser_client.get(reverse('admin:updates_page')).content.decode()
    assert 'since' in html or 'seit' in html
