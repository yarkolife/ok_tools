"""Storages the server mounts itself: admin, encryption, agent endpoint, agent units."""

from django.contrib.auth.models import Permission
from django.test import override_settings
from django.urls import reverse
from media_files import storage_mounts
from media_files.models import StorageLocation
from pathlib import Path
import importlib.util
import json
import pytest


TOKEN = 'test-agent-token-' + 'x' * 20
SYNC_URL = '/internal/storage/host-sync/'


def _agent():
    """deployment/storage/oktools-storage.py as a module."""
    path = Path(__file__).resolve().parents[1] / 'deployment' / 'storage' / 'oktools-storage.py'
    spec = importlib.util.spec_from_file_location('oktools_storage', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def superuser_client(client, django_user_model):
    user = django_user_model.objects.create_superuser(
        email='admin.mustermann@example.com', password='x')
    client.force_login(user)
    return client


def _smb_storage(**extra):
    data = dict(name='NAS Archiv (Demo)', storage_type='ARCHIVE', mount_kind='smb',
                mount_location=r'\\nas.example\Archiv\Videos', mount_username='OK\\max',
                mount_password=storage_mounts.encrypt('geheim'), is_active=True)
    data.update(extra)
    storage = StorageLocation(**data)
    storage_mounts.clean_mount(storage)
    storage_mounts.note_config_change(storage, None)
    storage.save()
    return storage


def _sync(client, body=None, token=TOKEN, **headers):
    return client.post(SYNC_URL, data=json.dumps(body or {}), content_type='application/json',
                       HTTP_X_INTERNAL_TOKEN=token, **headers)


# ---------------------------------------------------------------- address

@pytest.mark.parametrize('raw, kind, remote', [
    (r'\\nas\share\dir', 'smb', '//nas/share/dir'),
    ('smb://192.168.1.10/Videos', 'smb', '//192.168.1.10/Videos'),
    ('//nas/share/', 'smb', '//nas/share'),
    ('nas:/export/media', 'nfs', 'nas:/export/media'),
    ('nfs://nas/export', 'nfs', 'nas:/export'),
    ('/mnt/disk2/', 'local', '/mnt/disk2'),
])
def test__storage_mounts__parse_location(raw, kind, remote):
    loc = storage_mounts.parse_location(raw)
    assert (loc.kind, loc.remote) == (kind, remote)


@pytest.mark.parametrize('raw', [
    'Z:\\Videos', 'ftp://nas/x', r'\\nas', '/etc/ssl', '/srv/oktools/volumes/x',
    'nas:/', '/mnt/../etc', 'irgendwas',
])
def test__storage_mounts__parse_location_refuses(raw):
    with pytest.raises(storage_mounts.LocationError):
        storage_mounts.parse_location(raw)


def test__storage_mounts__password_encrypted_roundtrip():
    token = storage_mounts.encrypt('geheim')
    assert token != 'geheim' and token.startswith('gAAAAA')
    assert storage_mounts.decrypt(token) == 'geheim'
    assert storage_mounts.encrypt(token) == token  # not encrypted twice


# ---------------------------------------------------------------- admin

@pytest.mark.django_db
def test__storage_mounts__superuser_adds_smb_share(superuser_client):
    response = superuser_client.post(reverse('admin:media_files_storagelocation_add'), {
        'name': 'NAS Playout (Demo)', 'storage_type': 'PLAYOUT', 'path': '', 'unc_path': '',
        'is_active': 'on', 'mount_kind': 'smb', 'mount_location': r'\\nas.example\Playout',
        'mount_username': 'max', 'mount_domain': '', 'mount_password': 'geheim',
        'smb_version': 'auto', 'scan_schedule': '',
    })
    assert response.status_code == 302, response.content.decode()[:3000]
    storage = StorageLocation.objects.get(name='NAS Playout (Demo)')
    assert storage.mount_remote == '//nas.example/Playout'
    assert storage.mount_slug == 'nas-playout-demo'
    assert storage.path == '/srv/oktools/volumes/nas-playout-demo'
    assert storage.mount_password != 'geheim'
    assert storage_mounts.decrypt(storage.mount_password) == 'geheim'
    assert storage.mount_config_version == 1
    assert storage.mount_status == StorageLocation.MOUNT_STATUS_PENDING

    page = superuser_client.get(reverse('admin:media_files_storagelocation_change',
                                        args=[storage.pk]))
    assert 'geheim' not in page.content.decode()
    assert storage.mount_password not in page.content.decode()


@pytest.mark.django_db
def test__storage_mounts__empty_password_keeps_stored_one(superuser_client):
    storage = _smb_storage()
    stored = storage.mount_password
    response = superuser_client.post(
        reverse('admin:media_files_storagelocation_change', args=[storage.pk]), {
            'name': storage.name, 'storage_type': 'ARCHIVE', 'unc_path': '',
            'is_active': 'on', 'mount_kind': 'smb', 'mount_location': storage.mount_location,
            'mount_username': 'max', 'mount_domain': 'OK', 'mount_password': '',
            'smb_version': 'auto', 'scan_schedule': '',
        })
    assert response.status_code == 302, response.content.decode()[:3000]
    storage.refresh_from_db()
    assert storage.mount_password == stored
    assert storage.mount_config_version == 1  # nothing the agent applies changed


@pytest.mark.django_db
def test__storage_mounts__staff_cannot_set_up_a_share(client, django_user_model):
    staff = django_user_model.objects.create_user(email='staff.mustermann@example.com',
                                                  password='x')
    staff.is_staff = True
    staff.save()
    staff.user_permissions.add(*Permission.objects.filter(
        codename__in=['add_storagelocation', 'change_storagelocation', 'view_storagelocation']))
    client.force_login(staff)
    response = client.post(reverse('admin:media_files_storagelocation_add'), {
        'name': 'Fremd (Demo)', 'storage_type': 'CUSTOM', 'path': '/mnt/fremd', 'unc_path': '',
        'is_active': 'on', 'mount_kind': 'smb', 'mount_location': r'\\evil\share',
        'mount_password': 'x', 'scan_schedule': '',
    })
    assert response.status_code == 302, response.content.decode()[:3000]
    storage = StorageLocation.objects.get(name='Fremd (Demo)')
    assert storage.mount_kind == '' and storage.mount_remote == ''
    assert storage.path == '/mnt/fremd'


@pytest.mark.django_db
def test__storage_mounts__duplicate_share_refused():
    _smb_storage()
    other = StorageLocation(name='Doppelt (Demo)', mount_kind='smb',
                            mount_location='smb://nas.example/Archiv/Videos')
    with pytest.raises(Exception) as exc:
        storage_mounts.clean_mount(other)
    assert 'NAS Archiv (Demo)' in str(exc.value)


# ---------------------------------------------------------------- agent endpoint

@pytest.mark.django_db
@override_settings(STORAGE_AGENT_TOKEN=TOKEN)
def test__storage_agent__needs_token_and_direct_call(client):
    storage = _smb_storage()
    assert _sync(client, token='wrong').status_code == 403
    assert _sync(client, token='').status_code == 403
    via_nginx = _sync(client, HTTP_X_FORWARDED_FOR='203.0.113.9')
    assert via_nginx.status_code == 404
    from_lan = _sync(client, REMOTE_ADDR='192.168.1.77')
    assert from_lan.status_code == 404
    response = _sync(client)
    assert response.status_code == 200
    entry = response.json()['storages'][0]
    assert entry['id'] == storage.pk and entry['password'] == 'geheim'
    assert entry['remote'] == '//nas.example/Archiv/Videos'
    assert (entry['username'], entry['domain']) == ('max', 'OK')


@pytest.mark.django_db
@override_settings(STORAGE_AGENT_TOKEN='')
def test__storage_agent__off_without_token(client):
    assert _sync(client, token='').status_code == 403


@pytest.mark.django_db
@override_settings(STORAGE_AGENT_TOKEN=TOKEN)
def test__storage_agent__report_down_and_back_notifies(client, django_capture_on_commit_callbacks,
                                                       django_user_model):
    from notifications.models import NotificationEvent
    from notifications.models import Subscription
    from notifications.models import UserNotification

    admin = django_user_model.objects.create_user(
        email='speicher-admin@example.com', password='x', is_staff=True, is_superuser=True)
    Subscription.objects.create(user=admin, module='media_files',
                                event_type=Subscription.ALL_TYPES)

    def events(code):
        return NotificationEvent.objects.filter(event_type=code).count()

    storage = _smb_storage()
    version = storage.mount_config_version
    up = {'mounted': True, 'responding': True, 'free_bytes': 5 * 10 ** 12,
          'total_bytes': 8 * 10 ** 12, 'applied_version': version, 'checked_at': '1'}
    with django_capture_on_commit_callbacks(execute=True):
        assert _sync(client, {'report': {'smb_helper': True},
                              'storages': {str(storage.pk): up}}).status_code == 200
    storage.refresh_from_db()
    assert storage.mount_status == StorageLocation.MOUNT_STATUS_OK
    assert storage.mount_free_bytes == 5 * 10 ** 12
    assert storage_mounts.agent_online()
    assert events('media_files.storage_down') == 0

    down = {'mounted': False, 'error': 'Zugriff verweigert: Benutzername oder Passwort falsch',
            'applied_version': version, 'checked_at': '2'}
    with django_capture_on_commit_callbacks(execute=True):
        _sync(client, {'storages': {str(storage.pk): down}})
        _sync(client, {'storages': {str(storage.pk): {**down, 'checked_at': '3'}}})
    storage.refresh_from_db()
    assert storage.mount_status == StorageLocation.MOUNT_STATUS_ERROR
    assert 'Passwort falsch' in storage.mount_error
    assert events('media_files.storage_down') == 1  # once, not every minute
    event = NotificationEvent.objects.get(event_type='media_files.storage_down')
    assert 'Passwort falsch' in event.payload['error']
    # Copies and exports fail until it is back: the subscriber gets it at once.
    item = UserNotification.objects.get(user=admin, event=event)
    assert item.dismissed_at is None

    with django_capture_on_commit_callbacks(execute=True):
        _sync(client, {'storages': {str(storage.pk): {**up, 'checked_at': '4'}}})
    assert events('media_files.storage_back') == 1
    item.refresh_from_db()
    assert item.dismissed_at is not None  # back again: nothing left to do
    storage.refresh_from_db()
    assert storage.mount_status == StorageLocation.MOUNT_STATUS_OK and not storage.mount_error



@pytest.mark.django_db
def test__storage_mounts__config_change_raises_version():
    storage = _smb_storage()
    before = storage_mounts.config_snapshot(storage)
    storage_mounts.note_config_change(storage, before)
    assert storage.mount_config_version == 1
    storage.mount_read_only = True
    storage_mounts.note_config_change(storage, before)
    assert storage.mount_config_version == 2
    assert storage_mounts.status_from(
        {'mounted': True, 'responding': True, 'applied_version': 1}, storage
    ) == StorageLocation.MOUNT_STATUS_PENDING


@pytest.mark.django_db
def test__storage_mounts__changelist_shows_status(superuser_client):
    storage = _smb_storage()
    StorageLocation.objects.filter(pk=storage.pk).update(
        mount_status=StorageLocation.MOUNT_STATUS_ERROR,
        mount_error='NAS antwortet nicht - ausgeschaltet (mount error(112))')
    page = superuser_client.get(reverse('admin:media_files_storagelocation_changelist'))
    assert page.status_code == 200
    assert 'NAS antwortet nicht - ausgeschaltet' in page.content.decode()


@pytest.mark.django_db
def test__storage_mounts__check_now_manual_dir(superuser_client, tmp_path):
    storage = StorageLocation.objects.create(name='Lokal (Demo)', path=str(tmp_path))
    (tmp_path / 'a.mp4').write_bytes(b'x')
    response = superuser_client.post(
        reverse('admin:media_files_storagelocation_check_mount', args=[storage.pk]))
    assert response.status_code == 302
    result = storage_mounts.check_now(storage)
    assert result['responding'] is True and result['free_bytes'] > 0


# ---------------------------------------------------------------- host agent

def test__storage_agent_script__smb_unit():
    agent = _agent()
    st = {'id': 3, 'slug': 'nas-archiv', 'name': 'NAS Archiv', 'kind': 'smb',
          'remote': '//nas/Archiv', 'username': 'max', 'password': 'p%w', 'domain': 'OK',
          'smb_version': 'auto', 'read_only': False}
    unit, cred = agent.render(st, None, {'USER_UID': '1001', 'USER_GID': '1002'})
    assert 'What=//nas/Archiv' in unit
    assert 'Where=/srv/oktools/volumes/nas-archiv' in unit
    options = next(line for line in unit.splitlines() if line.startswith('Options='))
    for opt in ('soft', 'nofail', '_netdev', 'uid=1001', 'gid=1002',
                'credentials=/etc/oktools-storage/nas-archiv.cred'):
        assert opt in options
    assert 'vers=' not in options and ',ro' not in options
    assert 'password' not in unit
    assert cred == 'username=max\npassword=p%w\ndomain=OK\n'
    unit2, _ = agent.render(st, '2.0', {})
    assert 'vers=2.0' in unit2


def test__storage_agent_script__nfs_local_guest():
    agent = _agent()
    nfs, cred = agent.render({'slug': 'n', 'kind': 'nfs', 'remote': 'nas:/export',
                              'read_only': True}, None, {})
    assert cred is None and 'Type=nfs' in nfs and 'soft' in nfs and ',ro' in nfs
    local, _ = agent.render({'slug': 'l', 'kind': 'local', 'remote': '/mnt/disk'}, None, {})
    assert 'Options=bind' in local
    guest, cred = agent.render({'slug': 'g', 'kind': 'smb', 'remote': '//nas/pub'}, None, {})
    assert cred is None and 'Options=guest' in guest
    with pytest.raises(ValueError):
        agent.render({'slug': 'x', 'kind': 'smb', 'remote': '//nas/a\nb'}, None, {})


def test__storage_agent_script__host_header_and_hints():
    agent = _agent()
    assert agent.host_header({'ALLOWED_HOSTS': '*, tools.example.org,localhost'}) == 'tools.example.org'
    assert agent.host_header({}) == 'localhost'
    assert agent.explain('mount error(13): Permission denied').startswith('Zugriff verweigert')
    assert agent.explain('mount error(112): Host is down').startswith('NAS antwortet nicht')


def test__storage_agent_script__reconcile_loop(tmp_path, monkeypatch):
    """Units and credentials appear, SMB falls back to 2.0, a busy share stays,
    a deleted share is removed - systemctl is simulated."""
    agent = _agent()
    monkeypatch.setattr(agent, 'UNIT_DIR', tmp_path / 'units')
    monkeypatch.setattr(agent, 'VOLUMES', tmp_path / 'volumes')
    monkeypatch.setattr(agent, 'CRED_DIR', tmp_path / 'cred')
    monkeypatch.setattr(agent, 'LOG', tmp_path / 'agent.log')
    (tmp_path / 'units').mkdir()
    calls = []
    active = set()
    fail_first = {'nas': True}
    busy = set()

    def fake_run(cmd, timeout=60):
        calls.append(cmd)
        if cmd[0] == 'systemd-escape':
            return 0, 'srv-oktools-volumes-' + Path(cmd[-1]).name + '.mount'
        if cmd[:2] == ['systemctl', 'is-active']:
            return 0, 'active' if cmd[2] in active else 'inactive'
        if cmd[:2] == ['systemctl', 'restart']:
            unit = (agent.UNIT_DIR / cmd[2]).read_text()
            if fail_first.get('nas') and 'vers=2.0' not in unit:
                return 1, 'failed'
            active.add(cmd[2])
            return 0, ''
        if cmd[:2] == ['systemctl', 'stop']:
            if cmd[2] in busy:
                return 1, 'target is busy'
            active.discard(cmd[2])
            return 0, ''
        if cmd[0] == 'journalctl':
            return 0, 'mount error(112): Host is down'
        return 0, ''

    monkeypatch.setattr(agent, 'run', fake_run)
    st = {'id': 1, 'slug': 'nas', 'name': 'NAS', 'kind': 'smb', 'remote': '//nas/a',
          'username': 'max', 'password': 'geheim', 'smb_version': 'auto', 'enabled': True,
          'config_version': 4}
    state = {}
    agent.reconcile([st], state, {})
    unit = tmp_path / 'units' / 'srv-oktools-volumes-nas.mount'
    cred = tmp_path / 'cred' / 'nas.cred'
    assert unit.exists() and 'vers=2.0' in unit.read_text()  # fell back for an old NAS
    assert oct(cred.stat().st_mode & 0o777) == '0o600'
    assert 'password=geheim' in cred.read_text()
    assert state['storages']['nas']['applied_version'] == 4

    # Deleted in the admin while a copy runs: stays, says why; then goes.
    busy.add(unit.name)
    agent.reconcile([], state, {})
    assert unit.exists()
    assert 'benutzt' in state['storages']['nas']['remove_error']
    busy.clear()
    agent.reconcile([], state, {})
    assert not unit.exists() and not cred.exists()
    assert 'nas' not in state['storages']
    assert ['systemctl', 'reset-failed', unit.name] in calls


def test__storage_agent_script__share_that_stopped_answering(tmp_path, monkeypatch):
    """A mounted share whose NAS is gone: stat on the mount point fails with
    "Host is down". The agent must carry on (and report), not crash."""
    import errno

    agent = _agent()
    monkeypatch.setattr(agent, 'UNIT_DIR', tmp_path / 'units')
    monkeypatch.setattr(agent, 'VOLUMES', tmp_path / 'volumes')
    monkeypatch.setattr(agent, 'CRED_DIR', tmp_path / 'cred')
    monkeypatch.setattr(agent, 'LOG', tmp_path / 'agent.log')
    (tmp_path / 'units').mkdir()
    dead = tmp_path / 'volumes' / 'nas'
    dead.mkdir(parents=True)  # the mount point exists, the share behind it is gone

    def fake_run(cmd, timeout=60):
        if cmd[0] == 'systemd-escape':
            return 0, 'srv-oktools-volumes-' + Path(cmd[-1]).name + '.mount'
        if cmd[:2] == ['systemctl', 'is-active']:
            return 0, 'active'
        return 0, ''

    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self == dead:
            raise OSError(errno.EHOSTDOWN, 'Host is down', str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(agent, 'run', fake_run)
    monkeypatch.setattr(agent, 'mount_entry',
                        lambda where: {'fstype': 'cifs', 'ro': False, 'vers': '3.1.1'}
                        if where == dead else None)
    monkeypatch.setattr(Path, 'stat', stat)
    st = {'id': 1, 'slug': 'nas', 'name': 'NAS', 'kind': 'smb', 'remote': '//nas/a',
          'username': '', 'password': '', 'smb_version': 'auto', 'enabled': True,
          'config_version': 1}
    state = {}
    agent.reconcile([st], state, {})  # must not raise
    assert state['storages']['nas']['applied_version'] == 1


@pytest.fixture
def host(tmp_path, monkeypatch):
    """The agent on a server where only <tmp>/mnt is allowed."""
    agent = _agent()
    for name in ('mnt', 'home', 'units', 'volumes'):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(agent, 'DEFAULT_ROOTS', (str(tmp_path / 'mnt'),))
    monkeypatch.setattr(agent, 'ROOTS_FILE', tmp_path / 'etc' / 'storage-roots')
    monkeypatch.setattr(agent, 'UNIT_DIR', tmp_path / 'units')
    monkeypatch.setattr(agent, 'VOLUMES', tmp_path / 'volumes')
    monkeypatch.setattr(agent, 'CRED_DIR', tmp_path / 'cred')
    monkeypatch.setattr(agent, 'LOG', tmp_path / 'agent.log')
    agent.tmp = tmp_path
    return agent


def test__storage_agent_script__local_directory_only_below_allowed_roots(host):
    disk = host.tmp / 'mnt' / 'disk'
    disk.mkdir()
    assert host.local_source(str(disk)) == str(disk)
    (host.tmp / 'mnt' / 'link').symlink_to(host.tmp / 'home')
    (host.tmp / 'mnt-other').mkdir()
    for path in ('/', '/etc', str(host.tmp / 'home'), str(host.tmp / 'mnt' / 'link'),
                 str(host.tmp / 'mnt' / '..' / 'home'), str(host.tmp / 'mnt-other'), str(host.VOLUMES)):
        with pytest.raises(ValueError):
            host.local_source(path)
        with pytest.raises(ValueError):
            host.render({'slug': 'x', 'kind': 'local', 'remote': path}, None, {})


def test__storage_agent_script__more_roots_only_from_a_file_of_root(host):
    home = str(host.tmp / 'home')
    host.ROOTS_FILE.parent.mkdir()
    host.ROOTS_FILE.write_text(f'# comment\n{home}\n/\nrelative\n')
    host.ROOTS_FILE.chmod(0o666)
    assert home not in host.allowed_roots()  # anybody could have written it
    host.ROOTS_FILE.chmod(0o644)
    import os
    if os.geteuid() == 0:
        assert home in host.allowed_roots()
        assert host.local_source(home) == home
        assert '/' not in host.allowed_roots()


def test__storage_agent_script__update_keeps_directories_in_use(host):
    home = str(host.tmp / 'home')
    (host.UNIT_DIR / 'srv-a.mount').write_text(
        f'{host.MARKER}\n[Mount]\nWhat={home}\nWhere={host.VOLUMES}/a\nType=none\nOptions=bind\n')
    host.keep_existing_roots()
    assert home in host.ROOTS_FILE.read_text().splitlines()
    assert oct(host.ROOTS_FILE.stat().st_mode & 0o777) == '0o644'
    host.ROOTS_FILE.write_text('# mine\n')
    host.keep_existing_roots()  # never overwritten
    assert host.ROOTS_FILE.read_text() == '# mine\n'


def test__storage_agent_script__refused_directory_is_not_mounted_and_said(host, monkeypatch):
    calls = []

    def fake_run(cmd, timeout=60):
        calls.append(cmd)
        if cmd[0] == 'systemd-escape':
            return 0, 'srv-oktools-volumes-' + Path(cmd[-1]).name + '.mount'
        return (0, 'inactive') if cmd[:2] == ['systemctl', 'is-active'] else (0, '')

    monkeypatch.setattr(host, 'run', fake_run)
    state = {}
    host.reconcile([{'id': 1, 'slug': 'etc', 'name': 'Etc', 'kind': 'local', 'remote': '/etc',
                     'enabled': True, 'config_version': 1}], state, {})
    assert not list(host.UNIT_DIR.iterdir())
    assert not [c for c in calls if c[:2] == ['systemctl', 'restart']]
    assert 'freigegeben' in state['storages']['etc']['config_error']


@pytest.mark.django_db
def test__storage_mounts__form_hints_at_directories_the_server_refuses():
    from django.core.exceptions import ValidationError
    from unittest.mock import patch

    def clean(path):
        storage_mounts.clean_mount(StorageLocation(
            name='Platte', storage_type='CUSTOM', mount_kind='local', mount_location=path))

    clean('/mnt/disk')
    with pytest.raises(ValidationError, match='storage-roots'):
        clean('/opt/disk')
    with patch('media_files.storage_mounts.agent_report') as report:
        report.return_value.report = {'local_roots': ['/data']}
        clean('/data/disk')
        with pytest.raises(ValidationError):
            clean('/database')
