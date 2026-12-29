"""Import and sync of the exchange: POST, rights, no details of errors."""

from austausch.models import ExchangeConfig
from austausch.models import ExchangeItem
from austausch.services.nextcloud_exchange_service import NextcloudExchangeService
from django.contrib.auth.models import Permission
from django.urls import reverse
from types import SimpleNamespace
from unittest.mock import patch
import logging
import pytest


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _enabled(settings):
    settings.AUSTAUSCH_ENABLED = True


@pytest.fixture
def staff(client, django_user_model):
    """Log in a staff member with exactly these rights."""
    def login(*codenames):
        user = django_user_model.objects.create_user(
            email=f'team{len(codenames)}@example.com', password='x', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
        client.force_login(user)
        return client
    return login


@pytest.fixture
def item():
    return ExchangeItem.objects.create(
        filename='1_a.mp4', file_path='/exchange/1_a.mp4', channel='ok', file_type='video')


def test__austausch__get_starts_nothing(staff, item):
    client = staff('view_exchangeitem')
    with patch('austausch.tasks.sync_exchange_folders_task.delay') as sync, \
            patch('austausch.api.ImportService') as service:
        assert client.get(reverse('austausch:api_sync')).status_code == 405
        assert client.get(reverse('austausch:api_import', args=[item.pk])).status_code == 405
    assert not sync.called and not service.called


def test__austausch__sync_and_import_need_a_right(staff, item):
    client = staff()
    with patch('austausch.tasks.sync_exchange_folders_task.delay') as sync, \
            patch('austausch.api.ImportService') as service:
        sync.return_value.id = 'abc'
        assert client.post(reverse('austausch:api_sync')).status_code == 403
        assert client.post(reverse('austausch:api_import', args=[item.pk])).status_code == 403
        assert client.post(reverse('austausch:api_import_batch'), {'item_ids': [item.pk]},
                           content_type='application/json').status_code == 403
        assert not sync.called and not service.called
        assert staff('view_exchangeitem').post(reverse('austausch:api_sync')).status_code == 200


def test__austausch__error_text_stays_in_the_log(staff):
    with patch('austausch.tasks.sync_exchange_folders_task.delay',
               side_effect=RuntimeError('redis://secret.example')):
        response = staff('view_exchangeitem').post(reverse('austausch:api_sync'))
    assert response.status_code == 500
    assert 'secret' not in response.content.decode()


def test__austausch__import_button_posts(staff, item):
    page = staff('view_exchangeitem').get(reverse('admin:austausch_exchangeitem_changelist')).content.decode()
    assert 'onclick="return importExchangeItem(this.href)"' in page
    assert 'function importExchangeItem(url)' in page


def test__austausch__password_neither_in_the_process_list_nor_in_the_log(tmp_path, caplog):
    config = ExchangeConfig.get_config()
    config.nextcloud_base_url = 'https://cloud.example'
    service = NextcloudExchangeService(config)
    service.username, service.password = 'max', 'ge"heim\\1'
    video = tmp_path / '1_a.mp4'
    video.write_bytes(b'x')
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(stdout='500', stderr='curl: (22) error', returncode=22)

    with patch('subprocess.run', fake_run), caplog.at_level(logging.DEBUG, logger='django'), \
            patch.object(service, 'ensure_directory', return_value=True):
        assert service._upload_via_public_share(str(video), '1_a.mp4', 'ShareToken') is False
        service._run_curl(['-X', 'PUT'], 'https://cloud.example/a', 'max:ge"heim\\1', 5)
    assert calls
    for cmd, kwargs in calls:
        assert '-v' not in cmd and '-u' not in cmd
        assert 'geheim' not in ' '.join(cmd) and 'heim' not in ' '.join(cmd)
        assert 'ShareToken' not in ' '.join(cmd)
        assert cmd[:3] == ['curl', '--config', '-']
    assert 'user = "ShareToken:"' in calls[0][1]['input']
    assert 'user = "max:ge\\"heim\\\\1"' in calls[-1][1]['input']
    assert 'ShareToken' not in caplog.text


def test__austausch__curl_reads_address_and_password_from_stdin():
    """With the real curl: the server gets the password as it is stored."""
    import base64
    import http.server
    import shutil
    import threading

    if not shutil.which('curl'):
        pytest.skip('needs curl')
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_PUT(self):
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
            seen.append((self.path, self.headers['Authorization']))
            self.send_response(201)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    password = 'ge"h\\eim #1 \'x'
    result = NextcloudExchangeService._run_curl(
        ['-X', 'PUT', '-T', __file__, '-H', 'Expect:'],
        f'http://127.0.0.1:{server.server_port}/a%20b', f'max:{password}', 20)
    server.server_close()
    assert result.stdout == '201', result.stderr
    assert seen == [('/a%20b', 'Basic ' + base64.b64encode(f'max:{password}'.encode()).decode())]
