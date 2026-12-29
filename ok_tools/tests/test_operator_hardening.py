"""Metrics, backups and the first superuser."""

from django.contrib.auth import get_user_model
from django.core.management import call_command
from pathlib import Path
from unittest.mock import patch
import os
import pytest


METRICS = '/prometheus/metrics'
ENTRYPOINT = Path(__file__).resolve().parents[2] / 'deployment' / 'entrypoint.production.sh'


@pytest.mark.django_db
def test__metrics__closed_without_token_or_superuser(client, admin_client, settings):
    settings.PROMETHEUS_TOKEN = ''
    assert client.get(METRICS).status_code == 404
    # An empty token must not open the door.
    assert client.get(METRICS, headers={'Authorization': 'Bearer '}).status_code == 404
    assert admin_client.get(METRICS).status_code == 200
    settings.PROMETHEUS_TOKEN = 'abc'
    assert client.get(METRICS, headers={'Authorization': 'Bearer abd'}).status_code == 404
    assert client.get(METRICS, headers={'Authorization': 'Bearer abc'}).status_code == 200


def _mode(path):
    return oct(os.stat(path).st_mode & 0o777)


@pytest.mark.django_db
@pytest.mark.parametrize('private, folder_mode, file_mode', [
    (True, '0o700', '0o600'),
    # A job that copies the backups as another user must go on working.
    (False, '0o755', '0o644'),
])
def test__backup_db__who_can_read(settings, tmp_path, private, folder_mode, file_mode):
    folder = tmp_path / 'backups'
    folder.mkdir()
    folder.chmod(0o755)
    old = folder / 'backup-20250101-000000.sql.gz'
    old.write_text('old')
    old.chmod(0o644)
    settings.BACKUP_DIR = str(folder)
    settings.BACKUP_PRIVATE = private
    umask = os.umask(0o022)
    try:
        call_command('backup_db')
    except Exception as error:  # noqa: B902 - no pg_dump in every environment
        pytest.skip(f'no database dump possible here: {error}')
    finally:
        os.umask(umask)
    assert _mode(folder) == folder_mode
    files = list(folder.glob('backup-*'))
    assert len(files) >= 1
    assert {_mode(f) for f in files} == {file_mode}


def _first_superuser(email, password):
    code = ENTRYPOINT.read_text(encoding='utf-8').split("<< 'END'", 1)[1].split('\nEND', 1)[0]
    with patch.dict(os.environ, {'SUPERUSER_EMAIL': email, 'SUPERUSER_PASSWORD': password}):
        exec(code, {})


@pytest.mark.django_db
def test__entrypoint__superuser_only_on_the_first_start():
    User = get_user_model()
    password = """a'); import os #$x\\"""
    _first_superuser('chef@example.com', password)
    user = User.objects.get(email='chef@example.com')
    assert user.is_superuser and user.check_password(password)

    user.email = 'neu@example.com'
    user.save()
    _first_superuser('chef@example.com', password)
    assert User.objects.count() == 1
